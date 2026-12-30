import asyncio
import logging
import random

import discord

from activegames import MULTI, MULTI_SECONDS, SOLO_SECONDS, AutoInteraction, track, untrack
from config import fmt
from gamefmt import LOSS, card, verdict
from replay import offer
from utils import NO_FUNDS


class OwnedView(discord.ui.View):
    """A game only one person can press. It has an idle timer: 60s solo (then the game is aborted and the bet is lost),
    30s in a multiplayer round (then a random legal move is played). Pass timeout=None for real time games (crash).
    Games that can be quit show up in activegames so quit/forcequit can abort them."""
    game = "Game"       # shown when the game is aborted

    def __init__(self, user: discord.abc.User, timeout: float | None = 60):
        super().__init__(timeout=None)
        self.user = user
        self.done = False
        self.multi = MULTI.get()
        self.idle = None if timeout is None else (MULTI_SECONDS if self.multi else SOLO_SECONDS)
        self._gid = user.guild.id
        self._message: discord.Message | None = None
        self._idle_task: asyncio.Task | None = None
        self.aborted = False

    # The timer starts once the game is on screen
    @property
    def message(self) -> discord.Message | None:
        return self._message

    @message.setter
    def message(self, value: discord.Message | None):
        self._message = value
        if value is not None and not self.done:
            track(self._gid, self.user.id, self)
            self.touch()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user.id:
            await interaction.response.send_message("This isn't your game.", ephemeral=False)
            return False
        self.touch()        # a move restarts the idle timer
        return True

    def disable_all(self):
        for child in self.children:
            child.disabled = True

    # ----- idle timer -----

    def _cancel_idle(self):
        if self._idle_task and self._idle_task is not asyncio.current_task():
            self._idle_task.cancel()

    def touch(self):
        if self.idle is None or self.done:
            return
        self._cancel_idle()
        self._idle_task = asyncio.create_task(self._wait_idle())

    async def _wait_idle(self):
        try:
            await asyncio.sleep(self.idle)
            if self.done:
                return
            if self.multi:
                await self.auto_move()
            else:
                await self.abort("Timed out.", refund=True)
        except asyncio.CancelledError:
            pass
        except Exception:
            logging.exception("Idle timer failed for %s", self)

    async def auto_move(self):
        """Multiplayer: press a random button that is allowed right now."""
        buttons = [b for b in self.children if isinstance(b, discord.ui.Button) and not b.disabled]
        random.shuffle(buttons)
        for button in buttons:
            press = AutoInteraction(self)
            await button.callback(press)
            if not press.rejected:
                if not self.done:
                    self.touch()
                return
        await self.abort("Timed out.", refund=True)

    def stop(self):
        finished = not self.done and not self.aborted
        self.done = True
        self._cancel_idle()
        untrack(self._gid, self.user.id, self)
        super().stop()
        if finished:
            offer(self._gid, self.user.id)

    # ----- aborting -----

    def staked(self) -> int:
        """Everything the player has put into this game (lost when it is aborted)."""
        return self.bet

    async def abort(self, reason: str = "Game aborted.", quitter: int | None = None, refund: bool = False) -> bool:
        """End the game early. Quit and forcequit lose the bet. A timeout (refund=True) gives the stake back."""
        if self.done:
            return False
        self.aborted = True
        self.stop()
        stake = self.staked()
        if refund and stake > 0:
            await pay(self.db, self._gid, self.user.id, stake)
            text, color = f"⏰ {reason} Your bet of **{fmt(stake, self._gid)}** was refunded.", None
        else:
            text, color = f"❌ {reason} You lost **{fmt(stake, self._gid)}**.", LOSS
        if self._message:
            e = card(self.user, self.game, text, color=color)
            try:
                await self._message.edit(embed=e, view=None)
            except discord.HTTPException:
                pass
        return True


async def take_bet(bot, ctx, amount: int) -> bool:
    if await bot.db.remove(ctx.guild.id, ctx.author.id, amount):
        return True
    ctx.bot.cooldowns.reset(ctx)
    await ctx.send(NO_FUNDS, ephemeral=False)
    return False


async def pay(db, guild_id: int, user_id: int, amount: int):
    if amount > 0:
        await db.add(guild_id, user_id, amount)


def outcome(guild_id: int, staked: int, returned: int) -> str:
    """One line result: staked = total put in, returned = total paid back."""
    return verdict(guild_id, returned - staked)
