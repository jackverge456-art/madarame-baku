"""Little animations for the games: a frame or two edited into one message, then the result."""
import asyncio
import random

import discord

from casino_logic import dice_text
from gamefmt import LIVE, card, shade
from replay import offer_for

DELAY = 0.6


async def swap(ctx, message: discord.Message | None, **kwargs) -> discord.Message:
    """Edit the message into something new. If it can't be edited (deleted...), send a fresh one instead."""
    if message is not None:
        try:
            await message.edit(**kwargs)
            return message
        except discord.HTTPException:
            pass
    return await ctx.send(**kwargs)


async def intro(ctx, game: str, frames: list[str], delay: float = DELAY) -> discord.Message:
    """Play the frames, then return the message so the game can be edited into it."""
    message = None
    for i, frame in enumerate(frames):
        if i:
            await asyncio.sleep(delay)
        message = await swap(ctx, message, embed=card(ctx.author, game, frame, color=LIVE))
    await asyncio.sleep(delay)
    return message


async def reveal(ctx, game: str, frames: list[str], line: str, net: int, fields=(), footer: str | None = None,
                 delay: float = DELAY) -> discord.Message:
    """For games that resolve instantly: play the frames, then show the result (green win, red loss, grey push)."""
    message = await intro(ctx, game, frames, delay) if frames else None
    result = await swap(ctx, message, embed=card(ctx.author, game, line, fields, footer, shade(net)))
    offer_for(ctx)
    return result


async def play_result(interaction, message, title: str, final: discord.Embed, frames=None, view=None,
                      delay: float = DELAY, extra=()):
    """For challenge games: spin a few frames on the game message, then show the final result. The first edit answers
    the button press (if it hasn't been answered yet), the rest edit the message. Extra embeds (a wild pet's
    own panel) are shown under the main one on every frame."""
    if not frames:
        emoji = (title or "🎲").split(" ", 1)[0]
        frames = [f"{emoji} Shuffling…", f"{emoji} Almost there…"]

    async def put(embed, v):
        embeds = [embed, *extra]
        if interaction is not None and not interaction.response.is_done():
            await interaction.response.edit_message(content=None, embeds=embeds, view=v)
        elif message is not None:
            await message.edit(content=None, embeds=embeds, view=v)

    for frame in frames:
        await put(card(None, title, frame, color=LIVE), None)
        await asyncio.sleep(delay)
    await put(final, view)


def dice_frames(count: int, label: str = "", rounds: int = 1) -> list[str]:
    """Dice that tumble to random faces before the real roll appears."""
    return [f"🎲 {dice_text([random.randint(1, 6) for _ in range(count)])}" for _ in range(rounds)]
