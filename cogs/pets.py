from reminders import remind_card

import config
from config import pet_sell_value
import activity
import petgain
import random
import re
from typing import Literal, Optional

import discord
from discord import app_commands
from discord.ext import commands

from cogs.economy import human_time
from cogs.pvp import PetDuelView, start_challenge, start_wild_encounter
from favourites import offer_make_room, ping_favourites
from gamefmt import INFO, PUSH, safe_emoji
from lobby import closing_view
from utils import roll_pet
from cogs.shop import price_button
from config import (apply_pet_boost, is_unsellable_pet, ADVENTURE_PAY_MULT, TRAIN_FACTOR, work_range, MAX_CUSTOM_PETS, MERCHANT_OFFERS, MERCHANT_PRICE_MULT,
                    PET_DUEL_STATS, PET_LEVEL_STAT_STEP, PET_MAX_LEVEL, PET_XP_LIMITS, PETS, RARITIES, custom_guild, fmt,
                    pet_level_mult, pets_for, pet_max_level, pet_stats_at, pet_hidden_bonus, PET_BONUS, PET_PAY_BOOST)
from utils import buy_retry_wait, mark_buy_try
from qol_rules import spare_plan, valid_nickname
from utils import Bet, best_pet, game_cooldown, hidden_pet_bonus, parse_amount, pet_pay_boost

CUSTOM_EMOJI_RE = re.compile(r"^<a?:[A-Za-z0-9_]{2,32}:(\d{15,25})>$")


RarityName = Literal["Common", "Uncommon", "Rare", "Epic", "Legendary", "Exotic"]


def custom_pets_of(guild_id: int) -> dict:
    return {p: v for p, v in PETS.items() if custom_guild(p) == guild_id}


def find_pet(guild_id: int, name: str) -> str | None:
    wanted = name.strip().casefold()
    return next((p for p, v in pets_for(guild_id).items() if v[0].casefold() == wanted), None)


def pet_info_lines(pid: str, level: int, count: int, best_rarity: str | None) -> list[str]:
    """What a pet you own is and does: its level, duel stats and each boost it gives. best_rarity is the rarity of
    your best pet (it sets the exploration and adventure pay boost). Pure, so it can be tested without Discord."""
    _, emoji, rarity = PETS[pid]
    max_level = pet_max_level(rarity)
    level = max(1, min(level, max_level))
    hp, atk = pet_stats_at(rarity, level)
    chance, multiple = PET_BONUS[rarity]
    command, hidden = pet_hidden_bonus(pid)
    pay = PET_PAY_BOOST[rarity]
    best = " (your best pet right now)" if best_rarity == rarity else ""
    return [
        f"**Rarity:** {RARITIES[rarity][1]} {rarity} • **Owned:** ×{count}",
        f"**Level:** {level}/{max_level}",
        f"**Duel stats:** {hp} HP, +{atk} attack",
        f"**Pet bonus:** {chance:.0%} chance on each `work` and `daily`, paying 50–100% of up to {multiple:.0%} of the base rate",
        f"**Pay boost:** +{pay:.0%} exploration and adventure pay while it's your best pet{best}",
        f"**Hidden bonus:** +{hidden:.0%} of your `{command}` pay",
    ]


def find_custom(guild_id: int, name: str) -> str | None:
    pid = find_pet(guild_id, name)
    return pid if pid and custom_guild(pid) == guild_id else None


def new_pet_id(guild_id: int, name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:24] or "pet"
    pid, n = f"c{guild_id}:{slug}", 2
    while pid in PETS:
        pid, n = f"c{guild_id}:{slug}{n}", n + 1
    return pid


def roll_offers(guild_id: int, count: int = MERCHANT_OFFERS, boost: dict | None = None,
                pet_boost: float = 0.0) -> list[str]:
    """Random Rare or better pets. Tier odds are the same weights as finding a pet while working.
    boost multiplies the odds of a tier (the roaming merchant uses it to favour higher tiers a little).
    pet_boost raises the Epic and Legendary odds exactly, as finding a pet does."""
    tiers = list(MERCHANT_PRICE_MULT)
    weights = [RARITIES[t][0] * (boost or {}).get(t, 1) for t in tiers]
    total = sum(weights)
    probs = apply_pet_boost(tiers, [w / total for w in weights], pet_boost)
    known = pets_for(guild_id)
    offers: list[str] = []
    for _ in range(count * 50):                                   # bounded, so an empty tier can't hang the command
        if len(offers) >= count:
            break
        tier = random.choices(tiers, weights=probs)[0]           # exact tier odds, as when finding a pet
        pool = [p for p, v in known.items() if v[2] == tier and p not in offers]
        if pool:
            offers.append(random.choice(pool))
    return offers


class MerchantView(discord.ui.LayoutView):
    """The pet merchant's stock for one person. Each pet can be bought once."""

    def __init__(self, db, guild_id: int, user: discord.Member, offers: list[str], base: int):
        super().__init__(timeout=900)
        self.db, self.g, self.user, self.offers = db, guild_id, user, offers
        self.prices = {p: db.merchant_price(guild_id, p) for p in offers}
        self.sold: set[str] = set()
        self.expired = False
        self.message: discord.Message | None = None
        self.build()

    def build(self):
        self.clear_items()
        total = sum(RARITIES[t][0] for t in MERCHANT_PRICE_MULT)
        odds = ", ".join(f"{RARITIES[t][1]} {t} {RARITIES[t][0] / total:.1%}" for t in MERCHANT_PRICE_MULT)
        parts = [discord.ui.TextDisplay(f"## 🐾 Pet Merchant\nRare, Epic and Legendary pets. Chance per slot: {odds}. "
                                        "This stock is yours to buy from, and he won't be back for 36 hours.")]
        for pet_id in self.offers:
            name, emoji, rarity = PETS[pet_id]
            hp, atk = PET_DUEL_STATS[rarity]
            sold = pet_id in self.sold
            if sold or self.expired:
                button = discord.ui.Button(label="Sold" if sold else "Gone", style=discord.ButtonStyle.secondary,
                                           disabled=True)
            else:
                button = discord.ui.Button(style=discord.ButtonStyle.success, **price_button(self.g, self.prices[pet_id]))
                button.callback = self.buy_callback(pet_id)
            parts.append(discord.ui.Separator())
            parts.append(discord.ui.Section(f"{emoji} **{name}**\n-# {RARITIES[rarity][1]} {rarity} | "
                                            f"❤️ {hp} ⚔️ +{atk} in pet duels at level {PET_MAX_LEVEL}", accessory=button))
        self.add_item(discord.ui.Container(*parts, accent_colour=discord.Colour.gold()))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user.id:
            await interaction.response.send_message("This stock was brought out for someone else. "
                                                    "Use `pet merchant` yourself.", ephemeral=False)
            return False
        return True

    def buy_callback(self, pet_id: str):
        async def callback(interaction: discord.Interaction):
            name, emoji, rarity = PETS[pet_id]
            price = self.prices[pet_id]
            if pet_id in self.sold:
                return await interaction.response.send_message("That one is already sold.", ephemeral=False)
            held, limit = await self.db.pet_slots(self.g, self.user.id)
            if held >= limit:
                def claim() -> bool:
                    if pet_id in self.sold:
                        return False
                    self.sold.add(pet_id)
                    return True

                async def bought():
                    activity.other(self.g, f"🛒 {self.user.mention} bought a {RARITIES[rarity][1]} **{name}** "
                                           f"from the pet merchant")
                    self.build()

                if await offer_make_room(interaction, self.db, self.g, self.user, pet_id, held, limit, price,
                                         claim, lambda: self.sold.discard(pet_id), bought, deferred=False):
                    return
                return await interaction.response.send_message(
                    f"Your pets are full ({held}/{limit}). Buy a **Pet Pouch** from the shop to hold more.",
                    ephemeral=False)
            wait = buy_retry_wait(self.g, self.user.id, pet_id)
            if wait:
                return await interaction.response.send_message(
                    f"You can try to buy the {name} again in {wait}s.", ephemeral=False, delete_after=5)
            mark_buy_try(self.g, self.user.id, pet_id)
            if not await self.db.remove(self.g, self.user.id, price):
                return await interaction.response.send_message(
                    f"The {name} costs {fmt(price, self.g)} and you don't have enough.", ephemeral=False, delete_after=5)
            owned = await self.db.pet_add(self.g, self.user.id, pet_id)
            activity.other(self.g, f"🛒 {self.user.mention} bought a {RARITIES[rarity][1]} **{name}** from the pet merchant")
            self.sold.add(pet_id)
            self.build()
            await interaction.response.edit_message(view=self)
            extra = f" You now have **{owned}**." if owned > 1 else ""
            await interaction.followup.send(f"{emoji} You bought a {RARITIES[rarity][1]} **{name}** for "
                                            f"{fmt(price, self.g)}!{extra}", ephemeral=False)
        return callback

    async def on_timeout(self):
        self.expired = True
        self.build()
        if self.message:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass


CUSTOM_EMOJI_PARTS = re.compile(r"^<(a?):([A-Za-z0-9_]{2,32}):(\d{15,25})>$")


def _button_emoji(guild_id: int):
    """The server's currency as a button emoji. Buttons can't show <:name:id> markup in their label."""
    sym = config.symbol(guild_id)
    m = CUSTOM_EMOJI_PARTS.match(sym)
    if m:
        return discord.PartialEmoji(name=m.group(2), id=int(m.group(3)), animated=bool(m.group(1)))
    return None if sym.isascii() else sym


class SellView(discord.ui.LayoutView):
    """Asked before selling a pet. Nothing is sold until the Sell button is pressed."""
    one_at_a_time = True        # a double click must not pay twice for one pet

    def __init__(self, db, guild_id: int, user: discord.Member, pet_id: str, level: int, value: int):
        super().__init__(timeout=60)
        self.db, self.g, self.user = db, guild_id, user
        self.pet_id, self.level, self.value = pet_id, level, value
        self.done = False
        self.message: discord.Message | None = None
        name, emoji, rarity = PETS[pet_id]
        text = (f"## Sell a pet?\n{emoji} **{name}** (level {level}, {RARITIES[rarity][1]} {rarity})\n"
                f"You'll get **{fmt(value, guild_id)}** for one copy. This can't be undone.")
        sell = discord.ui.Button(label=f"Sell for {value:,}", emoji=_button_emoji(guild_id), style=discord.ButtonStyle.danger)
        cancel = discord.ui.Button(label="Keep it", style=discord.ButtonStyle.secondary)
        sell.callback = self._sell
        cancel.callback = self._cancel
        self.add_item(discord.ui.Container(discord.ui.TextDisplay(text), discord.ui.ActionRow(sell, cancel),
                                           accent_colour=discord.Colour.red()))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user.id:
            await interaction.response.send_message("This sale is for someone else.", ephemeral=False)
            return False
        return True

    async def _finish(self, interaction: discord.Interaction, text: str):
        self.done = True
        self.stop()
        # an empty edit is refused on this kind of message, so the prompt becomes a card with the result
        await interaction.response.edit_message(view=closing_view(text, INFO))

    async def _sell(self, interaction: discord.Interaction):
        if self.done:
            return await interaction.response.send_message("This sale is over.", ephemeral=False)
        self.done = True
        # acknowledge straight away: Discord only allows 3 seconds, and the database work below can take longer
        await interaction.response.defer()
        # the pet may have been favourited or sold since the prompt: then nothing is taken and nothing is paid
        level = await self.db.pet_take(self.g, self.user.id, self.pet_id)
        if level is None:
            return await self._finish(interaction, "You can't sell that one any more.")
        if level != self.level:         # the price was for the level it had when you were asked
            await self.db.pet_give(self.g, self.user.id, self.pet_id, level)
            return await self._finish(interaction, "That pet's level changed, so it wasn't sold. Try again for its new price.")
        await self.db.add(self.g, self.user.id, self.value)
        name, emoji, _ = PETS[self.pet_id]
        activity.other(self.g, f"💰 {self.user.mention} sold a level {self.level} {name} for {fmt(self.value, self.g)}")
        await self._finish(interaction, f"💰 Sold {emoji} **{name}** for **{fmt(self.value, self.g)}**.")

    async def _cancel(self, interaction: discord.Interaction):
        if self.done:
            return await interaction.response.send_message("This sale is over.", ephemeral=False)
        await self._finish(interaction, "👋 Kept it.")

    async def on_timeout(self):
        if self.done:
            return
        self.done = True
        if self.message:
            try:
                await self.message.edit(view=closing_view("⌛ That sale expired. You kept your pet.", PUSH))
            except discord.HTTPException:
                pass


class GiftView(discord.ui.View):
    """A player offers one of their pets to another player. Only the receiver can accept. The giver can cancel.
    The pet only leaves the giver when the receiver accepts."""

    def __init__(self, bot, guild_id: int, giver: discord.Member, receiver: discord.Member, pet_id: str, level: int):
        super().__init__(timeout=config.PET_TRADE_SECONDS)
        self.bot, self.db, self.g = bot, bot.db, guild_id
        self.giver, self.receiver = giver, receiver
        self.pet_id, self.level = pet_id, level
        self.done = False
        self.message: discord.Message | None = None

    def describe(self) -> str:
        name, emoji, _ = PETS[self.pet_id]
        return (f"🎁 {self.giver.mention} offers {emoji} **{name}** (level {self.level}) to {self.receiver.mention}. "
                f"{self.receiver.mention}, accept or decline.")

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id not in (self.giver.id, self.receiver.id):
            await interaction.response.send_message("This gift isn't yours.", ephemeral=True)
            return False
        return True

    async def _execute(self) -> str:
        g, db = self.g, self.db
        held, limit = await db.pet_slots(g, self.receiver.id)
        if held >= limit:
            return f"🎁 Not sent: {self.receiver.mention}'s pets are full ({held}/{limit}). {self.giver.mention} keeps the pet."
        level = await db.pet_take(g, self.giver.id, self.pet_id)     # the pet leaves the giver only now
        if level is None:
            return f"🎁 Not sent: {self.giver.mention} no longer has that pet, or it's a favourite."
        await db.pet_give(g, self.receiver.id, self.pet_id, level)
        name, emoji, _ = PETS[self.pet_id]
        activity.other(g, f"🎁 {self.giver.mention} gave a level {level} {name} to {self.receiver.mention}")
        return f"🎁 {self.giver.mention} gave {emoji} **{name}** (level {level}) to {self.receiver.mention}."

    @discord.ui.button(label="Accept", style=discord.ButtonStyle.success)
    async def accept(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.done:
            return await interaction.response.send_message("This gift is over.", ephemeral=True)
        if interaction.user.id != self.receiver.id:
            return await interaction.response.send_message("Only the player being given the pet can accept.",
                                                           ephemeral=True)
        self.done = True
        self.stop()
        text = await self._execute()
        await interaction.response.edit_message(content=text, view=None)

    @discord.ui.button(label="Decline", style=discord.ButtonStyle.danger)
    async def decline(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.done:
            return await interaction.response.send_message("This gift is over.", ephemeral=True)
        who = "declined" if interaction.user.id == self.receiver.id else "cancelled"
        self.done = True
        self.stop()
        await interaction.response.edit_message(content=f"❌ Gift {who}. {self.giver.mention} keeps the pet.", view=None)

    async def on_timeout(self):
        self.done = True
        if self.message is not None:
            try:
                await self.message.edit(content="⌛ That gift offer expired. The pet stays with its owner.", view=None)
            except discord.HTTPException:
                pass


class SpareSellView(discord.ui.LayoutView):
    """Asked before ,pet sellspares. Nothing is sold until the button is pressed. The plan is worked out again on
    the press, so a pet that changed in the meantime isn't sold by mistake."""
    one_at_a_time = True        # a double click must not pay twice for the same pets

    def __init__(self, cog, guild_id: int, user: discord.Member, plan: list[tuple[str, int, int]], total: int):
        super().__init__(timeout=60)
        self.cog, self.g, self.user = cog, guild_id, user
        self.done = False
        self.message: discord.Message | None = None
        rows = "\n".join(f"{PETS[pid][1]} **{PETS[pid][0]}** ×{copies}" for pid, copies, _ in plan)
        text = (f"## Sell your spare pets?\n{rows}\n"
                f"You'll get **{fmt(total, guild_id)}**. One copy of each pet is kept. This can't be undone.")
        sell = discord.ui.Button(label=f"Sell for {total:,}", style=discord.ButtonStyle.danger)
        keep = discord.ui.Button(label="Keep them", style=discord.ButtonStyle.secondary)
        sell.callback = self._sell
        keep.callback = self._keep
        self.add_item(discord.ui.Container(discord.ui.TextDisplay(text), discord.ui.ActionRow(sell, keep),
                                           accent_colour=discord.Colour.red()))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user.id:
            await interaction.response.send_message("This sale is for someone else.", ephemeral=False)
            return False
        return True

    async def _finish(self, interaction: discord.Interaction, text: str):
        self.done = True
        self.stop()
        await interaction.response.edit_message(view=closing_view(text, INFO))

    async def _sell(self, interaction: discord.Interaction):
        if self.done:
            return await interaction.response.send_message("This sale is over.", ephemeral=False)
        self.done = True
        await interaction.response.defer()
        db = self.cog.bot.db
        plan = spare_plan(await db.pet_list(self.g, self.user.id), await db.user_favourites(self.g, self.user.id),
                          pets_for(self.g), is_unsellable_pet)
        if not plan:
            return await self._finish(interaction, "There are no spare pets left to sell.")
        total, sold = 0, 0
        base = db.settings(self.g)["base_rate"]
        for pid, copies, level in plan:
            value = pet_sell_value(base, pid, level, db.merchant_price(self.g, pid))
            for _ in range(copies):
                if await db.pet_take(self.g, self.user.id, pid) is None:
                    break
                total += value
                sold += 1
        await db.add(self.g, self.user.id, total)
        activity.other(self.g, f"💰 {self.user.mention} sold {sold} spare pet{'s' if sold != 1 else ''} for {fmt(total, self.g)}")
        await self._finish(interaction, f"💰 Sold **{sold}** spare pet{'s' if sold != 1 else ''} for **{fmt(total, self.g)}**.")

    async def _keep(self, interaction: discord.Interaction):
        if self.done:
            return await interaction.response.send_message("This sale is over.", ephemeral=False)
        await self._finish(interaction, "👋 Kept them all.")

    async def on_timeout(self):
        if self.done:
            return
        self.done = True
        if self.message:
            try:
                await self.message.edit(view=closing_view("⌛ That sale expired. You kept your pets.", PUSH))
            except discord.HTTPException:
                pass


class UndoGrantView(discord.ui.View):
    """Shown under an admin's ,pet grant for 60 seconds: one press takes the pet back."""

    def __init__(self, db, guild_id: int, admin: discord.Member, member: discord.Member, pet_id: str):
        super().__init__(timeout=60)
        self.db, self.g, self.admin, self.member, self.pet_id = db, guild_id, admin, member, pet_id
        self.message: discord.Message | None = None

    @discord.ui.button(label="Undo this gift", emoji="↩️", style=discord.ButtonStyle.secondary)
    async def undo(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.admin.id:
            return await interaction.response.send_message("Only the admin who gave it can undo it.", ephemeral=True)
        self.stop()
        button.disabled = True
        if (await self.db.pet_collection(self.g, self.member.id)).get(self.pet_id, 0) < 1:
            return await interaction.response.edit_message(content="That pet is no longer with the member.", view=None)
        await self.db.pet_remove_one(self.g, self.member.id, self.pet_id)
        name, emoji, _ = PETS[self.pet_id]
        await interaction.response.edit_message(content=f"↩️ Took back the {emoji} **{name}** from {self.member.display_name}.",
                                                view=None)

    async def on_timeout(self):
        for child in self.children:
            child.disabled = True
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass


class Pets(commands.Cog):
    """Pets are found at random while exploring (/exploration)."""

    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_command(description="See your pet collection (or someone else's)")
    @commands.guild_only()
    async def pets(self, ctx: commands.Context, user: Optional[discord.Member] = None, *, options: str = ""):
        """Options, in any order: level or name to sort; favourites or duplicates to filter. E.g. ,pets level dupes"""
        user = user or ctx.author
        g, db = ctx.guild.id, self.bot.db
        collection = {pid: n for pid, n in (await db.pet_collection(g, user.id)).items() if pid in pets_for(g)}
        if not collection:
            who = "You don't" if user == ctx.author else f"**{user.display_name}** doesn't"
            return await ctx.send(f"{who} have any pets yet. Keep exploring, you might find one!")

        words = {w.lower() for w in options.split()}
        owned = dict(collection)
        if words & {"favourites", "favorites"}:
            favourites = await db.user_favourites(g, user.id)
            owned = {pid: n for pid, n in owned.items() if pid in favourites}
        if words & {"duplicates", "dupes"}:
            owned = {pid: n for pid, n in owned.items() if n > 1}

        levels = await db.pet_levels(g, user.id)
        nicknames = await db.nickname_map(g, user.id)

        def label(pid: str) -> str:
            return f"{nicknames[pid]} ({PETS[pid][0]})" if pid in nicknames else PETS[pid][0]

        def level_of(pid: str) -> int:
            return min(levels[pid][0], pet_max_level(PETS[pid][2]))

        def line(pid: str) -> str:
            return f"{PETS[pid][1]} {label(pid)} ×{owned[pid]} • Lv {level_of(pid)}"

        embed = discord.Embed(title=f"🐾 {user.display_name}'s pets", color=discord.Color.gold())
        if not owned:
            embed.description = "No pets match those filters."
        elif words & {"level", "name"}:
            by_level = "level" in words
            order = sorted(owned, key=(lambda p: -level_of(p)) if by_level else (lambda p: label(p).lower()))
            embed.add_field(name=f"Sorted by {'level' if by_level else 'name'}",
                            value="\n".join(line(p) for p in order)[:1024], inline=False)
        else:
            for rarity in reversed(list(RARITIES)):
                lines = [line(pid) for pid in owned if PETS[pid][2] == rarity]
                if lines:
                    embed.add_field(name=f"{RARITIES[rarity][1]} {rarity}", value="\n".join(sorted(lines)), inline=False)
        held, limit = await db.pet_slots(g, user.id)
        embed.set_footer(text=f"{len(collection)}/{len(pets_for(g))} different pets • {held}/{limit} held")
        await ctx.send(embed=embed)

    @commands.hybrid_group(name="pet", description="Pet duels and the pet merchant")
    @commands.guild_only()
    async def pet(self, ctx: commands.Context):
        # ,pet on its own shows your collection; subcommands (,pet add, ,pet duel...) are handled by discord.py
        await ctx.invoke(self.pets)

    @pet.command(name="nickname", description="Name one of your pets, e.g. Fox = Sly. Write 'clear' to remove the name")
    @commands.guild_only()
    async def pet_nickname(self, ctx: commands.Context, *, text: str):
        g, uid, db = ctx.guild.id, ctx.author.id, self.bot.db
        pet_part, sep, nick = text.partition("=")
        if not sep:
            return await ctx.send(f"Write it as `{db.prefix(g)}pet nickname Fox = Sly`, or `= clear` to remove the name.",
                                  ephemeral=False)
        pid = find_pet(g, pet_part.strip())
        if pid is None:
            return await ctx.send(f"No pet called **{pet_part.strip()}**.", ephemeral=False)
        if (await db.pet_collection(g, uid)).get(pid, 0) < 1:
            return await ctx.send(f"You don't own a **{PETS[pid][0]}**.", ephemeral=False)
        nick = nick.strip()
        if not nick or nick.lower() == "clear":
            await db.nickname_set(g, uid, pid, None)
            return await ctx.send(f"{PETS[pid][1]} **{PETS[pid][0]}** has no nickname now.", ephemeral=False)
        if not valid_nickname(nick):
            return await ctx.send("Nicknames can be up to 16 characters, and can't contain @, < or >.", ephemeral=False)
        await db.nickname_set(g, uid, pid, nick)
        await ctx.send(f"{PETS[pid][1]} **{PETS[pid][0]}** is now called **{nick}**.", ephemeral=False)

    @pet.command(name="sellspares", description="Sell every spare copy of your pets, keeping one of each. Favourites and exotics are kept")
    @commands.guild_only()
    async def pet_sellspares(self, ctx: commands.Context):
        g, uid, db = ctx.guild.id, ctx.author.id, self.bot.db
        plan = spare_plan(await db.pet_list(g, uid), await db.user_favourites(g, uid), pets_for(g), is_unsellable_pet)
        if not plan:
            return await ctx.send("You have no spare pets to sell. Favourites and exotics are always kept, and one copy "
                                  "of each pet stays with you.", ephemeral=False)
        base = db.settings(g)["base_rate"]
        total = sum(pet_sell_value(base, pid, level, db.merchant_price(g, pid)) * copies for pid, copies, level in plan)
        view = SpareSellView(self, g, ctx.author, plan, total)
        view.message = await ctx.send(view=view, ephemeral=False)

    @pet.command(name="duel", description="Challenge a member to a duel between your pets for coins")
    @commands.guild_only()
    @game_cooldown()
    async def pet_duel(self, ctx: commands.Context, user: discord.Member, bet: Bet):
        db, g = self.bot.db, ctx.guild.id
        if await best_pet(db, g, ctx.author.id) is None:
            ctx.bot.cooldowns.reset(ctx)
            return await ctx.send("You need a pet to pet duel. You can find one while exploring.", ephemeral=False)
        if not user.bot and await best_pet(db, g, user.id) is None:
            ctx.bot.cooldowns.reset(ctx)
            return await ctx.send(f"**{user.display_name}** doesn't have a pet yet.", ephemeral=False)
        await start_challenge(self.bot, ctx, user, bet, PetDuelView, "🐾 **Pet Duel!**")

    @pet.command(name="merchant", description="Buy a rare, epic or legendary pet from the traveling merchant")
    @commands.guild_only()
    async def pet_merchant(self, ctx: commands.Context):
        db, g, uid = self.bot.db, ctx.guild.id, ctx.author.id
        left = await db.claim(g, uid, "last_merchant", self.bot.cooldowns.seconds(g, "pet merchant"))
        if left:
            return await ctx.send(view=remind_card(ctx, f"The merchant has moved on. He'll be back in **{human_time(left)}**.", left), ephemeral=False)
        boost_pct = db.best_pet_boost(g, [r.id for r in ctx.author.roles])
        view = MerchantView(db, g, ctx.author, roll_offers(g, pet_boost=boost_pct), db.settings(g)["base_rate"])
        view.message = await ctx.send(view=view)

    @pet.command(name="favourite", description="Favourite a pet you own. It can't be sold to make room, and you're pinged when it appears")
    @commands.guild_only()
    @app_commands.describe(name="The pet's name")
    async def pet_favourite(self, ctx: commands.Context, *, name: str):
        g, uid, db = ctx.guild.id, ctx.author.id, self.bot.db
        pid = find_pet(g, name)
        if pid is None:
            return await ctx.send(f"No pet called **{name}**.", ephemeral=False)
        if (await db.pet_collection(g, uid)).get(pid, 0) < 1:
            return await ctx.send(f"You don't own a **{PETS[pid][0]}**.", ephemeral=False)
        on = await db.pet_favourite_toggle(g, uid, pid)
        emoji, pname = PETS[pid][1], PETS[pid][0]
        if on:
            await ctx.send(f"⭐ {emoji} **{pname}** is a favourite now. It won't be sold to make room, and you'll be pinged when one appears.", ephemeral=False)
        else:
            await ctx.send(f"{emoji} **{pname}** is no longer a favourite.", ephemeral=False)

    @pet.command(name="info", description="See one of your pets: its level, duel stats and boosts")
    @commands.guild_only()
    @app_commands.describe(name="The pet's name")
    async def pet_info(self, ctx: commands.Context, *, name: str):
        g, uid, db = ctx.guild.id, ctx.author.id, self.bot.db
        pid = find_pet(g, name)
        if pid is None:
            return await ctx.send(f"No pet called **{name}**.", ephemeral=False)
        owned = await db.pet_collection(g, uid)
        if owned.get(pid, 0) < 1:
            return await ctx.send(f"You don't own a **{PETS[pid][0]}**. You can only look at pets you have.", ephemeral=False)
        levels = await db.pet_levels(g, uid)
        level = levels[pid][0] if pid in levels else 1
        _, best_rarity = pet_pay_boost(owned)
        embed = discord.Embed(title=f"{PETS[pid][1]} {PETS[pid][0]}",
                              description="\n".join(pet_info_lines(pid, level, owned[pid], best_rarity)),
                              color=discord.Color.gold())
        await ctx.send(embed=embed)

    @pet.command(name="sell", description="Sell one of your pets for part of the pet merchant's price")
    @commands.guild_only()
    @app_commands.describe(name="The pet to sell")
    async def pet_sell(self, ctx: commands.Context, *, name: str):
        g, uid, db = ctx.guild.id, ctx.author.id, self.bot.db
        pid = find_pet(g, name)
        if pid is None:
            return await ctx.send(f"No pet called **{name}**.", ephemeral=False)
        if is_unsellable_pet(pid):
            return await ctx.send(f"**{PETS[pid][0]}** is exotic and can't be sold.", ephemeral=False)
        rows = [r for r in await db.pet_list(g, uid) if r[0] == pid]
        if not rows:
            return await ctx.send(f"You don't own a **{PETS[pid][0]}**.", ephemeral=False)
        if pid in await db.user_favourites(g, uid):
            return await ctx.send(f"**{PETS[pid][0]}** is a favourite. Unfavourite it with `{db.prefix(g)}pet favourite {PETS[pid][0]}` first.",
                                  ephemeral=False)
        _, _, level = rows[0]
        value = pet_sell_value(db.settings(g)["base_rate"], pid, level, db.merchant_price(g, pid))
        view = SellView(db, g, ctx.author, pid, level, value)
        view.message = await ctx.send(view=view)

    @pet.command(name="price", description="Admin: set what the pet merchant charges for a pet (or 'reset')")
    @commands.guild_only()
    @app_commands.describe(text="The pet's name, then the new price (or 'reset'), e.g. Dragon 5000")
    async def pet_price(self, ctx: commands.Context, *, text: str):
        g, db = ctx.guild.id, self.bot.db
        name, _, price_text = text.strip().rpartition(" ")
        pid = find_pet(g, name) if name else None
        if pid is None:
            return await ctx.send("Use `pet price <pet name> <price>` or `pet price <pet name> reset`.", ephemeral=False)
        default = config.merchant_base_price(db.settings(g)["base_rate"], pid)
        if price_text.lower() == "reset":
            await db.pet_price_set(g, pid, None)
            await self._refresh_market(g)
            return await ctx.send(f"{PETS[pid][1]} **{PETS[pid][0]}** is back to the default price of "
                                  f"{fmt(default, g)}.", ephemeral=False)
        ok, value = parse_amount(price_text)
        if not ok or value is None or value < 1:
            return await ctx.send("The price has to be a whole number of at least 1 (2k and 1.5m work too).",
                                  ephemeral=False)
        await db.pet_price_set(g, pid, value)
        await self._refresh_market(g)
        await ctx.send(f"The merchant now charges {fmt(value, g)} for {PETS[pid][1]} **{PETS[pid][0]}** "
                       f"(default {fmt(default, g)}).", ephemeral=False)

    async def _refresh_market(self, g: int):
        """Keep the market channel's exclusive item in step with a changed price."""
        market = self.bot.get_cog("ExclusiveMarket")
        if market is not None:
            await market.refresh(g)

    @commands.hybrid_command(description="Train a pet to earn coins. Rarer pets earn more")
    @commands.guild_only()
    @app_commands.describe(name="The pet to train (your favourite, or your strongest, if you leave it out)")
    async def train(self, ctx: commands.Context, *, name: str = ""):
        g, uid, db = ctx.guild.id, ctx.author.id, self.bot.db
        if name.strip():
            pid = find_pet(g, name)
            if pid is None or (await db.pet_collection(g, uid)).get(pid, 0) < 1:
                return await ctx.send(f"You don't have a pet called **{name.strip()}**.", ephemeral=False)
        else:
            pid = await best_pet(db, g, uid, below_max=True)     # favourite (else strongest) pet not at max level
            if pid is None:
                if await best_pet(db, g, uid) is None:
                    return await ctx.send("You don't have a pet to train yet. Find one while exploring or buy one "
                                          "from the merchant.", ephemeral=False)
                which = "favourite pets are" if await db.user_favourites(g, uid) else "pets are"
                return await ctx.send(f"All your {which} at max level, so there's nothing to train. "
                                      "Name one to train it anyway.", ephemeral=False)
        emoji, pname, rarity = PETS[pid][1], PETS[pid][0], PETS[pid][2]
        base = db.settings(g)["base_rate"]
        pay = max(1, round(random.randint(*work_range(base)) * TRAIN_FACTOR.get(rarity, 0.6)))
        left = await db.claim(g, uid, "last_train", self.bot.cooldowns.seconds(g, "train"), pay)
        if left:
            return await ctx.send(view=remind_card(ctx, f"Your pets need a rest. Train again in **{human_time(left)}**.",
                                                   left), ephemeral=False)
        await ctx.send(f"🏋️ You trained your {emoji} **{pname}** ({RARITIES[rarity][1]} {rarity}) and earned "
                       f"**{fmt(pay, g)}**.", ephemeral=False)

    @pet.command(name="xp", description="How pets level up: XP rates and what each level needs")
    @commands.guild_only()
    async def pet_xp(self, ctx: commands.Context):
        g, p = ctx.guild.id, self.bot.db.prefix(ctx.guild.id)
        s = self.bot.db.pet_xp_settings(g)

        def need(level: int) -> int:
            return max(1, round(s["level_base"] * level))

        legend = pet_max_level("Legendary")
        to_max = sum(need(lv) for lv in range(1, PET_MAX_LEVEL))
        to_legend = sum(need(lv) for lv in range(1, legend))
        gain = round(s["gain"])
        text = (f"A pet earns **{gain} XP** for taking part in a pet duel or a race, and **{round(gain * s['win_multiplier'])} XP** "
                f"for a win. Each pet can earn XP once every **{s['cooldown']:g} minute(s)**. The pet used is your strongest "
                f"one (rarity and level).\n"
                f"Going from level L to L+1 takes **{s['level_base']:g} × L** XP: level 1→2 needs {need(1)}, "
                f"level {PET_MAX_LEVEL - 1}→{PET_MAX_LEVEL} needs {need(PET_MAX_LEVEL - 1)}.\n"
                f"Level {PET_MAX_LEVEL} takes {to_max:,} XP in total. Legendary pets go up to level {legend} "
                f"({to_legend:,} XP in total).\n"
                f"Each level adds {PET_LEVEL_STAT_STEP:.1%} of the level {PET_MAX_LEVEL} stats: level 1 has "
                f"{pet_level_mult(1):.1%} of them, level {PET_MAX_LEVEL} has all of them and a level {legend} Legendary has "
                f"{pet_level_mult(legend):.1%}.\n"
                f"Wild pets fight at their max level, and a pet you tame starts at level 1 to 5. Admins can change all of this with `{p}pet xpset`.")
        await ctx.send(embed=discord.Embed(title="⭐ Pet levels", description=text))

    @pet.command(name="xpset", description="Admin: change a pet XP rate or requirement")
    @commands.guild_only()
    @app_commands.describe(setting="gain (XP per duel or race), win_multiplier, cooldown (minutes) or level_base (XP per level)",
                           value="The new value")
    async def pet_xpset(self, ctx: commands.Context,
                        setting: Literal["gain", "win_multiplier", "cooldown", "level_base"], value: float):
        if not ctx.author.guild_permissions.administrator:
            return await ctx.send("You need the Administrator permission to change pet XP.", ephemeral=False)
        lo, hi = PET_XP_LIMITS[setting]
        if not lo <= value <= hi:
            return await ctx.send(f"`{setting}` has to be between {lo:g} and {hi:g}.", ephemeral=False)
        await self.bot.db.set_pet_xp_setting(ctx.guild.id, setting, value)
        await ctx.send(f"Pet XP `{setting}` is now **{value:g}**. Use `pet xp` to see how it adds up.")

    @commands.hybrid_command(description="Go on an adventure for coins (pays more than work, takes longer)")
    @commands.guild_only()
    async def adventure(self, ctx: commands.Context):
        db, g, uid = self.bot.db, ctx.guild.id, ctx.author.id
        base = db.settings(g)["base_rate"]
        pet_boost, boost_rarity = pet_pay_boost(await db.pet_collection(g, uid))
        base_pay = round(random.randint(*work_range(base)) * ADVENTURE_PAY_MULT)
        pay = round(base_pay * (1 + pet_boost))
        boost_pay = pay
        pay += await hidden_pet_bonus(db, g, uid, "adventure", pay)
        left = await db.claim(g, uid, "last_adventure", self.bot.cooldowns.seconds(g, "adventure"), pay)
        if left:
            return await ctx.send(view=remind_card(ctx, f"You're still recovering from your last adventure. Try again in "
                                  f"**{human_time(left)}**.", left), ephemeral=False)
        place = random.choice(["a dark forest", "an abandoned mine", "a sunken ship", "a mountain pass",
                               "a hidden cave", "a ruined castle"])
        if boost_rarity and boost_pay > base_pay:
            petgain.add(boost_pay - base_pay)
        extra = f"\n🐾 Your {boost_rarity} pet added **{fmt(boost_pay - base_pay, g)}**." if boost_rarity and boost_pay > base_pay else ""
        text = f"🗺️ **Adventure!** You explored {place} and came back with **{fmt(pay, g)}**!{extra}"
        # same wild pet roll as exploration, so an adventure can turn one up too
        owned_items = await db.items_owned(g, uid)
        lure = "mythic_lure" in owned_items
        pet_id = roll_pet(g, lure, db.best_pet_boost(g, [r.id for r in ctx.author.roles]))
        wear = await db.item_use(g, uid, "mythic_lure") if lure else None
        if wear == "broke":
            text += "\n🎣 Your **Mythic Lure** snapped. You'll need a new one."
            activity.other(g, f"🎣 {ctx.author.mention}'s Mythic Lure snapped")
        elif wear == "worn":
            text += "\n⚠️ Your **Mythic Lure** is badly worn. It could snap at any time now."
        if pet_id:
            name, emoji, _ = PETS[pet_id]
            activity.other(g, f"🗺️ {ctx.author.mention} found a wild {emoji} **{name}** on an adventure")
            await ping_favourites(ctx.channel, db, g, pet_id)
            held, limit = await db.pet_slots(g, uid)
            if held >= limit:
                text += f"\n🐾 You spot a wild {emoji} **{name}**, but your pets are full ({held}/{limit}). It wanders off."
                pet_id = None
        await ctx.send(text)
        if pet_id:
            await start_wild_encounter(ctx, db, pet_id, owned_items)

    @pet.command(name="add", description="Admin: create a custom pet and place it in a rarity")
    @commands.guild_only()
    @app_commands.describe(rarity="The rarity it's found in", emoji="The pet's emoji", name="The pet's name")
    async def pet_add(self, ctx: commands.Context, rarity: RarityName, emoji: str, *, name: str):
        if not ctx.author.guild_permissions.administrator:
            return await ctx.send("You need the Administrator permission to make pets.", ephemeral=False)
        g, name, emoji = ctx.guild.id, name.strip(), emoji.strip()
        custom = CUSTOM_EMOJI_RE.match(emoji)
        if custom:
            if ctx.guild.get_emoji(int(custom.group(1))) is None:
                return await ctx.send("That server emoji isn't on this server. Use one from this server or a normal emoji.",
                                      ephemeral=False)
        elif safe_emoji(emoji) is None or len(emoji) > 16:
            return await ctx.send("The emoji must be a normal emoji or one from this server.",
                                  ephemeral=False)
        if not 1 <= len(name) <= 32:
            return await ctx.send("The name must be 1-32 characters.", ephemeral=False)
        if find_pet(g, name) or len(custom_pets_of(g)) >= MAX_CUSTOM_PETS:
            return await ctx.send(f"That name is taken, or the server already has {MAX_CUSTOM_PETS} custom pets.", ephemeral=False)
        pid = new_pet_id(g, name)
        PETS[pid] = (name, emoji, rarity)
        await self.bot.db.custom_pet_save(g, pid, name, emoji, rarity)
        await ctx.send(f"Added {emoji} **{name}** as a {rarity} pet. It can now be found while exploring.", ephemeral=False)

    @pet.command(name="remove", description="Admin: delete a custom pet (anyone who owns it loses it)")
    @commands.guild_only()
    @app_commands.describe(name="The custom pet's name")
    async def pet_remove(self, ctx: commands.Context, *, name: str):
        if not ctx.author.guild_permissions.administrator:
            return await ctx.send("You need the Administrator permission to remove pets.", ephemeral=False)
        g = ctx.guild.id
        pid = find_custom(g, name)
        if pid is None:
            return await ctx.send("There's no custom pet with that name.", ephemeral=False)
        pname = PETS.pop(pid)[0]
        await self.bot.db.custom_pet_delete(g, pid)
        await ctx.send(f"Removed **{pname}**. Anyone who owned one has lost it.", ephemeral=False)

    @pet.command(name="move", description="Admin: move a custom pet to a different rarity")
    @commands.guild_only()
    @app_commands.describe(rarity="The new rarity", name="The custom pet's name")
    async def pet_move(self, ctx: commands.Context, rarity: RarityName, *, name: str):
        if not ctx.author.guild_permissions.administrator:
            return await ctx.send("You need the Administrator permission to move pets.", ephemeral=False)
        g = ctx.guild.id
        pid = find_custom(g, name)
        if pid is None:
            return await ctx.send("There's no custom pet with that name.", ephemeral=False)
        pname, emoji, _ = PETS[pid]
        PETS[pid] = (pname, emoji, rarity)
        await self.bot.db.custom_pet_save(g, pid, pname, emoji, rarity)
        await ctx.send(f"{emoji} **{pname}** is now a {rarity} pet.", ephemeral=False)

    @pet.command(name="grant", description="Admin: give a member a pet for free (built-in or custom)")
    @commands.guild_only()
    @app_commands.describe(user="The member to give it to", name="The pet's name")
    async def pet_grant(self, ctx: commands.Context, user: discord.Member, *, name: str):
        if not ctx.author.guild_permissions.administrator:
            return await ctx.send("You need the Administrator permission to grant pets.", ephemeral=False)
        g = ctx.guild.id
        pid = find_pet(g, name)
        if pid is None or user.bot:
            return await ctx.send("I couldn't find that pet, or that member is a bot.", ephemeral=False)
        await self.bot.db.pet_add(g, user.id, pid)   # admins can give past the limit
        view = UndoGrantView(self.bot.db, g, ctx.author, user, pid)
        view.message = await ctx.send(f"Gave {user.display_name} a {PETS[pid][1]} **{PETS[pid][0]}**.", view=view,
                                      ephemeral=False)

    @pet.command(name="give", description="Give one of your pets to another player. They have to accept")
    @commands.guild_only()
    @app_commands.describe(user="The player to give it to", name="The pet's name")
    async def pet_give(self, ctx: commands.Context, user: discord.Member, *, name: str):
        g, me, db = ctx.guild.id, ctx.author, self.bot.db
        if user.bot or user.id == me.id:
            return await ctx.send("Pick another player to give it to.", ephemeral=False)
        pid = find_pet(g, name)
        levels = await db.pet_levels(g, me.id)
        if pid is None or pid not in levels:
            return await ctx.send("You don't have a pet with that name.", ephemeral=False)
        if PETS[pid][2] == "Exotic":
            return await ctx.send("Exotic pets can't be given away.", ephemeral=False)
        if await db.pet_is_favourite(g, me.id, pid):
            return await ctx.send("Favourite pets can't be given away. Unfavourite it first.", ephemeral=False)
        held, limit = await db.pet_slots(g, user.id)
        if held >= limit:
            return await ctx.send(f"{user.display_name}'s pets are full ({held}/{limit}).", ephemeral=False)
        view = GiftView(self.bot, g, me, user, pid, levels[pid][0])
        view.message = await ctx.send(view.describe(), view=view)

    @pet.command(name="spawn", description="Admin: make a wild pet appear in this channel right now")
    @commands.guild_only()
    @app_commands.describe(rarity="Force this rarity (leave empty for a normal spawn roll)")
    async def pet_spawn(self, ctx: commands.Context, rarity: Optional[RarityName] = None):
        if not ctx.author.guild_permissions.administrator:
            return await ctx.send("You need the Administrator permission to spawn pets.", ephemeral=False)
        spawns = self.bot.get_cog("Spawns")
        if spawns is None:
            return await ctx.send("The spawn system isn't loaded.", ephemeral=False)
        if ctx.channel.id in spawns.live:
            return await ctx.send("A wild pet is already waiting in this channel. Let it be fought or wait for it to wander off.",
                                  ephemeral=False)
        if await spawns.spawn(ctx.channel, rarity) is None:
            return await ctx.send("No pet could spawn. Check that the server has a pet of that rarity.", ephemeral=False)
        await ctx.send("Spawned.", ephemeral=False)

    @commands.hybrid_command(name="transmute", description="Turn a pet into another pet of the same rarity for 10% of its price")
    @commands.guild_only()
    @app_commands.describe(text="Your pet, then 'to' and the pet you want, e.g. Frog to Toad")
    async def transmute(self, ctx: commands.Context, *, text: str):
        g, uid, db = ctx.guild.id, ctx.author.id, self.bot.db
        src_name, sep, dst_name = text.partition(" to ")
        if not sep or not src_name.strip() or not dst_name.strip():
            return await ctx.send(f"Use `{db.prefix(g)}transmute <your pet> to <new pet>`, e.g. `{db.prefix(g)}transmute Frog to Toad`.",
                                  ephemeral=False)
        src, dst = find_pet(g, src_name), find_pet(g, dst_name)
        if src is None:
            return await ctx.send(f"No pet called **{src_name.strip()}**.", ephemeral=False)
        if dst is None:
            return await ctx.send(f"No pet called **{dst_name.strip()}**.", ephemeral=False)
        if not [r for r in await db.pet_list(g, uid) if r[0] == src]:
            return await ctx.send(f"You don't own a **{PETS[src][0]}**.", ephemeral=False)
        if src in await db.user_favourites(g, uid):
            return await ctx.send(f"**{PETS[src][0]}** is a favourite. Unfavourite it with `{db.prefix(g)}pet favourite {PETS[src][0]}` first.",
                                  ephemeral=False)
        if is_unsellable_pet(src) or is_unsellable_pet(dst):
            return await ctx.send("Exotic pets can't be transmuted.", ephemeral=False)
        if src == dst:
            return await ctx.send("That's the same pet.", ephemeral=False)
        if PETS[src][2] != PETS[dst][2]:
            return await ctx.send(f"Transmute only turns a pet into one of the same rarity. **{PETS[src][0]}** is "
                                  f"{PETS[src][2]} and **{PETS[dst][0]}** is {PETS[dst][2]}.", ephemeral=False)
        cost = max(1, round(db.merchant_price(g, src) * config.TRANSMUTE_COST_SHARE))
        if not await db.remove(g, uid, cost):
            return await ctx.send(f"Transmuting costs **{fmt(cost, g)}**, and you don't have that in cash.", ephemeral=False)
        if await db.pet_take(g, uid, src) is None:      # sold, traded or favourited a moment ago
            await db.add(g, uid, cost)
            return await ctx.send(f"You no longer have that **{PETS[src][0]}**, so nothing was charged.", ephemeral=False)
        await db.pet_add(g, uid, dst, level=1)
        activity.other(g, f"🔁 {ctx.author.mention} transmuted {PETS[src][0]} into {PETS[dst][0]} for {fmt(cost, g)}")
        await ctx.send(f"🔁 Transmuted {PETS[src][1]} **{PETS[src][0]}** into {PETS[dst][1]} **{PETS[dst][0]}** for "
                       f"**{fmt(cost, g)}**. It starts at level 1.", ephemeral=False)

    @commands.hybrid_command(description="List every pet you can find and which ones you have, by rarity")
    @commands.guild_only()
    async def petdex(self, ctx: commands.Context):
        g = ctx.guild.id
        unlocked = await self.bot.db.unlocked_pets(g)
        # exotic pets stay hidden until someone on this server buys one from the exclusive market
        pool = {p: v for p, v in pets_for(g).items() if v[2] != "Exotic" or p in unlocked}
        owned = await self.bot.db.pet_collection(g, ctx.author.id)
        tiers = [r for r in RARITIES if any(p[2] == r for p in pool.values())]
        view = PetdexView(ctx.author.id, tiers, pool, owned)
        await ctx.send(embed=view.embed(), view=view)


class PetdexView(discord.ui.View):
    """The petdex with one page per rarity, picked from a dropdown."""

    def __init__(self, author_id: int, tiers: list[str], pool: dict, owned: dict):
        super().__init__(timeout=120)
        self.author_id, self.tiers, self.pool, self.owned = author_id, tiers, pool, owned
        self.rarity = tiers[0]
        self.select = discord.ui.Select(
            placeholder="Choose a rarity",
            options=[discord.SelectOption(label=self._label(r), value=r) for r in tiers][:25])
        self.select.callback = self._pick
        self.add_item(self.select)

    @staticmethod
    def _label(rarity: str) -> str:
        label = f"{RARITIES[rarity][1]} {rarity}"
        return label + " (exclusive market)" if RARITIES[rarity][0] == 0 else label

    def embed(self) -> discord.Embed:
        lines = [f"{'✅' if pid in self.owned else '▫️'} {emoji} {name}"
                 for pid, (name, emoji, r) in self.pool.items() if r == self.rarity]
        have = sum(1 for pid, (_, _, r) in self.pool.items() if r == self.rarity and pid in self.owned)
        e = discord.Embed(title=f"📖 Petdex: {self._label(self.rarity)}", color=discord.Color.gold(),
                          description="✅ = you have it.")
        e.add_field(name="Pets", value=("\n".join(lines) or "—")[:1024], inline=False)
        e.set_footer(text=f"You have {have}/{len(lines)} {self.rarity} pets. Pick another rarity below.")
        return e

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("This petdex is someone else's. Run `petdex` for your own.", ephemeral=True)
            return False
        return True

    async def _pick(self, interaction: discord.Interaction):
        self.rarity = self.select.values[0]
        await interaction.response.edit_message(embed=self.embed(), view=self)



async def setup(bot):
    await bot.add_cog(Pets(bot))
