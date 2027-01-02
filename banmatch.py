"""The BAN match: a week-long event for everyone who signs up. Two teams of up to 7 (Tipa and Azura) and the Outlaws.

Players' own money is put aside when the match starts and comes back when it ends, so the match money is separate.
It is won by the first leader to own the target item, by the Protoporos nightmare (see check_guild), or by the leader
with the most money at the deadline. The buttons and games are in banviews.py, the commands in cogs/banmatch.py."""
import asyncio
import logging
import time
from collections import defaultdict

import discord
from discord.ext import commands

import activegames
from config import INCOME_COMMANDS, SHOP_ITEMS, fmt

TEAM_SIZE = 7
DAY = 86400
TEAMS = ("A", "B")
OUTLAWS = "O"
REFEREE, DISQUALIFIED = "R", "X"            # not teams: referees who don't play, and disqualified players are out for good
SIDES = (*TEAMS, OUTLAWS)
NAMES = {"A": "Team Tipa", "B": "Team Azura", "O": "The Outlaws", "R": "Referees", "X": "Disqualified"}
SIGNUP_SECONDS = 24 * 3600   # how long sign-ups stay open
PICK_SECONDS = 5 * 60       # how long each of the richest players has to choose a team
VOTE_SECONDS = 12 * 3600    # how long a team has to vote for a new leader when theirs is out
LEADER_FINE = 20            # percent of its money a team loses when its leader is eliminated
ROB_SAFE_SECONDS = 10 * 60  # no robbing someone this long after one of their games is paid out
SETTLE_SECONDS = 4 * 60     # after the last pick, games have to be finished for this long before money is put aside
SETTLE_LIMIT = 15 * 60      # but one game that never ends can't hold the match up longer than this
MAX_ROBBERS = 2             # how many robbers a leader can pick
NIGHTMARE_SHARE = 0.80      # the second team needs this share of the richest team's money
# Commands that gamble. During the match only Russian roulette against other players is allowed.
GAMBLE_ROOTS = {
    "coinflip", "slot", "slots", "blackjack", "higher", "russian", "roulette", "dice", "poker", "sic", "three",
    "baccarat", "keno", "limbo", "wheel", "plinko", "guess", "high", "red", "mines", "crash", "scratch", "war",
    "duel", "rock", "carduel", "diceduel", "oddeven", "nim", "closest", "quickdraw", "race", "gauntlet", "rr",
    "sevens",
}
# Ways to turn things you owned before the match into match money, or to pass money around outside the rules
CLOSED_COMMANDS = {"gift", "opengift", "trade", "market sell", "market buy", "pet sell", "pet sellspares", "placebounty",
                   "cancelbounty"}
DEAD_BLOCKED = INCOME_COMMANDS | {"all", "train", "give", "rob"}

LOCKS: dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)      # one change to a server's match at a time
BUSY: set[tuple[int, int]] = set()                              # (guild, user) in a BAN match game right now
PAID_AT: dict[tuple[int, int], float] = {}                      # (guild, user) -> when their last game was paid out


class BanMatchBlocked(commands.CheckFailure):
    """A command that the BAN match doesn't allow for this player."""


# ---------------------------------------------------------------- state

async def running(db, guild_id: int) -> dict | None:
    """The match, once play has begun (not during sign-ups or while teams are being picked)."""
    st = await db.ban_get(guild_id)
    return st if st and st["active"] and st.get("phase", "main") not in ("signup", "draft") else None


def day_no(st: dict, now: float | None = None) -> int:
    """Day 1 is the first 24 hours of the match."""
    return int(((now or time.time()) - st["start"]) // DAY) + 1


def alive(members: dict, team: str) -> list[int]:
    return [uid for uid, m in members.items() if m["team"] == team and not m["dead"]]


def acting_leader(members: dict, team: str) -> int | None:
    """The living leader, or the living co-leader if the leader is out."""
    living = alive(members, team)
    for role in ("leader", "coleader"):
        for uid in living:
            if members[uid]["role"] == role:
                return uid
    return None


def outlaws_defeated(st: dict, members: dict) -> bool:
    """The Outlaws lose when their leader and co-leader are both dead, or when nobody is left."""
    everyone = [uid for uid, m in members.items() if m["team"] == OUTLAWS]
    if not everyone:
        return day_no(st) >= 3 or bool(st.get("elected"))       # nobody was left over for a third team, or all are disqualified
    if not alive(members, OUTLAWS):
        return True
    return bool(st.get("elected")) and acting_leader(members, OUTLAWS) is None


def side_name(members: dict, user_id: int) -> str:
    return NAMES[members[user_id]["team"]] if user_id in members else "not playing"


def item_name(st: dict) -> str:
    """The win item with its emoji. For a shop role the name was saved when the match started."""
    if st.get("item") in SHOP_ITEMS:
        return f"{SHOP_ITEMS[st['item']][1]} {SHOP_ITEMS[st['item']][0]}"
    return st.get("item_name") or "the target item"


async def owns(db, guild, user_id: int, item: str) -> bool:
    """item is a shop item's id, or 'role:<id>' for a role the shop sells."""
    if not item.startswith("role:"):
        return item in await db.items_owned(guild.id, user_id)
    member = guild.get_member(user_id)
    return member is not None and any(role.id == int(item[5:]) for role in member.roles)


def who(guild, user_id: int | None) -> str:
    if user_id is None:
        return "nobody"
    member = guild.get_member(user_id)
    return member.display_name if member else str(user_id)


async def leader_money(db, guild_id: int, members: dict) -> dict[str, int]:
    """What each side's leader has. A stake in a game that is still being played counts as theirs."""
    out, games = {}, await db.ban_games_open(guild_id)
    for team in SIDES:
        uid = acting_leader(members, team)
        out[team] = sum(await db.accounts(guild_id, uid)) + sum(x["stakes"].get(uid, 0) for x in games) if uid else 0
    return out


def clear_busy(guild_id: int):
    BUSY.difference_update([key for key in BUSY if key[0] == guild_id])


async def sync_busy(db, guild_id: int):
    """Only the players of games that are still open stay marked as in a game."""
    games = await db.ban_games_open(guild_id)
    clear_busy(guild_id)
    BUSY.update((guild_id, uid) for game in games for uid in game["stakes"])


def in_game(guild_id: int, members) -> bool:
    """Is any of these players in one of the bot's own games, with a stake taken that isn't paid out yet?"""
    return any(not getattr(view, "is_lobby", False) and not getattr(view, "no_stake", False)
               for uid in members for view in activegames.ACTIVE.get((guild_id, uid), []))


# ---------------------------------------------------------------- what players may do

CLOSING = ("The BAN match is about to start, so games are closed for a few minutes. Your own money is put aside once every "
           "game is finished.")


JOINING = "You're about to join the Outlaws, so games are closed for you until you're in."


def takes_stakes(bot, qualified: str) -> bool:
    return (is_gamble(qualified) or qualified in pvp_names(bot) or qualified in CLOSED_COMMANDS
            or qualified.split()[0] in CLOSED_COMMANDS)


async def closing(db, guild_id: int, user_id: int) -> bool:
    """Between the last pick and the start, future players can't open games: a stake taken from their own money would
    otherwise be paid out as match money."""
    st = await db.ban_get(guild_id)
    return bool(st and st["active"] and st.get("phase") == "draft" and st.get("closing")
                and user_id in (*st["order"], *st["rest"]))


def pvp_names(bot) -> set[str]:
    """Every PvP command (player against player): duels, card and dice duels, nim, gauntlet, pet duels and so on."""
    return {c.qualified_name for c in bot.walk_commands()
            if (c.cog is not None and c.cog.qualified_name in ("PvP", "PvPGames")) or c.qualified_name == "pet duel"}


def is_gamble(qualified: str) -> bool:
    return qualified.split()[0] in GAMBLE_ROOTS


def is_referee(members: dict, member) -> bool:
    """Referees, who may also be playing, and admins who aren't playing."""
    mine = members.get(member.id)
    if mine is not None:
        return mine["ref"] and mine["team"] != DISQUALIFIED
    return member.guild_permissions.administrator


def takes_sides(members: dict, referee_id: int, player_ids) -> str | None:
    """A referee who plays can't decide a game that they or their own side are in. Returns why, or None."""
    team = members.get(referee_id, {}).get("team")
    if team in SIDES and any(members.get(uid, {}).get("team") == team for uid in player_ids):
        return f"Your own side, {NAMES[team]}, is in this game. Another referee has to decide it."
    return None


def unplaced(st: dict, members: dict) -> list[int]:
    """Who still has to pick a team, in order."""
    return [uid for uid in st["order"] if members.get(uid, {}).get("team", REFEREE) == REFEREE]


NO_GAMBLING = ("You can't gamble with commands during the BAN match. Only Russian roulette against other players, and "
               "matches with `protoporpos match`.")


async def gate(bot, ctx) -> str | None:
    """Returns why a command can't be used right now, or None if it can."""
    if ctx.guild is None or ctx.command is None:
        return None
    db, g, uid = bot.db, ctx.guild.id, ctx.author.id
    st = await running(db, g)
    if st is None:
        qual = ctx.command.qualified_name
        return CLOSING if takes_stakes(bot, qual) and await closing(db, g, uid) else None
    member = (await db.ban_members(g)).get(uid)
    if member is None or member["team"] == REFEREE:
        return JOINING if str(uid) in st.get("joining", {}) and takes_stakes(bot, ctx.command.qualified_name) else None
    qual = ctx.command.qualified_name
    root = qual.split()[0]
    pvp = qual in pvp_names(bot)
    if (member["dead"] or member["team"] == DISQUALIFIED) and (pvp or is_gamble(qual) or root in DEAD_BLOCKED):
        return "💀 You're out of the BAN match."
    if qual == "rob" and not member["robber"]:
        return "Only the robbers picked by your leader can rob during the BAN match."
    if root in CLOSED_COMMANDS or qual in CLOSED_COMMANDS:
        return f"`{qual}` is closed for players during the BAN match."
    if pvp and not (st.get("pvp") or st.get("proto")):      # the nightmare is played with them
        return NO_GAMBLING
    if is_gamble(qual) and not pvp and qual != "russian roulette":
        return NO_GAMBLING
    return wrong_channel(st, ctx.channel.id) if pvp or is_gamble(qual) else None


def wrong_channel(st: dict, channel_id: int) -> str | None:
    """Games can be played anywhere except in the channel with the sign-ups and announcements."""
    if channel_id == st["channel_id"]:
        return f"<#{channel_id}> is only for BAN match announcements. Play in any other channel."
    return None


async def locked(db, guild_id: int, user_id: int) -> bool:
    """Is this person playing in a running match, with their own money put aside?"""
    if await running(db, guild_id) is None:
        return False
    member = (await db.ban_members(guild_id)).get(user_id)
    return member is not None and member["team"] != REFEREE


async def join_reason(db, guild_id: int, user_id: int, pvp: bool = False, host: int | None = None) -> str | None:
    """Joining someone else's game with a button follows the same rule as starting one. host is whose game it is."""
    st = await running(db, guild_id)
    if st is None:
        return CLOSING if await closing(db, guild_id, user_id) else None
    members = await db.ban_members(guild_id)
    member, other = members.get(user_id), members.get(host)
    playing = member is not None and member["team"] != REFEREE
    if host is not None and playing != (other is not None and other["team"] != REFEREE):
        return "BAN match players and people outside the match can't play each other."      # match money would become real
    if not playing:
        return JOINING if str(user_id) in st.get("joining", {}) else None
    if member["dead"] or member["team"] == DISQUALIFIED:
        return "💀 You're out of the BAN match."
    if other is not None and host != user_id and other["team"] == member["team"]:
        return "You can only play against other sides during the BAN match."       # losing on purpose would pass money on
    return None if pvp and (st.get("pvp") or st.get("proto")) else NO_GAMBLING


async def transfer_allowed(db, guild_id: int, sender: int, receiver: int) -> tuple[str | None, bool]:
    """(why this payment isn't allowed or None, whether it is a BAN match payment). Players can only pay their own team,
    once a day. Call transfer_done when a match payment went through."""
    st = await running(db, guild_id)
    if st is None:
        return None, False
    members = await db.ban_members(guild_id)
    a, b = members.get(sender), members.get(receiver)
    playing = [m for m in (a, b) if m is not None and m["team"] != REFEREE]
    if not playing:
        return None, False
    if len(playing) < 2:
        return "Only BAN match players on the same team can send each other money.", True
    if a["team"] != b["team"] or a["team"] not in SIDES:
        return "You can only send money to your own team during the BAN match.", True
    if a["dead"] or b["dead"]:
        return "💀 Players who are out of the BAN match can't send or get money.", True
    if await db.ban_daily_get(guild_id, sender, "give", str(day_no(st))) >= 1:
        return "You've already sent money today. During the BAN match you can do that once a day.", True
    return None, True


async def transfer_done(db, guild_id: int, sender: int):
    st = await running(db, guild_id)
    if st:
        await db.ban_daily_add(guild_id, sender, "give", str(day_no(st)))


async def rob_reason(db, guild_id: int, robber: int, target: int) -> str | None:
    """Why this robbery isn't allowed. The gate has already checked that the robber was picked by their leader."""
    if await running(db, guild_id) is None:
        return None
    members = await db.ban_members(guild_id)
    a, b = members.get(robber), members.get(target)
    a_in, b_in = (m is not None and m["team"] != REFEREE for m in (a, b))
    if not a_in and not b_in:
        return None
    if a_in != b_in:
        return "BAN match players and people outside the match can't rob each other."
    if b["dead"] or b["team"] == DISQUALIFIED:
        return "💀 That player is out of the BAN match."
    if a["team"] == b["team"]:
        return "You can't rob your own team during the BAN match."
    if (guild_id, target) in BUSY:
        return "They're in a BAN match game. Nobody can be robbed while a game is played or paid."
    if time.time() - PAID_AT.get((guild_id, target), 0) < ROB_SAFE_SECONDS:
        return f"They've just been in a game. Players can't be robbed for {ROB_SAFE_SECONDS // 60} minutes after one is paid."
    return None


# ---------------------------------------------------------------- start: people sign up, then teams are picked, richest first

async def start(bot, guild: discord.Guild, host_id: int, days: int, item: str, channel_id: int, prize: int,
                team_start: int, min_bet: int, daily_matches: int, item_label: str | None = None) -> str | None:
    """Open sign-ups. Only people who sign up, or who an admin adds, play. Returns a problem, or None."""
    db, g = bot.db, guild.id
    async with LOCKS[g]:
        if (await db.ban_get(g) or {}).get("active"):
            return "A BAN match is already running. `banmatch stop` ends it."
        old = await db.ban_get(g) or {}
        await db.ban_reset(g)
        await db.ban_set(g, active=1, phase="signup", start=None, end=None, item=item, channel_id=channel_id, prize=prize,
                         team_start=team_start, winner=None, item_name=item_label, days=days, min_bet=min_bet, daily_matches=daily_matches,
                         pvp=False, host=host_id, role_id=old.get("role_id"), ref_log=old.get("ref_log"), signed=[], order=[], rest=[],
                         signup_until=time.time() + SIGNUP_SECONDS, signup_length=SIGNUP_SECONDS)
    return None


async def sign_up(db, guild_id: int, user_id: int, on: bool) -> str | None:
    """Someone signs up, or takes their name off again. Returns a problem, or None."""
    async with LOCKS[guild_id]:
        st, members = await db.ban_get(guild_id), await db.ban_members(guild_id)
        if not st or not st["active"] or st.get("phase") != "signup":
            return "Sign-ups are closed."
        if on and user_id == st["host"]:
            return "You're running this match, so you can't play in it."
        if on == (user_id in st["signed"]):
            return "You've already signed up." if on else "You haven't signed up."
        await _sign_locked(db, guild_id, st, members, user_id, on)
    return None


async def join_outlaws(db, guild_id: int, user_id: int) -> str:
    """Anyone who isn't playing can join the Outlaws at any point, until the Outlaws are defeated. Returns what to tell them."""
    st = await db.ban_get(guild_id)
    if not st or not st["active"]:
        return "No BAN match is running."
    if st.get("phase") == "signup":
        return await sign_up(db, guild_id, user_id, True) or "You're signed up to play."
    async with LOCKS[guild_id]:
        st, members = await db.ban_get(guild_id), await db.ban_members(guild_id)
        if not st["active"]:
            return "No BAN match is running."
        if user_id == st["host"]:
            return "You're running this match, so you can't play in it."
        mine, now = members.get(user_id), time.time()
        if mine is not None and mine["team"] != REFEREE:
            return "💀 You're out of this match, so you can't join again." if mine["dead"] else "You're already playing."
        if st.get("phase") == "draft":
            if user_id in (*st["order"], *st["rest"]):
                return "You've already signed up."
            await db.ban_set(guild_id, rest=[*st["rest"], user_id], **({"quiet": now} if st.get("closing") else {}))
            return "You're in. You'll start as an Outlaw when the match begins."
        if st.get("proto") or st.get("outlaws_out") or outlaws_defeated(st, members):
            return "The Outlaws have already been defeated, so nobody can join them any more."
        joining = st.get("joining", {})
        if str(user_id) in joining:
            return JOINING
        await db.ban_set(guild_id, joining={**joining, str(user_id): now})
    return (f"You'll join the Outlaws in about {SETTLE_SECONDS // 60} minutes. Finish any open game first: you can't gamble until "
            "you're in. Your own money is then put aside until the match ends, and you start with nothing.")


async def _let_in(bot, guild, st: dict, members: dict) -> list[str]:
    """Bring in the new Outlaws who have had no open game for SETTLE_SECONDS. The lock must be held."""
    db, g, now = bot.db, guild.id, time.time()
    joining, lines = dict(st.get("joining", {})), []
    if not joining:
        return lines
    for key, since in list(joining.items()):
        uid = int(key)
        if members.get(uid, {}).get("team", REFEREE) != REFEREE or guild.get_member(uid) is None:
            joining.pop(key)                    # an admin added them meanwhile, or they left the server
        elif any(not getattr(view, "no_stake", False) for view in activegames.ACTIVE.get((g, uid), [])):
            joining[key] = now
        elif now - since >= SETTLE_SECONDS:
            joining.pop(key)
            await db.ban_join(g, uid, OUTLAWS)
            if await owns(db, guild, uid, st["item"]):
                st["owners"] = [*st.get("owners", []), uid]
            lines.append(f"🏴 **{who(guild, uid)}** joined {NAMES[OUTLAWS]}.")
    await db.ban_set(g, joining=joining, owners=st.get("owners", []))
    return lines


async def _sign_locked(db, guild_id: int, st: dict, members: dict, user_id: int, on: bool, team: str | None = None):
    signed = [uid for uid in st["signed"] if uid != user_id] + ([user_id] if on else [])
    await db.ban_set(guild_id, signed=signed)
    if user_id in members and members[user_id]["team"] != REFEREE:
        await db.ban_remove(guild_id, user_id)      # the side an admin had put them on
    if on and team:
        await db.ban_member_set(guild_id, user_id, team=team, role="")


async def close_signups(bot, guild) -> str | None:
    """Start team picking with the people who signed up. Those an admin has put on a side already stay there, and the richest
    of the others (by bank) pick the places that are left. Returns a problem, or None."""
    db, g = bot.db, guild.id
    async with LOCKS[g]:
        st, members = await db.ban_get(g), await db.ban_members(g)
        if not st or not st["active"] or st.get("phase") != "signup":
            return "Sign-ups aren't open."
        signed = [uid for uid in st["signed"] if (m := guild.get_member(uid)) and not m.bot]
        rank = {uid: i for i, uid in enumerate(await db.ban_rank(g))}
        ranked = sorted(signed, key=lambda uid: rank.get(uid, len(rank)))
        placed = [uid for uid in ranked if uid in members and members[uid]["team"] in TEAMS]
        free = [uid for uid in ranked if members.get(uid, {}).get("team", REFEREE) == REFEREE]
        order = placed + free[:max(0, TEAM_SIZE * 2 - len(placed))]
        if len(order) < 2:
            return "At least 2 people have to sign up for the teams."
        await db.ban_set(g, phase="draft", order=order, rest=[uid for uid in ranked if uid not in order],
                         deadline=time.time() + PICK_SECONDS)
    return None


def signup_text(guild, st: dict, members: dict) -> str:
    signed = st["signed"]
    names = ", ".join(who(guild, uid) + (f" ({NAMES[members[uid]['team']]})" if members.get(uid, {}).get("team") in SIDES else "") for uid in signed[:50])
    return (f"Only people who sign up play. Get **{item_name(st)}** first to win"
            + (f" the prize of **{fmt(st['prize'], guild.id)}**" if st["prize"] else "") + ".\n\n"
            f"• It lasts **{st['days']} days**. During it, your own money is **put aside** and you play with match money. "
            "You get your own money back when it ends.\n"
            f"• The {TEAM_SIZE * 2} richest who sign up pick {NAMES['A']} or {NAMES['B']}. The others play as {NAMES[OUTLAWS]}, who can't win. Anyone can still join the Outlaws later.\n"
            f"• {NAMES['A']} and {NAMES['B']} each have to play **at least {st['daily_matches']} game"
            f"{'s' if st['daily_matches'] != 1 else ''} a day**. The Outlaws' leader has to play **at least 1 every 2 days**.\n\n"
            + (f"⏳ Sign-ups close <t:{int(st['signup_until'])}:R>.\n\n" if st.get("phase") == "signup" and st.get("signup_until") else "") +
            f"**Signed up ({len(signed)}):** {names or 'nobody yet'}" + (f" and {len(signed) - 50} more" if signed[50:] else ""))


def team_cap(st: dict) -> int:
    """With fewer than 14 players on the teams, each team gets half of them, so no team can end up empty."""
    return min(TEAM_SIZE, -(-len(st["order"]) // 2))


def draft_text(guild, st: dict, members: dict) -> str:
    lines = []
    for team in TEAMS:
        names = ", ".join(who(guild, uid) for uid, m in members.items() if m["team"] == team) or "nobody yet"
        lines.append(f"**{NAMES[team]}** ({len([1 for m in members.values() if m['team'] == team])}/{team_cap(st)}): {names}")
    waiting = unplaced(st, members)
    if waiting:
        lines.append(f"\n**Now picking:** <@{waiting[0]}>, until <t:{int(st['deadline'])}:R>")
        if waiting[1:]:
            lines.append("**Next:** " + ", ".join(who(guild, uid) for uid in waiting[1:]))
    else:
        lines.append("\n**Everyone has picked.** Games are closed now. The match starts in a few minutes, once every open game "
                     "is finished.")
    lines.append(f"\nThe richest who signed up pick in order, richest first. The others who signed up join {NAMES[OUTLAWS]}. "
                 "If a player is too slow, they're put on the smaller team.")
    return "\n".join(lines)


async def pick(bot, guild, user_id: int | None, team: str | None) -> str | None:
    """A player picks a team. user_id None places whoever's turn it is on the smaller team. Returns a problem, or None."""
    db, g = bot.db, guild.id
    async with LOCKS[g]:
        st = await db.ban_get(g)
        if not st or not st["active"] or st.get("phase") != "draft":
            return "Team picking is over."
        members = await db.ban_members(g)
        waiting = unplaced(st, members)
        if user_id is not None and (not waiting or waiting[0] != user_id):
            return "It's not your turn to pick." if user_id in waiting else "You're not one of the players picking a team."
        sizes = {t: sum(1 for m in members.values() if m["team"] == t) for t in TEAMS}
        if team is None:
            team = min(TEAMS, key=sizes.get)
        if waiting and sizes[team] >= team_cap(st):
            return f"{NAMES[team]} is full."
        if waiting:
            await db.ban_member_set(g, waiting[0], team=team)
        if len(waiting) > 1:
            await db.ban_set(g, deadline=time.time() + PICK_SECONDS)
            return None
        await _try_begin(bot, guild)
    return None


async def _try_begin(bot, guild) -> bool:
    """Everyone has picked. Begin once nobody has been in a game for SETTLE_SECONDS. The lock must be held."""
    db, g, now = bot.db, guild.id, time.time()
    st = await db.ban_get(g)
    opened, quiet = st.get("closing") or now, st.get("quiet") or now
    if any(not getattr(view, "no_stake", False) for uid in (*st["order"], *st["rest"])
           for view in activegames.ACTIVE.get((g, uid), [])):
        quiet = now
    await db.ban_set(g, closing=opened, quiet=quiet)
    if now - quiet < SETTLE_SECONDS and now - opened < SETTLE_LIMIT:
        return False
    await _begin(bot, guild)
    return True


async def _begin(bot, guild):
    """Everyone has a team: put the players' own money aside, hand out the team money and start the clock."""
    db, g = bot.db, guild.id
    st = await db.ban_get(g)
    for uid in st["rest"]:
        await db.ban_member_set(g, uid, team=OUTLAWS)
    members = await db.ban_members(g)
    for team, other in (TEAMS, TEAMS[::-1]):
        spare = [uid for uid in st["order"] if uid in alive(members, other)]
        if not alive(members, team) and len(spare) > 1:     # everyone on it was removed or left: the last picker switches
            await db.ban_member_set(g, spare[-1], team=team, role="")
            members[spare[-1]].update(team=team, role="")
    funds = {uid: 0 for uid, m in members.items() if m["team"] in SIDES}
    owners = [uid for uid in funds if await owns(db, guild, uid, st["item"])]   # it has to be won during the match
    for team in TEAMS:
        ids = alive(members, team)
        for uid in ids:
            funds[uid] = st["team_start"] // len(ids)
        if ids and acting_leader(members, team) is None:    # the richest leads until an admin picks someone
            await db.ban_member_set(g, min(ids, key=lambda uid: (uid in owners, st["order"].index(uid))), role="leader")
    now = time.time()
    await db.ban_begin(g, funds, phase="main", start=now, end=now + st["days"] * DAY, reported=1, owners=owners)
    for uid, m in members.items():
        if m["team"] in TEAMS:
            await give_role(guild, st, uid, True)
    st, members = await db.ban_get(g), await db.ban_members(g)
    lines = [f"**{NAMES[t]}**: {', '.join(who(guild, uid) for uid in alive(members, t)) or 'nobody'}\n"
             f"Leader: {who(guild, acting_leader(members, t))}" for t in TEAMS]
    lines.append(f"**{NAMES[OUTLAWS]}**: {len(alive(members, OUTLAWS))} players")
    share = {t: st["team_start"] // max(1, len(alive(members, t))) for t in TEAMS}
    await announce(bot, guild, st, "The match has begun!\n\n" + "\n".join(lines) + "\n\n"
                   f"Get **{item_name(st)}** to win. Ends <t:{int(st['end'])}:R>.\n"
                   f"{NAMES['A']} players start with {fmt(share['A'], g)} each, {NAMES['B']} with {fmt(share['B'], g)}, and the "
                   "Outlaws with nothing. Your own money is put aside and comes back when the match ends.\n"
                   f"Type `{db.prefix(g)}protoporpos` for the commands you can use. Not playing yet? Join the Outlaws any time "
                   f"with `{db.prefix(g)}protoporpos join`.")


async def give_role(guild, st: dict, user_id: int, on: bool):
    """The BAN role pays its daily income through collect. Only the two teams get it."""
    role = guild.get_role(st.get("role_id") or 0)
    member = guild.get_member(user_id)
    if role is None or member is None:
        return
    try:
        await (member.add_roles if on else member.remove_roles)(role, reason="BAN match")
    except discord.HTTPException:
        logging.warning("Couldn't %s the BAN role for %s", "give" if on else "remove", user_id)


async def set_leader(bot, guild: discord.Guild, user_id: int, role: str) -> str:
    """role: 'leader' or 'coleader'. Each side has one of each."""
    db, g = bot.db, guild.id
    async with LOCKS[g]:
        st, members = await db.ban_get(g), await db.ban_members(g)
        m = members.get(user_id)
        if not st or not st["active"] or m is None or m["team"] not in SIDES:
            return "That member isn't on a team in the BAN match."
        if m["dead"]:
            return "That player is out of the match."
        if m["team"] in TEAMS and await owns(db, guild, user_id, st["item"]):
            return (f"{who(guild, user_id)} already owns the item that wins the match, so they can't lead. "
                    "Pick someone else.")
        for uid, other in members.items():
            if other["team"] == m["team"] and other["role"] == role and uid != user_id:
                await db.ban_member_set(g, uid, role="")
        await db.ban_member_set(g, user_id, role=role)
        if role == "leader" and st.get("elections", {}).pop(m["team"], None):      # an admin decided it
            await db.ban_set(g, elections=st["elections"])
        if m["team"] == OUTLAWS and role == "leader":
            await db.ban_set(g, elected=True)
    return f"{who(guild, user_id)} is now the {'co-leader' if role == 'coleader' else 'leader'} of {NAMES[m['team']]}."


async def toggle_robber(db, guild, user_id: int, by_leader: int | None = None) -> str:
    """Allow or stop a robber. A leader can only pick from their own side, and at most MAX_ROBBERS."""
    g = guild.id
    async with LOCKS[g]:
        members = await db.ban_members(g)
        m = members.get(user_id)
        if m is None or m["team"] not in SIDES or m["dead"]:
            return "That member isn't playing in the BAN match."
        if by_leader is not None:
            if acting_leader(members, members.get(by_leader, {}).get("team", "")) != by_leader:
                return "Only your side's leader can pick robbers."
            if m["team"] != members[by_leader]["team"]:
                return "You can only pick robbers from your own side."
            if not m["robber"] and sum(1 for uid in alive(members, m["team"]) if members[uid]["robber"]) >= MAX_ROBBERS:
                return f"You already have {MAX_ROBBERS} robbers. Use the command on one of them to remove them first."
        await db.ban_member_set(g, user_id, robber=int(not m["robber"]))
    return f"{who(guild, user_id)} {'can no longer rob' if m['robber'] else 'can now rob'} during the BAN match."


# ---------------------------------------------------------------- games

async def settle(bot, guild, game_id: int, winners: list[int], payouts: dict[int, int]) -> str | None:
    """Pay a game and work out who is eliminated. Returns the lines to show, or None if it was settled already."""
    db, g = bot.db, guild.id
    async with LOCKS[g]:
        game = await db.ban_game(g, game_id)
        if game is None or not await db.ban_game_close(g, game_id, payouts):
            return None
        st, members = await db.ban_get(g), await db.ban_members(g)
        today = str(day_no(st))
        for uid in game["stakes"]:
            PAID_AT[(g, uid)] = time.time()
            await db.ban_daily_add(g, uid, "gamble", today)
        for team in {members[uid]["team"] for uid in game["stakes"] if uid in members}:
            await db.ban_daily_add(g, 0, f"match_{team}", today)
        died = []
        for uid in game["stakes"]:
            m = members.get(uid)
            if uid in winners or m is None or m["dead"]:
                continue
            if game["life"] or m["team"] == OUTLAWS:        # an Outlaw staked everything, whatever they earned meanwhile
                died.append(uid)
        await db.ban_game_died(game_id, died)
        lines = []
        for uid in died:
            m = (await db.ban_members(g))[uid]
            lines += await _eliminate(bot, guild, uid)
            if m["role"] == "leader" and m["team"] in TEAMS:
                lines += await _fine_team(db, g, m["team"], game_id)
    return "\n".join(lines)


async def _eliminate(bot, guild, user_id: int) -> list[str]:
    """The player is out. Their leftover money goes to whoever leads their team, and a dead team leader is replaced."""
    db, g = bot.db, guild.id
    await db.ban_member_set(g, user_id, dead=1, robber=0)
    members = await db.ban_members(g)
    team = members[user_id]["team"]
    lines = [f"💀 **{who(guild, user_id)}** ({NAMES[team]}) is eliminated."]
    return lines + await _succession(bot, guild, members, user_id, team, pass_money=True)


async def _fine_team(db, g: int, team: str, game_id: int) -> list[str]:
    """Losing the leader costs every player left on the team a share of their money. Saved, so undoing the game returns it."""
    lost = await db.ban_fine(g, alive(await db.ban_members(g), team), LEADER_FINE)
    if not lost:
        return []
    st = await db.ban_get(g)
    fines, elections = st.get("fines", {}), st.get("elections", {})
    saved = fines.setdefault(str(game_id), {})
    for uid, amount in lost.items():
        saved[str(uid)] = saved.get(str(uid), 0) + amount
    if team in elections:
        elections[team]["held"] = elections[team]["held"] * (100 - LEADER_FINE) // 100
    await db.ban_set(g, fines=fines, elections=elections)
    return [f"💸 {NAMES[team]} lost its leader, so it loses {LEADER_FINE}% of its money: {fmt(sum(lost.values()), g)}."]


async def _succession(bot, guild, members: dict, user_id: int, team: str, pass_money: bool) -> list[str]:
    db, g, lines = bot.db, guild.id, []
    proto = (await db.ban_get(g)).get("proto")
    if proto and user_id in proto["players"].get(team, []):
        proto["players"].pop(team)
        await db.ban_set(g, proto=proto)
        lines.append(f"{NAMES[team]} has to pick its Protoporos players again.")
    if team in TEAMS and not any(members[uid]["role"] == "leader" for uid in alive(members, team)):
        heir = acting_leader(members, team)
        if heir is None:
            ids = alive(members, team)
            money = {uid: sum(await db.accounts(g, uid)) for uid in ids}
            owners = (await db.ban_get(g)).get("owners", [])
            heir = max(ids, key=lambda uid: (uid not in owners, money[uid])) if ids else None
        if heir is not None:
            was = members[heir]["role"]
            await db.ban_member_set(g, heir, role="leader")
            members[heir]["role"] = "leader"
            elections = (await db.ban_get(g)).get("elections", {})
            if len(alive(members, team)) > 1:
                until = time.time() + VOTE_SECONDS
                elections[team] = {"until": until, "votes": {}, "standin": heir, "was": was, "held": 0}
                lines.append(f"👑 **{who(guild, heir)}** leads {NAMES[team]} for now. {NAMES[team]}, vote for your new leader with "
                             f"`{db.prefix(g)}protoporpos vote @player`. The vote ends <t:{int(until)}:R>, or when everyone has voted.")
            else:
                elections.pop(team, None)
                lines.append(f"👑 **{who(guild, heir)}** now leads {NAMES[team]}.")
            await db.ban_set(g, elections=elections)
    heir = acting_leader(members, team)
    if pass_money and heir is not None:
        moved = await db.ban_move_all(g, user_id, heir)
        if moved:
            lines.append(f"Their remaining {fmt(moved, g)} goes to **{who(guild, heir)}**.")
            elections = (await db.ban_get(g)).get("elections", {})
            if elections.get(team, {}).get("standin") == heir:      # whoever wins the vote gets it from them
                elections[team]["held"] += moved
                await db.ban_set(g, elections=elections)
    return lines


async def _count_votes(db, guild, team: str, members: dict) -> str:
    """End a team's vote. The most votes leads. A tie, or no votes at all, keeps whoever stood in, then the richer player."""
    g = guild.id
    st = await db.ban_get(g)
    vote_ = st["elections"].pop(team)
    await db.ban_set(g, elections=st["elections"])
    living, standin = alive(members, team), vote_["standin"]
    votes = [c for v, c in vote_["votes"].items() if int(v) in living]
    money = {uid: sum(await db.accounts(g, uid)) for uid in living}
    chosen = max(living, key=lambda uid: (votes.count(uid), uid == standin, money[uid]))
    if chosen == standin:
        return f"👑 **{who(guild, chosen)}** stays the leader of {NAMES[team]}."
    await db.ban_member_set(g, standin, role=vote_["was"] if members[chosen]["role"] != vote_["was"] else "")
    await db.ban_member_set(g, chosen, role="leader")
    moved = await db.ban_move_all(g, standin, chosen, limit=vote_["held"])
    return (f"👑 {NAMES[team]} voted: **{who(guild, chosen)}** is the new leader."
            + (f" The old leader's {fmt(moved, g)} goes to them." if moved else ""))


async def _team_vote(db, guild, st: dict, members: dict, voter: int, choice: int) -> str:
    """A living player of Tipa or Azura votes for a new leader. The lock must be held."""
    g, team = guild.id, members[voter]["team"]
    elections = st.get("elections", {})
    if team not in elections:
        return f"{NAMES[team]} isn't voting. A vote starts when your leader is out of the match."
    living = alive(members, team)
    if choice not in living:
        return "Pick a living player on your own team."
    if choice in st.get("owners", []):
        return "They already had the item that wins the match, so they can't win it as leader. Pick someone else."
    elections[team]["votes"][str(voter)] = choice
    await db.ban_set(g, elections=elections)
    text = f"You voted for **{who(guild, choice)}**."
    if all(str(uid) in elections[team]["votes"] for uid in living):
        return text + "\n" + await _count_votes(db, guild, team, members)
    return text + f" {len([u for u in living if str(u) in elections[team]['votes']])} of {len(living)} have voted. You can change your vote."


async def void_game(bot, guild, game_id: int) -> bool:
    """Call off a game that hasn't finished: every stake goes back."""
    return await bot.db.ban_game_close(guild.id, game_id, None)


async def nullify(bot, guild, game_id: int) -> str:
    """Undo a game that was already paid, for cheating. Players it eliminated are back in."""
    db, g = bot.db, guild.id
    async with LOCKS[g]:
        game = await db.ban_game(g, game_id)
        if game is not None and game["status"] == "open":
            await db.ban_game_close(g, game_id, None)
            return f"Game #{game_id} was called off and the stakes returned."
        result = await db.ban_game_nullify(g, game_id)
        if result is None:
            return f"There's no finished game #{game_id}."
        members = await db.ban_members(g)
        for uid in game["died"]:
            if uid in members and members[uid]["team"] in SIDES:
                await db.ban_member_set(g, uid, dead=0)
                elections = (await db.ban_get(g)).get("elections", {})
                if members[uid]["role"] == "leader" and elections.pop(members[uid]["team"], None):
                    await db.ban_set(g, elections=elections)        # their leader is back, so there's nothing to vote on
                for other, m in members.items():        # a revived leader leads again, so whoever took over steps down
                    if other != uid and members[uid]["role"] and (m["team"], m["role"]) == (members[uid]["team"], members[uid]["role"]):
                        await db.ban_member_set(g, other, role="")
        if not outlaws_defeated(await db.ban_get(g), await db.ban_members(g)):
            await db.ban_set(g, outlaws_out=False)
        fines = (await db.ban_get(g)).get("fines", {})
        fine = {int(uid): n for uid, n in fines.pop(str(game_id), {}).items() if members.get(int(uid), {}).get("team") in SIDES}
        if fine:
            await db.ban_refund(g, fine)
            await db.ban_set(g, fines=fines)
    back, owed = result
    text = f"Game #{game_id} is nullified. {fmt(back, g)} went back to the players who lost it."
    if back < owed:
        text += f" The winners had already spent the other {fmt(owed - back, g)}."
    if fine:
        text += f" The {fmt(sum(fine.values()), g)} a team lost with its leader is returned."
    if game["died"]:
        text += (" Players it eliminated are back in the match. Other money that went to their leader when they were eliminated "
                 "stays there, so an admin has to move it back.")
    return text


async def disqualify(bot, guild, user_id: int) -> str:
    db, g = bot.db, guild.id
    async with LOCKS[g]:
        st, members = await db.ban_get(g), await db.ban_members(g)
        m = members.get(user_id)
        if not st or not st["active"] or st.get("phase") in ("signup", "draft") or m is None or m["team"] not in SIDES:
            return "That member isn't playing in the BAN match."
        lines = await _take_out(bot, guild, members, user_id, pass_money=False)
        await db.ban_member_set(g, user_id, ref=0)
    await give_role(guild, st, user_id, False)
    return "\n".join([f"🚫 **{who(guild, user_id)}** is disqualified and gets no reward."] + lines)


async def _take_out(bot, guild, members: dict, user_id: int, pass_money: bool) -> list[str]:
    team = members[user_id]["team"]
    await bot.db.ban_member_set(guild.id, user_id, team=DISQUALIFIED, role="", robber=0, dead=1)
    return await _succession(bot, guild, await bot.db.ban_members(guild.id), user_id, team, pass_money)


async def drop_picker(bot, guild, st: dict, user_id: int) -> bool:
    """Take someone out while teams are being picked. False (and the match is called off) if fewer than 2 pickers are left.
    The lock must be held."""
    db, g = bot.db, guild.id
    members = await db.ban_members(g)
    current = next(iter(unplaced(st, members)), None)
    order, rest = ([uid for uid in st[key] if uid != user_id] for key in ("order", "rest"))
    await db.ban_set(g, order=order, rest=rest, **({"deadline": time.time() + PICK_SECONDS} if current == user_id else {}))
    await db.ban_remove(g, user_id)
    if len(order) >= 2:
        return True
    await db.ban_close(g, "stopped", {})
    return False


async def member_left(bot, guild, user_id: int):
    """Someone left the server: they're out of the match, and the cash they had put aside is lost like any leaver's."""
    db, g = bot.db, guild.id
    async with LOCKS[g]:
        st, members = await db.ban_get(g), await db.ban_members(g)
        if not st or not st["active"]:
            return
        if st.get("phase") == "signup":
            if user_id in st["signed"]:
                await _sign_locked(db, g, st, members, user_id, False)
            return
        if st.get("phase") == "draft":
            if user_id not in (*st["order"], *st["rest"]):
                return
            picker = user_id in st["order"]
            text = None if await drop_picker(bot, guild, st, user_id) else \
                "Team picking was called off. There aren't enough players left."
        else:
            m = members.get(user_id)
            await db.ban_wallet_cash_lost(g, user_id)
            if m is None or m["team"] not in SIDES or m["dead"]:
                return
            text = "\n".join([f"🚪 <@{user_id}> ({NAMES[m['team']]}) left the server and is out of the match."]
                             + await _take_out(bot, guild, members, user_id, pass_money=True))
    if st.get("phase") == "draft" and picker:       # not for every future Outlaw who leaves: it pings whoever's turn it is
        import banviews
        await banviews.refresh_draft(bot, guild)
    if text:
        await announce(bot, guild, st, text)


# ---------------------------------------------------------------- the Outlaws choose their leaders on day 2

async def vote(db, guild, voter: int, choice: int) -> str:
    g = guild.id
    async with LOCKS[g]:
        st = await running(db, g)
        members = await db.ban_members(g)
        if st is None or voter not in members or members[voter]["dead"] or members[voter]["team"] not in SIDES:
            return "Only living players in the match can vote."
        if members[voter]["team"] in TEAMS:
            return await _team_vote(db, guild, st, members, voter, choice)
        living = alive(members, OUTLAWS)
        if st.get("elected"):
            return "The Outlaws already have their leaders."
        if day_no(st) < 2:
            return "The Outlaws choose their leaders on the second day of the match."
        if choice not in living:
            return "Pick a living Outlaw."
        votes = {**st.get("votes", {}), str(voter): choice}
        await db.ban_set(g, votes=votes)
    return (f"You voted for **{who(guild, choice)}**. The most votes leads, second place is co-leader. You can change your vote "
            "until the day ends.")


async def _elect(bot, guild, st: dict, members: dict) -> str:
    """Most votes leads, second most is co-leader. Ties, and seats nobody voted for, go to the richer player."""
    db, g = bot.db, guild.id
    living = alive(members, OUTLAWS)
    votes = [c for v, c in st.get("votes", {}).items() if int(v) in living]
    money = {uid: sum(await db.accounts(g, uid)) for uid in living}
    ranked = sorted(living, key=lambda uid: (votes.count(uid), money[uid]), reverse=True)
    for uid, role in zip(ranked, ("leader", "coleader", *[""] * len(ranked))):
        await db.ban_member_set(g, uid, role=role)
        members[uid]["role"] = role
    await db.ban_set(g, elected=True)
    text = f"🏴 The Outlaws are led by **{who(guild, ranked[0])}**"
    return text + (f", with **{who(guild, ranked[1])}** as co-leader." if ranked[1:] else ".")


# ---------------------------------------------------------------- the Protoporos nightmare: a best of three

async def nightmare_games(db, guild, user_id: int, games: list[str]) -> str:
    """The richest team's leader picks the three games."""
    g = guild.id
    async with LOCKS[g]:
        st, members = await running(db, g), await db.ban_members(g)
        proto = (st or {}).get("proto")
        if not proto:
            return "The Protoporos nightmare hasn't started."
        if acting_leader(members, proto["first"]) != user_id:
            return f"Only the leader of {NAMES[proto['first']]} picks the games."
        if proto["results"]:
            return "The first game has been played, so the games can't change."
        games = [" ".join(x.split())[:60] for x in games if x.strip()]
        if len(games) != 3:
            return "Name exactly 3 games with commas between them, like `duel, nim, poker`."
        proto["games"] = games
        await db.ban_set(g, proto=proto)
    return "The games are **" + "**, **".join(games) + "**." + lineup_text(guild, proto)


async def nightmare_players(db, guild, user_id: int, players: list[int]) -> str:
    g = guild.id
    async with LOCKS[g]:
        st, members = await running(db, g), await db.ban_members(g)
        proto = (st or {}).get("proto")
        if not proto:
            return "The Protoporos nightmare hasn't started."
        team = members.get(user_id, {}).get("team")
        if team not in TEAMS or acting_leader(members, team) != user_id:
            return "Only a team's leader picks its players."
        if proto["results"] and team in proto["players"]:       # a team that lost one of its players picks again
            return "The first game has been played, so the players can't change."
        living = alive(members, team)
        if any(uid not in living for uid in players):
            return "Every player has to be a living member of your own team."
        if len(set(players)) < min(3, len(living)):
            return "Pick 3 different players." if len(living) >= 3 else "Use everyone who is left before repeating a player."
        proto["players"][team] = players
        await db.ban_set(g, proto=proto)
    return f"{NAMES[team]} plays with " + ", ".join(f"**{who(guild, uid)}**" for uid in players) + "." + lineup_text(guild, proto)


def lineup_text(guild, proto: dict) -> str:
    """The three pairings once both teams and the games are known, or what is still missing."""
    missing = ([f"{NAMES[proto['first']]} has to pick the 3 games"] if not proto["games"] else []) + \
              [f"{NAMES[t]} has to pick 3 players" for t in TEAMS if t not in proto["players"]]
    if missing:
        return "\nStill waiting: " + "; ".join(missing) + "."
    lines = []
    for i, game in enumerate(proto["games"]):
        done = f" → {NAMES[proto['results'][i]]} won" if i < len(proto["results"]) else ""
        lines.append(f"**Game {i + 1}: {game}**: {who(guild, proto['players']['A'][i])} vs {who(guild, proto['players']['B'][i])}{done}")
    return "\n\n" + "\n".join(lines) + "\n\nFirst team to win 2 games wins Protoporos. A referee records each result."


async def nightmare_result(bot, guild, winner_id: int) -> str:
    """A referee records who won the next game."""
    db, g = bot.db, guild.id
    async with LOCKS[g]:
        st = await running(db, g)
        proto = (st or {}).get("proto")
        if not proto:
            return "The Protoporos nightmare hasn't started."
        if not proto["games"] or any(t not in proto["players"] for t in TEAMS):
            return "The games or players aren't picked yet." + lineup_text(guild, proto)
        i = len(proto["results"])
        team = next((t for t in TEAMS if proto["players"][t][i] == winner_id), None)
        if team is None:
            return f"That player isn't in game {i + 1}." + lineup_text(guild, proto)
        if in_game(g, await db.ban_members(g)):
            return "A player is still in one of the bot's games. Record the result when it's finished."
        proto["results"].append(team)
        await db.ban_set(g, proto=proto)
        if proto["results"].count(team) >= 2:
            await _finish(bot, guild, st, team, f"they won the Protoporos nightmare {proto['results'].count(team)}-"
                                                f"{len(proto['results']) - proto['results'].count(team)}")
            return f"🏆 {NAMES[team]} wins Protoporos!"
    return f"Game {i + 1} goes to **{NAMES[team]}**." + lineup_text(guild, proto)


# ---------------------------------------------------------------- the clock: winners, days and deadlines

def standings(money: dict[str, int], g: int) -> str:
    return "\n".join(f"**{NAMES[t]}**: {fmt(v, g)}" for t, v in money.items())


async def _signup_timer(bot, guild, st: dict):
    """Sign-ups close by themselves. With too few people they stay open for another round."""
    import banviews
    db, g, now = bot.db, guild.id, time.time()
    length = st.get("signup_length", 4 * 3600)          # sign-ups opened before build 199 had 4 hours
    if st.get("signup_until") and length != SIGNUP_SECONDS:     # the length changed while they were open
        st["signup_until"] += SIGNUP_SECONDS - length
        await db.ban_set(g, signup_until=st["signup_until"], signup_length=SIGNUP_SECONDS)
        await banviews.refresh_signup(bot, guild)
    if st.get("signup_until") and now < st["signup_until"]:
        return
    problem = await banviews.close_signups(bot, guild) if st.get("signup_until") else None
    if st.get("signup_until") and problem is None:
        return
    st = await db.ban_get(g)
    if not st["active"] or st.get("phase") != "signup":
        return                                      # an admin closed or stopped it meanwhile
    await db.ban_set(g, signup_until=now + SIGNUP_SECONDS, signup_length=SIGNUP_SECONDS)
    await banviews.refresh_signup(bot, guild)
    if problem:
        await announce(bot, guild, st, f"{problem} Sign-ups stay open until <t:{int(now + SIGNUP_SECONDS)}:f>.")


async def check_guild(bot, guild: discord.Guild):
    """Runs every minute: team picking, daily reports, the Outlaws' vote, and every way to win."""
    db, g = bot.db, guild.id
    st = await db.ban_get(g)
    if not st or not st["active"]:
        return
    if st.get("phase") == "signup":
        return await _signup_timer(bot, guild, st)
    if st.get("phase") == "draft":
        members = await db.ban_members(g)
        if not unplaced(st, members):
            async with LOCKS[g]:
                st = await db.ban_get(g)
                begun = st["active"] and st.get("phase") == "draft" and await _try_begin(bot, guild)
            if begun:
                import banviews
                await banviews.refresh_draft(bot, guild)
        elif time.time() >= st["deadline"]:
            await pick(bot, guild, None, None)
            import banviews
            await banviews.refresh_draft(bot, guild)
        return
    import banlog
    await banlog.tick(bot, guild)
    async with LOCKS[g]:
        st = await running(db, g)
        if st is None:
            return
        members = await db.ban_members(g)
        new = await _let_in(bot, guild, st, members)
        if new:
            await announce(bot, guild, st, "\n".join(new)[:4000])
            members = await db.ban_members(g)
        await _daily(bot, guild, st, members)
        for team, election in list(st.get("elections", {}).items()):
            voters = [str(uid) for uid in alive(members, team)]
            if voters and (time.time() >= election["until"] or all(v in election["votes"] for v in voters)):
                await announce(bot, guild, st, await _count_votes(db, guild, team, members))
                members = await db.ban_members(g)
        if in_game(g, members):
            return          # a stake is still out: ending now would pay match money into someone's own. Checked again in a minute
        for team, other in (TEAMS, TEAMS[::-1]):
            if not alive(members, team) and alive(members, other):
                return await _finish(bot, guild, st, other, f"everyone on {NAMES[team]} is eliminated")
        if st.get("proto"):
            return                                  # from here only the best of three decides it
        if not alive(members, "A") and not alive(members, "B"):
            return await _finish(bot, guild, st, None, "Everyone on both teams is eliminated.")
        defeated = outlaws_defeated(st, members)
        for side in TEAMS:                          # the Outlaws can't win
            uid = acting_leader(members, side)
            if uid and uid not in st.get("owners", []) and await owns(db, guild, uid, st["item"]):
                return await _finish(bot, guild, st, side, f"{who(guild, uid)} got {item_name(st)}")
        money = await leader_money(db, g, members)
        if defeated:
            if not st.get("outlaws_out"):
                await db.ban_set(g, outlaws_out=True)
                await announce(bot, guild, st, "🏴 The Outlaws have been defeated.")
            first, second = sorted(TEAMS, key=money.get, reverse=True)
            if money[first] > 0 and money[second] >= money[first] * NIGHTMARE_SHARE:
                await db.ban_set(g, proto={"first": first, "games": [], "players": {}, "results": []})
                p = db.prefix(g)
                return await announce(
                    bot, guild, st, f"# 🌑 The Protoporos nightmare has started\nThe Outlaws are gone and {NAMES[second]} is within "
                    f"{1 - NIGHTMARE_SHARE:.0%} of {NAMES[first]}'s money. A best of three now decides the whole match.\n\n"
                    f"• The leader of **{NAMES[first]}** picks 3 games: `{p}protoporpos games <game>, <game>, <game>`\n"
                    f"• Both leaders pick 3 players, in order: `{p}protoporpos players @one @two @three`\n"
                    "• Player 1 plays game 1, and so on. A referee runs each game.")
        if time.time() < st["end"]:
            return
        money.pop(OUTLAWS)
        best = max(money.values())
        leading = [t for t in money if money[t] == best]
        if best > 0 and len(leading) == 1:
            return await _finish(bot, guild, st, leading[0], "their leader has the most money at the deadline")
        await _finish(bot, guild, st, None, standings(money, g))


async def _daily(bot, guild, st: dict, members: dict):
    """When a new day starts, say who missed the day's games. On day 2 the Outlaws vote, and the vote closes on day 3."""
    db, g, today = bot.db, guild.id, day_no(st)
    lines = []
    if today > st.get("reported", 1):
        day = str(today - 1)
        for team in TEAMS:
            played = await db.ban_daily_get(g, 0, f"match_{team}", day)
            if played < st.get("daily_matches", 0):
                lines.append(f"⚠️ {NAMES[team]} played {played} of {st['daily_matches']} required games.")
        boss = acting_leader(members, OUTLAWS)
        if st.get("elected") and boss and (today - 1) % 2 == 0:         # one game every 2 days: days 3-4, 5-6 and so on
            # a leader who died in those days played, so whoever took over isn't blamed
            leaders = [boss] + [uid for uid, m in members.items() if m["team"] == OUTLAWS and m["dead"] and m["role"] == "leader"]
            if not sum([await db.ban_daily_get(g, uid, "gamble", str(d)) for uid in leaders for d in (today - 2, today - 1)]):
                lines.append(f"⚠️ **{who(guild, boss)}** leads the Outlaws and has to play at least one game every 2 days, but didn't.")
        lines = [f"**Day {day} is over.**"] + (lines or ["Every side played its required games."])
        if today == 2 and alive(members, OUTLAWS) and not st.get("elected"):
            lines.append(f"🏴 Outlaws, choose your leaders today: `{db.prefix(g)}protoporpos vote @player`")
        await db.ban_set(g, reported=today)
    if today >= 3 and not st.get("elected") and alive(members, OUTLAWS):
        lines.append(await _elect(bot, guild, st, members))
        st["elected"] = True
    if lines:
        await announce(bot, guild, st, "\n".join(lines))


async def _finish(bot, guild, st, winner: str | None, reason: str):
    """winner None is a draw. The lock must be held."""
    db, g = bot.db, guild.id
    members = await db.ban_members(g)
    winners = [uid for uid, m in members.items() if m["team"] == winner]
    share = st["prize"] // len(winners) if winners and st["prize"] else 0
    if not await db.ban_close(g, winner or "draw", {uid: share for uid in winners} if share else {}):
        return
    clear_busy(g)
    for uid, m in members.items():
        if m["team"] in (*TEAMS, DISQUALIFIED):
            await give_role(guild, st, uid, False)
    if winner is None:
        text = f"⏱️ The BAN match ended in a draw.\n{reason}"
    else:
        text = f"🏆 **{NAMES[winner]}** won the BAN match: {reason}.\n" + (
            f"Each of the {len(winners)} members gets {fmt(share, g)}." if share else "No prize was set.")
    await announce(bot, guild, st, text + "\nEveryone has their own money back.")


async def stop(bot, guild) -> bool:
    db, g = bot.db, guild.id
    async with LOCKS[g]:
        st, members = await db.ban_get(g), await db.ban_members(g)
        if not await db.ban_close(g, "stopped", {}):
            return False
        clear_busy(g)
    for uid, m in members.items():
        if m["team"] in (*TEAMS, DISQUALIFIED):
            await give_role(guild, st, uid, False)
    return True


async def announce(bot, guild, st, text: str):
    channel = guild.get_channel(st.get("channel_id") or 0)
    if channel is not None:
        try:
            await channel.send(embed=discord.Embed(title="⚔️ BAN match", description=text, color=discord.Color.gold()))
        except discord.HTTPException:
            logging.warning("Couldn't post the BAN match update in %s", guild.id)


async def recover(bot, guild):
    """After a restart the roulette tables are gone, so return their stakes. Referee games can still be finished."""
    for game in await bot.db.ban_games_open(guild.id):
        if game["kind"] == "roulette" and await void_game(bot, guild, game["id"]):
            await announce(bot, guild, await bot.db.ban_get(guild.id),
                           f"The bot restarted, so Russian roulette game #{game['id']} was called off. The stakes are returned.")
        elif game["kind"] != "roulette":
            BUSY.update((guild.id, uid) for uid in game["stakes"])


async def watch(bot):
    """Checks every minute whether something in a match is due."""
    for guild in bot.guilds:
        try:
            await recover(bot, guild)
        except Exception:
            logging.exception("BAN match recovery failed in %s", guild.id)
    while True:
        await asyncio.sleep(60)
        for guild in bot.guilds:
            try:
                await check_guild(bot, guild)
            except Exception:
                logging.exception("BAN match check failed in %s", guild.id)
