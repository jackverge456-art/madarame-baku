"""The BAN match: a week-long team event. Two teams of up to 7 and an outlaw team of everyone else.
Money that counts is the money held by a team's leader. The first team whose leader owns the target item wins,
or if nobody does by the deadline, the team whose leader holds the most money."""
import asyncio
import logging
import time

import discord
from discord.ext import commands

from config import fmt

TEAM_SIZE = 7
DAY = 86400
TEAMS = ("A", "B")
OUTLAWS = "O"
NAMES = {"A": "Team Alpha", "B": "Team Bravo", "O": "The Outlaws"}
# Commands that gamble. Teams and outlaws can't use them (Russian roulette against other players is the exception).
GAMBLE_ROOTS = {
    "coinflip", "slot", "slots", "blackjack", "higher", "russian", "roulette", "dice", "poker", "sic", "three",
    "baccarat", "keno", "limbo", "wheel", "plinko", "guess", "high", "red", "mines", "crash", "scratch", "war",
    "duel", "rock", "carduel", "diceduel", "oddeven", "nim", "closest", "quickdraw", "race", "gauntlet", "rr",
    "sevens",
}


class BanMatchBlocked(commands.CheckFailure):
    """A command that the BAN match doesn't allow for this player."""


def today() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


def pvp_names(bot) -> set[str]:
    """Every PvP command (player against player): duels, card and dice duels, nim, gauntlet, pet duels and so on."""
    return {c.qualified_name for c in bot.walk_commands()
            if (c.cog is not None and c.cog.qualified_name in ("PvP", "PvPGames")) or c.qualified_name == "pet duel"}


def is_gamble(qualified: str) -> bool:
    root = qualified.split()[0]
    return root in GAMBLE_ROOTS


async def start(db, guild: discord.Guild, days: int, item: str, channel_id: int | None, prize: int,
                team_start: int) -> int:
    """Sort everyone by bank: the 14 richest go on the two teams (alternating, so the richest picks first), the rest
    become outlaws. Returns how many players were placed."""
    g = guild.id
    await db.ban_member_clear(g)
    ranked = [uid for uid in await db.ban_rank(g) if (m := guild.get_member(uid)) and not m.bot]
    top = ranked[:TEAM_SIZE * 2]
    for i, uid in enumerate(top):
        await db.ban_member_set(g, uid, team=TEAMS[i % 2])
    for uid in ranked[TEAM_SIZE * 2:]:
        await db.ban_member_set(g, uid, team=OUTLAWS)
    now = time.time()
    await db.ban_set(g, active=1, start=now, end=now + days * DAY, item=item, channel_id=channel_id,
                     prize=prize, team_start=team_start, winner=None)
    return len(ranked)


async def set_leader(bot, guild: discord.Guild, user_id: int, role: str) -> str:
    """role: 'leader' or 'coleader'. Team leaders are funded the first time they're set."""
    db, g = bot.db, guild.id
    members = await db.ban_members(g)
    m = members.get(user_id)
    if m is None:
        return "That member isn't in the BAN match."
    if role == "leader":
        for uid, other in members.items():       # one leader per team
            if other["team"] == m["team"] and other["role"] == "leader" and uid != user_id:
                await db.ban_member_set(g, uid, role="")
    await db.ban_member_set(g, user_id, role=role)
    text = f"{guild.get_member(user_id).display_name if guild.get_member(user_id) else user_id} is now the {role} of {NAMES[m['team']]}."
    if role == "leader" and m["team"] in TEAMS:
        st = await db.ban_get(g) or {}
        if await db.ban_daily_add(g, 0, f"fund_{m['team']}", "start") == 1:   # each team is funded once, whoever leads it
            fund = st.get("team_start")
            fund = 10_000_000 if fund is None else fund      # an admin can set it to 0
            if fund:
                await db.adjust(g, user_id, fund, "cash")
                text += f" They've been given {fmt(fund, g)} for the team."
    return text


async def gate(bot, ctx) -> str | None:
    """Returns why a command can't be used right now, or None if it can."""
    if ctx.guild is None or ctx.command is None:
        return None
    db, g, uid = bot.db, ctx.guild.id, ctx.author.id
    st = await db.ban_get(g)
    if not st or not st["active"]:
        return None
    member = (await db.ban_members(g)).get(uid)
    if member is None:
        return None
    qual = ctx.command.qualified_name
    if member["team"] == OUTLAWS:
        cash, bank = await db.accounts(g, uid)
        if cash + bank == 0:
            await db.ban_member_set(g, uid, dead=1)
            if is_gamble(qual) or qual.split()[0] in ("rob", "give"):
                return "💀 You're out of the BAN match: you have no money left."
    if qual == "rob" and not member["robber"]:
        return "Only the robbers picked by your leader can rob during the BAN match."
    if qual in pvp_names(bot):          # every PvP command is open to teams and outlaws
        return None
    if is_gamble(qual):
        if qual != "russian roulette":      # everyone in the match, teams and outlaws alike
            return "Teams and outlaws can't gamble with commands during the BAN match. Only Russian roulette against other players."
        if st["channel_id"] and ctx.channel.id != st["channel_id"]:
            return f"BAN match gambles only count in <#{st['channel_id']}>."
        await db.ban_daily_add(g, uid, "gamble", today())
    return None


async def transfer_allowed(db, guild_id: int, sender: int, receiver: int) -> str | None:
    """Players on the same team can send each other money once a day. Returns a reason if they can't."""
    st = await db.ban_get(guild_id)
    if not st or not st["active"]:
        return None
    members = await db.ban_members(guild_id)
    a, b = members.get(sender), members.get(receiver)
    if not a or not b or a["team"] not in TEAMS or a["team"] != b["team"]:
        return None
    if await db.ban_daily_get(guild_id, sender, "give", today()) >= 1:
        return "You've already sent money to a teammate today. Teammates can send money once a day during the BAN match."
    await db.ban_daily_add(guild_id, sender, "give", today())
    return None


def standings(team_money: dict[str, int], g: int) -> str:
    return "\n".join(f"**{NAMES[t]}**: {fmt(v, g)}" for t, v in team_money.items())


async def check_guild(bot, guild: discord.Guild):
    db, g = bot.db, guild.id
    st = await db.ban_get(g)
    if not st or not st["active"]:
        return
    members = await db.ban_members(g)
    leaders = {m["team"]: uid for uid, m in members.items() if m["role"] == "leader" and m["team"] in TEAMS}
    winner, reason = None, None
    for team in TEAMS:
        uid = leaders.get(team)
        if uid and st["item"] in await db.items_owned(g, uid):
            winner, reason = team, f"{guild.get_member(uid).display_name if guild.get_member(uid) else uid} got the {st['item']}"
            break
    if winner is None and time.time() >= st["end"]:
        money = {}
        for team in TEAMS:
            uid = leaders.get(team)
            money[team] = sum(await db.accounts(g, uid)) if uid else 0
        best = max(money.values())
        leading = [t for t in TEAMS if money[t] == best]
        if len(leading) == 1 and best > 0:
            winner, reason = leading[0], "the most money at the deadline"
        else:
            await db.ban_set(g, active=0, winner="draw")
            await _announce(bot, guild, st, f"⏱️ The BAN match ended in a draw.\n{standings(money, g)}")
            return
    if winner is None:
        return
    await _finish(bot, guild, st, winner, reason)


async def _finish(bot, guild, st, winner: str, reason: str):
    db, g = bot.db, guild.id
    members = await db.ban_members(g)
    winners = [uid for uid, m in members.items() if m["team"] == winner]
    share = st["prize"] // len(winners) if winners and st["prize"] else 0
    for uid in winners:
        if share:
            await db.adjust(g, uid, share, "cash")
    await db.ban_set(g, active=0, winner=winner)
    text = (f"🏆 **{NAMES[winner]}** won the BAN match: {reason}.\n"
            + (f"Each of the {len(winners)} members gets {fmt(share, g)}." if share else "No prize was set."))
    await _announce(bot, guild, st, text)


async def _announce(bot, guild, st, text: str):
    channel = guild.get_channel(st.get("channel_id") or 0)
    if channel is not None:
        try:
            await channel.send(embed=discord.Embed(title="⚔️ BAN match", description=text,
                                                   color=discord.Color.gold()))
        except discord.HTTPException:
            logging.warning("Couldn't post the BAN match update in %s", guild.id)


async def watch(bot):
    """Checks every minute whether a team has won."""
    while True:
        await asyncio.sleep(60)
        for guild in bot.guilds:
            try:
                await check_guild(bot, guild)
            except Exception:
                logging.exception("BAN match check failed in %s", guild.id)
