"""Stops Discord's "didn't respond in time" error on slow buttons, dropdowns and modals.

Discord expects an answer within 3 seconds of a click, and many games and shops do database work before they answer.
This module changes how every view and modal runs its callbacks (every game, shop, trade and prompt uses them):

- If a callback is still running after WATCHDOG_SECONDS, the click is acknowledged then, so Discord stops waiting.
- If a callback finishes without answering (for example it returned early), the click is answered quietly, so Discord
  doesn't show an error.
- Once a click is acknowledged, edit_message and send_message are sent through the follow-up path instead of failing,
  so a callback doesn't need to know whether the click was already acknowledged.
- A view with `one_at_a_time = True` handles its clicks one after another. A second quick click waits for the first, then
  is refused if the first one finished the view. Use it wherever a click takes money or a pet. It must not be used on a
  view whose callback keeps running for the whole game, because the other buttons would wait for it.

Import this before any view or modal is created. bot.py does that, after gamefmt.install(): the two wrap the same methods,
so a cog that imports this module would change the order and with it how replies look.
"""
import asyncio
import logging

import discord
import config
from discord.interactions import InteractionResponse
from discord.ui.modal import Modal
from discord.ui.view import BaseView

WATCHDOG_SECONDS = 1.5

_original_edit_message = InteractionResponse.edit_message
_original_send_message = InteractionResponse.send_message


async def _edit_message(self, **kwargs):
    if self.is_done():
        return await self._parent.edit_original_response(**kwargs)
    return await _original_edit_message(self, **kwargs)


async def _send_message(self, *args, **kwargs):
    if self.is_done():
        return await self._parent.followup.send(*args, **kwargs)
    return await _original_send_message(self, *args, **kwargs)


async def _acknowledge(interaction: discord.Interaction):
    if not interaction.response.is_done():
        try:
            await interaction.response.defer()
        except discord.HTTPException:
            pass    # the click has already expired; nothing more can be done


async def _run_callback(callback, interaction: discord.Interaction):
    task = asyncio.ensure_future(callback(interaction))
    await asyncio.wait({task}, timeout=WATCHDOG_SECONDS)
    if not task.done():
        await _acknowledge(interaction)     # still working: tell Discord now
    await task                              # re-raises any error, handled by the caller
    await _acknowledge(interaction)         # finished without an answer: answer quietly


def _apply_edge(interaction: discord.Interaction):
    roles = getattr(interaction.user, "roles", [])
    config.apply_house_edge(interaction.guild_id, [r.id for r in roles])


async def _run_alone(self, item, interaction: discord.Interaction):
    """One click of a `one_at_a_time` view: wait for the click before it, then act only if the view is still open."""
    lock = self.__dict__.setdefault("_click_lock", asyncio.Lock())
    async with lock:
        # The click before this one may have ended the view or switched this button off
        if getattr(self, "done", False) or self.is_finished() or getattr(item, "disabled", False):
            return await interaction.response.send_message("That's already done.", ephemeral=True)
        item._refresh_state(interaction, interaction.data)  # type: ignore
        if not (await item._run_checks(interaction) and await self.interaction_check(interaction)):
            return
        self._refresh_timeout()
        await item.callback(interaction)


async def _view_scheduled_task(self, item, interaction: discord.Interaction):
    try:
        _apply_edge(interaction)
    except Exception:
        logging.exception("Could not look up the house edge for a button click; using the server edge")
    # A game that already paid out or ended must not act on a second click: two quick clicks could both settle it.
    if getattr(self, "done", False):
        if not interaction.response.is_done():
            try:
                await interaction.response.send_message("That round is already over.", ephemeral=True)
            except discord.HTTPException:
                pass
        return
    try:
        if getattr(self, "one_at_a_time", False):
            return await _run_callback(lambda click: _run_alone(self, item, click), interaction)
        item._refresh_state(interaction, interaction.data)  # type: ignore
        allow = await item._run_checks(interaction) and await self.interaction_check(interaction)
        if not allow:
            return
        self._refresh_timeout()
        await _run_callback(item.callback, interaction)
    except Exception as e:
        logging.exception("Button %r failed", getattr(item, "label", item))
        await _acknowledge(interaction)     # an error must not leave the click hanging in Discord
        return await self.on_error(interaction, e, item)


async def _modal_scheduled_task(self, interaction, components, resolved):
    try:
        _apply_edge(interaction)
    except Exception:
        logging.exception("Could not look up the house edge for a submit; using the server edge")
    try:
        self._refresh_timeout()
        self._refresh(interaction, components, resolved)
        allow = await self.interaction_check(interaction)
        if not allow:
            return
        await _run_callback(self.on_submit, interaction)
    except Exception as e:
        logging.exception("Modal %r failed", type(self).__name__)
        await _acknowledge(interaction)
        return await self.on_error(interaction, e)
    else:
        self.stop()


InteractionResponse.edit_message = _edit_message
InteractionResponse.send_message = _send_message
BaseView._scheduled_task = _view_scheduled_task
Modal._scheduled_task = _modal_scheduled_task
