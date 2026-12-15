"""Every bet game opens a lobby first: others can join the round, or the host can start solo."""
import asyncio
import copy
import functools
import inspect
import logging
import random
import time

import discord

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
from gamefmt import INFO, LIVE, LOSS, card
from reminders import cooldown_card

NO_MENTIONS = discord.AllowedMentions.none()


class GameLobby(discord.ui.View):
    def __init__(self, ctx, game: str, bet: int | None, min_players: int = 2, solo_ok: bool = True):
        super().__init__(timeout=config.GAME_LOBBY_SECONDS)
        self.min_players, self.solo_ok = min_players, solo_ok
        self.ctx, self.game, self.bet, self.host = ctx, game, bet, ctx.author
        self.players: list[discord.Member] = [ctx.author]
        self.mode = "start"        # "solo" if the host chose Start solo; a timeout starts with whoever has joined
        self.message: discord.Message | None = None
        track(ctx.guild.id, ctx.author.id, self)
        self.refresh()

    def embed(self) -> discord.Embed:
        g = self.ctx.guild.id
        fields = ([("Bet", fmt(self.bet, g))] if self.bet is not None else []) + [
            (f"Players ({len(self.players)}/{config.GAME_LOBBY_MAX})", ", ".join(p.display_name for p in self.players))]
        return card(self.host, f"🎮 {self.game}", None, fields, f"Starts in {config.GAME_LOBBY_SECONDS}s", INFO)

    def refresh(self):
        self.start_button.disabled = len(self.players) < self.min_players
        self.solo_button.disabled = not self.solo_ok

    async def update(self, interaction: discord.Interaction):
        self.refresh()
        await interaction.response.edit_message(embed=self.embed(), view=self, allowed_mentions=NO_MENTIONS)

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
                await self.message.edit(embed=self.embed(), view=self, allowed_mentions=NO_MENTIONS)
            except discord.HTTPException:
                pass
        return True

    async def host_only(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.host.id:
            return True
        await deny(interaction, "Only the host can start the game.")
        return False

    @discord.ui.button(label="Join", style=discord.ButtonStyle.success)
    async def join_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        user, bot, g = interaction.user, self.ctx.bot, self.ctx.guild.id
        if any(p.id == user.id for p in self.players):
            return await deny(interaction, "You're already in.")
        if len(self.players) >= config.GAME_LOBBY_MAX:
            return await deny(interaction, "This game is full.")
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

    @discord.ui.button(label="Leave", style=discord.ButtonStyle.secondary)
    async def leave_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id == self.host.id or not any(p.id == interaction.user.id for p in self.players):
            return await deny(interaction, "You can't leave this one.")
        self.players = [p for p in self.players if p.id != interaction.user.id]
        untrack(self.ctx.guild.id, interaction.user.id, self)
        self.ctx.bot.cooldowns.give_back(self.ctx.guild.id, interaction.user.id, self.ctx.command)
        await self.update(interaction)

    @discord.ui.button(label="Start", style=discord.ButtonStyle.primary, disabled=True)
    async def start_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if await self.host_only(interaction):
            await interaction.response.defer()
            self.mode = "start"
            self.stop()

    @discord.ui.button(label="Start solo", style=discord.ButtonStyle.secondary)
    async def solo_button(self, interaction: discord.Interaction, button: discord.ui.Button):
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
            view.message = await ctx.send(embed=view.embed(), view=view, allowed_mentions=NO_MENTIONS)
            await view.wait()
            view.release()
            if view.mode == "cancel":
                for p in view.players:
                    ctx.bot.cooldowns.give_back(ctx.guild.id, p.id, ctx.command)
                try:
                    await view.message.edit(embed=card(ctx.author, f"🎮 {view.game}", "❌ Cancelled.", color=LOSS), view=None)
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
                await view.message.edit(embed=card(ctx.author, f"🎮 {view.game}", note, color=LIVE), view=None,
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
