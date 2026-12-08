from favourites import ping_favourites
"""Wild pets that wander into active channels. Anyone can take the fight, and it's the usual wild pet duel."""
import asyncio
import logging
import random
import time
from collections import deque

import discord
from discord.ext import commands

import config
from utils import buy_retry_wait, mark_buy_try
from config import MERCHANT_PRICE_MULT, PET_DUEL_STATS, PET_MAX_LEVEL, PETS, RARITIES, fmt, pets_for
from cogs.pvp import WildEncounterView
from cogs.pets import roll_offers
from cogs.shop import price_button
import activity
from gamefmt import LIVE, PUSH, card


def roll_spawn(guild_id: int, rarity: str | None = None) -> str | None:
    """A pet for a spawn. Every rarity above Common has its odds multiplied by SPAWN_RARE_BOOST.
    rarity forces that tier (used by the admin command)."""
    pool = pets_for(guild_id)
    tiers = [r for r in RARITIES if any(p[2] == r for p in pool.values())]
    if rarity is not None:
        if rarity not in tiers:
            return None
        return random.choice([pid for pid, p in pool.items() if p[2] == rarity])
    if not tiers:
        return None
    weights = [RARITIES[r][0] * (config.SPAWN_RARE_BOOST if r != "Common" else 1) for r in tiers]
    tier = random.choices(tiers, weights=weights)[0]
    return random.choice([pid for pid, p in pool.items() if p[2] == tier])


class RoamingMerchantView(discord.ui.LayoutView):
    """The roaming pet merchant. His stock is the same for everyone, and each pet can be bought once. He leaves
    after NATURAL_MERCHANT_SECONDS."""

    def __init__(self, cog: "Spawns", guild_id: int, channel_id: int, offers: list[str]):
        super().__init__(timeout=config.NATURAL_MERCHANT_SECONDS)
        self.cog, self.db, self.g, self.channel_id = cog, cog.bot.db, guild_id, channel_id
        self.offers = offers
        self.prices = {p: self.db.merchant_price(guild_id, p) for p in offers}
        self.sold: set[str] = set()
        self.expired = False
        self.message: discord.Message | None = None
        self.build()

    def build(self):
        self.clear_items()
        total = sum(RARITIES[t][0] for t in MERCHANT_PRICE_MULT)
        odds = ", ".join(f"{RARITIES[t][1]} {t} {RARITIES[t][0] / total:.1%}" for t in MERCHANT_PRICE_MULT)
        status = "He has moved on." if self.expired else (
            f"He moves on in {config.NATURAL_MERCHANT_SECONDS // 60} minutes.")
        parts = [discord.ui.TextDisplay(f"## 🧳 The pet merchant\nRare, Epic and Legendary pets. Chance per slot: {odds}. "
                                        f"This stock is the same for everyone, and each pet can only be bought once. {status}")]
        for pet_id in self.offers:
            name, emoji, rarity = PETS[pet_id]
            hp, atk, arm = PET_DUEL_STATS[rarity]
            sold = pet_id in self.sold
            if sold or self.expired:
                button = discord.ui.Button(label="Sold" if sold else "Gone", style=discord.ButtonStyle.secondary,
                                           disabled=True)
            else:
                button = discord.ui.Button(style=discord.ButtonStyle.success, **price_button(self.g, self.prices[pet_id]))
                button.callback = self.buy_callback(pet_id)
            parts.append(discord.ui.Separator())
            parts.append(discord.ui.Section(f"{emoji} **{name}**\n-# {RARITIES[rarity][1]} {rarity} | "
                                            f"❤️ {hp} ⚔️ +{atk} 🛡️ -{arm} in pet duels at level {PET_MAX_LEVEL}",
                                            accessory=button))
        self.add_item(discord.ui.Container(*parts, accent_colour=discord.Colour.gold()))

    def buy_callback(self, pet_id: str):
        async def callback(interaction: discord.Interaction):
            if self.expired:
                return await interaction.response.send_message("He has already moved on.", ephemeral=False)
            if pet_id in self.sold:
                return await interaction.response.send_message("That one is already sold.", ephemeral=False)
            await interaction.response.defer()   # the database work below can take a moment
            name, emoji, rarity = PETS[pet_id]
            price, uid = self.prices[pet_id], interaction.user.id
            held, limit = await self.db.pet_slots(self.g, uid)
            if held >= limit:
                return await interaction.followup.send(f"Your pets are full ({held}/{limit}). Buy a **Pet Pouch** "
                                                       f"from the shop to hold more.", ephemeral=False)
            if pet_id in self.sold:          # someone else may have bought it while we were checking
                return await interaction.followup.send("That one has just been sold.", ephemeral=False)
            wait = buy_retry_wait(self.g, uid, pet_id)
            if wait:
                return await interaction.followup.send(
                    f"You can try to buy the {name} again in {wait}s.", ephemeral=False, delete_after=5)
            mark_buy_try(self.g, uid, pet_id)
            self.sold.add(pet_id)            # claim it before any more waiting, so only one buyer gets it
            if not await self.db.remove(self.g, uid, price):
                self.sold.discard(pet_id)
                return await interaction.followup.send(
                    f"The {name} costs {fmt(price, self.g)} and you don't have enough.", ephemeral=False, delete_after=5)
            owned = await self.db.pet_add(self.g, uid, pet_id)
            activity.other(self.g, f"🛒 {interaction.user.mention} bought a {RARITIES[rarity][1]} **{name}** from the roaming merchant")
            self.build()
            await interaction.edit_original_response(view=self)
            extra = f" You now have **{owned}**." if owned > 1 else ""
            await interaction.followup.send(f"{emoji} {interaction.user.mention} bought a {RARITIES[rarity][1]} "
                                            f"**{name}** for {fmt(price, self.g)}!{extra}", ephemeral=False)
        return callback

    async def on_timeout(self):
        self.expired = True
        self.cog.live.discard(self.channel_id)
        self.build()
        if self.message:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass


class SpawnView(discord.ui.View):
    """A wild pet waiting in a channel. The first person to press Fight takes the duel."""

    def __init__(self, cog: "Spawns", guild_id: int, channel_id: int, pet_id: str):
        super().__init__(timeout=config.SPAWN_LIFETIME_SECONDS)
        self.cog, self.g, self.channel_id, self.pet_id = cog, guild_id, channel_id, pet_id
        self.taken = False
        self.message: discord.Message | None = None

    @discord.ui.button(label="Fight it!", emoji="⚔️", style=discord.ButtonStyle.success)
    async def fight(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.taken:
            return await interaction.response.send_message("Someone else got there first.", ephemeral=False)
        self.taken = True
        self.cog.live.discard(self.channel_id)
        self.stop()
        for item in self.children:
            item.disabled = True
        owned = await self.cog.bot.db.items_owned(self.g, interaction.user.id)
        duel = WildEncounterView(self.cog.bot.db, self.g, interaction.user, owned, self.pet_id)
        await interaction.response.edit_message(
            content=interaction.user.mention, embed=duel.embed(), view=duel,
        )
        duel.message = interaction.message
        duel.start_timer()

    async def on_timeout(self):
        self.cog.live.discard(self.channel_id)
        if self.taken or self.message is None:
            return
        name, emoji, _ = PETS[self.pet_id]
        for item in self.children:
            item.disabled = True
        try:
            await self.message.edit(content=None, embed=card(None, "🐾 Wild pet", f"{emoji} The wild **{name}** wandered off.",
                                                             color=PUSH), view=self)
        except discord.HTTPException:
            pass


class Spawns(commands.Cog):
    """Wild pets appear in channels that are chatting. Roughly once a day per active channel."""

    def __init__(self, bot):
        self.bot = bot
        self.activity: dict[int, deque] = {}     # channel id -> times of its most recent messages
        self.live: set[int] = set()              # channels with a spawn waiting to be fought
        self.task: asyncio.Task | None = None

    async def cog_load(self):
        self.task = asyncio.create_task(self.loop())

    async def cog_unload(self):
        if self.task:
            self.task.cancel()

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or message.guild is None:
            return
        q = self.activity.setdefault(message.channel.id, deque(maxlen=config.SPAWN_ACTIVE_MESSAGES))
        q.append(time.time())

    def is_active(self, q: deque) -> bool:
        return len(q) == q.maxlen and time.time() - q[0] <= config.SPAWN_ACTIVE_WINDOW

    async def loop(self):
        await self.bot.wait_until_ready()
        while True:
            await asyncio.sleep(config.SPAWN_CHECK_SECONDS)
            try:
                for cid, q in list(self.activity.items()):
                    if not self.is_active(q) or cid in self.live or random.random() >= config.SPAWN_CHANCE:
                        continue
                    channel = self.bot.get_channel(cid)
                    if channel is not None:
                        if random.random() < config.MERCHANT_SPAWN_SHARE:
                            await self.spawn_merchant(channel)
                        else:
                            await self.spawn(channel)
            except Exception:
                logging.exception("Wild pet spawn check failed")

    async def spawn_merchant(self, channel: discord.abc.Messageable):
        """The pet merchant wanders in with one stock for everyone. Anyone who owns a favourited pet in it is tagged."""
        g = channel.guild.id
        offers = roll_offers(g, config.NATURAL_MERCHANT_OFFERS, config.NATURAL_MERCHANT_TIER_BOOST)
        view = RoamingMerchantView(self, g, channel.id, offers)
        try:
            view.message = await channel.send(view=view)
        except discord.HTTPException:
            return
        self.live.add(channel.id)
        lines, tagged = [], set()
        for pet_id in offers:
            uids = await self.bot.db.favourited_by(g, pet_id)
            if uids:
                tagged.update(uids)
                lines.append(f"⭐ {' '.join(f'<@{u}>' for u in uids)} your favourite {PETS[pet_id][1]} "
                             f"**{PETS[pet_id][0]}** is in his stock!")
        if lines:
            await channel.send("\n".join(lines),
                               allowed_mentions=discord.AllowedMentions(users=[discord.Object(id=u) for u in tagged]))

    async def spawn(self, channel: discord.abc.Messageable, rarity: str | None = None) -> str | None:
        """Post a wild pet in the channel. Returns the pet id, or None if nothing spawned."""
        pid = roll_spawn(channel.guild.id, rarity)
        if pid is None:
            return None
        name, emoji, rarity = PETS[pid]
        view = SpawnView(self, channel.guild.id, channel.id, pid)
        try:
            view.message = await channel.send(
                embed=card(None, "🌿 Wild pet", f"{emoji} A wild {RARITIES[rarity][1]} **{rarity} {name}** wandered into the "
                                              f"chat! Press **Fight it!** to duel it. Win to tame it.", color=LIVE),
                view=view,
            )
        except discord.HTTPException:
            return None
        self.live.add(channel.id)
        await ping_favourites(channel, self.bot.db, channel.guild.id, pid)
        return pid


async def setup(bot):
    await bot.add_cog(Spawns(bot))
