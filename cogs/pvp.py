import activity
import bounty_market
import config
import asyncio
import random

import discord
from discord.ext import commands

from config import fmt
from duel_logic import (HEAVY_COST, HELP, MAX_ENERGY, MAX_ROUNDS, MOVES, START_ENERGY, START_HEALS, START_HP,
                        resolve)
from config import (PETS, SHOP_ITEMS, WILD_PET_MAX_LEVEL, WILD_PET_SPAWN_MIN_LEVEL, WILD_PET_SPAWN_MAX_LEVEL,
                    PET_HELPER_SHARE, pet_max_level, pet_stats_at, wild_pet_stats)
import banmatch
from activegames import MULTI_SECONDS, SOLO_SECONDS, cancel_task, track, untrack
from animation import play_result
from gamefmt import INFO, LIVE, LOSS, PUSH, WIN, card
from favourites import MakeRoomView, sell_candidates, sell_value
from utils import NO_FUNDS, Bet, award_pet_xp, best_gear_ids, best_pet_level, game_cooldown, group_help

ROUND_SECONDS = MULTI_SECONDS        # against another member: a random move is played for whoever is too slow
WILD_ROUND_SECONDS = SOLO_SECONDS   # against a wild pet: too slow and it gets away


class ChallengeView(discord.ui.View):
    """Base for 'X challenges Y' prompts: only the opponent can answer. Subclasses implement start()."""
    one_at_a_time = True        # a double click on Accept must not take both stakes twice

    def __init__(self, db, guild_id: int, challenger: discord.Member, opponent: discord.Member, bet: int):
        super().__init__(timeout=60)
        self.db, self.guild_id = db, guild_id
        self.challenger, self.opponent, self.bet = challenger, opponent, bet
        self.message: discord.Message | None = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.opponent.id:
            await interaction.response.send_message("This challenge isn't for you.", ephemeral=True)
            return False
        return True

    async def start(self, interaction: discord.Interaction):
        raise NotImplementedError

    @discord.ui.button(label="Accept", style=discord.ButtonStyle.success)
    async def accept(self, interaction: discord.Interaction, button: discord.ui.Button):
        blocked = await banmatch.join_reason(self.db, self.guild_id, self.opponent.id, pvp=True, host=self.challenger.id)
        if blocked:
            return await interaction.response.send_message(blocked, ephemeral=True)
        # Hold both stakes up front so nobody can spend them mid-game
        if not await self.db.remove(self.guild_id, self.opponent.id, self.bet):
            return await interaction.response.send_message(NO_FUNDS, ephemeral=True)
        if not await self.db.remove(self.guild_id, self.challenger.id, self.bet):
            await self.db.add(self.guild_id, self.opponent.id, self.bet)  # refund
            self.stop()
            return await interaction.response.edit_message(
                content=None, embed=card(None, "Challenge", f"❌ {self.challenger.mention} can no longer afford it.",
                                         color=LOSS), view=None)
        self.stop()
        await self.start(interaction)

    @discord.ui.button(label="Decline", style=discord.ButtonStyle.danger)
    async def decline(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(
            content=None, embed=card(None, "Challenge", f"❌ {self.opponent.mention} declined.", color=LOSS), view=None)

    async def on_timeout(self):
        if self.message:
            await self.message.edit(content=None, embed=card(None, "Challenge", "⏱️ Expired.", color=PUSH), view=None)


def hp_bar(hp: int, max_hp: int = START_HP) -> str:
    filled = max(0, round(hp / max_hp * 10))
    return "🟩" * filled + "🟥" * (10 - filled)


class DuelFightView(discord.ui.View):
    """Turn based duel. Each round both fighters secretly pick a move, then it resolves."""

    def __init__(self, db, guild_id: int, p1: discord.Member, p2: discord.Member, bet: int, stats: dict,
                 title: str = "⚔️ Duel"):
        """stats[user id] = {name, max_hp, bonus, armour, kit} (kit is a line of text about their gear)."""
        super().__init__(timeout=None)
        self.db, self.g, self.bet, self.title = db, guild_id, bet, title
        self.players = (p1, p2)
        self.stats = stats
        self.refresh_gear()
        self.hp = {p.id: stats[p.id]["max_hp"] for p in self.players}
        self.energy = {p.id: START_ENERGY for p in self.players}
        self.heals = {p.id: START_HEALS for p in self.players}
        self.afk = {p.id: 0 for p in self.players}
        self.choices: dict[int, str] = {}
        self.round = 1
        self.log = "Pick a move."
        self.done = False
        self.message: discord.Message | None = None
        self.timer: asyncio.Task | None = None
        self.round_seconds = ROUND_SECONDS
        for key, label in MOVES.items():
            name, _, rest = label.partition(" ")
            button = discord.ui.Button(label=rest, emoji=name,
                                       style=discord.ButtonStyle.danger if key in ("strike", "heavy")
                                       else discord.ButtonStyle.success if key == "heal"
                                       else discord.ButtonStyle.secondary)
            button.callback = self.make_callback(key)
            self.add_item(button)

    # ----- gear -----

    def refresh_gear(self):
        """Work out each fighter's weapon and armour bonus (and the kit line) from the gear they're using now."""
        bonus, armour = [], []
        for p in self.players:
            st = self.stats[p.id]
            w, a = (SHOP_ITEMS[i] if i else None for i in (st["gear"]["weapon"], st["gear"]["armour"]))
            bonus.append(st["base_bonus"] + (w[3] if w else 0))
            armour.append(a[3] if a else 0)
            st["kit"] = st["prefix"] + gear_text((w[0], w[1], w[3]) if w else None, (a[0], a[1], a[3]) if a else None)
        self.bonus, self.armour = tuple(bonus), tuple(armour)

    async def wear(self, m1: str, m2: str) -> tuple[list[tuple], list[tuple]]:
        """Gear is used up whenever a strike or heavy strike is done (the attacker's weapon) or taken (the target's
        armour), even if it was blocked or dodged. Returns (broken, worn): broken is (player, slot, item id, replacement
        item id or None) and worn is (player, slot, item id) for gear that just reached the point where it can break."""
        attacks = ("strike", "heavy")
        p1, p2 = self.players
        used = []
        if m1 in attacks:
            used += [(p1, "weapon"), (p2, "armour")]
        if m2 in attacks:
            used += [(p2, "weapon"), (p1, "armour")]
        broken, worn = [], []
        self.low_gear = []          # (player, item) for gear that is down to its last few uses this round
        for player, slot in used:
            st = self.stats[player.id]
            item = st["gear"][slot]
            if not item or st.get("wild"):     # a wild pet's armour is its own, it doesn't wear out
                continue
            result = await self.db.item_use(self.g, player.id, item)
            if result == "broke":
                activity.other(self.g, f"🔨 {player.mention}'s {item.replace('_', ' ')} broke")
                st["owned"].discard(item)
                nxt = best_gear_ids(st["owned"], st["pet"])[slot]
                st["gear"][slot] = nxt
                broken.append((player, slot, item, nxt))
            elif result == "worn":
                worn.append((player, slot, item))
            elif result == "low":
                self.low_gear.append((player, item))
        return broken, worn

    async def break_animation(self, interaction: discord.Interaction | None, broken: list[tuple]):
        """Show gear breaking in the middle of the fight."""
        if interaction is not None:
            await interaction.response.defer()      # the animation edits the message itself
        for player, slot, item, nxt in broken:
            name, emoji = SHOP_ITEMS[item][0], SHOP_ITEMS[item][1]
            who = player.display_name
            frames = [f"⚠️ **{who}'s {emoji} {name}** is cracking…",
                      f"💥 **{who}'s {emoji} {name}** shatters!",
                      f"🔄 **{who}** switches to {SHOP_ITEMS[nxt][1]} **{SHOP_ITEMS[nxt][0]}**." if nxt
                      else f"🫳 **{who}** has no {slot} left and fights on without it."]
            for frame in frames:
                e = self.embed(discord.Color.red())
                e.add_field(name="💥 Gear", value=frame, inline=False)
                await self.message.edit(embeds=[e, *self.extra_embeds(discord.Color.red())])
                await asyncio.sleep(0.9)

    # ----- display -----

    def other(self, uid: int) -> discord.Member:
        return self.players[1] if self.players[0].id == uid else self.players[0]

    def panel(self, p) -> tuple[str, str]:
        """One fighter's field: name, health bar, energy, heals, gear and status."""
        hp = self.hp[p.id]
        status = "✅ locked in" if p.id in self.choices and not self.done else ""
        st = self.stats[p.id]
        return (st["name"], f"❤️ {max(hp, 0)}/{st['max_hp']} {hp_bar(hp, st['max_hp'])}\n"
                            f"⚡ {self.energy[p.id]}/{MAX_ENERGY}  💚 {self.heals[p.id]}\n{st['kit']}\n{status}")

    def visible_players(self) -> tuple:
        """The fighters shown in the main embed. Extra embeds (see extra_embeds) show the rest."""
        return self.players

    def extra_embeds(self, color=None) -> list[discord.Embed]:
        return []

    def embed(self, color=None) -> discord.Embed:
        fields = [self.panel(p) for p in self.visible_players()]
        footer = " • ".join(x for x in (f"Pot {fmt(self.bet * 2, self.g)}" if self.bet else "",
                                        "" if self.done else f"{self.round_seconds}s per round") if x)
        return card(None, f"{self.title} • round {self.round}/{MAX_ROUNDS}", self.log, fields, footer or None,
                    color or discord.Color.orange())

    def all_embeds(self, color=None) -> list[discord.Embed]:
        """Everything the fight message shows: the main embed, then any extra embeds."""
        return [self.embed(color), *self.extra_embeds(color)]
    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id not in self.hp:
            await interaction.response.send_message("You're not in this duel.", ephemeral=True)
            return False
        return True

    # ----- rounds -----

    def start_timer(self):
        for p in self.players:
            if p.id:                        # a wild pet has no account to track
                track(self.g, p.id, self)
        cancel_task(self.timer)
        self.timer = asyncio.create_task(self.round_timer(self.round))

    def stop(self):
        for p in self.players:
            if p.id:
                untrack(self.g, p.id, self)
        super().stop()

    def legal_moves(self, uid: int) -> list[str]:
        moves = ["strike", "guard", "dodge"]
        if self.energy[uid] >= HEAVY_COST:
            moves.append("heavy")
        if self.heals[uid] > 0:
            moves.append("heal")
        return moves

    async def round_timer(self, round_no: int):
        try:
            await asyncio.sleep(self.round_seconds)
        except asyncio.CancelledError:
            return
        if self.done or self.round != round_no:
            return
        await self.on_idle()

    async def on_idle(self):
        """Someone didn't move in time: a random move they can play is played for them."""
        for p in self.players:
            if p.id not in self.choices:
                self.afk[p.id] += 1
                self.choices[p.id] = random.choice(self.legal_moves(p.id))
        await self.resolve_round(None)

    async def abort(self, reason: str = "Game aborted.", quitter: int | None = None) -> bool:
        """quit/forcequit: the quitter loses and the other fighter takes the pot."""
        loser = next((p for p in self.players if p.id == quitter), None)
        if self.done or loser is None:
            return False
        self.log += f"\n🚪 {loser.display_name} quit."
        await self.finish(None, self.other(loser.id), "")
        return True

    def make_callback(self, move: str):
        async def callback(interaction: discord.Interaction):
            uid = interaction.user.id
            if self.done:
                return await interaction.response.send_message("This duel is over.", ephemeral=True)
            if uid in self.choices:
                return await interaction.response.send_message("You already locked in this round.", ephemeral=True)
            if move == "heavy" and self.energy[uid] < HEAVY_COST:
                return await interaction.response.send_message(
                    f"Heavy needs {HEAVY_COST} energy. You have {self.energy[uid]}.", ephemeral=True)
            if move == "heal" and self.heals[uid] <= 0:
                return await interaction.response.send_message("You're out of heals.", ephemeral=True)
            self.choices[uid] = move
            self.afk[uid] = 0
            if len(self.choices) < 2:
                await interaction.response.send_message("✅", ephemeral=True)
                return await self.message.edit(embeds=self.all_embeds())
            await self.resolve_round(interaction)
        return callback

    async def resolve_round(self, interaction: discord.Interaction | None):
        if self.done:
            return
        cancel_task(self.timer)
        p1, p2 = self.players
        m1, m2 = self.choices[p1.id], self.choices[p2.id]
        for p, m in ((p1, m1), (p2, m2)):
            if m == "heavy":
                self.energy[p.id] -= HEAVY_COST
            elif m == "heal":
                self.heals[p.id] -= 1
        d1, d2, h1, h2, text = resolve(m1, m2, self.bonus, self.armour)
        self.hp[p1.id] = min(self.stats[p1.id]["max_hp"], self.hp[p1.id] - d1 + h1)
        self.hp[p2.id] = min(self.stats[p2.id]["max_hp"], self.hp[p2.id] - d2 + h2)
        text = text.replace("{A}", f"**{p1.display_name}**").replace("{B}", f"**{p2.display_name}**")
        self.log = (f"{p1.display_name}: {MOVES[m1]} | {p2.display_name}: {MOVES[m2]}\n{text}\n"
                    f"{p1.display_name} {'-' + str(d1) if d1 else ''}{' +' + str(h1) if h1 else ''}"
                    f" | {p2.display_name} {'-' + str(d2) if d2 else ''}{' +' + str(h2) if h2 else ''}").replace("  ", " ")

        broken, worn = await self.wear(m1, m2)
        for player, slot, item in worn:
            self.log += f"\n⚠️ {player.display_name}'s {SHOP_ITEMS[item][1]} {SHOP_ITEMS[item][0]} is badly worn and could break at any time."
        for player, item in self.low_gear:
            self.log += f"\n🔧 {player.display_name}'s {SHOP_ITEMS[item][1]} {SHOP_ITEMS[item][0]} has only a few uses left."
        if broken:
            self.refresh_gear()
            for player, slot, item, nxt in broken:
                self.log += f"\n💥 {player.display_name}'s {SHOP_ITEMS[item][1]} {SHOP_ITEMS[item][0]} broke!"
            await self.break_animation(interaction, broken)
            interaction = None      # the interaction was used up by the animation; edit the message directly from here
        if self.done:               # someone quit while the round was being worked out: that already settled the bets
            return

        forfeit = [p for p in self.players if self.afk[p.id] >= 2]
        loser = None
        if len(forfeit) == 1:
            loser = forfeit[0]
            self.log += f"\n⏰ {loser.display_name} stopped responding and forfeits!"
        elif len(forfeit) == 2:
            return await self.finish(interaction, None, "⏰ Nobody is responding. Both bets are refunded.")
        elif self.hp[p1.id] <= 0 or self.hp[p2.id] <= 0:
            if self.hp[p1.id] <= 0 and self.hp[p2.id] <= 0:
                return await self.finish(interaction, None, "💀 Double knockout! Both bets are refunded.")
            loser = p1 if self.hp[p1.id] <= 0 else p2
        elif self.round >= MAX_ROUNDS:
            if self.hp[p1.id] == self.hp[p2.id]:
                return await self.finish(interaction, None, "🤝 Dead even after the last round. Both bets are refunded.")
            loser = p1 if self.hp[p1.id] < self.hp[p2.id] else p2
        if loser:
            return await self.finish(interaction, self.other(loser.id), "")

        for p in self.players:
            self.energy[p.id] = min(MAX_ENERGY, self.energy[p.id] + 1)
        self.choices.clear()
        self.round += 1
        self.start_timer()
        await self.repost(interaction)

    async def repost(self, interaction):
        """Post the fight as a new message each round and delete the previous round's message."""
        if interaction is not None:
            await interaction.response.defer()
        old = self.message
        channel = old.channel if old is not None else interaction.channel
        self.message = await channel.send(embeds=self.all_embeds(), view=self)
        if old is not None:
            try:
                await old.delete()
            except discord.HTTPException:
                try:                       # no permission to delete: at least take its buttons off
                    await old.edit(view=None)
                except discord.HTTPException:
                    pass

    async def finish(self, interaction, winner: discord.Member | None, note: str):
        if self.done:
            return
        self.done = True
        self.stop()
        cancel_task(self.timer)
        if winner:
            note = f"🏆 **{winner.display_name}** wins {fmt(self.bet * 2, self.g)}!"
        xp_lines = []
        for p in self.players:        # in a pet duel both pets earn XP, double for the winner
            pet_id = self.stats[p.id].get("pet_id")
            if pet_id:
                line = await award_pet_xp(self.db, self.g, p.id, pet_id, bool(winner) and winner.id == p.id,
                                          owner=p.display_name)
                if line:
                    xp_lines.append(line)
        if xp_lines:
            note += "\n" + "\n".join(xp_lines)
        self.log += f"\n\n{note}"
        e = self.embed(discord.Color.gold() if winner else discord.Color.greyple())
        try:
            # Show the result first so Discord gets its answer in time; the payout follows
            await play_result(interaction, self.message, e.title or "Result", e)
        finally:
            if winner:
                await self.db.add(self.g, winner.id, self.bet * 2)
                loser = self.players[1] if winner.id == self.players[0].id else self.players[0]
                await bounty_market.on_result(self.db, self.g, winner.id, loser.id,
                                              "pet duel" if self.title == "🐾 Pet Duel" else "duel")
            else:
                for p in self.players:
                    await self.db.add(self.g, p.id, self.bet)
        if getattr(self, "rematch", None) and self.message is not None:
            # offer the same game again with the same bet: either player can ask, and the other one must accept
            try:
                offer = RematchView(self)
                offer.message = await self.message.channel.send(
                    f"Want a rematch? Same bet: {fmt(self.bet, self.g)}.", view=offer,
                    allowed_mentions=discord.AllowedMentions.none())
            except discord.HTTPException:
                pass


REMATCH_SECONDS = 60


class RematchView(discord.ui.View):
    """Shown after a duel. Either player can ask for a rematch with the same bet, and the other player still has to
    accept it. Asking for one uses the same game cooldown as starting a duel."""

    def __init__(self, fight):
        super().__init__(timeout=REMATCH_SECONDS)
        self.fight = fight
        self.players = (fight.players[0], fight.players[1])
        self.used = False
        self.message: discord.Message | None = None

    @discord.ui.button(label="Rematch", emoji="🔁", style=discord.ButtonStyle.primary)
    async def rematch(self, interaction: discord.Interaction, button: discord.ui.Button):
        me = interaction.user
        if me.id not in {p.id for p in self.players}:
            return await interaction.response.send_message("Only the two players can ask for a rematch.", ephemeral=True)
        if self.used:
            return await interaction.response.send_message("That rematch has already been asked for.", ephemeral=True)
        view_cls, command_name = self.fight.rematch
        command = interaction.client.get_command(command_name)
        if command is not None:
            wait = interaction.client.cooldowns.take(self.fight.g, me.id, command)
            if wait:
                from cooldowns import retry_text
                return await interaction.response.send_message(
                    f"You can ask for a rematch in **{retry_text(wait)}**.", ephemeral=True)
        self.used = True
        self.stop()
        button.disabled = True
        await interaction.response.edit_message(view=self)
        opponent = self.players[1] if me.id == self.players[0].id else self.players[0]
        challenge = view_cls(self.fight.db, self.fight.g, me, opponent, self.fight.bet)
        challenge.message = await interaction.channel.send(
            content=opponent.mention, view=challenge,
            embed=card(me, "Rematch", f"{opponent.mention}, accept the rematch?",
                       [("Bet each", fmt(self.fight.bet, self.fight.g))], color=INFO))

    async def on_timeout(self):
        for child in self.children:
            child.disabled = True
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass


def gear_text(weapon, armour, sign_w="+", sign_a="-") -> str:
    parts = [f"{weapon[1]} {weapon[0]} {sign_w}{weapon[2]}" if weapon else "", f"{armour[1]} {armour[0]} {sign_a}{armour[2]}" if armour else ""]
    return " | ".join(x for x in parts if x) or "No gear"


class DuelView(ChallengeView):
    async def start(self, interaction: discord.Interaction):
        stats = {}
        for p in (self.challenger, self.opponent):
            owned = await self.db.items_owned(self.guild_id, p.id)
            stats[p.id] = {"name": p.display_name, "max_hp": START_HP, "owned": owned, "pet": False,
                           "gear": best_gear_ids(owned), "base_bonus": 0, "prefix": "", "kit": ""}
        fight = DuelFightView(self.db, self.guild_id, self.challenger, self.opponent, self.bet, stats)
        fight.rematch = (DuelView, "duel")
        await interaction.response.edit_message(
            content=f"{self.challenger.mention} vs {self.opponent.mention}",
            embeds=fight.all_embeds(), view=fight,
        )
        fight.message = interaction.message
        fight.start_timer()


class PetDuelView(ChallengeView):
    """Same fight, but each side fights with their strongest pet. Rarer and higher level pets have more health, hit
    harder and take less damage (config.pet_stats_at), and pet gear from the shop adds to that. Both pets earn XP."""

    async def start(self, interaction: discord.Interaction):
        stats, best = {}, {}
        for p in (self.challenger, self.opponent):
            best[p.id] = await best_pet_level(self.db, self.guild_id, p.id)
            if best[p.id] is None:      # sold or traded their last pet after the challenge was sent
                for q in (self.challenger, self.opponent):
                    await self.db.add(self.guild_id, q.id, self.bet)
                return await interaction.response.edit_message(content=None, embed=card(
                    None, "🐾 Pet Duel", f"❌ {p.mention} has no pet to fight with. Both bets are refunded.", color=PUSH),
                    view=None)
        for p in (self.challenger, self.opponent):
            pet_id, level = best[p.id]
            name, emoji, rarity = PETS[pet_id]
            hp, atk = pet_stats_at(rarity, level)
            owned = await self.db.items_owned(self.guild_id, p.id)
            stats[p.id] = {"name": f"{emoji} {name} Lv {level} ({p.display_name})", "max_hp": hp, "owned": owned,
                           "pet": True, "pet_id": pet_id,
                           "gear": best_gear_ids(owned, pet=True), "base_bonus": atk,
                           "prefix": f"{rarity} Lv {level} | ⚔️ +{atk}\n", "kit": ""}
        fight = DuelFightView(self.db, self.guild_id, self.challenger, self.opponent, self.bet, stats, "🐾 Pet Duel")
        fight.rematch = (PetDuelView, "pet duel")
        await interaction.response.edit_message(
            content=f"{self.challenger.mention} vs {self.opponent.mention}",
            embeds=fight.all_embeds(), view=fight,
        )
        fight.message = interaction.message
        fight.start_timer()


# ---------- Wild pet encounters (exploration) ----------


class WildFoe:
    """A wild pet on the other side of the fight. It has no Discord account, so it has a fixed id and picks its own moves."""
    id = 0

    def __init__(self, name: str):
        self.display_name = name
        self.mention = name


class WildEncounterView(DuelFightView):
    """You fight a wild pet with your own gear. Win and it joins your collection. Lose or draw and it gets away.
    It fights at its max level stats times WILD_PET_BOOST (config.wild_pet_stats). A pet you tame starts at a random level from 1 to 5."""

    no_stake = True     # nobody bet on it, so a BAN match doesn't have to wait for it

    def __init__(self, db, guild_id: int, player: discord.Member, owned: set[str], pet_id: str,
                 helper: tuple[str, int] | None = None):
        name, emoji, rarity = PETS[pet_id]
        level = random.randint(WILD_PET_SPAWN_MIN_LEVEL, min(WILD_PET_SPAWN_MAX_LEVEL, pet_max_level(rarity)))
        hp, atk = wild_pet_stats(rarity, level)
        foe = WildFoe(f"{emoji} Wild {name} Lv {level}")
        # A pet you own fights alongside you: it adds part of its attack to yours for this fight
        helper_line, helper_atk = "", 0
        if helper is not None:
            h_pid, h_level = helper
            h_name, h_emoji, h_rarity = PETS[h_pid]
            _, h_atk = pet_stats_at(h_rarity, h_level)
            helper_atk = int(h_atk * PET_HELPER_SHARE + 0.5)
            helper_line = f"🐾 {h_emoji} {h_name} Lv {h_level} helps | ⚔️ +{helper_atk}\n"
        wild_armour = None
        if random.random() < config.WILD_ARMOUR_CHANCE:
            wild_armour = random.choices(list(config.WILD_ARMOUR_WEIGHTS),
                                         weights=list(config.WILD_ARMOUR_WEIGHTS.values()))[0]
        stats = {
            player.id: {"name": player.display_name, "max_hp": START_HP, "owned": owned, "pet": False,
                        "gear": best_gear_ids(owned), "base_bonus": helper_atk, "prefix": helper_line, "kit": ""},
            foe.id: {"name": foe.display_name, "max_hp": hp, "owned": set(), "pet": True, "wild": True,
                     "gear": {"weapon": None, "armour": wild_armour}, "base_bonus": atk,
                     "prefix": f"Wild {rarity} Lv {level} | ⚔️ +{atk}\n", "kit": ""},
        }
        super().__init__(db, guild_id, player, foe, 0, stats, "🐾 Wild encounter")
        self.player, self.foe, self.pet_id, self.level = player, foe, pet_id, level
        self.round_seconds = WILD_ROUND_SECONDS

    def visible_players(self) -> tuple:
        return (self.player,)

    def extra_embeds(self, color=None) -> list[discord.Embed]:
        """The wild pet's own embed: its health, energy and gear, separate from yours."""
        name, value = self.panel(self.foe)
        return [card(None, "🐾 Wild pet", None, [(name, value)], None, color or discord.Color.orange())]

    async def on_idle(self):
        """You didn't move in time: the wild pet gets away."""
        await self.finish(None, self.foe, "")

    def foe_pick(self) -> str:
        moves = {"strike": 40, "guard": 20, "dodge": 15}
        if self.energy[self.foe.id] >= HEAVY_COST:
            moves["heavy"] = 15
        if self.heals[self.foe.id] > 0:
            moves["heal"] = 10
        return random.choices(list(moves), weights=list(moves.values()))[0]

    def start_timer(self):
        # The wild pet locks in its move at the start of every round, so only you have to pick
        if not self.done and self.foe.id not in self.choices:
            self.choices[self.foe.id] = self.foe_pick()
        super().start_timer()

    async def finish(self, interaction, winner, note: str):
        if self.done:
            return
        self.done = True
        self.stop()
        cancel_task(self.timer)
        name, emoji, rarity = PETS[self.pet_id]
        held, limit = await self.db.pet_slots(self.g, self.player.id)
        offer = None
        if winner is self.player and held >= limit:
            cands = await sell_candidates(self.db, self.g, self.player.id)
            if cands:    # offer to sell the worst pet to make room (favourites and exotics are never offered)
                caught = random.randint(1, WILD_PET_MAX_LEVEL)
                value = await sell_value(self.db, self.g, cands[0][0], cands[0][2])
                note = f"🏆 You beat the wild {name}, but your pets are full ({held}/{limit})."
                offer = MakeRoomView(self.db, self.g, self.player, self.pet_id, caught, held, limit, cands[0], value,
                                     options=cands)
            else:
                note = f"🏆 You beat the wild {name}, but your pets are full ({held}/{limit}), so it wandered off."
        elif winner is self.player:
            caught = random.randint(1, WILD_PET_MAX_LEVEL)
            owned = await self.db.pet_add(self.g, self.player.id, self.pet_id, level=caught)
            activity.other(self.g, f"🐾 {self.player.mention} tamed a wild {name} (level {caught})")
            extra = f" You now have **{owned}**." if owned > 1 else " It's a new addition to your collection."
            note = f"🏆 You beat the wild {name} and tamed it! It starts at level {caught}.{extra}"
        else:
            note = f"💨 The wild {name} got away."
        self.log += f"\n\n{note}"
        color = discord.Color.gold() if winner is self.player else discord.Color.greyple()
        e = self.embed(color)
        await play_result(interaction, self.message, e.title or "Result", e, extra=self.extra_embeds(color))
        if offer is not None and self.message is not None:
            offer.message = await self.message.channel.send(content=self.player.mention, view=offer)


async def start_wild_encounter(ctx: commands.Context, db, pet_id: str, owned: set[str]):
    g, uid = ctx.guild.id, ctx.author.id
    collection = await db.pet_collection(g, uid)
    helper = None
    if collection:
        h_pid = random.choice(list(collection))
        h_level = (await db.pet_levels(g, uid)).get(h_pid, (1, 0, 0))[0]
        helper = (h_pid, h_level)
    name, emoji, rarity = PETS[pet_id]
    view = WildEncounterView(db, g, ctx.author, owned, pet_id, helper)
    view.message = await ctx.send(content=ctx.author.mention, embeds=view.all_embeds(), view=view)
    view.start_timer()


# ---------- Rock paper scissors ----------

BEATS = {"rock": "scissors", "paper": "rock", "scissors": "paper"}
EMOJI = {"rock": "🪨", "paper": "📄", "scissors": "✂️"}


class RPSPlayView(discord.ui.View):
    """Both players secretly lock in a choice; the result is revealed when both have."""

    def __init__(self, db, guild_id: int, p1: discord.Member, p2: discord.Member, bet: int):
        super().__init__(timeout=MULTI_SECONDS)
        self.db, self.guild_id, self.p1, self.p2, self.bet = db, guild_id, p1, p2, bet
        self.choices: dict[int, str] = {}
        self.message: discord.Message | None = None
        self.done = False
        for p in (p1, p2):
            track(guild_id, p.id, self)

    def stop(self):
        for p in (self.p1, self.p2):
            untrack(self.guild_id, p.id, self)
        super().stop()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id not in (self.p1.id, self.p2.id):
            await interaction.response.send_message("You're not in this match.", ephemeral=True)
            return False
        return True

    async def pick(self, interaction: discord.Interaction, choice: str):
        """A pick from a player's private panel. The panel is answered there; the result goes on the match message."""
        uid = interaction.user.id
        if self.done:
            return await interaction.response.edit_message(content="That round is already over.", view=None)
        if uid in self.choices:
            return await interaction.response.edit_message(content="You already locked in your pick.", view=None)
        self.choices[uid] = choice
        waiting = " Waiting for your opponent..." if len(self.choices) < 2 else ""
        await interaction.response.edit_message(content=f"You locked in {EMOJI[choice]} **{choice}**.{waiting}",
                                                view=None)
        if len(self.choices) == 2:
            await self.settle()

    async def settle(self, interaction: discord.Interaction | None = None, quitter: int | None = None):
        if self.done:
            return
        self.done = True
        self.stop()
        refund_both, winner = False, None
        if quitter is not None:
            winner = self.p2 if quitter == self.p1.id else self.p1
            loser = self.p1 if winner is self.p2 else self.p2
            line, color, fields = f"🚪 {loser.display_name} quit. 🏆 **{winner.display_name}** wins " \
                                  f"**{fmt(self.bet * 2, self.guild_id)}**!", WIN, []
        else:
            c1, c2 = self.choices[self.p1.id], self.choices[self.p2.id]
            fields = [(self.p1.display_name, EMOJI[c1]), (self.p2.display_name, EMOJI[c2])]
            if c1 == c2:
                refund_both = True
                line, color = "🤝 Tie! Bets returned.", PUSH
            else:
                winner = self.p1 if BEATS[c1] == c2 else self.p2
                line, color = f"🏆 **{winner.display_name}** wins **{fmt(self.bet * 2, self.guild_id)}**!", WIN
        e = card(None, "✊ Rock paper scissors", line, fields, f"Pot {fmt(self.bet * 2, self.guild_id)}", color)
        try:
            # Show the result first so Discord gets its answer in time; the payout follows
            await play_result(interaction, self.message, e.title or "Result", e)
        finally:
            if refund_both:
                await self.db.add(self.guild_id, self.p1.id, self.bet)
                await self.db.add(self.guild_id, self.p2.id, self.bet)
            else:
                await self.db.add(self.guild_id, winner.id, self.bet * 2)
                loser = self.p2 if winner is self.p1 else self.p1
                await bounty_market.on_result(self.db, self.guild_id, winner.id, loser.id, "rock paper scissors")

    async def abort(self, reason: str = "Game aborted.", quitter: int | None = None) -> bool:
        if self.done or quitter not in (self.p1.id, self.p2.id):
            return False
        await self.settle(quitter=quitter)
        return True

    # The pick buttons live on a private panel, not on this shared message. Discord shows the button you clicked on a
    # shared message, so Rock/Paper/Scissors buttons here let the other player see what you chose.
    @discord.ui.button(label="Choose your move", emoji="✊", style=discord.ButtonStyle.primary)
    async def choose(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id in self.choices:
            return await interaction.response.send_message("You already locked in your pick.", ephemeral=True)
        await interaction.response.send_message("Pick your move. Only you can see this.", view=RPSPickView(self),
                                                ephemeral=True)

    async def on_timeout(self):
        """Too slow: a random pick is made for whoever hasn't locked one in."""
        for p in (self.p1, self.p2):
            self.choices.setdefault(p.id, random.choice(list(EMOJI)))
        await self.settle()


class RPSPickView(discord.ui.View):
    """One player's private Rock / Paper / Scissors panel, sent as a message only they can see."""

    def __init__(self, play: RPSPlayView):
        super().__init__(timeout=MULTI_SECONDS)
        self.play = play

    @discord.ui.button(label="Rock", emoji="🪨", style=discord.ButtonStyle.secondary)
    async def rock(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.play.pick(interaction, "rock")

    @discord.ui.button(label="Paper", emoji="📄", style=discord.ButtonStyle.secondary)
    async def paper(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.play.pick(interaction, "paper")

    @discord.ui.button(label="Scissors", emoji="✂️", style=discord.ButtonStyle.secondary)
    async def scissors(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.play.pick(interaction, "scissors")


class RPSChallengeView(ChallengeView):
    async def start(self, interaction: discord.Interaction):
        play = RPSPlayView(self.db, self.guild_id, self.challenger, self.opponent, self.bet)
        e = card(None, "✊ Rock paper scissors", f"{self.challenger.mention} vs {self.opponent.mention}",
                 [("Pot", fmt(self.bet * 2, self.guild_id))], color=LIVE)
        await interaction.response.edit_message(content=None, embed=e, view=play)
        play.message = interaction.message


async def start_challenge(bot, ctx: commands.Context, user: discord.Member, bet: int, view_cls, text: str):
    """Post an Accept/Decline challenge to another member."""
    if user.bot or user.id == ctx.author.id:
        ctx.bot.cooldowns.reset(ctx)
        return await ctx.send("Pick a different member.", ephemeral=True)
    db, g = bot.db, ctx.guild.id
    if await db.balance(g, ctx.author.id) < bet:
        ctx.bot.cooldowns.reset(ctx)
        return await ctx.send(NO_FUNDS, ephemeral=True)
    view = view_cls(db, g, ctx.author, user, bet)
    game = text.replace("**", "").rstrip("!")
    view.message = await ctx.send(content=user.mention, view=view, embed=card(
        ctx.author, game, f"{user.mention}, accept?", [("Bet each", fmt(bet, g))], color=INFO))


class PvP(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def challenge(self, ctx: commands.Context, user: discord.Member, bet: int, view_cls, text: str):
        await start_challenge(self.bot, ctx, user, bet, view_cls, text)

    @commands.hybrid_command(description="Challenge a member to a turn based duel for coins")
    @commands.guild_only()
    @game_cooldown()
    async def duel(self, ctx: commands.Context, user: discord.Member, bet: Bet):
        await self.challenge(ctx, user, bet, DuelView, "⚔️ **Duel!**")

    @commands.hybrid_group(name="rock", description="Rock games")
    @commands.guild_only()
    async def rock(self, ctx: commands.Context):
        await group_help(ctx)

    @rock.group(name="paper", description="Rock paper...")
    @commands.guild_only()
    async def rock_paper(self, ctx: commands.Context):
        await group_help(ctx)

    @rock_paper.command(name="scissors", description="Play rock paper scissors against another member")
    @commands.guild_only()
    @game_cooldown()
    async def rock_paper_scissors(self, ctx: commands.Context, user: discord.Member, bet: Bet):
        await self.challenge(ctx, user, bet, RPSChallengeView, "✊ **Rock Paper Scissors!**")


async def setup(bot):
    await bot.add_cog(PvP(bot))
