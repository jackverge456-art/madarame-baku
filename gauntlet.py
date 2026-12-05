"""PvP gauntlet: one random player is the boss with boosted stats. Everyone else duels the boss at the same time.
Whoever beats the boss becomes a slayer, and the slayers duel each other in a bracket until one champion is left.

Pot split: if nobody beats the boss, the boss takes the whole pot. Otherwise the champion gets CHAMPION_SHARE of
the pot and the other slayers split the rest. Players who lose to the boss get nothing."""
import asyncio
import random

import discord

from cogs.pvp import DuelFightView
from config import SHOP_ITEMS, fmt
from duel_logic import START_HP
from gamefmt import LIVE, card
from utils import best_gear_ids

BOSS_HP_BONUS = 40
BOSS_BONUS = 2
BOSS_ARMOUR = 2
CHAMPION_SHARE = 60   # percent of the pot


async def build_stats(db, guild_id: int, member: discord.Member, boss: bool = False) -> dict:
    owned = await db.items_owned(guild_id, member.id)
    st = {"name": member.display_name, "max_hp": START_HP, "owned": owned, "pet": False,
          "gear": best_gear_ids(owned), "base_bonus": 0, "base_armour": 0, "prefix": "", "kit": ""}
    if boss:
        st.update(name=f"👑 {member.display_name}", max_hp=START_HP + BOSS_HP_BONUS, base_bonus=BOSS_BONUS,
                  base_armour=BOSS_ARMOUR, prefix="👑 ")
    return st


class GauntletFight(DuelFightView):
    """A normal duel, but it pays nothing: the gauntlet settles the pot at the end. The result is put in self.result."""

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


async def run_fight(ctx, db, guild_id: int, a: discord.Member, b: discord.Member, a_is_boss: bool = False,
                    b_is_boss: bool = False):
    """Post one duel and wait for it. Returns the winning member, or None for a draw."""
    stats = {a.id: await build_stats(db, guild_id, a, a_is_boss), b.id: await build_stats(db, guild_id, b, b_is_boss)}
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
    if len(paid) < 3:
        for p in paid:
            await db.add(g, p.id, bet)
        for p in players:
            bot.cooldowns.give_back(g, p.id, ctx.command)
        return await ctx.send(card(ctx.author, "👑 Gauntlet", "❌ Not enough players could pay. Stakes returned.",
                                   color=LIVE))
    players = paid
    pool = bet * len(players)
    boss = random.choice(players)
    challengers = [p for p in players if p.id != boss.id]

    await ctx.send(embed=card(
        ctx.author, "👑 Gauntlet",
        f"**{boss.display_name}** is the boss! Everyone else duels them at once. Beat the boss to enter the final bracket.",
        [("Pot", fmt(pool, g)), ("Players", str(len(players)))], color=LIVE))

    # phase 1: everyone against the boss, all at once
    results = await asyncio.gather(*(run_fight(ctx, db, g, c, boss, False, True) for c in challengers))
    slayers, lines = [], []
    for c, winner in zip(challengers, results):
        if winner is not None and winner.id == c.id:
            slayers.append(c)
            lines.append(f"✅ {c.display_name} beat the boss")
        else:
            lines.append(f"❌ {c.display_name} lost to the boss")

    # phase 2: the slayers duel each other in a bracket. A draw is settled by a coin toss.
    random.shuffle(slayers)
    rnd = list(slayers)
    while len(rnd) > 1:
        pairs = [(rnd[i], rnd[i + 1]) for i in range(0, len(rnd) - 1, 2)]
        bye = [rnd[-1]] if len(rnd) % 2 else []
        winners = await asyncio.gather(*(run_fight(ctx, db, g, a, b) for a, b in pairs))
        nxt = [w if w is not None else random.choice((a, b)) for (a, b), w in zip(pairs, winners)]
        rnd = nxt + bye
    champion = rnd[0] if rnd else None

    # payouts
    if champion is None:
        await db.add(g, boss.id, pool)
        summary = f"👑 Nobody beat **{boss.display_name}**. The boss takes **{fmt(pool, g)}**."
    else:
        others = [s for s in slayers if s.id != champion.id]
        champ_cut = pool * CHAMPION_SHARE // 100
        if others:
            each = (pool - champ_cut) // len(others)
            for s in others:
                await db.add(g, s.id, each)
            champ_cut = pool - each * len(others)
        await db.add(g, champion.id, champ_cut)
        share = f"{fmt(champ_cut, g)} (champion)" + (f", others {fmt(each, g)} each" if others else "")
        summary = f"🏆 **{champion.display_name}** is the champion: {share}."

    await ctx.send(embed=card(ctx.author, "👑 Gauntlet", summary, [("Results", "\n".join(lines))],
                              footer=f"Pot {fmt(pool, g)}", color=LIVE))
