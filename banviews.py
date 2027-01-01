"""The BAN match's buttons: picking teams, the table where players agree to a game, Russian roulette, and referee games."""
import functools
import random
import inspect
import logging
from types import SimpleNamespace

import discord

import banmatch as BM
from activegames import track, untrack
from config import fmt
from gamefmt import INFO, LIVE, card
from lobby import deny

NO_MENTIONS = discord.AllowedMentions.none()
TABLE_SECONDS = 15 * 60     # how long a table waits for its players and a referee
MAX_TABLE = 6


# ---------------------------------------------------------------- signing up

class SignupView(discord.ui.View):
    """Persistent, like the team picking."""

    def __init__(self, bot):
        super().__init__(timeout=None)
        self.bot = bot

    async def sign(self, interaction: discord.Interaction, on: bool):
        problem = await BM.sign_up(self.bot.db, interaction.guild.id, interaction.user.id, on)
        if problem:
            return await interaction.response.send_message(problem, ephemeral=True)
        await interaction.response.edit_message(embed=await signup_embed(self.bot, interaction.guild), view=self)

    @discord.ui.button(label="I want to play", emoji="⚔️", style=discord.ButtonStyle.success, custom_id="banmatch:signup:join")
    async def join(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.sign(interaction, True)

    @discord.ui.button(label="Take my name off", style=discord.ButtonStyle.secondary, custom_id="banmatch:signup:leave")
    async def leave(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.sign(interaction, False)

    @discord.ui.button(label="Close sign-ups (admin)", style=discord.ButtonStyle.primary, custom_id="banmatch:signup:close")
    async def close(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message("Only admins can close sign-ups.", ephemeral=True)
        await interaction.response.defer()
        problem = await close_signups(self.bot, interaction.guild)
        if problem:
            await interaction.followup.send(problem, ephemeral=True)


async def signup_embed(bot, guild) -> discord.Embed:
    st, members = await bot.db.ban_get(guild.id), await bot.db.ban_members(guild.id)
    is_open = bool(st["active"]) and st.get("phase") == "signup"
    return discord.Embed(title="⚔️ BAN match: sign up to play" if is_open else "⚔️ BAN match: sign-ups are closed",
                         description=BM.signup_text(guild, st, members), color=discord.Color.gold())


async def post_signup(bot, guild, channel):
    message = await channel.send(embed=await signup_embed(bot, guild), view=SignupView(bot))
    await bot.db.ban_set(guild.id, signup_message=message.id, draft_channel=channel.id)


async def refresh_signup(bot, guild):
    st = await bot.db.ban_get(guild.id)
    channel = guild.get_channel((st or {}).get("draft_channel") or 0)
    if channel is None or not st.get("signup_message"):
        return
    view = {} if st["active"] and st.get("phase") == "signup" else {"view": None}
    try:
        await channel.get_partial_message(st["signup_message"]).edit(embed=await signup_embed(bot, guild), **view)
    except discord.HTTPException:
        logging.warning("Couldn't update the BAN match sign-ups in %s", guild.id)


async def close_signups(bot, guild) -> str | None:
    """Close sign-ups and post the team picking in the same channel. Returns a problem, or None."""
    problem = await BM.close_signups(bot, guild)
    if problem:
        return problem
    await refresh_signup(bot, guild)
    st = await bot.db.ban_get(guild.id)
    channel = guild.get_channel(st.get("draft_channel") or 0) or guild.get_channel(st["channel_id"])
    if channel is None:
        return "I can't find the channel any more, so I couldn't post the team picking."
    await post_draft(bot, guild, channel)
    return None


# ---------------------------------------------------------------- picking teams

class DraftView(discord.ui.View):
    """Persistent, so it keeps working after a restart. Everything it knows is in the database."""

    def __init__(self, bot):
        super().__init__(timeout=None)
        self.bot = bot

    async def choose(self, interaction: discord.Interaction, team: str):
        problem = await BM.pick(self.bot, interaction.guild, interaction.user.id, team)
        if problem:
            return await interaction.response.send_message(problem, ephemeral=True)
        await interaction.response.defer()
        await refresh_draft(self.bot, interaction.guild)

    @discord.ui.button(label=f"Join {BM.NAMES['A']}", style=discord.ButtonStyle.danger, custom_id="banmatch:draft:A")
    async def team_a(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.choose(interaction, "A")

    @discord.ui.button(label=f"Join {BM.NAMES['B']}", style=discord.ButtonStyle.primary, custom_id="banmatch:draft:B")
    async def team_b(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.choose(interaction, "B")

    @discord.ui.button(label="Place for them (admin)", style=discord.ButtonStyle.secondary, custom_id="banmatch:draft:skip")
    async def skip(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message("Only admins can skip a player's turn.", ephemeral=True)
        problem = await BM.pick(self.bot, interaction.guild, None, None)
        if problem:
            return await interaction.response.send_message(problem, ephemeral=True)
        await interaction.response.defer()
        await refresh_draft(self.bot, interaction.guild)


class OutlawView(discord.ui.View):
    """Persistent, under the teams once the match has begun."""

    def __init__(self, bot):
        super().__init__(timeout=None)
        self.bot = bot

    @discord.ui.button(label="Join the Outlaws", emoji="🏴", style=discord.ButtonStyle.secondary, custom_id="banmatch:outlaws:join")
    async def join(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message(await BM.join_outlaws(self.bot.db, interaction.guild.id, interaction.user.id),
                                                ephemeral=True)


async def post_draft(bot, guild, channel):
    st = await bot.db.ban_get(guild.id)
    message = await channel.send(embed=await draft_embed(bot, guild), view=DraftView(bot))
    await bot.db.ban_set(guild.id, draft_message=message.id, draft_channel=channel.id)
    await ping_picker(guild, st, await bot.db.ban_members(guild.id), channel)


async def draft_embed(bot, guild) -> discord.Embed:
    st, members = await bot.db.ban_get(guild.id), await bot.db.ban_members(guild.id)
    picking = bool(st["active"]) and st.get("phase") == "draft"
    return discord.Embed(title="⚔️ BAN match: pick your team" if picking else "⚔️ BAN match: the teams",
                         description=BM.draft_text(guild, st, members) if picking else "\n".join(
                             f"**{BM.NAMES[t]}**: " + (", ".join(BM.who(guild, u) for u, m in members.items() if m["team"] == t)
                                                       or "nobody") for t in BM.TEAMS),
                         color=discord.Color.gold())


async def ping_picker(guild, st: dict, members: dict, channel):
    waiting = BM.unplaced(st, members)
    if waiting and st["active"] and st.get("phase") == "draft":
        try:
            await channel.send(f"<@{waiting[0]}>, it's your turn to pick a team.", delete_after=BM.PICK_SECONDS,
                               allowed_mentions=discord.AllowedMentions(users=[discord.Object(id=waiting[0])]))
        except discord.HTTPException:
            pass


async def refresh_draft(bot, guild):
    st = await bot.db.ban_get(guild.id)
    channel = guild.get_channel((st or {}).get("draft_channel") or 0)
    if channel is None:
        return
    view = {} if st["active"] and st.get("phase") == "draft" else {"view": OutlawView(bot) if st["active"] else None}
    try:
        await channel.get_partial_message(st["draft_message"]).edit(embed=await draft_embed(bot, guild), **view)
    except discord.HTTPException:
        logging.warning("Couldn't update the BAN match team picking in %s", guild.id)
    await ping_picker(guild, st, await bot.db.ban_members(guild.id), channel)


# ---------------------------------------------------------------- the table: agree on the stakes, then a referee starts

class Table(discord.ui.View):
    """Players agree to a game here. Nobody is charged until a referee starts it, and every player has to press Ready for
    the stakes as shown: if they change, everyone has to agree again. An Outlaw always stakes everything they have."""
    is_lobby = True             # nobody at a table can be robbed
    one_at_a_time = True

    def __init__(self, bot, guild, host, bet: int, bullets: int | None = None, players: list | None = None, life: bool = False,
                 self_run: bool = False):
        """self_run: the two players run the game themselves, without a referee.
        bullets: a Russian roulette table anyone in the match can join. Without it: a referee's game with fixed players."""
        super().__init__(timeout=TABLE_SECONDS)
        self.bot, self.guild, self.g, self.host = bot, guild, guild.id, host
        self.bet, self.bullets, self.life = bet, bullets, life
        self.players = players if players is not None else [host]
        self.ready: set[int] = set()
        self.stakes: dict[int, int] = {}
        self.sides: dict[int, str] = {}
        self.note = ""
        self.game_id: int | None = None         # set once the referee has started it
        self.message: discord.Message | None = None
        self.self_run = self_run
        if self_run:
            self.remove_item(self.lives)        # the bot can't check the result, so staking a life there takes a referee
        if bullets is None:
            self.remove_item(self.join)
            self.remove_item(self.leave)
        for p in self.players:
            track(self.g, p.id, self)

    def release(self):
        for p in self.players:
            untrack(self.g, p.id, self)

    async def work_out(self) -> str | None:
        """Work out every stake from what the players have now. Returns why the game can't be played, or None."""
        db = self.bot.db
        st, members = await BM.running(db, self.g), await db.ban_members(self.g)
        if st is None:
            return "No BAN match games can be played right now."
        totals = {}
        for p in self.players:
            m = members.get(p.id)
            if m is None or m["team"] not in BM.SIDES or m["dead"]:
                return f"{p.display_name} isn't a living player in the BAN match."
            self.sides[p.id] = m["team"]
            cash, bank = await db.accounts(self.g, p.id)
            totals[p.id] = cash + max(bank, 0)
        outlaws = [p.id for p in self.players if self.sides[p.id] == BM.OUTLAWS]
        base = max([self.bet, *(totals[uid] for uid in outlaws)])       # the others match the biggest Outlaw stake
        stakes = {p.id: totals[p.id] if p.id in outlaws else base for p in self.players}
        if stakes != self.stakes:
            self.stakes, self.ready = stakes, set()
        low = st.get("min_bet", 0)
        for p in self.players:
            if stakes[p.id] < max(1, low):
                return f"{p.display_name} needs at least {fmt(max(1, low), self.g)} to gamble."
            if totals[p.id] < stakes[p.id]:
                return f"{p.display_name} can't cover a stake of {fmt(stakes[p.id], self.g)}."
            if (self.g, p.id) in BM.BUSY:
                return f"{p.display_name} is already in a game."
        return None

    def embed(self, problem: str | None = None) -> discord.Embed:
        lines = [f"{'✅' if p.id in self.ready else '⬜'} **{p.display_name}** ({BM.NAMES.get(self.sides.get(p.id, ''), '?')}): "
                 f"{fmt(self.stakes.get(p.id, 0), self.g)}" for p in self.players]
        if self.life:
            lines.append("\n☠️ **Lives are staked.** Whoever loses is eliminated from the BAN match.")
        if problem or self.note:
            lines.append(f"\n{problem or self.note}")
        title = (f"🔫 BAN match Russian roulette ({self.bullets} bullet{'s' if self.bullets > 1 else ''})"
                 if self.bullets else "⚔️ BAN match game")
        e = discord.Embed(title=title, description="\n".join(lines), color=INFO)
        e.add_field(name="Pot", value=fmt(sum(self.stakes.values()), self.g))
        e.set_footer(text="Press Ready to agree to these stakes. " + ("Then any player can start the game."
                              if self.bullets or self.self_run else "A referee starts the game."))
        return e

    async def update(self, interaction: discord.Interaction):
        problem = await self.work_out()
        await interaction.response.edit_message(embed=self.embed(problem), view=self)

    def playing(self, user) -> bool:
        return any(p.id == user.id for p in self.players)

    @discord.ui.button(label="Join", style=discord.ButtonStyle.success)
    async def join(self, interaction: discord.Interaction, button: discord.ui.Button):
        user = interaction.user
        if self.playing(user):
            return await deny(interaction, "You're already at this table.")
        if len(self.players) >= MAX_TABLE:
            return await deny(interaction, "This table is full.")
        self.players.append(user)
        problem = await self.work_out()
        if problem:
            self.players.remove(user)
            await self.work_out()
            return await deny(interaction, problem)
        track(self.g, user.id, self)
        self.ready.clear()              # a new player changes the game, so everyone agrees again
        await interaction.response.edit_message(embed=self.embed(), view=self)

    @discord.ui.button(label="Leave", style=discord.ButtonStyle.secondary)
    async def leave(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id == self.host.id or not self.playing(interaction.user):
            return await deny(interaction, "You can't leave this table. The player who opened it can cancel it.")
        await self.drop(interaction.user.id)
        await self.update(interaction)

    async def drop(self, user_id: int):
        self.players = [p for p in self.players if p.id != user_id]
        self.stakes.pop(user_id, None)
        self.ready.clear()
        untrack(self.g, user_id, self)

    @discord.ui.button(label="Ready", style=discord.ButtonStyle.success)
    async def agree(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.playing(interaction.user):
            return await deny(interaction, "You're not at this table.")
        before = dict(self.stakes)
        problem = await self.work_out()
        if problem is None:
            if before == self.stakes:
                self.ready.add(interaction.user.id)
                self.note = ""
            else:
                self.note = "The stakes changed. Check them and press Ready again."
        await interaction.response.edit_message(embed=self.embed(problem), view=self)

    @discord.ui.button(label="Stake lives: on / off", style=discord.ButtonStyle.danger)
    async def lives(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.playing(interaction.user):
            return await deny(interaction, "You're not at this table.")
        self.life = not self.life
        self.ready.clear()              # nobody's life is staked unless they press Ready after seeing this
        await self.update(interaction)

    @discord.ui.button(label="Start", style=discord.ButtonStyle.primary, row=1)
    async def begin(self, interaction: discord.Interaction, button: discord.ui.Button):
        db = self.bot.db
        by_players = self.bullets is not None or self.self_run      # the bot decides roulette, and both confirm a player match
        if by_players and not self.playing(interaction.user) and not BM.is_referee(await db.ban_members(self.g), interaction.user):
            return await deny(interaction, "Only the players at this table can start it.")
        if not by_players and (not BM.is_referee(await db.ban_members(self.g), interaction.user) or self.playing(interaction.user)):
            return await deny(interaction, "Only a referee who isn't at this table can start the game.")
        if not by_players and (reason := BM.takes_sides(await db.ban_members(self.g), interaction.user.id,
                                                              [p.id for p in self.players])):
            return await deny(interaction, reason)
        before = dict(self.stakes)
        problem = await self.work_out()
        if problem is None and before != self.stakes:
            problem = "The stakes changed, so everyone has to press Ready again."
        if problem is None and len({self.sides[p.id] for p in self.players}) < 2:
            problem = "There have to be players from at least two sides."
        if problem is None and any(p.id not in self.ready for p in self.players):
            problem = "Everyone has to press Ready first."
        if problem:
            return await interaction.response.edit_message(embed=self.embed(problem), view=self)
        stakes = {p.id: self.stakes[p.id] for p in self.players}
        keys = {(self.g, uid) for uid in stakes}
        BM.BUSY.update(keys)            # before the money moves, so nobody can be robbed or start a second game
        game_id = None
        try:
            game_id = await db.ban_game_open(self.g, "roulette" if self.bullets else "player" if self.self_run else "referee", stakes, self.life)
        finally:
            if game_id is None:
                BM.BUSY.difference_update(keys)
        if game_id is None:
            return await interaction.response.edit_message(embed=self.embed("Someone can't cover their stake any more."), view=self)
        BM.BUSY.update(keys)            # again, in case another game ended while this one was being saved
        self.game_id = game_id
        await interaction.response.defer()
        self.stop()

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary, row=1)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.host.id and not BM.is_referee(await self.bot.db.ban_members(self.g), interaction.user):
            return await deny(interaction, "Only the player who opened the table or a referee can cancel it.")
        await interaction.response.defer()
        self.stop()

    async def abort(self, reason: str = "Game aborted.", quitter: int | None = None) -> bool:
        """quit/forcequit at the table. No money has moved yet."""
        if self.is_finished():
            return False
        if self.bullets is None or quitter == self.host.id:
            self.stop()
            return True
        await self.drop(quitter)
        problem = await self.work_out()
        try:
            await self.message.edit(embed=self.embed(problem), view=self)
        except discord.HTTPException:
            pass
        return True

    async def run(self, channel, content: str | None = None) -> bool:
        """Post the table and wait for the start. Returns whether the game started."""
        try:
            problem = await self.work_out()
            self.message = await channel.send(content=content, embed=self.embed(problem), view=self,
                                              allowed_mentions=discord.AllowedMentions(users=True) if content else NO_MENTIONS)
            await self.wait()
        finally:
            self.stop()
            self.release()
        closing = (f"Game #{self.game_id} has started." if self.game_id else "This table was closed. Nobody was charged.")
        try:
            await self.message.edit(embed=discord.Embed(title="⚔️ BAN match game", description=closing, color=LIVE), view=None)
        except discord.HTTPException:
            pass
        return self.game_id is not None


# ---------------------------------------------------------------- Russian roulette

def roulette_view(bot, table: Table):
    from cogs.games import CHAMBERS, SharedRouletteView

    class BanRouletteView(SharedRouletteView):
        """The shared revolver with match rules: the whole pot is paid out, and losing can eliminate a player."""

        def __init__(self):
            ctx = SimpleNamespace(guild=table.guild, author=table.host)
            super().__init__(bot, ctx, table.players, max(table.stakes.values()), table.bullets)
            self.pot = sum(table.stakes.values())
            random.shuffle(self.alive)      # nobody can choose to go first and lose on purpose

        def embed(self, final: bool = False) -> discord.Embed:
            e = card(None, f"🔫 BAN match Russian roulette #{table.game_id}", "\n".join(self.log[-6:]) + "\n🔫 " + "🟢" * self.pulls
                     + "⚪" * (CHAMBERS - self.pulls), [("Pot", fmt(self.pot, self.guild_id)),
                     ("Still in", ", ".join(p.display_name for p in self.alive))] +
                     ([] if final else [("Turn", self.current().display_name)]),
                     f"{self.bullets} bullet{'s' if self.bullets > 1 else ''}" + (" • lives are staked" if table.life else ""), LIVE)
            return e

        async def _finish(self, note: str, winners: list[discord.Member]):
            self.done = True
            self.token += 1
            share, extra = divmod(self.pot, len(winners))
            payouts = {w.id: share + (extra if i == 0 else 0) for i, w in enumerate(winners)}
            try:
                lines = await BM.settle(bot, table.guild, table.game_id, [w.id for w in winners], payouts)
            finally:
                await BM.sync_busy(bot.db, self.guild_id)
                self.stop()
            self.log.append(note)
            if lines is None:
                self.log.append("A referee called this game off, so it paid nothing.")
            else:
                self.log.append(f"{', '.join(w.display_name for w in winners)} won **{fmt(self.pot, self.guild_id)}**.")
                self.log += lines.split("\n") if lines else []
            await self._show(view=False)
            await log_game(bot, table.guild, table.game_id)

    return BanRouletteView()


def takeover(func):
    """Put this on Russian roulette: players in a running BAN match get a BAN match table instead of the normal lobby."""
    sig = inspect.signature(func)

    @functools.wraps(func)
    async def wrapper(self, ctx, *args, **kwargs):
        st = await BM.running(ctx.bot.db, ctx.guild.id) if ctx.guild is not None else None
        member = (await ctx.bot.db.ban_members(ctx.guild.id)).get(ctx.author.id) if st else None
        if member is None or member["team"] == BM.REFEREE:
            return await func(self, ctx, *args, **kwargs)
        kwargs.pop("solo", None)
        if ctx.message is not None:
            ctx.bot.solo_ids.discard(ctx.message.id)
        given = sig.bind(self, ctx, *[a for a in args if str(a).lower() != "solo"], **kwargs).arguments
        await play_roulette(ctx, st, member, given["bet"], str(given.get("bullets", "1")))
    return wrapper


async def play_roulette(ctx, st: dict, member: dict, bet: int, bullets: str):
    async def refuse(text: str):
        ctx.bot.cooldowns.reset(ctx)
        await ctx.send(text, ephemeral=False)

    if not bullets.isdecimal() or not 1 <= int(bullets) <= 5:
        return await refuse("Bullets must be a number from 1 to 5, e.g. `russian roulette 100 3`.")
    if member["team"] != BM.OUTLAWS and bet < st.get("min_bet", 0):
        return await refuse(f"The smallest bet in the BAN match is {fmt(st['min_bet'], ctx.guild.id)}.")
    table = Table(ctx.bot, ctx.guild, ctx.author, 0 if member["team"] == BM.OUTLAWS else bet, int(bullets))
    problem = await table.work_out()
    if problem:
        table.stop()
        table.release()
        return await refuse(problem)
    await ctx.send("🔫 BAN match rules apply: play against other sides. Your table is open below.", ephemeral=False)
    if not await table.run(ctx.channel):
        return
    try:
        view = roulette_view(ctx.bot, table)
        view.message = await ctx.channel.send(content=" ".join(p.mention for p in table.players), embed=view.embed(), view=view)
    except Exception:
        await BM.void_game(ctx.bot, ctx.guild, table.game_id)       # it never began, so the stakes go back
        await BM.sync_busy(ctx.bot.db, ctx.guild.id)
        raise
    view.schedule_idle()
    await log_game(ctx.bot, ctx.guild, table.game_id, url=view.message.jump_url, channel_id=ctx.channel.id)


# ---------------------------------------------------------------- games a referee runs (anything outside the bot's commands)

async def log_game(bot, guild, game_id: int, **extra):
    import banlog
    await banlog.update(bot, guild, game_id, **extra)


async def finish_referee_game(bot, guild, game_id: int, winner_id: int) -> str:
    game = await bot.db.ban_game(guild.id, game_id)
    if game is None or game["kind"] == "roulette":
        return f"There's no game to decide with the number #{game_id}."
    if winner_id not in game["stakes"]:
        return "That player isn't in this game."
    pot = sum(game["stakes"].values())
    lines = await BM.settle(bot, guild, game_id, [winner_id], {winner_id: pot})
    if lines is None:
        return f"Game #{game_id} is already finished."
    await BM.sync_busy(bot.db, guild.id)
    await log_game(bot, guild, game_id)
    return f"🏆 **{BM.who(guild, winner_id)}** won game #{game_id} and takes **{fmt(pot, guild.id)}**." + (f"\n{lines}" if lines else "")


async def call_off(bot, guild, game_id: int) -> str:
    """Before the result: return the stakes. After it: undo the game."""
    text = await BM.nullify(bot, guild, game_id)
    await BM.sync_busy(bot.db, guild.id)
    await log_game(bot, guild, game_id)
    return text


class RefereeView(discord.ui.View):
    """The referee says who won. If the buttons are lost in a restart, banref result and banref void do the same."""

    def __init__(self, bot, guild, game_id: int, players: list):
        super().__init__(timeout=None)
        self.bot, self.guild, self.game_id = bot, guild, game_id
        self.player_ids = [p.id for p in players]
        for p in players:
            self.add(f"{p.display_name[:60]} won", discord.ButtonStyle.success, p.id)
        self.add("Call it off", discord.ButtonStyle.secondary, None)

    def add(self, label: str, style, winner_id: int | None):
        button = discord.ui.Button(label=label, style=style)

        async def pressed(interaction: discord.Interaction):
            if not BM.is_referee(await self.bot.db.ban_members(self.guild.id), interaction.user):
                return await deny(interaction, "Only a referee can decide this game.")
            if reason := BM.takes_sides(await self.bot.db.ban_members(self.guild.id), interaction.user.id, self.player_ids):
                return await deny(interaction, reason)
            await interaction.response.defer()
            text = (await call_off(self.bot, self.guild, self.game_id) if winner_id is None
                    else await finish_referee_game(self.bot, self.guild, self.game_id, winner_id))
            self.stop()
            await interaction.edit_original_response(embed=discord.Embed(title="⚔️ BAN match game", description=text,
                                                                         color=discord.Color.gold()), view=None)
        button.callback = pressed
        self.add_item(button)


async def play_referee_game(ctx, one, two, bet: int, life: bool):
    table = Table(ctx.bot, ctx.guild, ctx.author, bet, None, [one, two], life)
    problem = await table.work_out()
    if problem is None and table.sides[one.id] == table.sides[two.id]:
        problem = "The players have to be on different sides."
    if problem:
        table.stop()
        table.release()
        return await ctx.send(problem)
    if not await table.run(ctx.channel):
        return
    message = await ctx.channel.send(embed=discord.Embed(
        title=f"⚔️ BAN match game #{table.game_id}", color=LIVE,
        description=f"**{one.display_name}** vs **{two.display_name}** for **{fmt(sum(table.stakes.values()), ctx.guild.id)}**."
                    + ("\n☠️ The loser is eliminated." if table.life else "") + "\nPlay the game, then the referee picks the winner."),
        view=RefereeView(ctx.bot, ctx.guild, table.game_id, [one, two]))
    await log_game(ctx.bot, ctx.guild, table.game_id, url=message.jump_url, channel_id=ctx.channel.id)
