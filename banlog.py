"""BAN match games the players run themselves, and the log where referees see every game.

A player's match pays out 10 minutes after the loser confirms the result, so a referee has time to step in. Anything that
looks like a fixed game, and every disagreement, waits for a referee instead."""
import logging
import time

import discord

import banmatch as BM
import banviews
from config import fmt
from gamefmt import LIVE
from lobby import deny

REVIEW_SECONDS = 10 * 60    # between a confirmed result and the payout
SILENT_SECONDS = 10 * 60    # one player says they won and the other says nothing: a referee decides
FORGOTTEN_SECONDS = 60 * 60 # nobody says who won: the stakes go back
HELD_SECONDS = 60 * 60      # no referee came: the stakes go back, so nobody is stuck in a game
PAIR_LIMIT = 3              # games a day the same two players can run without a referee
BIG_STAKE = 50              # percent of their money someone loses in player matches in a day. From here a referee has to approve
NO_MENTIONS = discord.AllowedMentions.none()
KINDS = {"roulette": "Russian roulette", "player": "Player match", "referee": "Referee game"}


def day_start(st: dict) -> float:
    return st["start"] + (BM.day_no(st) - 1) * BM.DAY


async def pair_today(db, g: int, st: dict, one: int, two: int) -> list[dict]:
    """The matches these two ran themselves today, without the ones that were called off."""
    return [x for x in await db.ban_games_since(g, day_start(st))
            if x["kind"] == "player" and x["status"] != "void" and set(x["stakes"]) == {one, two}]


async def suspicions(db, g: int, st: dict, game: dict, winner: int) -> list[str]:
    """Why this result looks like money being handed over. Empty if it looks fine."""
    loser, out = next(uid for uid in game["stakes"] if uid != winner), []
    wins = [x for x in await pair_today(db, g, st, winner, loser) if x["status"] == "settled" and x["payouts"].get(winner)]
    if wins:
        out.append(f"the same player has already won {len(wins)} of their matches today")
    # added up over the day, so money can't be handed over in smaller pieces or to several people
    lost = game["stakes"][loser] + sum(x["stakes"][loser] for x in await db.ban_games_since(g, day_start(st))
                                       if x["kind"] == "player" and x["status"] == "settled" and loser in x["stakes"]
                                       and not x["payouts"].get(loser))
    share = lost * 100 // max(1, lost + sum(await db.accounts(g, loser)))
    if share >= BIG_STAKE:
        out.append(f"the loser would have lost {share}% of their money in player matches today")
    if (await db.ban_members(g)).get(loser, {}).get("team") == BM.OUTLAWS:
        out.append("the loser is an Outlaw, so this eliminates them")
    return out


# ---------------------------------------------------------------- the buttons, which keep working after a restart

class GameButton(discord.ui.DynamicItem[discord.ui.Button], template=r"banmatch:(?P<act>report|win|void):(?P<game>\d+):(?P<uid>\d+)"):
    def __init__(self, act: str, game_id: int, uid: int, label: str = "?", style=discord.ButtonStyle.secondary):
        self.act, self.game_id, self.uid = act, game_id, uid
        super().__init__(discord.ui.Button(label=label[:80], style=style, custom_id=f"banmatch:{act}:{game_id}:{uid}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["act"], int(match["game"]), int(match["uid"]), item.label or "?", item.style)

    async def callback(self, interaction: discord.Interaction):
        bot, guild = interaction.client, interaction.guild
        if self.act == "report":
            await interaction.response.defer(ephemeral=True)
            return await interaction.followup.send(await report(bot, guild, self.game_id, interaction.user.id, self.uid), ephemeral=True)
        members, game = await bot.db.ban_members(guild.id), await bot.db.ban_game(guild.id, self.game_id)
        if not BM.is_referee(members, interaction.user):
            return await deny(interaction, "Only a referee can decide this game.")
        if game is None or await BM.running(bot.db, guild.id) is None:
            return await deny(interaction, "That game isn't part of a running match any more.")
        if reason := BM.takes_sides(members, interaction.user.id, game["stakes"]):
            return await deny(interaction, reason)
        await interaction.response.defer(ephemeral=True)
        text = (await banviews.call_off(bot, guild, self.game_id) if self.act == "void"
                else await banviews.finish_referee_game(bot, guild, self.game_id, self.uid))
        info = (await bot.db.ban_get(guild.id)).get("pgames", {}).get(str(self.game_id), {})
        await tell(guild, info, f"⚔️ A referee decided: {text}")
        await bot.audit(guild.id, f"⚔️ {interaction.user.mention} decided BAN match game #{self.game_id}: {text}")
        await interaction.followup.send(text, ephemeral=True, allowed_mentions=NO_MENTIONS)


def buttons(*items) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    for item in items:
        view.add_item(item)
    return view


# ---------------------------------------------------------------- the referees' log

async def card(bot, guild, game: dict) -> tuple[discord.Embed, discord.ui.View | None]:
    """One game as the referees see it: who, how much, where, what happened, and what looks wrong."""
    g, db = guild.id, bot.db
    st, members = await db.ban_get(g), await db.ban_members(g)
    info = st.get("pgames", {}).get(str(game["id"]), {})
    lines = [f"**{BM.who(guild, uid)}** ({BM.NAMES.get(members.get(uid, {}).get('team'), '?')}): {fmt(stake, g)}"
             for uid, stake in game["stakes"].items()]
    lines.append(f"Pot: **{fmt(sum(game['stakes'].values()), g)}**" + (" • ☠️ lives are staked" if game["life"] else ""))
    if info.get("url"):
        lines.append(f"[Go to the game]({info['url']})")
    items, color = [], LIVE
    if game["status"] == "void":
        lines.append("🚫 Called off." + (f" {info['note']}" if info.get("note") else ""))
    elif game["status"] == "settled":
        lines.append("🏆 Won by " + ", ".join(BM.who(guild, uid) for uid, n in game["payouts"].items() if n) + ".")
        items, color = [GameButton("void", game["id"], 0, "Undo (cheating)", discord.ButtonStyle.danger)], discord.Color.green()
    else:
        if info.get("held"):
            lines.append(f"🚨 **Needs a referee:** {info['held']}.")
            color = discord.Color.red()
        elif info.get("winner"):
            lines.append(f"⏳ **{BM.who(guild, info['winner'])}** won. It pays out <t:{int(info['due'])}:R> unless a referee steps in.")
        else:
            lines.append("🎮 Being played.")
        if info.get("winner"):
            lines.append(f"Result given by the players: **{BM.who(guild, info['winner'])}** won.")
        if game["kind"] != "roulette":
            items = [GameButton("win", game["id"], uid, f"{BM.who(guild, uid)[:60]} won", discord.ButtonStyle.success)
                     for uid in game["stakes"]]
        items.append(GameButton("void", game["id"], 0, "Call it off", discord.ButtonStyle.danger))
    return (discord.Embed(title=f"#{game['id']} {KINDS.get(game['kind'], game['kind'])}", description="\n".join(lines), color=color),
            buttons(*items) if items else None)


async def tell(guild, info: dict, text: str, users=()):
    """Say something in the channel the game is played in. Only these users are pinged."""
    channel = guild.get_channel(info.get("channel") or 0)
    if channel is None:
        return
    try:
        await channel.send(text[:2000], allowed_mentions=discord.AllowedMentions(
            everyone=False, roles=False, users=[discord.Object(id=uid) for uid in users]))
    except discord.HTTPException:
        logging.warning("Couldn't post in a BAN match game's channel in %s", guild.id)


async def call_referees(bot, guild, game_id: int):
    """Ping everyone who can decide this game: referees whose side isn't in it, and whoever runs the match. Without a log
    channel it goes to the channel the game is played in."""
    db, g = bot.db, guild.id
    st, game, members = await db.ban_get(g), await db.ban_game(g, game_id), await db.ban_members(g)
    info = st.get("pgames", {}).get(str(game_id), {})
    refs = [uid for uid, m in members.items() if m["ref"] and not BM.takes_sides(members, uid, game["stakes"])]
    refs += [st["host"]] if st.get("host") and st["host"] not in refs else []
    where = st["ref_log"] if guild.get_channel(st.get("ref_log") or 0) else info.get("channel")
    p = db.prefix(g)
    await tell(guild, {"channel": where}, " ".join(f"<@{uid}>" for uid in refs)
               + f" game #{game_id} needs a referee: {info.get('held')}. Without one, the stakes go back "
                 f"<t:{int(info.get('held_at', time.time()) + HELD_SECONDS)}:R>.\n"
                 f"`{p}banref result {game_id} @winner` or `{p}banref void {game_id}`", refs)


async def update(bot, guild, game_id: int, ping: bool = False, url: str | None = None, channel_id: int | None = None):
    """Post a game in the referees' log, or bring its card up to date. Never stops the game itself if the log fails."""
    if url:
        await remember(bot.db, guild.id, game_id, url=url, channel=channel_id)
    if ping:
        await call_referees(bot, guild, game_id)
    try:
        g, db = guild.id, bot.db
        st, game = await db.ban_get(g), await db.ban_game(g, game_id)
        channel = guild.get_channel((st or {}).get("ref_log") or 0)
        if channel is None or game is None:
            return
        embed, view = await card(bot, guild, game)
        known = st.get("pgames", {}).get(str(game_id), {}).get("card")
        if known:
            await channel.get_partial_message(known).edit(embed=embed, view=view)
        else:
            message = await channel.send(embed=embed, view=view, allowed_mentions=NO_MENTIONS)
            await remember(db, g, game_id, card=message.id)
    except discord.HTTPException:
        logging.warning("Couldn't update the BAN match log in %s", guild.id)


async def remember(db, g: int, game_id: int, **fields):
    async with NOTES:
        games = (await db.ban_get(g)).get("pgames", {})
        games.setdefault(str(game_id), {}).update(fields)
        await db.ban_set(g, pgames=games)


NOTES = BM.asyncio.Lock()       # one change to the saved notes at a time


# ---------------------------------------------------------------- matches the players run themselves

async def open_match(ctx, opponent: discord.Member, bet: int) -> str | None:
    """Two players agree on a stake, play anything they like, and both say who won. Returns a problem, or None."""
    bot, guild, g, db = ctx.bot, ctx.guild, ctx.guild.id, ctx.bot.db
    st, members = await BM.running(db, g), await db.ban_members(g)
    if st is None:
        return "No BAN match is being played right now."
    reason = BM.wrong_channel(st, ctx.channel.id)
    if reason:
        return reason
    a, b = members.get(ctx.author.id), members.get(opponent.id)
    for m in (a, b):
        if m is None or m["team"] not in BM.SIDES or m["dead"]:
            return "Both of you have to be living players in the BAN match."
    if a["team"] == b["team"]:
        return "You can only play against other sides."
    if bet < st.get("min_bet", 0) and BM.OUTLAWS not in (a["team"], b["team"]):
        return f"The smallest stake is {fmt(st['min_bet'], g)}."
    if len(await pair_today(db, g, st, ctx.author.id, opponent.id)) >= PAIR_LIMIT:
        return (f"You two have already run {PAIR_LIMIT} matches today. Play someone else, or ask a referee to run it. "
                "Russian roulette has no limit.")
    table = banviews.Table(bot, guild, ctx.author, bet, None, [ctx.author, opponent], self_run=True)
    problem = await table.work_out()
    if problem:
        table.stop()
        table.release()
        return problem
    if not await table.run(ctx.channel, content=opponent.mention):
        return None
    gid = table.game_id
    await remember(db, g, gid, at=time.time(), reports={}, channel=ctx.channel.id)
    message = await ctx.channel.send(embed=discord.Embed(
        title=f"⚔️ BAN match game #{gid}", color=LIVE,
        description=f"{ctx.author.mention} vs {opponent.mention} for **{fmt(sum(table.stakes.values()), g)}**.\n\n"
                    "Play your game here, so referees can check it. Then **both press who won**.\n"
                    "You can't start another game until this one is paid out or called off.\n"
                    f"It pays out {REVIEW_SECONDS // 60} minutes after the loser confirms. Referees see every match, and losing on "
                    "purpose gets you disqualified."),
        view=buttons(*[GameButton("report", gid, p.id, f"{p.display_name[:60]} won", discord.ButtonStyle.primary)
                       for p in table.players]))
    await update(bot, guild, gid, url=message.jump_url, channel_id=ctx.channel.id)
    return None


async def report(bot, guild, game_id: int, user_id: int, winner: int) -> str:
    """A player says who won. Returns what to tell them."""
    db, g = bot.db, guild.id
    async with NOTES:
        st, game = await BM.running(db, g), await db.ban_game(g, game_id)
        if st is None or game is None or game["kind"] != "player" or game["status"] != "open":
            return "This game is already finished."
        if user_id not in game["stakes"]:
            return "Only the two players can say who won."
        games = st.get("pgames", {})
        info = games.setdefault(str(game_id), {"at": time.time(), "reports": {}})
        if info.get("winner"):
            return "The result is already confirmed. If it's wrong, tell a referee."
        reports = info.setdefault("reports", {})
        first = not reports
        reports[str(user_id)] = winner
        info.setdefault("said", time.time())
        ping, public = False, None
        other = next(uid for uid in game["stakes"] if uid != user_id)
        if len(reports) == 2 and len(set(reports.values())) == 2:
            ping = not info.get("held")
            if ping:
                info.update(held="the players don't agree who won", held_at=time.time())
                public = f"Game #{game_id}: you don't agree on who won, so a referee has been called."
            text = "You don't agree on who won, so a referee decides. You can still change your answer."
        elif winner == user_id and len(reports) < 2:
            text = (f"Noted. Your opponent has to confirm it. If they don't within {SILENT_SECONDS // 60} minutes, a referee decides.")
            if first:
                public = (f"<@{other}>, **{BM.who(guild, user_id)}** says they won game #{game_id}. Press who won within "
                          f"{SILENT_SECONDS // 60} minutes, or a referee decides.")
        else:                                       # the loser has confirmed it
            info.update(winner=winner, due=time.time() + REVIEW_SECONDS, held=None)
            why = await suspicions(db, g, st, game, winner)
            if why:
                info["held"], ping = " and ".join(why), True
                info["held_at"] = time.time()
                public = f"**{BM.who(guild, winner)}** won game #{game_id}. A referee has to approve it before it pays out."
                text = "Confirmed. A referee has to approve this one before it pays out."
            else:
                text = f"Confirmed. It pays out in {REVIEW_SECONDS // 60} minutes."
                public = f"**{BM.who(guild, winner)}** won game #{game_id}. It pays out <t:{int(info['due'])}:R>."
        await db.ban_set(g, pgames=games)
    if public:
        await tell(guild, info, public, [other])
    await update(bot, guild, game_id, ping=ping)
    return text


async def tick(bot, guild):
    """Every minute: pay confirmed matches, and deal with the ones nobody answers."""
    db, g, now = bot.db, guild.id, time.time()
    st = await BM.running(db, g)
    if st is None:
        return
    for game in await db.ban_games_open(g):
        info = st.get("pgames", {}).get(str(game["id"]))
        if game["kind"] != "player":
            continue
        if info is None or "at" not in info:        # the bot stopped right after the stakes were taken
            await remember(db, g, game["id"], at=now, reports={})
            continue
        text = None
        if info.get("held"):
            if now - info.get("held_at", now) >= HELD_SECONDS:
                await remember(db, g, game["id"], note="No referee decided it in time.")
                text = await banviews.call_off(bot, guild, game["id"]) + " No referee decided it in time."
        elif info.get("winner"):
            if now >= info["due"]:
                text = await banviews.finish_referee_game(bot, guild, game["id"], info["winner"])
        elif info.get("said"):
            if now - info["said"] >= SILENT_SECONDS:
                await remember(db, g, game["id"], held="only one player said who won", held_at=now)
                await update(bot, guild, game["id"], ping=True)
        elif now - info["at"] >= FORGOTTEN_SECONDS:
            text = await banviews.call_off(bot, guild, game["id"]) + " Nobody said who won."
        if text:
            await tell(guild, info, text)


async def recent(bot, guild, limit: int = 15) -> str:
    """The latest games, newest first, for banref games."""
    st = await bot.db.ban_get(guild.id)
    lines = []
    for x in reversed((await bot.db.ban_games_since(guild.id, 0))[-limit:]):
        info = st.get("pgames", {}).get(str(x["id"]), {})
        state = {"void": "🚫 called off", "open": "🚨 needs a referee" if info.get("held") else "🎮 open"}.get(x["status"]) or \
            "🏆 " + ", ".join(BM.who(guild, uid) for uid, n in x["payouts"].items() if n)
        link = f" [see it]({info['url']})" if info.get("url") else ""
        lines.append(f"**#{x['id']}** {KINDS.get(x['kind'], x['kind'])}: " + " vs ".join(BM.who(guild, uid) for uid in x["stakes"])
                     + f", pot {fmt(sum(x['stakes'].values()), guild.id)}. {state}{link}")
    return "\n".join(lines)
