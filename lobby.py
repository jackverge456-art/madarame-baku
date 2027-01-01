"""Every bet game opens a lobby first: others can join the round, or the host can start solo."""
import asyncio
import copy
import functools
import inspect
import logging
import random
import time

import discord

import banmatch
import config
from activegames import MULTI, track, untrack
from cooldowns import retry_text
from replay import remember
from config import fmt

DENY_COOLDOWN = 10          # seconds a member must wait between "you can't do that" replies
_denied_at: dict[int, float] = {}


async def deny(interaction: discord.Interaction, text: str | None = None, view=None):
    """A private "can't do that" reply. After one, the member has to wait DENY_COOLDOWN seconds before the next."""
    now = time.monotonic()
    uid = interaction.user.id
    last = _denied_at.get(uid)
    if last is not None and now - last < DENY_COOLDOWN:
        wait = int(DENY_COOLDOWN - (now - last)) + 1
        return await interaction.response.send_message(f"Slow down. You can try again in {wait}s.", ephemeral=True)
    if len(_denied_at) > 5000:
        _denied_at.clear()
    _denied_at[uid] = now
    kwargs = {}
    if text is not None:
        kwargs["content"] = text
    if view is not None:
        kwargs["view"] = view
    return await interaction.response.send_message(ephemeral=True, **kwargs)
from gamefmt import INFO, LIVE, LOSS
from reminders import cooldown_card

NO_MENTIONS = discord.AllowedMentions.none()


def closing_view(text: str, color: discord.Color) -> discord.ui.LayoutView:
    """The lobby's last message: the same card, with no buttons left on it."""
    view = discord.ui.LayoutView()
    view.add_item(discord.ui.Container(discord.ui.TextDisplay(text), accent_colour=color))
    return view


class GameLobby(discord.ui.LayoutView):
    is_lobby = True     # activegames.in_lobby uses this: players in a lobby can't be robbed
    """The lobby card. The buttons sit in two rows of two, so they are half the width of a phone screen each,
    not one wide row of four."""

    def __init__(self, ctx, game: str, bet: int | None, min_players: int = 2, solo_ok: bool = True):
        super().__init__(timeout=config.GAME_LOBBY_SECONDS)
        self.deadline = time.monotonic() + config.GAME_LOBBY_SECONDS   # the "Starts in" countdown counts down to this
        self.min_players, self.solo_ok = min_players, solo_ok
        self.ctx, self.game, self.bet, self.host = ctx, game, bet, ctx.author
        self.players: list[discord.Member] = [ctx.author]
        self.mode = "start"        # "solo" if the host chose Start solo; a timeout starts with whoever has joined
        self.message: discord.Message | None = None
        self.join_btn = discord.ui.Button(label="Join", style=discord.ButtonStyle.success)
        self.leave_btn = discord.ui.Button(label="Leave", style=discord.ButtonStyle.secondary)
        self.start_button = discord.ui.Button(label="Start", style=discord.ButtonStyle.primary, disabled=True)
        self.solo_button = discord.ui.Button(label="Start solo", style=discord.ButtonStyle.secondary)
        self.join_btn.callback = self.join_button
        self.leave_btn.callback = self.leave_button
        self.start_button.callback = self.start_pressed
        self.solo_button.callback = self.solo_pressed
        track(ctx.guild.id, ctx.author.id, self)
        self.build()

    def text(self) -> str:
        g = self.ctx.guild.id
        lines = [f"## 🎮 {self.game}"]
        if self.bet is not None:
            lines.append(f"**Bet:** {fmt(self.bet, g)}")
        names = ", ".join(p.display_name for p in self.players)
        lines.append(f"**Players ({len(self.players)}/{config.GAME_LOBBY_MAX}):** {names}")
        left = max(0, int(self.deadline - time.monotonic() + 0.999))
        lines.append(f"-# Starts in {left}s")
        return "\n".join(lines)

    def refresh(self):
        self.start_button.disabled = len(self.players) < self.min_players
        self.solo_button.disabled = not self.solo_ok

    def build(self):
        """Rebuild the card from the current state: the text, then the buttons in two rows of two."""
        self.refresh()
        self.clear_items()
        self.add_item(discord.ui.Container(
            discord.ui.TextDisplay(self.text()),
            discord.ui.ActionRow(self.join_btn, self.leave_btn),
            discord.ui.ActionRow(self.start_button, self.solo_button),
            accent_colour=INFO))

    async def update(self, interaction: discord.Interaction):
        self.build()
        await interaction.response.edit_message(view=self, allowed_mentions=NO_MENTIONS)

    def release(self):
        for p in self.players:
            untrack(self.ctx.guild.id, p.id, self)

    async def abort(self, reason: str = "Game aborted.", quitter: int | None = None) -> bool:
        """quit/forcequit while waiting: the host cancels the game, anyone else just leaves it."""
        if quitter == self.host.id:
            self.mode = "cancel"
            self.release()
            self.stop()
            return True
        member = next((p for p in self.players if p.id == quitter), None)
        if member is None:
            return False
        self.players.remove(member)
        untrack(self.ctx.guild.id, member.id, self)
        self.ctx.bot.cooldowns.give_back(self.ctx.guild.id, member.id, self.ctx.command)
        self.refresh()
        if self.message:
            try:
                self.build()
                await self.message.edit(view=self, allowed_mentions=NO_MENTIONS)
            except discord.HTTPException:
                pass
        return True

    async def host_only(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.host.id:
            return True
        await deny(interaction, "Only the host can start the game.")
        return False

    async def join_button(self, interaction: discord.Interaction, button=None):
        user, bot, g = interaction.user, self.ctx.bot, self.ctx.guild.id
        if any(p.id == user.id for p in self.players):
            return await deny(interaction, "You're already in.")
        if len(self.players) >= config.GAME_LOBBY_MAX:
            return await deny(interaction, "This game is full.")
        blocked = await banmatch.join_reason(bot.db, g, user.id, host=self.host.id,
                                             pvp=self.ctx.command.qualified_name in banmatch.pvp_names(bot))
        if blocked:
            return await deny(interaction, blocked)
        if self.bet is not None and await bot.db.balance(g, user.id) < self.bet:
            return await deny(interaction, f"You need {fmt(self.bet, g)} in cash to join.")
        wait = bot.cooldowns.take(g, user.id, self.ctx.command)
        if wait:
            text = f"You can play `{self.ctx.command.qualified_name}` again in **{retry_text(wait)}**."
            return await deny(interaction, view=cooldown_card(bot, g, interaction.channel_id, user.id,
                                                              self.ctx.command.qualified_name, wait, text))
        self.players.append(user)
        track(self.ctx.guild.id, user.id, self)
        await self.update(interaction)

    async def leave_button(self, interaction: discord.Interaction, button=None):
        if interaction.user.id == self.host.id or not any(p.id == interaction.user.id for p in self.players):
            return await deny(interaction, "You can't leave this one.")
        self.players = [p for p in self.players if p.id != interaction.user.id]
        untrack(self.ctx.guild.id, interaction.user.id, self)
        self.ctx.bot.cooldowns.give_back(self.ctx.guild.id, interaction.user.id, self.ctx.command)
        await self.update(interaction)

    async def start_pressed(self, interaction: discord.Interaction):
        if await self.host_only(interaction):
            await interaction.response.defer()
            self.mode = "start"
            self.stop()

    async def solo_pressed(self, interaction: discord.Interaction):
        if await self.host_only(interaction):
            await interaction.response.defer()
            self.mode = "solo"
            self.stop()


def as_player(ctx, member: discord.Member):
    """A copy of the context that acts as another player. Messages are tagged with their name."""
    base = type(ctx)

    async def send(self, content=None, **kwargs):
        if not isinstance(kwargs.get("view"), discord.ui.LayoutView):
            kwargs.setdefault("allowed_mentions", NO_MENTIONS)
            if not kwargs.get("embed"):      # games with an embed already show the player's name on top
                content = f"**{member.display_name}**\n{content}" if content else f"**{member.display_name}**"
        return await base.send(self, content, **kwargs)

    proxy = copy.copy(ctx)
    proxy.__class__ = type("PlayerContext", (base,), {"send": send})
    # Context sets author on each instance, which would hide a class-level value, so set it on the copy itself
    proxy.author = member
    return proxy


def shared_dealer_deck() -> list[int]:
    """A shuffled deck of card ranks 1-13 used for the dealer's cards, so everyone in a lobby gets the same dealer."""
    deck = [r for r in range(1, 14) for _ in range(4)]
    random.shuffle(deck)
    return deck


async def _tick(view: "GameLobby"):
    """Redraw the lobby every few seconds so its "Starts in" countdown keeps going down. Stops when the lobby closes."""
    while not view.is_finished():
        await asyncio.sleep(5)
        if view.is_finished() or view.message is None:
            return
        try:
            view.build()
            await view.message.edit(view=view, allowed_mentions=NO_MENTIONS)
        except discord.HTTPException:
            return


def lobby(shared: bool = False):
    """Put this on a bet game's callback: the command opens a lobby before the game runs.
    shared=True: one game for the whole lobby (ctx.lobby_players lists everyone). Otherwise every player gets their own game."""
    def decorator(func):
        sig = inspect.signature(func)

        @functools.wraps(func)
        async def wrapper(self, ctx, *args, solo: bool = False, **kwargs):
            # "blackjack solo 100" plays straight away, no lobby. The word can sit anywhere after the bet:
            # "rr all solo" or "rr 100 3 solo". It is taken out so it isn't read as an argument.
            if any(isinstance(a, str) and a.lower() == "solo" for a in args):
                solo = True
                args = tuple(a for a in args if not (isinstance(a, str) and a.lower() == "solo"))
            if ctx.message is not None and ctx.interaction is None and ctx.message.id in ctx.bot.solo_ids:
                ctx.bot.solo_ids.discard(ctx.message.id)
                solo = True
            if ctx.guild is None or solo:
                if ctx.guild is not None:
                    remember(ctx, self, ctx.command, args, kwargs, solo=True)
                return await func(self, ctx, *args, **kwargs)
            bet = sig.bind(self, ctx, *args, **kwargs).arguments.get("bet")
            view = GameLobby(ctx, ctx.command.qualified_name.title(), bet)
            ping = await ctx.bot.db.lobby_ping_get(ctx.guild.id)
            if ping:   # the server's chosen role hears about every lobby (,lobby pingrole)
                await ctx.send(f"<@&{ping}> {ctx.author.display_name} opened a **{view.game}** lobby. Join with the button below.",
                               allowed_mentions=discord.AllowedMentions(roles=[discord.Object(id=ping)]))
            view.message = await ctx.send(view=view, allowed_mentions=NO_MENTIONS)
            ticker = asyncio.create_task(_tick(view))
            await view.wait()
            ticker.cancel()
            view.release()
            if view.mode == "cancel":
                for p in view.players:
                    ctx.bot.cooldowns.give_back(ctx.guild.id, p.id, ctx.command)
                try:
                    await view.message.edit(view=closing_view(f"## 🎮 {view.game}\n❌ Cancelled.", LOSS))
                except discord.HTTPException:
                    pass
                return
            joiners = view.players[1:]
            if view.mode == "solo":
                for p in joiners:
                    ctx.bot.cooldowns.give_back(ctx.guild.id, p.id, ctx.command)
                joiners = []
            try:
                note = "▶️ Starting solo." if not joiners else \
                    "▶️ Starting with " + ", ".join(p.display_name for p in view.players) + "."
                await view.message.edit(view=closing_view(f"## 🎮 {view.game}\n{note}", LIVE),
                                        allowed_mentions=NO_MENTIONS)
            except discord.HTTPException:
                pass
            if not joiners:
                remember(ctx, self, ctx.command, args, kwargs, solo=True)
                return await func(self, ctx, *args, **kwargs)
            ctx.lobby_dealer_deck = shared_dealer_deck()   # one dealer for the whole lobby (blackjack)
            if shared:
                ctx.lobby_players = [ctx.author] + joiners
                remember(ctx, self, ctx.command, args, kwargs, solo=False)
                return await func(self, ctx, *args, **kwargs)
            players = [ctx] + [as_player(ctx, p) for p in joiners]
            for c in players:
                remember(c, self, ctx.command, args, kwargs, solo=False)
            token = MULTI.set(True)        # every game in this round gets the multiplayer timer (30s, random move)
            try:
                results = await asyncio.gather(*(func(self, c, *args, **kwargs) for c in players), return_exceptions=True)
            finally:
                MULTI.reset(token)
            for c, r in zip(players, results):
                if isinstance(r, Exception):
                    logging.error("Lobby game %s failed for %s", ctx.command, c.author, exc_info=r)
        wrapper.has_lobby = True
        return wrapper
    return decorator
