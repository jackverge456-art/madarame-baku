"""PvP gauntlet: a single-elimination bracket of 4 or more players. Each player puts in the same bet.

Every round the players are paired off and duel. Each win gives the winner a stat buff for the rest of the tournament
(more health and attack), so the longer you last, the stronger you get. An odd player out gets a bye to the next round.
A draw is settled by a coin toss. The champion takes CHAMPION_SHARE of the pot and the runner-up takes the rest."""
import asyncio
import random

import discord

from cogs.pvp import DuelFightView
from config import fmt
from duel_logic import START_HP
from gamefmt import LIVE, card
from utils import best_gear_ids

CHAMPION_SHARE = 70        # percent of the pot
WIN_HP_BUFF = 5            # extra health per win
WIN_ATTACK_BUFF = 1        # extra attack per win
MIN_PLAYERS = 4


async def build_stats(db, guild_id: int, member: discord.Member, wins: int = 0) -> dict:
    owned = await db.items_owned(guild_id, member.id)
    st = {"name": member.display_name, "max_hp": START_HP + wins * WIN_HP_BUFF, "owned": owned, "pet": False,
          "gear": best_gear_ids(owned), "base_bonus": wins * WIN_ATTACK_BUFF, "base_armour": 0, "prefix": "", "kit": ""}
    if wins:
        st["prefix"] = "🔥" * min(wins, 3) + " "
    return st


class GauntletFight(DuelFightView):
    """A normal duel, but it pays nothing: the tournament settles the pot. The result is put in self.result."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.result: asyncio.Future = asyncio.get_running_loop().create_future()

    async def finish(self, interaction, winner, note: str):
        self.done = True
        self.stop()
        if self.timer:
            self.timer.cancel()
        self.log += f"\n\n{note or (f'🏆 **{winner.display_name}** wins!' if winner else '🤝 Draw.')}"
        e = self.embed(discord.Color.gold() if winner else discord.Color.greyple())
        if interaction:
            await interaction.response.edit_message(embed=e, view=None)
        elif self.message:
            await self.message.edit(embed=e, view=None)
        if not self.result.done():
            self.result.set_result(winner)


async def run_fight(ctx, db, guild_id: int, a: discord.Member, b: discord.Member, a_wins: int = 0, b_wins: int = 0):
    """Post one duel and wait for it. Returns the winning member, or None for a draw."""
    stats = {a.id: await build_stats(db, guild_id, a, a_wins), b.id: await build_stats(db, guild_id, b, b_wins)}
    fight = GauntletFight(db, guild_id, a, b, 0, stats, title="👑 Gauntlet")
    fight.message = await ctx.send(content=f"{a.mention} vs {b.mention}", embed=fight.embed(), view=fight)
    fight.start_timer()
    return await fight.result


async def run_gauntlet(bot, ctx, bet: int, players: list[discord.Member]):
    db, g = bot.db, ctx.guild.id

    # everyone puts in their stake first (someone who can't pay is left out)
    paid = []
    for p in players:
        if await db.remove(g, p.id, bet):
            paid.append(p)
    if len(paid) < MIN_PLAYERS:
        for p in paid:
            await db.add(g, p.id, bet)
        for p in players:
            bot.cooldowns.give_back(g, p.id, ctx.command)
        return await ctx.send(card(ctx.author, "👑 Gauntlet",
                                   f"❌ Not enough players could pay (need {MIN_PLAYERS}). Stakes returned.", color=LIVE))
    players = paid
    pool = bet * len(players)
    wins = {p.id: 0 for p in players}

    await ctx.send(embed=card(ctx.author, "👑 Gauntlet",
                              "Single elimination. Every win gives a stat buff for the rest of the tournament.",
                              [("Pot", fmt(pool, g)), ("Players", str(len(players)))], color=LIVE))

    seeds = list(players)
    random.shuffle(seeds)
    rnd = seeds
    losers: list[discord.Member] = []          # in the order they were knocked out
    round_no = 0
    while len(rnd) > 1:
        round_no += 1
        pairs = [(rnd[i], rnd[i + 1]) for i in range(0, len(rnd) - 1, 2)]
        bye = [rnd[-1]] if len(rnd) % 2 else []
        names = ", ".join(a.display_name for a in rnd)
        await ctx.send(embed=card(ctx.author, f"👑 Round {round_no}", f"Players left: {names}", color=LIVE))
        winners = await asyncio.gather(*(run_fight(ctx, db, g, a, b, wins[a.id], wins[b.id]) for a, b in pairs))
        nxt = []
        for (a, b), w in zip(pairs, winners):
            if w is None:
                w = random.choice((a, b))       # a draw is settled by a coin toss
            loser = b if w.id == a.id else a
            wins[w.id] += 1
            losers.append(loser)
            nxt.append(w)
        rnd = nxt + bye

    champion = rnd[0]
    runner_up = losers[-1]
    champ_cut = pool * CHAMPION_SHARE // 100
    runner_cut = pool - champ_cut
    await db.add(g, champion.id, champ_cut)
    await db.add(g, runner_up.id, runner_cut)

    placings = [champion, runner_up] + list(reversed(losers))[1:]
    lines = [f"{i}. {p.display_name} ({wins[p.id]} win{'s' if wins[p.id] != 1 else ''})"
             for i, p in enumerate(placings, 1)]
    await ctx.send(embed=card(ctx.author, "👑 Gauntlet",
                              f"🏆 **{champion.display_name}** is the champion: {fmt(champ_cut, g)}. "
                              f"**{runner_up.display_name}** takes {fmt(runner_cut, g)}.",
                              [("Placings", "\n".join(lines))], footer=f"Pot {fmt(pool, g)}", color=LIVE))
