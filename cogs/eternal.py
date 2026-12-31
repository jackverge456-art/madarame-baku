"""The eternal pet merchant: one channel an admin designates, three pets, twice the normal merchant price, and a new
stock every day (UTC). The stock is the same for everyone. It's kept in the database, so it survives restarts."""
import asyncio
import datetime
import logging

import discord
from discord import app_commands
from discord.ext import commands

import activity
import config
from utils import buy_retry_wait, mark_buy_try
from config import MERCHANT_PRICE_MULT, PET_DUEL_STATS, PET_MAX_LEVEL, PETS, RARITIES, fmt
from cogs.pets import roll_offers
from favourites import offer_make_room
from cogs.shop import price_button


def today() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")


class EternalMerchantView(discord.ui.LayoutView):
    """Today's stock. It never times out (it lasts until the daily reset), so it's registered again after a restart."""

    def __init__(self, db, guild_id: int, offers: list[str], sold: list[str], day: str):
        super().__init__(timeout=None)
        offers = [p for p in offers if p in PETS]       # a custom pet may have been deleted since the stock was picked
        self.db, self.g, self.offers, self.day = db, guild_id, offers, day
        self.message: discord.Message | None = None
        self.sold: set[str] = set(p for p in sold if p)
        self.prices = {p: db.merchant_price(guild_id, p) * config.ETERNAL_MERCHANT_PRICE_MULT for p in offers}
        self.build()

    def build(self):
        self.clear_items()
        total = sum(RARITIES[t][0] for t in MERCHANT_PRICE_MULT)
        odds = ", ".join(f"{RARITIES[t][1]} {t} {RARITIES[t][0] / total:.1%}" for t in MERCHANT_PRICE_MULT)
        parts = [discord.ui.TextDisplay(
            f"## 🧳 The pet merchant\n"
            f"Rare, Epic and Legendary pets at twice the usual price. Chance per slot: {odds}. "
            f"The stock is the same for everyone, each pet can only be bought once, and he gets a new stock every day.")]
        for pet_id in [p for p in self.offers if p in PETS]:
            name, emoji, rarity = PETS[pet_id]
            hp, atk = PET_DUEL_STATS[rarity]
            sold = pet_id in self.sold
            if sold:
                button = discord.ui.Button(label="Sold", style=discord.ButtonStyle.secondary, disabled=True,
                                           custom_id=f"eternal:{self.g}:{pet_id}:sold")
            else:
                button = discord.ui.Button(style=discord.ButtonStyle.success, custom_id=f"eternal:{self.g}:{pet_id}",
                                           **price_button(self.g, self.prices[pet_id]))
                button.callback = self.buy_callback(pet_id)
            parts.append(discord.ui.Separator())
            parts.append(discord.ui.Section(f"{emoji} **{name}**\n-# {RARITIES[rarity][1]} {rarity} | "
                                            f"❤️ {hp} ⚔️ +{atk} in pet duels at level {PET_MAX_LEVEL}",
                                            accessory=button))
        self.add_item(discord.ui.Container(*parts, accent_colour=discord.Colour.gold()))

    def buy_callback(self, pet_id: str):
        async def callback(interaction: discord.Interaction):
            self.message = interaction.message or self.message      # a make-room purchase updates the stock later
            if pet_id not in PETS:
                return await interaction.response.send_message("That pet no longer exists.", ephemeral=True)
            if pet_id in self.sold:
                return await interaction.response.send_message("That one is already sold.", ephemeral=False)
            await interaction.response.defer()   # the database work below can take a moment
            name, emoji, rarity = PETS[pet_id]
            price, uid = self.prices[pet_id], interaction.user.id
            held, limit = await self.db.pet_slots(self.g, uid)
            if held >= limit:
                def claim() -> bool:
                    if pet_id in self.sold:
                        return False
                    self.sold.add(pet_id)
                    return True

                async def bought():
                    await self.db.eternal_mark_sold(self.g, pet_id)
                    activity.other(self.g, f"🛒 <@{uid}> bought a {RARITIES[rarity][1]} **{name}** from the pet merchant")
                    self.build()
                    if getattr(self, "message", None):
                        try:
                            await self.message.edit(view=self)
                        except discord.HTTPException:
                            pass

                if await offer_make_room(interaction, self.db, self.g, interaction.user, pet_id, held, limit, price,
                                         claim, lambda: self.sold.discard(pet_id), bought, deferred=True):
                    return
                return await interaction.followup.send(f"Your pets are full ({held}/{limit}). Buy a **Pet Pouch** "
                                                       f"from the shop to hold more.", ephemeral=False)
            if pet_id in self.sold:          # someone may have bought it while we were checking
                return await interaction.followup.send("That one has just been sold.", ephemeral=False)
            wait = buy_retry_wait(self.g, uid, pet_id)
            if wait:
                return await interaction.followup.send(
                    f"You can try to buy the {name} again in {wait}s.", ephemeral=False, delete_after=5)
            mark_buy_try(self.g, uid, pet_id)
            self.sold.add(pet_id)            # claim it before waiting again, so only one buyer gets it
            if not await self.db.remove(self.g, uid, price):
                self.sold.discard(pet_id)
                return await interaction.followup.send(
                    f"The {name} costs {fmt(price, self.g)} and you don't have enough.", ephemeral=False, delete_after=5)
            owned = await self.db.pet_add(self.g, uid, pet_id)
            await self.db.eternal_mark_sold(self.g, pet_id)
            activity.other(self.g, f"🛒 {interaction.user.mention} bought a {RARITIES[rarity][1]} **{name}** "
                                   f"from the pet merchant")
            self.build()
            await interaction.edit_original_response(view=self)
            extra = f" You now have **{owned}**." if owned > 1 else ""
            await interaction.followup.send(f"{emoji} {interaction.user.mention} bought a {RARITIES[rarity][1]} "
                                            f"**{name}** for {fmt(price, self.g)}!{extra}", ephemeral=False)
        return callback


async def resume_eternal(bot):
    """Register today's stock after a restart, so its buttons still work."""
    for guild_id, channel_id, message_id, stock, sold, day in await bot.db.eternal_rows():
        if message_id and stock and day == today():
            view = EternalMerchantView(bot.db, guild_id, stock.split(","), sold.split(","), day)
            bot.add_view(view, message_id=message_id)


class EternalMerchant(commands.Cog):
    """Designate the channel for the eternal pet merchant. Admins only."""

    def __init__(self, bot):
        self.bot = bot
        self.task: asyncio.Task | None = None

    async def cog_load(self):
        self.task = asyncio.create_task(self.loop())

    async def cog_unload(self):
        if self.task:
            self.task.cancel()

    async def loop(self):
        await self.bot.wait_until_ready()
        while True:
            await asyncio.sleep(config.ETERNAL_CHECK_SECONDS)
            try:
                rows = await self.bot.db.eternal_rows()
            except Exception:
                logging.exception("Could not read the eternal merchants")
                continue
            for guild_id, channel_id, _, _, _, day in rows:
                if day == today():
                    continue
                try:            # one server's missing channel or permission must not stop the others
                    await self.post(guild_id, channel_id)
                except Exception:
                    logging.exception("Eternal merchant daily reset failed in guild %s", guild_id)

    async def _channel(self, channel_id: int):
        channel = self.bot.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(channel_id)
            except discord.HTTPException:
                return None
        return channel

    async def _delete_old(self, guild_id: int):
        row = await self.bot.db.eternal_get(guild_id)
        if row and row[1]:
            channel = await self._channel(row[0])
            if channel is not None:
                try:
                    await (await channel.fetch_message(row[1])).delete()
                except discord.HTTPException:
                    pass

    async def post(self, guild_id: int, channel_id: int):
        """Take down yesterday's stock (if any) and post a fresh one in the channel."""
        db = self.bot.db
        await self._delete_old(guild_id)
        channel = await self._channel(channel_id)
        if channel is None:
            return None
        offers = roll_offers(guild_id, config.ETERNAL_MERCHANT_OFFERS)
        view = EternalMerchantView(db, guild_id, offers, [], today())
        message = await channel.send(view=view)
        await db.eternal_save(guild_id, channel_id, message.id, offers, today())
        return message

    @commands.hybrid_group(name="eternalmerchant", description="Admin: a pet merchant that stays in one channel",
                           fallback="view")
    @commands.guild_only()
    async def eternal(self, ctx: commands.Context):
        row = await self.bot.db.eternal_get(ctx.guild.id)
        if not row:
            return await ctx.send(f"There's no eternal merchant. Admins can set one with "
                                  f"`{self.bot.db.prefix(ctx.guild.id)}eternalmerchant channel #channel`.", ephemeral=False)
        await ctx.send(f"The eternal merchant is in <#{row[0]}>, with a new stock every day (UTC).", ephemeral=False)

    @eternal.command(name="channel", description="Admin: set the channel the eternal merchant lives in")
    @commands.guild_only()
    @app_commands.describe(channel="The channel for the merchant")
    async def eternal_channel(self, ctx: commands.Context, channel: discord.TextChannel):
        perms = channel.permissions_for(ctx.guild.me)
        if not (perms.view_channel and perms.send_messages and perms.embed_links):
            return await ctx.send(f"I need View Channel, Send Messages and Embed Links in {channel.mention}.",
                                  ephemeral=False)
        message = await self.post(ctx.guild.id, channel.id)
        if message is None:
            return await ctx.send("I couldn't post the merchant there. Try again.", ephemeral=False)
        await ctx.send(f"The eternal merchant is now in {channel.mention}.", ephemeral=False)

    @eternal.command(name="off", description="Admin: take the eternal merchant away")
    @commands.guild_only()
    async def eternal_off(self, ctx: commands.Context):
        await self._delete_old(ctx.guild.id)
        await self.bot.db.eternal_clear(ctx.guild.id)
        await ctx.send("The eternal merchant has left.", ephemeral=False)


async def setup(bot):
    await bot.add_cog(EternalMerchant(bot))
