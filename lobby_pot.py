"""Shared pots for the lobby version of a casino game. Everyone in the lobby antes the same bet, and the best hand or
roll takes the pot. The house keeps the same cut as the shared roulette (house edge, less the extra house edge)."""
from animation import reveal
from config import EXTRA_HOUSE_EDGE, fmt, house_edge


async def take_stakes(bot, guild_id: int, players, bet: int) -> bool:
    """Take the same bet from everyone. If one of them can't cover it, everyone already charged gets it back."""
    taken = []
    for p in players:
        if not await bot.db.remove(guild_id, p.id, bet):
            for q in taken:
                await bot.db.add(guild_id, q.id, bet)
            return False
        taken.append(p)
    return True


def house_take(pot: int) -> int:
    """What the winners share out of the pot. The rest is the house's."""
    return int(pot * house_edge() * (1 - EXTRA_HOUSE_EDGE))


def best_of(scores: dict) -> list:
    """The members with the highest score (ties all win), in the order they joined."""
    top = max(scores.values())
    return [m for m, s in scores.items() if s == top]


async def split_pot(bot, guild_id: int, winners, pot: int) -> dict:
    """Pay the winners their share of the pot. The first winner gets any coins that don't divide evenly.
    Returns what each winner was paid."""
    total = house_take(pot)
    share, extra = divmod(total, len(winners))
    paid = {}
    for i, w in enumerate(winners):
        amount = share + (extra if i == 0 else 0)
        await bot.db.add(guild_id, w.id, amount)
        paid[w] = amount
    return paid


async def play_shared_pot(ctx, bot, players, bet: int, game: str, results: dict, scores: dict, show, frames: list[str]):
    """One round for the whole lobby. results: member -> what they got (cards or dice). scores: member -> comparable
    value, higher wins. show: turns a result into the text for its field. Everyone is charged first, then paid."""
    g = ctx.guild.id
    if not await take_stakes(bot, g, players, bet):
        return await ctx.send(f"Someone in the lobby can't cover the {fmt(bet, g)} bet, so nobody was charged.",
                              ephemeral=False)
    pot = bet * len(players)
    winners = best_of(scores)
    paid = await split_pot(bot, g, winners, pot)
    names = ", ".join(w.display_name for w in winners)
    line = f"🏆 **{names}** takes the pot" if len(winners) == 1 else f"🤝 Split between **{names}**"
    fields = [(p.display_name + (" 🏆" if p in winners else ""), show(results[p])) for p in players]
    net = paid.get(ctx.author, 0) - bet
    await reveal(ctx, game, frames, line, net, fields, footer=f"Ante {fmt(bet, g)} each • Pot {fmt(pot, g)}")
