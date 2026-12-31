import time

import discord
from discord import app_commands
from discord.ext import commands

import config
from cooldowns import MAX_COOLDOWN, fmt_duration, parse_duration, trackable


# database cooldowns: the column each one is stored in, and the command it belongs to
CLAIM_COOLDOWNS = {
    "last_daily": "daily", "last_work": "work", "last_rob": "rob", "last_crime": "crime", "last_slut": "slut",
    "last_adventure": "adventure", "last_merchant": "pet merchant", "last_exploration": "exploration",
    "last_fish": "fish", "last_dig": "dig", "last_hunt": "hunt", "last_train": "train",
}


def _human(seconds: float) -> str:
    seconds = int(seconds)
    if seconds >= 3600:
        return f"{seconds // 3600}h {seconds % 3600 // 60}m"
    if seconds >= 60:
        return f"{seconds // 60}m {seconds % 60}s"
    return f"{seconds}s"


class Cooldown(commands.Cog):
    """Administrators choose a command and set how long members wait between uses."""

    def __init__(self, bot):
        self.bot = bot

    async def check(self, ctx: commands.Context) -> bool:
        if ctx.author.guild_permissions.administrator:
            return True
        await ctx.send("You need the Administrator permission to manage cooldowns.", ephemeral=False)
        return False

    def resolve(self, text: str, prefix: str = config.PREFIX) -> commands.Command | None:
        """'work', '/slot machine', ',hl', a custom alias... -> the real command (exact name only, no extra arguments)."""
        words = text.strip().removeprefix("/").removeprefix(prefix).lower().split()
        if not words:
            return None
        target = config.SHORTCUTS.get(words[0]) if len(words) == 1 else None
        if target:
            words = target.split()
        cmd = self.bot.get_command(" ".join(words))
        if cmd is None or cmd.qualified_name.count(" ") + 1 != len(words):
            return None
        return cmd

    async def find(self, ctx: commands.Context, text: str) -> commands.Command | None:
        p = self.bot.db.prefix(ctx.guild.id)
        cmd = self.resolve(text, p)
        if cmd is None:
            alias = self.bot.db.aliases(ctx.guild.id).get(text.strip().removeprefix(p).lower())
            cmd = self.resolve(alias, p) if alias else None
        if cmd is None:
            await ctx.send(f"I couldn't find a command called `{text.strip()}`. Use the exact name, e.g. `work` or "
                           f"`slot machine`.", ephemeral=False)
        elif not trackable(cmd):
            await ctx.send(f"`{cmd.qualified_name}` can't have a cooldown. Pick a command under it instead.",
                           ephemeral=False)
        else:
            return cmd
        return None

    def choices(self, current: str) -> list[app_commands.Choice[str]]:
        current = current.lower().strip().removeprefix("/")
        found = [c.qualified_name for c in sorted(self.bot.walk_commands(), key=lambda c: c.qualified_name)
                 if trackable(c) and current in c.qualified_name]
        return [app_commands.Choice(name=n, value=n) for n in found[:25]]

    @commands.hybrid_group(name="cooldown", description="Set how long members wait between uses of a command",
                           invoke_without_command=True)
    @commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    async def cooldown(self, ctx: commands.Context):
        p = self.bot.db.prefix(ctx.guild.id)
        await ctx.send(
            f"`{p}cooldown set <duration> <command>`: e.g. `{p}cooldown set 30s blackjack`, `{p}cooldown set 2h work`,"
            f" `{p}cooldown set 0 money` (0 = no cooldown)\n"
            f"`{p}cooldown all <duration>`: the same cooldown for every command (not work, exploration, daily, crime, rob, adventure, pet merchant)\n"
            f"`{p}cooldown reset <command>`: back to the default (`all` resets everything)\n"
            f"`{p}cooldown list`: every command's cooldown",
            ephemeral=False,
        )

    @cooldown.command(name="set", description="Set the cooldown for a command")
    @app_commands.describe(duration="How long to wait, e.g. 30s, 5m, 1h30m, 2d. Use 0 for no cooldown",
                           command="The command, e.g. work or slot machine")
    async def cooldown_set(self, ctx: commands.Context, duration: str, *, command: str):
        if not await self.check(ctx):
            return
        cmd = await self.find(ctx, command)
        if cmd is None:
            return
        secs = parse_duration(duration)
        if secs is None:
            return await ctx.send("Use a duration like `30s`, `5m`, `1h30m` or `2d` (or `0` for no cooldown).",
                                  ephemeral=False)
        if secs > MAX_COOLDOWN:
            return await ctx.send("The longest cooldown is 30 days.", ephemeral=False)
        await self.bot.db.cooldown_set(ctx.guild.id, cmd.qualified_name, secs)
        shown = "no cooldown" if secs == 0 else f"**{fmt_duration(secs)}**"
        await ctx.send(f"`{cmd.qualified_name}` now has {shown}.", ephemeral=False)

    @cooldown_set.autocomplete("command")
    async def set_autocomplete(self, interaction: discord.Interaction, current: str):
        return self.choices(current)

    @cooldown.command(name="all", description="Set one cooldown for every command (work, daily, pet merchant... stay as they are)")
    @app_commands.describe(duration="How long to wait, e.g. 30s, 5m, 1h30m. Use 0 for no cooldown")
    async def cooldown_all(self, ctx: commands.Context, duration: str):
        if not await self.check(ctx):
            return
        secs = parse_duration(duration)
        if secs is None:
            return await ctx.send("Use a duration like `30s`, `5m`, `1h30m` or `2d` (or `0` for no cooldown).",
                                  ephemeral=False)
        if secs > MAX_COOLDOWN:
            return await ctx.send("The longest cooldown is 30 days.", ephemeral=False)
        names = [c.qualified_name for c in self.bot.walk_commands()
                 if trackable(c) and c.qualified_name not in config.COMMAND_COOLDOWNS]
        await self.bot.db.cooldown_set_many(ctx.guild.id, {n: secs for n in names})
        shown = "no cooldown" if secs == 0 else f"**{fmt_duration(secs)}**"
        left = ", ".join(f"`{n}`" for n in config.COMMAND_COOLDOWNS)
        await ctx.send(f"{len(names)} commands now have {shown}. Left alone: {left}.", ephemeral=False)

    @cooldown.command(name="reset", description="Put a command's cooldown back to the default")
    @app_commands.describe(command="The command, e.g. work or slot machine")
    async def cooldown_reset(self, ctx: commands.Context, *, command: str):
        if not await self.check(ctx):
            return
        if command.strip().lower() == "all":
            await self.bot.db.cooldown_clear(ctx.guild.id)
            return await ctx.send("Every cooldown is back to its default.", ephemeral=False)
        cmd = await self.find(ctx, command)
        if cmd is None:
            return
        await self.bot.db.cooldown_remove(ctx.guild.id, cmd.qualified_name)
        await ctx.send(f"`{cmd.qualified_name}` is back to the default: **{fmt_duration(self.bot.cooldowns.default(cmd))}**.",
                       ephemeral=False)

    @cooldown_reset.autocomplete("command")
    async def reset_autocomplete(self, interaction: discord.Interaction, current: str):
        return self.choices(current)

    @cooldown.command(name="list", description="Show every command's cooldown")
    async def cooldown_list(self, ctx: commands.Context):
        if not await self.check(ctx):
            return
        g = ctx.guild.id
        custom = self.bot.db.cooldown_overrides(g)
        by_cog: dict[str, list[str]] = {}
        for cmd in sorted(self.bot.walk_commands(), key=lambda c: c.qualified_name):
            if not trackable(cmd):
                continue
            secs = fmt_duration(self.bot.cooldowns.seconds(g, cmd))
            line = f"`{cmd.qualified_name}` {secs}"
            by_cog.setdefault(cmd.cog_name or "Other", []).append(
                f"**{line}**" if cmd.qualified_name in custom else line)

        # Discord limits: 25 fields per embed, 1024 characters per field value, 6000 characters per embed in total.
        # Too much for one embed makes Discord reject the whole message, so the list is split across several.
        description = (f"**Bold** = changed by an admin. "
                       f"Change one with `{self.bot.db.prefix(g)}cooldown set`.")
        fields: list[tuple[str, str]] = []
        for cog, lines in by_cog.items():
            value, part = "", 1
            for line in lines:
                if len(value) + len(line) + 1 > 1000:
                    fields.append((cog if part == 1 else f"{cog} ({part})", value))
                    value, part = "", part + 1
                value += line + "\n"
            fields.append((cog if part == 1 else f"{cog} ({part})", value))

        embeds, current, size = [], None, 0
        for name, value in fields:
            name = name[:256]
            cost = len(name) + len(value)
            if current is None or len(current.fields) >= 25 or size + cost > 5500:
                first = not embeds
                title = "Cooldowns" if first else f"Cooldowns ({len(embeds) + 1})"
                current = discord.Embed(title=title, description=description if first else None)
                embeds.append(current)
                size = len(title) + (len(description) if first else 0)
            current.add_field(name=name, value=value, inline=True)
            size += cost

        if not embeds:
            return await ctx.send("No commands can have a cooldown.", ephemeral=False)
        for embed in embeds:
            await ctx.send(embed=embed, ephemeral=False)


    @commands.hybrid_command(name="cooldowns", description="See every cooldown you have running and when it ends")
    @commands.guild_only()
    async def cooldowns_list(self, ctx: commands.Context):
        g, uid, bot = ctx.guild.id, ctx.author.id, self.bot
        now = time.time()
        remaining: dict[str, float] = {}          # command name -> seconds left (the longest one wins)

        def note(name: str, seconds_left: float):
            if seconds_left > 0:
                remaining[name] = max(remaining.get(name, 0), seconds_left)

        for column, last in (await bot.db.cooldown_claims(g, uid)).items():
            name = CLAIM_COOLDOWNS.get(column)
            if name and last:
                note(name, last + bot.cooldowns.seconds(g, name) - now)
        chat = bot.db.settings(g)
        last_chat = (await bot.db.cooldown_claims(g, uid)).get("last_chat", 0)
        if last_chat:
            note("chat money", last_chat + chat["chat_cooldown"] - now)
        income = await bot.db.role_income(g)
        for role_id, last in (await bot.db.role_claims(g, uid)).items():
            if role_id in income:
                note(f"collect (role {role_id})", last + income[role_id][1] - now)
        for (guild_id, user_id, name), used in bot.cooldowns._last.items():
            if guild_id == g and user_id == uid:
                try:
                    # these are kept on the monotonic clock, not the time of day
                    note(name, used + bot.cooldowns.seconds(g, name) - time.monotonic())
                except AttributeError:
                    pass

        if not remaining:
            return await ctx.send("Nothing is cooling down. Everything is ready!", ephemeral=False)
        lines = [f"`{name}`: ready in **{_human(left)}**" for name, left in sorted(remaining.items(), key=lambda kv: kv[1])]
        await ctx.send(embed=discord.Embed(title="Your cooldowns", description="\n".join(lines)),
                       ephemeral=False)


async def setup(bot):
    await bot.add_cog(Cooldown(bot))
