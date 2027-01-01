"""The market channel. Every 4 hours a random exclusive item goes on sale at 20% off (a pet by rarity odds, or a shop item;
1% of the time an exotic one). The first buyer gets it. Wishlisted players are tagged under the embed, and the tags are
removed at the next rotation. Players list their pets for sale with the button, and the channel shows every listing."""
import asyncio
import logging
import random
import time

import discord
from discord.ext import commands, tasks

import activity
import banmatch
from cogs.pets import find_pet
import config
from gamefmt import safe_emoji
from utils import clear_channel
from config import (EXCLUSIVE_DISCOUNT, EXCLUSIVE_EXOTIC_CHANCE, EXCLUSIVE_FLIP_COST, EXCLUSIVE_PET_SHARE,
                    EXCLUSIVE_ROTATION_SECONDS,
                    EXOTIC_ITEMS, PETS, PET_MARKET_MAX_PRICE, PET_MARKET_PAGE, RARITIES, SHOP_ITEMS, fmt,
                    is_unsellable_pet, pets_for)

NO_MENTIONS = discord.AllowedMentions.none()


PVP_KINDS = ("weapon", "armour", "pet_weapon", "pet_armour")   # duel gear: never on the market, except the exotics


def roll_exclusive(g: int) -> tuple[str, str]:
    """('pet', id) or ('item', id). Exotic 1% of the time (exotic pets and exotic PvP gear). Otherwise a pet, picked
    by rarity odds, or a normal shop item that isn't PvP gear."""
    exotic = [("pet", p) for p, v in pets_for(g).items() if v[2] == "Exotic"] + [("item", i) for i in EXOTIC_ITEMS]
    if random.random() < EXCLUSIVE_EXOTIC_CHANCE:
        return random.choice(exotic)
    if random.random() < EXCLUSIVE_PET_SHARE:
        pool = {p: v for p, v in pets_for(g).items() if v[2] != "Exotic" and RARITIES[v[2]][0] > 0}
        tiers = sorted({v[2] for v in pool.values()})
        rarity = random.choices(tiers, weights=[RARITIES[t][0] for t in tiers])[0]
        return "pet", random.choice([p for p, v in pool.items() if v[2] == rarity])
    items = [i for i, v in SHOP_ITEMS.items() if i not in EXOTIC_ITEMS and v[2] not in PVP_KINDS]
    return "item", random.choice(items)


def full_price(db, g: int, kind: str, iid: str) -> int:
    if kind == "pet":
        return db.merchant_price(g, iid)
    return db.item_shop_price(g, iid)


def live_prices(db, g: int, st: dict) -> tuple[int, int]:
    """(full price, discounted price) of the current exclusive item at today's server prices, so a /shop price or
    /rate change shows up straight away instead of waiting for the next rotation."""
    full = full_price(db, g, st["kind"], st["id"])
    return full, max(1, round(full * (1 - EXCLUSIVE_DISCOUNT)))


def label(kind: str, iid: str) -> str:
    if kind == "pet":
        return f"{PETS[iid][1]} **{PETS[iid][0]}** ({PETS[iid][2]})"
    return f"{SHOP_ITEMS[iid][1]} **{SHOP_ITEMS[iid][0]}**"


class ListingModal(discord.ui.Modal, title="Place a pet for sale"):
    pet = discord.ui.TextInput(label="Pet name", max_length=40)
    price = discord.ui.TextInput(label="Your price in coins", max_length=20, placeholder="e.g. 5000000")

    def __init__(self, cog):
        super().__init__()
        self.cog = cog

    async def on_submit(self, interaction: discord.Interaction):
        text = await self.cog.list_pet(interaction.guild, interaction.user, str(self.pet), str(self.price))
        await interaction.response.send_message(text, ephemeral=True)


class BuySelect(discord.ui.Select):
    def __init__(self, cog, choices):
        self.cog = cog
        super().__init__(placeholder="Choose something to buy",
                         options=[discord.SelectOption(label=l[:100], value=v, description=d[:100],
                                                       emoji=icon) for v, l, d, icon in choices])

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        value = self.values[0]
        if value == "exclusive":
            text = await self.cog.buy(interaction.guild, interaction.user)
        else:
            text = await self.cog.buy_listing(interaction.guild, interaction.user, int(value.split(":", 1)[1]))
        await interaction.followup.send(text, ephemeral=True)


class BuyView(discord.ui.View):
    """Private dropdown of everything for sale: the exclusive item and players' listings."""
    def __init__(self, cog, choices):
        super().__init__(timeout=120)
        self.add_item(BuySelect(cog, choices))


class ExclusiveView(discord.ui.View):
    def __init__(self, cog, sold: bool = False):
        super().__init__(timeout=None)
        self.cog = cog   # sold no longer disables Buy: player listings can still be bought

    @discord.ui.button(label="Buy", emoji="🛒", style=discord.ButtonStyle.success, custom_id="exclusive:buy")
    async def buy(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.cog.buy_dropdown(interaction)

    @discord.ui.button(label="Place item for sale", emoji="🏷️", style=discord.ButtonStyle.primary,
                       custom_id="exclusive:sell")
    async def sell(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(ListingModal(self.cog))

    @discord.ui.button(label="Flip", emoji="🔄", style=discord.ButtonStyle.secondary, custom_id="exclusive:flip")
    async def flip(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.cog.flip_button(interaction)


class ExclusiveMarket(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.lock = asyncio.Lock()

    async def cog_load(self):
        self.bot.add_view(ExclusiveView(self))      # keeps the buttons working after a restart
        self.tick.start()

    async def cog_unload(self):
        self.tick.cancel()

    @tasks.loop(seconds=60)
    async def tick(self):
        now = time.time()
        for g, st in await self.bot.db.exclusive_states():
            if st.get("channel_id") and st.get("rotates_at", 0) <= now:
                try:
                    await self.rotate(g)
                except Exception:
                    logging.exception("Couldn't rotate the exclusive market in guild %s", g)

    @tick.before_loop
    async def before_tick(self):
        await self.bot.wait_until_ready()

    @staticmethod
    async def _delete(channel: discord.TextChannel | None, message_id):
        if channel is None or not message_id:
            return
        try:
            await (await channel.fetch_message(message_id)).delete()
        except discord.HTTPException:
            pass

    async def clear_market(self, g: int):
        """Wipe every message in this server's market channel (used by the economy wipe)."""
        st = await self.bot.db.exclusive_state_get(g) or {}
        guild = self.bot.get_guild(g)
        channel = guild.get_channel(st["channel_id"]) if guild and st.get("channel_id") else None
        await clear_channel(channel)

    async def rotate(self, g: int):
        async with self.lock:
            db = self.bot.db
            st = await db.exclusive_state_get(g)
            guild = self.bot.get_guild(g)
            channel = guild.get_channel(st["channel_id"]) if guild and st.get("channel_id") else None
            if channel is None:
                return
            await clear_channel(channel)               # the reset wipes every message in the market channel
            kind, iid = roll_exclusive(g)
            st.update(kind=kind, id=iid)
            full, price = live_prices(db, g, st)
            st.update(full=full, price=price,
                      rotates_at=time.time() + EXCLUSIVE_ROTATION_SECONDS, sold_to=None,
                      message_id=None, tag_message_id=None, purchase_ids=[])
            msg = await channel.send(embed=await self.build_embed(g, st), view=ExclusiveView(self))
            st["message_id"] = msg.id
            if kind == "pet":
                wishers = await db.wishers(g, iid)
                if wishers:
                    tags = " ".join(f"<@{w}>" for w in wishers)
                    tag = await channel.send(f"⭐ Wishlisted for {label(kind, iid)}: {tags}",
                                             allowed_mentions=discord.AllowedMentions(users=True))
                    st["tag_message_id"] = tag.id
            await db.exclusive_state_set(g, st)

    async def build_embed(self, g: int, st: dict) -> discord.Embed:
        db = self.bot.db
        emb = discord.Embed(title="🏪 Market", colour=discord.Colour.gold())
        if st.get("kind"):
            st["full"], st["price"] = live_prices(db, g, st)
            if st.get("sold_to"):
                status = f"Sold to <@{st['sold_to']}>"
            else:
                status = f"Rotates <t:{int(st['rotates_at'])}:R> • first buyer gets it"
            emb.add_field(name=f"🌟 EXCLUSIVE • {int(EXCLUSIVE_DISCOUNT * 100)}% OFF 🌟", inline=False,
                          value=f"> {label(st['kind'], st['id'])}\n> **{fmt(st['price'], g)}** ~~{fmt(st['full'], g)}~~\n> {status}")
        listings, total = await db.market_page(g, 0)
        lines = []
        for lid, seller, pid, level, price in listings:
            name, emoji, _rarity = PETS[pid]
            lines.append(f"`#{lid}` {emoji} **{name}** Lv {level} • **{fmt(price, g)}** • <@{seller}>")
        emb.add_field(name="For sale by players", inline=False,
                      value="\n".join(lines) if lines else "Nothing listed yet. Use the button below to list a pet.")
        footer = "Buy a listing with ,market buy <number>"
        if total > PET_MARKET_PAGE:
            footer += f" • {total} listings, see ,market list for more"
        emb.set_footer(text=footer)
        return emb

    async def refresh(self, g: int):
        st = await self.bot.db.exclusive_state_get(g)
        if not st or not st.get("channel_id") or not st.get("message_id"):
            return
        channel = self.bot.get_channel(st["channel_id"])
        if channel is None:
            return
        try:
            msg = await channel.fetch_message(st["message_id"])
            await msg.edit(embed=await self.build_embed(g, st), view=ExclusiveView(self, sold=bool(st.get("sold_to"))))
        except discord.HTTPException:
            pass

    async def buy(self, guild: discord.Guild, user: discord.Member) -> str:
        g, db = guild.id, self.bot.db
        async with self.lock:
            st = await db.exclusive_state_get(g)
            if not st or not st.get("kind"):
                return "Nothing is on sale right now."
            if st.get("sold_to"):
                return "Sold already."
            st["full"], st["price"] = live_prices(db, g, st)
            kind, iid, price = st["kind"], st["id"], st["price"]
            if kind == "pet":
                held, limit = await db.pet_slots(g, user.id)
                if held >= limit:
                    return f"Your pets are full ({held}/{limit})."
                if not await db.remove(g, user.id, price):
                    return f"That costs **{fmt(price, g)}** and you don't have enough."
                await db.pet_give(g, user.id, iid, 1)
                if PETS[iid][2] == "Exotic":
                    await db.unlock_pet(g, iid)
            else:
                if iid in await db.items_owned(g, user.id):
                    return "You already own that."
                if not await db.remove(g, user.id, price):
                    return f"That costs **{fmt(price, g)}** and you don't have enough."
                await db.item_add(g, user.id, iid)
            st["sold_to"] = user.id
            await db.exclusive_state_set(g, st)
        await self.refresh(g)
        channel = self.bot.get_channel(st["channel_id"])
        if channel is not None:
            await self.announce(g, channel, f"🛒 {user.mention} bought {label(kind, iid)} for **{fmt(price, g)}**.")
            if kind == "pet" and PETS[iid][2] == "Exotic":
                await self.announce(g, channel, f"🔓 **{PETS[iid][0]}** is now unlocked in petdex for everyone on this server.")
        return f"You bought {label(kind, iid)} for **{fmt(price, g)}**."

    async def flip(self, guild: discord.Guild, user: discord.Member) -> str:
        """Re-roll the exclusive item now for EXCLUSIVE_FLIP_COST. The 4 hour timer starts again from this flip."""
        g, db = guild.id, self.bot.db
        cost = fmt(EXCLUSIVE_FLIP_COST, g)
        async with self.lock:
            st = await db.exclusive_state_get(g) or {}
            channel = guild.get_channel(st["channel_id"]) if st.get("channel_id") else None
            if channel is None:
                return "The market isn't set up in a channel right now."
            if not await db.remove(g, user.id, EXCLUSIVE_FLIP_COST):
                return f"Flipping the market costs **{cost}** and you don't have enough."
        try:
            await self.rotate(g)                 # takes the lock itself, so it runs outside the block above
        except Exception:
            await db.add(g, user.id, EXCLUSIVE_FLIP_COST)   # the flip failed, so give the money back
            raise
        await self.announce(g, channel, f"🔄 {user.mention} flipped the market for **{cost}**. A new item is up.")
        return f"You flipped the market for **{cost}**."

    async def flip_button(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)     # the re-roll can take longer than Discord's 3 second limit
        msg = await self.flip(interaction.guild, interaction.user)
        await interaction.followup.send(msg, ephemeral=True)

    async def announce(self, g: int, channel: discord.TextChannel, text: str):
        """Post a line in the market channel and remember it, so the next reset deletes it."""
        msg = await channel.send(text, allowed_mentions=NO_MENTIONS)
        async with self.lock:
            st = await self.bot.db.exclusive_state_get(g) or {}
            st.setdefault("purchase_ids", []).append(msg.id)
            await self.bot.db.exclusive_state_set(g, st)

    async def buy_listing(self, guild: discord.Guild, user: discord.Member, listing_id: int) -> str:
        """Buy a pet a player put up for sale (the same rules as ,market buy)."""
        g, db = guild.id, self.bot.db
        if await banmatch.join_reason(db, g, user.id):
            return "Players can't buy pets from others during the BAN match."
        held, limit = await db.pet_slots(g, user.id)
        if held >= limit:
            return f"Your pets are full ({held}/{limit}). Buy a **Pet Pouch** from the shop to hold more."
        row = await db.market_take(g, listing_id)
        if row is None:
            return "That listing is gone."
        seller, pid, level, price = row
        if seller == user.id:
            await db.market_restore(g, listing_id, seller, pid, level, price)
            return "You can't buy your own pet. Cancel the listing to take it back."
        if await banmatch.join_reason(db, g, seller):        # a sale would be extra match money
            await db.market_restore(g, listing_id, seller, pid, level, price)
            return "That seller is playing in the BAN match, so their pets can't be bought right now."
        if not await db.remove(g, user.id, price):
            await db.market_restore(g, listing_id, seller, pid, level, price)
            return f"That costs **{fmt(price, g)}** and you don't have enough."
        await db.add(g, seller, price)
        await db.pet_give(g, user.id, pid, level)
        await db.sale_record(g, pid, level, price)
        activity.other(g, f"🏪 {user.mention} bought a level {level} {PETS[pid][0]} from <@{seller}> for {fmt(price, g)}")
        channel = self.bot.get_channel((await db.exclusive_state_get(g) or {}).get("channel_id") or 0)
        if channel is not None:
            await self.announce(g, channel, f"🏪 {user.mention} bought a level {level} **{PETS[pid][0]}** from "
                                            f"<@{seller}> for **{fmt(price, g)}**.")
        return f"🏪 You bought {PETS[pid][1]} **{PETS[pid][0]}** (level {level}) for **{fmt(price, g)}**."

    async def buy_choices(self, guild: discord.Guild) -> list[tuple]:
        """(value, label, description, icon) for the buy dropdown: the exclusive item first, then player listings.
        The currency symbol is the option icon, since Discord shows custom emoji as raw text in descriptions."""
        g, db = guild.id, self.bot.db
        st = await db.exclusive_state_get(g) or {}
        sym = config._symbols.get(g, config.CURRENCY)
        icon = safe_emoji(sym)      # None when the currency is plain text such as $, which can't be an icon
        out = []
        if st.get("kind") and not st.get("sold_to"):
            kind, iid = st["kind"], st["id"]
            name = PETS[iid][0] if kind == "pet" else SHOP_ITEMS[iid][0]
            _, price_now = live_prices(db, g, st)
            out.append(("exclusive", f"⭐ {name} (exclusive)", f"{price_now:,} • first buyer gets it", icon))
        for lid, seller, pid, level, price in await db.market_all(g):
            member = guild.get_member(seller)
            who = member.display_name if member else "a player"
            out.append((f"listing:{lid}", f"{PETS[pid][0]} Lv {level}", f"{price:,} • from {who}", icon))
        return out[:25]     # Discord shows at most 25 choices

    async def buy_dropdown(self, interaction: discord.Interaction):
        choices = await self.buy_choices(interaction.guild)
        if not choices:
            return await interaction.response.send_message("Nothing is for sale right now.", ephemeral=True)
        await interaction.response.send_message("Choose what to buy:", view=BuyView(self, choices), ephemeral=True)

    async def list_pet(self, guild: discord.Guild, user: discord.Member, name: str, price_text: str) -> str:
        g, db = guild.id, self.bot.db
        try:
            price = int(price_text.replace(",", "").strip())
        except ValueError:
            return "The price must be a number."
        if not 1 <= price <= PET_MARKET_MAX_PRICE:
            return f"The price must be between 1 and {fmt(PET_MARKET_MAX_PRICE, g)}."
        pid = find_pet(g, name.strip())
        if pid is None:
            return f"No pet called **{name.strip()}**."
        if is_unsellable_pet(pid):
            return f"**{PETS[pid][0]}** is exotic and can't be listed."
        owned = {pid_: level for pid_, _count, level in await db.pet_list(g, user.id)}
        if pid not in owned:
            return f"You don't own a **{PETS[pid][0]}**."
        if pid in await db.user_favourites(g, user.id):
            return f"**{PETS[pid][0]}** is a favourite. Unfavourite it to list it."
        listing = await db.market_list(g, user.id, pid, price)
        if listing is None:
            return "You can't list that one right now."
        await self.refresh(g)
        return f"🏷️ Listed {PETS[pid][1]} **{PETS[pid][0]}** (level {owned[pid]}) for **{fmt(price, g)}** as `#{listing}`."

    @commands.hybrid_command(name="exclusive", description="Admin: post the market in a channel. No channel turns it off")
    @commands.guild_only()
    async def exclusive(self, ctx: commands.Context, channel: discord.TextChannel | None = None):
        if not ctx.author.guild_permissions.administrator:
            return await ctx.send("Only administrators can set up the market channel.", ephemeral=True)
        g, db = ctx.guild.id, self.bot.db
        st = await db.exclusive_state_get(g) or {}
        old = self.bot.get_channel(st["channel_id"]) if st.get("channel_id") else None
        await self._delete(old, st.get("message_id"))
        await self._delete(old, st.get("tag_message_id"))
        if channel is None:
            st.update(channel_id=None, message_id=None, tag_message_id=None)
            await db.exclusive_state_set(g, st)
            return await ctx.send("The market channel is off.", ephemeral=True)
        st.update(channel_id=channel.id, message_id=None, tag_message_id=None, rotates_at=0)
        await db.exclusive_state_set(g, st)
        await ctx.send(f"The market is now in {channel.mention}. The first item goes up within a minute.", ephemeral=True)


async def setup(bot):
    await bot.add_cog(ExclusiveMarket(bot))
