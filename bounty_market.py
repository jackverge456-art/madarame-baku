"""Member bounties. A member puts coins on another member; whoever beats that member in a head to head game
claims them. A bounty is for any of those games, or for the one game the placer picks.

The coins are held when the bounty goes up. They go to the claimer when the target loses to them, or back to the
placer if the placer cancels. A placer can't claim their own bounty.
"""
import logging

import discord

from config import fmt

GAMES = ["duel", "pet duel", "rock paper scissors", "diceduel", "carduel", "oddeven", "quickdraw", "nim", "closest"]

_bot = None


def bind(bot):
    global _bot
    _bot = bot


async def _say(guild_id: int, text: str):
    if _bot is None:
        return
    channel_id = _bot.db.log_channel(guild_id, "bounties")
    channel = _bot.get_channel(channel_id) if channel_id else None
    if channel is None:
        return
    try:
        await channel.send(text, allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException:
        logging.warning("Member bounties: couldn't post in %s", channel_id)


async def on_result(db, guild_id: int, winner_id: int | None, loser_id: int | None, game: str) -> int:
    """Pay the open bounties on the loser that this win counts for. Returns the total paid to the winner.

    Never raises: a problem here must not break the game that just finished.
    """
    if winner_id is None or loser_id is None or winner_id == loser_id:
        return 0
    try:
        claims = await db.bounty_claim(guild_id, loser_id, winner_id, game)
        total = sum(amount for _id, amount, _placer in claims)
        if total:
            await db.add(guild_id, winner_id, total)
        for bounty_id, amount, _placer in claims:
            await _say(guild_id, f"🎯 <@{winner_id}> beat <@{loser_id}> at **{game}** and claimed bounty "
                                 f"#{bounty_id} for **{fmt(amount, guild_id)}**.")
        return total
    except Exception:
        logging.exception("Member bounties: claim failed for %s beating %s", winner_id, loser_id)
        return 0
