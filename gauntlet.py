"""PvP gauntlet: one player is the boss. The boss's health, attack and armour scale with how many players attack it.
Everyone else fights the boss at the same time, in one fight. If the boss falls, the survivors fight each other from
the condition they are in (health, energy, heals and gear carry over). Weapons and armour wear down as they are used.
Everyone puts in the same bet. The champion takes CHAMPION_SHARE of the pot and the runner-up takes the rest. The boss
gets BOSS_WINNINGS_BONUS percent on top of whatever they win, for taking the hits."""
import asyncio
import random

import discord

from activegames import MULTI_SECONDS, track, untrack
from cogs.pvp import gear_text
from config import SHOP_ITEMS, fmt
from duel_logic import HEAVY_COST, MAX_ENERGY, MAX_ROUNDS, MOVES, START_ENERGY, START_HEALS, START_HP, resolve
from gamefmt import LIVE, card
from utils import best_gear_ids

CHAMPION_SHARE = 70             # percent of the pot
MIN_PLAYERS = 3
ROUND_SECONDS = MULTI_SECONDS
MAX_TOTAL_ROUNDS = MAX_ROUNDS * 2   # if nobody has fallen by then, the highest health left wins
BOSS_STAT_STEP = 0.5            # boss stats = 1 + this for each challenger (3 players = 2 challengers = 2x)
BOSS_WINNINGS_BONUS = 8         # percent extra on the boss's winnings, paid by the house for the hits they take
ATTACKS = ("strike", "heavy")


def boss_multiplier(challengers: int) -> float:
    return 1 + BOSS_STAT_STEP * challengers


class Fighter:
    def __init__(self, member: discord.Member, mult: float, owned: set, gear: dict):
        self.member = member
        self.id = member.id
        self.name = member.display_name
        self.mult = mult
        self.owned = owned
        self.gear = gear                       # {"weapon": item id or None, "armour": item id or None}
        self.max_hp = round(START_HP * mult)
        self.hp = self.max_hp
        self.energy = START_ENERGY
        self.heals = START_HEALS
        self.alive = True
        self.bonus = self.armour = 0
        self.refresh_stats()

    def refresh_stats(self):
        """Attack and armour from the gear being used right now, scaled by the boss multiplier."""
        w = SHOP_ITEMS[self.gear["weapon"]][3] if self.gear.get("weapon") else 0
        a = SHOP_ITEMS[self.gear["armour"]][3] if self.gear.get("armour") else 0
        self.bonus, self.armour = round(w * self.mult), round(a * self.mult)

    def gear_line(self) -> str:
        w, a = self.gear.get("weapon"), self.gear.get("armour")
        weapon = (SHOP_ITEMS[w][0], SHOP_ITEMS[w][1], self.bonus) if w else None
        armour = (SHOP_ITEMS[a][0], SHOP_ITEMS[a][1], self.armour) if a else None
        return gear_text(weapon, armour)


async def make_fighter(db, guild_id: int, member: discord.Member, mult: float) -> Fighter:
    owned = set(await db.items_owned(guild_id, member.id))
    gear = best_gear_ids(owned)
    return Fighter(member, mult, owned, {"weapon": gear.get("weapon"), "armour": gear.get("armour")})


class GauntletFight(discord.ui.View):
    """One message, shared by everyone in the gauntlet. Each round every fighter still standing picks a move in
    secret, then all picks resolve together."""

    def __init__(self, db, guild_id: int, fighters: list[Fighter], boss_id: int | None, title: str = "👑 Gauntlet"):
        super().__init__(timeout=None)
        self.db, self.g, self.title = db, guild_id, title
        self.fighters = {f.id: f for f in fighters}
        self.order = [f.id for f in fighters]
        self.boss_id = boss_id
        self.knocked_out: list[Fighter] = []     # in the order they fell; the last one is the runner-up
        self.round = 1
        self.picks: dict[int, str] = {}
        self.resolving = False
        self.done = False
        self.log = "Pick a move. Everyone fights the boss at once."
        self.message: discord.Message | None = None
        self.timer: asyncio.Task | None = None
        self.result: asyncio.Future = asyncio.get_running_loop().create_future()
        for key, label in MOVES.items():
            name, _, rest = label.partition(" ")
            button = discord.ui.Button(
                label=rest, emoji=name,
                style=discord.ButtonStyle.danger if key in ATTACKS
                else discord.ButtonStyle.success if key == "heal" else discord.ButtonStyle.secondary)
            button.callback = self.make_callback(key)
            self.add_item(button)

    # ----- state -----

    def alive(self) -> list[Fighter]:
        return [self.fighters[i] for i in self.order if self.fighters[i].alive]

    def boss_standing(self) -> bool:
        return self.boss_id is not None and self.fighters[self.boss_id].alive

    def pairs(self) -> list[tuple[Fighter, Fighter]]:
        """While the boss stands, every challenger fights the boss and nobody else. After the boss falls, the
        survivors fight each other, every pair at once."""
        live = self.alive()
        if self.boss_standing():
            boss = self.fighters[self.boss_id]
            return [(boss, f) for f in live if f.id != boss.id]
        return [(live[i], live[j]) for i in range(len(live)) for j in range(i + 1, len(live))]

    def legal(self, f: Fighter, move: str) -> bool:
        if move == "heavy" and f.energy < HEAVY_COST:
            return False
        if move == "heal" and f.heals <= 0:
            return False
        return True

    def all_picked(self) -> bool:
        return all(f.id in self.picks for f in self.alive())

    # ----- buttons -----

    def make_callback(self, move: str):
        async def callback(interaction: discord.Interaction):
            await self.pick(interaction, move)
        return callback

    async def pick(self, interaction: discord.Interaction, move: str):
        f = self.fighters.get(interaction.user.id)
        if self.done:
            return await interaction.response.send_message("This gauntlet is over.", ephemeral=True)
        if f is None or not f.alive:
            return await interaction.response.send_message("You're not fighting in this gauntlet any more.",
                                                           ephemeral=True)
        if not self.legal(f, move):
            why = "You need 2 energy for a heavy blow." if move == "heavy" else "You have no heals left."
            return await interaction.response.send_message(why, ephemeral=True)
        self.picks[f.id] = move
        await interaction.response.send_message(f"You picked {MOVES[move]}. Waiting for the others.", ephemeral=True)
        if self.all_picked() and not self.resolving:
            await self.resolve_round()

    # ----- gear -----

    async def wear(self, a: Fighter, b: Fighter, move_a: str, move_b: str) -> list[str]:
        """Gear is used up when it is used in a strike: the attacker's weapon and the target's armour, even if the
        blow is blocked or dodged. Returns the messages for gear that broke or is badly worn."""
        used = []
        if move_a in ATTACKS:
            used += [(a, "weapon"), (b, "armour")]
        if move_b in ATTACKS:
            used += [(b, "weapon"), (a, "armour")]
        notes = []
        for f, slot in used:
            item = f.gear.get(slot)
            if not item:
                continue
            result = await self.db.item_use(self.g, f.id, item)
            name = SHOP_ITEMS[item][0]
            if result == "broke":
                f.owned.discard(item)
                nxt = best_gear_ids(f.owned)[slot]
                f.gear[slot] = nxt
                f.refresh_stats()
                switch = f" and switches to {SHOP_ITEMS[nxt][0]}" if nxt else " and has nothing left in that slot"
                notes.append(f"🔨 **{f.name}**'s {name} broke{switch}.")
            elif result == "worn":
                notes.append(f"⚠️ **{f.name}**'s {name} is badly worn.")
        return notes

    # ----- rounds -----

    def start_timer(self):
        for f in self.alive():
            track(self.g, f.id, self)
        if self.timer and self.timer is not asyncio.current_task():
            self.timer.cancel()             # (the round timer itself may be the task calling in here)
        self.timer = asyncio.create_task(self.round_timer(self.round))

    async def round_timer(self, rnd: int):
        await asyncio.sleep(ROUND_SECONDS)
        if self.done or self.round != rnd or self.resolving:
            return
        for f in self.alive():             # whoever is too slow gets a random move
            if f.id not in self.picks:
                self.picks[f.id] = random.choice([m for m in MOVES if self.legal(f, m)])
        await self.resolve_round()

    async def flash(self):
        """Briefly show that the round is being resolved, before the result appears."""
        if self.message is None:
            return
        try:
            e = self.embed()
            e.description = f"⚔️ Resolving round {self.round}…"
            await self.message.edit(embed=e, view=None)
        except discord.HTTPException:
            return
        await asyncio.sleep(1.2)

    async def resolve_round(self):
        if self.resolving or self.done:
            return
        self.resolving = True
        try:
            await self.flash()
            live = self.alive()
            dmg = {f.id: 0 for f in live}
            heal = {f.id: 0 for f in live}
            lines, wear_notes = [], []
            pairs = self.pairs()
            for a, b in pairs:
                da, db_, ha, hb, text = resolve(self.picks[a.id], self.picks[b.id],
                                                bonus=(a.bonus, b.bonus), armour=(a.armour, b.armour))
                dmg[a.id] += da
                dmg[b.id] += db_
                heal[a.id] = max(heal[a.id], ha)     # a heal counts once per round, however many fights it's in
                heal[b.id] = max(heal[b.id], hb)
                lines.append(text.replace("{A}", a.name).replace("{B}", b.name))
            for a, b in pairs:
                wear_notes += await self.wear(a, b, self.picks[a.id], self.picks[b.id])
            live = [f for f in live if f.alive]     # someone may have quit meanwhile, and has already fallen

            for f in live:
                move = self.picks[f.id]
                f.hp = min(f.max_hp, f.hp - dmg[f.id] + heal[f.id])
                if move == "heavy":
                    f.energy -= HEAVY_COST
                if move == "heal":
                    f.heals -= 1
                f.energy = min(MAX_ENERGY, f.energy + 1)

            falling = [f for f in live if f.hp <= 0]
            random.shuffle(falling)             # fighters who fall in the same round are ordered at random
            for f in falling:
                f.alive, f.hp = False, 0
            if falling and not self.alive():    # everyone fell together: one of them is kept standing at 1 HP
                revived = falling.pop(0)
                revived.alive, revived.hp = True, 1
            for f in falling:
                self.knocked_out.append(f)
                lines.append(f"💀 **{f.name}** falls!")

            self.log = "\n".join(lines + wear_notes) or "Nothing lands."
            self.picks.clear()
            self.round += 1
            await self.advance()
        finally:
            self.resolving = False
        if not self.done and len(self.alive()) <= 1:    # the last opponent quit while the result was being shown
            await self.finish()

    async def abort(self, reason: str, user_id: int) -> bool:
        """A player who quits (or is forced out) falls in the fight. Returns True if they were still fighting."""
        f = self.fighters.get(user_id)
        if self.done or f is None or not f.alive or len(self.alive()) <= 1:    # the last one standing has won
            return False
        f.alive, f.hp = False, 0
        self.knocked_out.append(f)
        self.log = f"🚪 **{f.name}** left the fight."
        if self.resolving:      # a round is being worked out: it still needs this pick, and carries the fight on itself
            return True
        self.picks.pop(user_id, None)
        if self.all_picked() and len(self.alive()) > 1:
            await self.resolve_round()
        else:
            await self.advance()
        return True

    async def advance(self):
        """After a round (or someone leaving): finish if the fight is decided, otherwise carry on."""
        if len(self.alive()) <= 1 or self.round > MAX_TOTAL_ROUNDS:
            return await self.finish()
        self.start_timer()
        await self.refresh()

    async def finish(self):
        if self.done:
            return
        self.done = True
        live = self.alive()
        if len(live) == 1:
            champion = live[0]
        else:                                   # out of rounds: highest health wins, the rest fall lowest first
            live.sort(key=lambda f: (f.hp, random.random()), reverse=True)
            champion = live[0]
            for f in reversed(live[1:]):
                f.alive = False
                self.knocked_out.append(f)
        if self.timer and self.timer is not asyncio.current_task():
            self.timer.cancel()
        for f in self.fighters.values():
            untrack(self.g, f.id, self)
        placings = [champion] + list(reversed(self.knocked_out))
        self.log += f"\n\n🏆 **{champion.name}** wins the gauntlet!"
        await self.refresh()
        if not self.result.done():
            self.result.set_result(placings)

    # ----- display -----

    def embed(self, color=LIVE) -> discord.Embed:
        boss = self.fighters[self.boss_id] if self.boss_id is not None else None
        if self.done:
            phase = "Finished"
        elif self.boss_standing():
            phase = f"Everyone fights the boss, **{boss.name}**"
        else:
            phase = "The boss has fallen. The survivors fight each other"
        e = discord.Embed(title=self.title, description=f"{phase}\nRound {self.round}", color=color)
        for i in self.order:
            f = self.fighters[i]
            name = ("👑 " if boss and f.id == boss.id else "") + f.name
            if not f.alive:
                value = "💀 Knocked out"
            else:
                state = "✅ locked in" if f.id in self.picks else "…"
                value = f"❤️ {f.hp}/{f.max_hp} • ⚡ {f.energy} • 💚 {f.heals} • {state}\n{f.gear_line()}"
            e.add_field(name=name, value=value, inline=False)
        e.add_field(name="Last round", value=self.log[:1024], inline=False)
        return e

    async def refresh(self):
        if self.message is None:
            return
        try:
            if self.done:
                await self.message.edit(embed=self.embed(discord.Color.gold()), view=None)
            else:
                await self.message.edit(embed=self.embed(), view=self)
        except discord.HTTPException:
            pass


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
        return await ctx.send(embed=card(ctx.author, "👑 Gauntlet",
                                   f"❌ Not enough players could pay (need {MIN_PLAYERS}). Stakes returned.", color=LIVE))
    players = paid
    pool = bet * len(players)

    boss = random.choice(players)
    mult = boss_multiplier(len(players) - 1)
    fighters = [await make_fighter(db, g, p, mult if p.id == boss.id else 1) for p in players]
    await ctx.send(embed=card(ctx.author, "👑 Gauntlet",
                              f"👑 **{boss.display_name}** is the boss. Their health, attack and armour scale with the "
                              f"number of challengers: **{mult:g}x** here. Everyone else fights them at once. If the "
                              "boss falls, the survivors fight each other from where they stand.",
                              [("Pot", fmt(pool, g)), ("Players", str(len(players)))], color=LIVE))

    fight = GauntletFight(db, g, fighters, boss.id)
    fight.message = await ctx.send(content=" ".join(p.mention for p in players), embed=fight.embed(), view=fight)
    fight.start_timer()
    placings = [f.member for f in await fight.result]
    champion, runner_up = placings[0], placings[1]

    champ_cut = pool * CHAMPION_SHARE // 100
    runner_cut = pool - champ_cut
    await db.add(g, champion.id, champ_cut)
    await db.add(g, runner_up.id, runner_cut)

    extra = 0
    if boss.id == champion.id:
        extra = champ_cut * BOSS_WINNINGS_BONUS // 100
    elif boss.id == runner_up.id:
        extra = runner_cut * BOSS_WINNINGS_BONUS // 100
    if extra:
        await db.add(g, boss.id, extra)

    lines = [f"{i}. {m.display_name}" for i, m in enumerate(placings, 1)]
    summary = (f"🏆 **{champion.display_name}** is the champion: {fmt(champ_cut, g)}. "
               f"**{runner_up.display_name}** takes {fmt(runner_cut, g)}.")
    if extra:
        summary += f"\n👑 The boss gets a bonus of {fmt(extra, g)} for taking the hits."
    await ctx.send(embed=card(ctx.author, "👑 Gauntlet", summary,
                              [("Placings", "\n".join(lines))], footer=f"Pot {fmt(pool, g)}", color=LIVE))
