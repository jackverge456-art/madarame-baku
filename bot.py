import asyncio
import logging
import uuid
import os
import re
import time

import discord
from discord import app_commands
from discord.ext import commands
from discord.ext.commands import converter as _converter


class MemberOrIdConverter(commands.MemberConverter):
    """Anywhere a command takes a member, a bare user ID works too: ,rob 149137185856894157.
    The member is fetched by ID, so they don't need to be in the cache."""
    async def convert(self, ctx, argument: str):
        text = argument.strip()
        if ctx.guild is not None and text.isdecimal():
            try:
                return await ctx.guild.fetch_member(int(text))
            except discord.HTTPException:       # not a member, or not a real ID (too long, for example)
                raise commands.MemberNotFound(argument)
        return await super().convert(ctx, argument)


# Every text command that annotates discord.Member now uses this converter (slash commands use Discord's picker).
_converter.CONVERTER_MAPPING[discord.Member] = MemberOrIdConverter
from dotenv import load_dotenv

import activity
import dashboard.server
import banmatch
import ledger
from banmatch import BanMatchBlocked
import config
import reminders
from cogs.eternal import resume_eternal
from cooldowns import Cooldowns, retry_text
from db import Database, data_dir
from utils import lacks_permission
from gamefmt import ColorContext, install as install_embed_replies

install_embed_replies()

load_dotenv()
SOLO_HINT = re.compile(r"\s*\[solo=False\]")   # the internal solo flag isn't shown in usage text
logging.basicConfig(level=logging.INFO)

ledger.install()   # tag views with the command that made them, so game payouts are tagged too

EXTENSIONS = (
    "cogs.economy", "cogs.games", "cogs.pvp", "cogs.shop",
    "cogs.bank", "cogs.pets", "cogs.casino", "cogs.arcade", "cogs.race", "cogs.admin", "cogs.aliases", "cogs.cooldown", "cogs.prefix", "cogs.info", "cogs.help", "cogs.spawns", "cogs.quitgame", "cogs.pvp_games", "cogs.logchannels", "cogs.channellock", "cogs.eternal", "cogs.autosave", "cogs.trading", "cogs.wishlist", "cogs.exclusive", "cogs.repair", "cogs.chart", "cogs.banmatch", "cogs.tutorial", "cogs.incomechannel", "cogs.invites", "cogs.insights", "cogs.bounties", "cogs.community", "cogs.gamehistory", "cogs.download", "cogs.qol", "cogs.sevens",
)


def server_prefix(bot, message: discord.Message):
    """Each server has its own prefix (set with /prefix set). Mentioning the bot always works."""
    prefix = bot.db.prefix(message.guild.id) if message.guild else config.PREFIX
    return commands.when_mentioned_or(prefix)(bot, message)


class NoPermission(commands.CheckFailure):
    """Raised when a member runs a command that needs a permission they don't have."""


class ChannelRestricted(commands.CheckFailure):
    """Raised when commands are locked in this channel, or this command is blocked here."""
    def __init__(self, locked: bool):
        self.locked = locked
        super().__init__("locked" if locked else "blocked")


class IncomeBlocked(commands.CheckFailure):
    """Raised when an income command is used in a channel where income commands are blocked."""


HOME_INVITE = "discord.gg/kakerou"
WRONG_SERVER_TEXT = f"This bot only works in the Kakerou server. Join {HOME_INVITE} to use it."


def _away_from_home(guild) -> bool:
    """True when a command comes from a server other than GUILD_ID's or one in config.EXTRA_SERVERS. DMs aren't a server, so
    they're not affected. If GUILD_ID isn't set, nothing is blocked."""
    home = os.getenv("GUILD_ID", "").strip()
    return guild is not None and home.isdigit() and guild.id != int(home) and guild.id not in config.EXTRA_SERVERS


class WrongServer(commands.CheckFailure):
    """Raised for a command used in a server other than the home server."""


class ChatRecentlyActive(commands.CheckFailure):
    def __init__(self, retry_after: float):
        self.retry_after = retry_after
        super().__init__(retry_after)


import interactions  # noqa: F401  (patches discord's click handling; must load before any view is made)


class CurrencyBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        # Both are privileged intents: enable them in the Developer Portal (Bot tab).
        intents.members = True          # /add money role, /remove money role, /clean leaderboard
        intents.message_content = True  # reading ",work" style commands
        super().__init__(
            command_prefix=server_prefix,
            intents=intents,
            help_command=None,          # we have our own help
            case_insensitive=True,
        )
        if os.getenv("DB_PATH"):
            db_path = os.getenv("DB_PATH")
        elif data_dir():
            db_path = os.path.join(data_dir(), "economy.db")
        else:
            db_path = "economy.db"
        if data_dir() is None and (os.getenv("RAILWAY_ENVIRONMENT") or os.getenv("RAILWAY_PROJECT_ID")):
            logging.warning("DATA WARNING: no persistent volume is set. Balances and settings will be LOST on every "
                            "redeploy. Attach a Volume to this service (mount path /data) and set DATA_DIR=/data.")
        logging.info("Data folder: %s (database: %s)", data_dir() or "bot folder (not persistent)", db_path)
        self.db = Database(db_path)
        config.set_edge_lookup(self.db.best_house_edge)
        activity.setup(self)
        ledger.setup(self.db)
        self.cooldowns = Cooldowns(self)
        self.solo_ids: set[int] = set()   # typed messages that asked for a solo game
        self.general_chat_channel_id = 1574906532074881105
        self.general_chat_cooldown = 30
        self.last_general_chat_message: dict[int, float] = {}   # guild -> when someone last chatted in the general channel
        self.last_chat_message: dict[int, float] = {}           # channel -> when a member last chatted there
        self.add_check(self._permission_check)
        self.add_check(self._ban_match_check)                # the BAN match limits what teams and outlaws can do
        self.add_check(self._channel_rules_check)             # locked channels and per-channel blocked commands
        self.add_check(self._income_channel_check)           # income commands blocked in chosen channels (/incomechannel)
        self.add_check(self._home_server_check)              # only the home server (GUILD_ID) gets commands
        self.tree.interaction_check = self._tree_home_gate   # the same rule for / commands
        self.add_check(self._general_chat_cooldown_check)   # income commands wait for general chat to go quiet
        self.before_invoke(self._activity_before)   # gives every command its cooldown, and starts activity logging
        self.after_invoke(self._activity_after)

    def _install_slash_filter(self):
        """Only commands that need a permission get a / version, and that is decided as each cog loads. Adding every
        / version first went past Discord's limit of 100 global slash commands, so the bot failed to start. Groups are
        kept here, and prune_free_slash_commands trims their free children once loading is done."""
        tree = self.tree
        original = tree.add_command

        def add_command(command, *args, **kwargs):
            name = command.qualified_name
            if not config.slash_allowed(name):
                return None
            if isinstance(command, app_commands.Group) or config.required_permission(name) is not None \
                    or name in config.FREE_SLASH:
                return original(command, *args, **kwargs)
            return None

        tree.add_command = add_command

    async def setup_hook(self):
        await self.db.connect()
        self._install_slash_filter()
        for ext in EXTENSIONS:
            await self.load_extension(ext)

        await reminders.resume(self)
        await resume_eternal(self)
        await dashboard.server.start(self)   # web login for admins; see dashboard/server.py
        self.prune_free_slash_commands()
        self.enable_user_installs()
        guild_id = os.getenv("GUILD_ID")
        if guild_id:
            # Older builds copied commands to this one server only. Remove those copies so each command shows once,
            # and sync globally so the commands also work in personal (user-installed) apps.
            guild = discord.Object(id=int(guild_id))
            self.tree.clear_commands(guild=guild)
            await self.tree.sync(guild=guild)
        await self.tree.sync()

    def enable_user_installs(self):
        """Let the slash commands work in a person's own apps (installed to them, not a server), including DMs.
        The Developer Portal's User Install toggle must also be on for this to show up."""
        for top in self.tree.get_commands():
            top.allowed_installs = app_commands.AppInstallationType(guild=True, user=True)
            top.allowed_contexts = app_commands.AppCommandContext(guild=True, dm_channel=True, private_channel=True)

    def prune_free_slash_commands(self):
        """Remove the / version of every command that needs no permission, so those are text-only (,work).
        Staff commands keep their / versions. Runs before the tree is synced, so Discord drops the removed ones."""
        def keep(name: str) -> bool:
            return config.slash_allowed(name) and (config.required_permission(name) is not None or name in config.FREE_SLASH)

        def prune(group: app_commands.Group):
            for child in list(group.commands):
                if isinstance(child, app_commands.Group):
                    prune(child)
                    if not child.commands:
                        group.remove_command(child.name)
                elif not keep(child.qualified_name):
                    group.remove_command(child.name)

        for top in list(self.tree.get_commands()):
            if isinstance(top, app_commands.Group):
                prune(top)
                if not top.commands:
                    self.tree.remove_command(top.name)
            elif not keep(top.qualified_name):
                self.tree.remove_command(top.name)

    async def on_ready(self):
        logging.info("Logged in as %s", self.user)
        if not getattr(self, "_updates_watch", False):     # on_ready can run again after a reconnect
            self._updates_watch = True
            asyncio.create_task(self._update_watch())
        self.audit_permissions()
        if not getattr(self, "_ban_watch", False):
            self._ban_watch = True
            asyncio.create_task(banmatch.watch(self))
        if not getattr(self, "_tax_watch", False):
            self._tax_watch = True
            asyncio.create_task(self._tax_loop())

    async def _tax_loop(self):
        """Once every 24 hours, tax large bank balances in each server (see Database.bank_tax_run)."""
        await self.wait_until_ready()
        while not self.is_closed():
            for guild in self.guilds:
                try:
                    taken = await self.db.bank_tax_run(guild.id, time.time())
                    if taken:
                        logging.info("Bank tax took %s in guild %s", taken, guild.id)
                except Exception:
                    logging.exception("Bank tax failed in guild %s", guild.id)
            await asyncio.sleep(600)

    async def _update_watch(self):
        """Post new builds as soon as the bot is running them, then keep checking, so a finished build goes out
        without a manual step or waiting for the next restart."""
        await self.wait_until_ready()
        while not self.is_closed():
            try:
                await self.post_updates()
            except Exception:
                logging.exception("Posting updates failed")
            await asyncio.sleep(120)

    async def post_updates(self):
        """Post every build newer than the one each server last saw into its updates channel."""
        from changelog import BUILD, CHANGELOG
        for guild in self.guilds:
            try:                                  # one server failing must not stop the others
                await self._post_updates_for(guild, BUILD, CHANGELOG)
            except Exception:
                logging.exception("Posting updates failed in guild %s", guild.id)

    async def _post_updates_for(self, guild, BUILD: int, CHANGELOG: dict):
        cid = self.db.log_channel(guild.id, "updates")
        channel = guild.get_channel(cid) if cid else None
        if channel is None:
            return
        seen = await self.db.last_build_seen(guild.id)
        if seen is None:
            # a server that has never been told a build: send the current build's changes, then count it as seen
            seen = BUILD - 1
        if seen >= BUILD:
            return
        lines = []
        for build in range(seen + 1, BUILD + 1):
            for item in CHANGELOG.get(build, []):
                lines.append(f"• {item}")
        if lines:
            try:
                await channel.send(embed=discord.Embed(
                    title=f"🆕 What's new (build {BUILD})", description="\n".join(lines)[:4000],
                    color=discord.Color.green()))
            except discord.HTTPException as e:
                logging.warning("Could not post updates in %s: %s", guild.id, e)
                return                            # keep the old build number, so it's retried next time
        await self.db.set_build_seen(guild.id, BUILD)

    async def on_message(self, message: discord.Message):
        if message.author.bot:
            return
        if message.guild is None:
            # Direct messages: only the commands in config.DM_COMMANDS (such as download) work here
            if config.dm_command_allowed(message.content):
                await self.process_commands(message)
            return
        prefix = self.db.prefix(message.guild.id)
        # Only real chat starts the general chat cooldown. A ,work typed in that channel is a command, not chat,
        # otherwise it would block itself.
        if message.channel.id == self.general_chat_channel_id and not message.content.startswith(prefix):
            self.last_general_chat_message[message.guild.id] = time.monotonic()
        # Quiet time for blocked income channels: plain chat only. Commands, bots and the ignored names don't count.
        if not message.content.startswith(prefix) and not self._quiet_ignored(message.author):
            self.last_chat_message[message.channel.id] = time.monotonic()
        # Shortcuts (",hl 100") and custom aliases (made with /alias): swap in the real command before processing
        if message.content.startswith(prefix):
            parts = message.content[len(prefix):].split(None, 1)
            if parts:
                name = parts[0].lower()
                target = self.db.aliases(message.guild.id).get(name) or config.SHORTCUTS.get(name)
                if target and self.get_command(name) is None:
                    rest = parts[1] if len(parts) > 1 else ""
                    message.content = f"{prefix}{target} {rest}".strip()
            self.strip_solo(message, prefix)
        await self.process_commands(message)

    def strip_solo(self, message: discord.Message, prefix: str):
        """'blackjack solo 100' or 'slots 100 solo' skips the game lobby: drop the word "solo" and remember the message.
        It can sit anywhere after the game's name. Games that ignore extra words (slots, coin flip...) would
        otherwise never see it."""
        words = message.content[len(prefix):].split()
        for n in range(1, min(len(words), 5)):
            cmd = self.get_command(" ".join(words[:n]))
            if cmd is None or isinstance(cmd, commands.Group) or not getattr(cmd.callback, "has_lobby", False):
                continue
            rest = [w for w in words[n:] if w.lower() != "solo"]
            if len(rest) < len(words) - n:
                words = words[:n] + rest
                message.content = prefix + " ".join(words)
                if len(self.solo_ids) > 500:
                    self.solo_ids.clear()
                self.solo_ids.add(message.id)
                return

    async def get_context(self, origin, *, cls=ColorContext):
        return await super().get_context(origin, cls=cls)

    def _home_server_check(self, ctx: commands.Context) -> bool:
        if ctx.command is not None and ctx.command.qualified_name in config.ANY_SERVER_COMMANDS:
            return True
        if _away_from_home(ctx.guild):
            raise WrongServer()
        return True

    async def _tree_home_gate(self, interaction: discord.Interaction) -> bool:
        command = getattr(interaction, "command", None)
        if command is not None and command.qualified_name in config.ANY_SERVER_COMMANDS:
            return True
        if not _away_from_home(interaction.guild):
            return True
        await interaction.response.send_message(WRONG_SERVER_TEXT, ephemeral=True)
        return False

    def _permission_check(self, ctx: commands.Context) -> bool:
        if ctx.guild is not None and ctx.command is not None and lacks_permission(ctx.author, ctx.command.qualified_name):
            raise NoPermission(ctx.command.qualified_name)
        return True

    def audit_permissions(self):
        """Logs any command that checks Administrator but isn't listed in config.RESTRICTED_COMMANDS. Those commands
        would show in ,help; add them to the list so they move to ,referee help."""
        import inspect
        import re
        pattern = re.compile(r"guild_permissions\.(administrator|manage_\w+)|self\.check\(ctx\)|_admin\(|lacks_permission|has_permissions")
        for command in self.walk_commands():
            if config.required_permission(command.qualified_name):
                continue
            try:
                source = inspect.getsource(command.callback)
            except (OSError, TypeError):
                continue
            if pattern.search(source):
                logging.warning("Command '%s' checks permissions but isn't in config.RESTRICTED_COMMANDS", command.qualified_name)

    async def _ban_match_check(self, ctx: commands.Context) -> bool:
        reason = await banmatch.gate(self, ctx)
        if reason:
            raise BanMatchBlocked(reason)
        return True

    def _channel_rules_check(self, ctx: commands.Context) -> bool:
        """Locked channel: no command works. Blocked command: that one command doesn't work in this channel.
        Staff commands always work, so an admin can never lock themselves out of fixing it."""
        if ctx.guild is None or ctx.command is None:
            return True
        name = ctx.command.qualified_name
        if config.required_permission(name) is not None:
            return True
        if self.db.is_locked(ctx.guild.id, ctx.channel.id):
            raise ChannelRestricted(True)
        for blocked in self.db.blocked_commands(ctx.guild.id, ctx.channel.id):
            if name == blocked or name.startswith(blocked + " "):
                raise ChannelRestricted(False)
        return True

    def _income_channel_check(self, ctx: commands.Context) -> bool:
        """Income commands don't run in the channels an admin has blocked them in."""
        if ctx.guild is None or ctx.command is None:
            return True
        root = ctx.command.qualified_name.split()[0].lower()
        if root not in config.INCOME_COMMANDS or root in config.TYPING_EXEMPT_COMMANDS:
            return True
        if ctx.channel.id in self.db.income_restricted(ctx.guild.id):
            last = self.last_chat_message.get(ctx.channel.id)
            if last is None or time.monotonic() - last >= config.INCOME_QUIET_SECONDS:
                return True   # the channel has been quiet long enough
            raise IncomeBlocked()
        return True

    @staticmethod
    def _quiet_ignored(author) -> bool:
        """Messages from bots (including the ones named in INCOME_QUIET_IGNORE_NAMES) don't count as chat."""
        names = {author.name.lower(), author.display_name.lower()}
        return getattr(author, "bot", False) or bool(names & config.INCOME_QUIET_IGNORE_NAMES)

    async def _general_chat_cooldown_check(self, ctx: commands.Context) -> bool:
        if ctx.guild is None or ctx.command is None:
            return True
        if ctx.channel.id != self.general_chat_channel_id:
            return True   # the chat cooldown only applies in the general chat channel
        root = ctx.command.qualified_name.split()[0].lower()
        if root not in config.INCOME_COMMANDS or root in config.TYPING_EXEMPT_COMMANDS:
            return True
        last_message = self.last_general_chat_message.get(ctx.guild.id)
        if last_message is None:
            return True
        remaining = self.general_chat_cooldown - (time.monotonic() - last_message)
        if remaining > 0:
            raise ChatRecentlyActive(remaining)
        return True

    async def on_command_error(self, ctx: commands.Context, error: Exception):
        error = getattr(error, "original", error)
        if isinstance(error, commands.CommandNotFound):
            return
        if isinstance(error, WrongServer):
            return await ctx.send(WRONG_SERVER_TEXT)
        # Checked before anything else, so a member who can't use a staff command never sees its usage text
        if ctx.command is not None and ctx.guild is not None and lacks_permission(ctx.author, ctx.command.qualified_name):
            return await ctx.send(f"You don't have permission to use `{ctx.command.qualified_name}`.", ephemeral=False)
        if isinstance(error, commands.NoPrivateMessage):
            return await ctx.send("Use this command in a server.", ephemeral=False)
        if isinstance(error, BanMatchBlocked):
            return await ctx.send(str(error), ephemeral=False)
        if isinstance(error, ChannelRestricted):
            where = ctx.channel.mention
            text = (f"🔒 Commands are locked in {where}." if error.locked
                    else f"🚫 `{ctx.command.qualified_name}` can't be used in {where}.")
            try:
                return await ctx.send(text, ephemeral=True, delete_after=8)
            except (TypeError, discord.HTTPException):
                return await ctx.send(text)
        if isinstance(error, IncomeBlocked):
            template = self.db.income_notice(ctx.guild.id) or config.INCOME_NOTICE_DEFAULT
            text = (template.replace("{command}", ctx.command.qualified_name)
                            .replace("{channel}", ctx.channel.mention))
            if ctx.interaction is not None:
                return await ctx.send(text, ephemeral=True)
            try:
                return await ctx.author.send(text)   # typed commands can't be ephemeral, so a DM keeps it hidden
            except discord.HTTPException:
                notice = await ctx.send(text)         # DMs closed: a notice that removes itself
                return await notice.delete(delay=8)
        if isinstance(error, ChatRecentlyActive):
            seconds = int(error.retry_after + 0.999)
            return await ctx.send(
                f"💬 General chat was active recently. Wait **{seconds} seconds** after the latest message "
                f"in <#{self.general_chat_channel_id}> before using income commands.",
                ephemeral=False,
            )
        if isinstance(error, commands.CommandOnCooldown):
            return await ctx.send(view=reminders.remind_card(
                ctx, f"Slow down! You can use `{ctx.command.qualified_name}` again in "
                     f"**{retry_text(error.retry_after)}**.", error.retry_after), ephemeral=False)
        if isinstance(error, commands.UserInputError) and ctx.command:
            self.cooldowns.reset(ctx)   # a typo shouldn't use up the cooldown
            usage = f"{self.db.prefix(ctx.guild.id) if ctx.guild else config.PREFIX}{ctx.command.qualified_name} {SOLO_HINT.sub('', ctx.command.signature)}".strip()
            reason = f"{error}\n" if isinstance(error, commands.BadArgument) else ""
            return await ctx.send(f"{reason}Usage: `{usage}`", ephemeral=False)
        logging.error("Error in command %s", ctx.command, exc_info=error)
        detail = ""
        if ctx.guild and ctx.author.guild_permissions.administrator:
            # admins see the real cause in the channel, so the problem can be reported without digging through logs
            detail = f"\n`{type(error).__name__}: {str(error)[:300]}`"
        try:
            await ctx.send(f"Something went wrong running that command.{detail}", ephemeral=False)
        except discord.HTTPException:
            pass

    async def _activity_before(self, ctx: commands.Context):
        ledger.SOURCE.set(ctx.command.qualified_name if ctx.command else "")
        if ctx.guild is not None and hasattr(ctx.author, "roles"):
            config.apply_house_edge(ctx.guild.id, [r.id for r in ctx.author.roles])
        await self.cooldowns.before_invoke(ctx)     # stops here if the command is cooling down
        if ctx.guild is None or ctx.command is None:
            return
        # Every command run gets a round, so a game's bet and its payouts can be matched up for the history. It starts
        # after the cooldown check, because a refused command never reaches _activity_after, which ends the round.
        round_id = uuid.uuid4().hex
        ledger.ROUND.set(round_id)
        ledger.round_begin(round_id, ctx.guild.id, ctx.command.qualified_name)
        ctx._round_id = round_id
        if not self.cooldowns._runs_subcommand(ctx):   # log a typed group once, not once per level
            if config.required_permission(ctx.command.qualified_name) is not None:
                activity.staff(ctx.guild.id, activity.staff_text(ctx))
        activity.begin(ctx)

    async def _activity_after(self, ctx: commands.Context):
        round_id = getattr(ctx, "_round_id", None)
        if round_id is not None:
            ledger.round_end(round_id)
        await activity.end(ctx)

    async def audit(self, guild_id: int, text: str):
        """Record a staff change in the audit trail (dashboard page) and post it to the money audit log, if set."""
        await self.db.staff_log_add(guild_id, text)
        channel_id = self.db.settings(guild_id)["audit_channel"]
        if not channel_id:
            return
        channel = self.get_channel(channel_id)
        if channel is None:
            return
        embed = discord.Embed(description=text, timestamp=discord.utils.utcnow(), color=discord.Color.blurple())
        try:
            await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            logging.warning("Couldn't write to the audit log channel in guild %s", guild_id)

    async def close(self):
        autosave = self.get_cog("Autosave")
        if autosave is not None and self.db.conn is not None:
            try:
                await autosave.save_all(force=True)   # one last save so nothing set since the hourly one is lost
            except Exception:
                logging.exception("The last autosave failed; closing the database anyway")
        await self.db.close()
        await super().close()


if __name__ == "__main__":
    token = os.getenv("DISCORD_TOKEN")
    if not token:
        raise SystemExit("Set DISCORD_TOKEN in your .env file.")
    CurrencyBot().run(token)
