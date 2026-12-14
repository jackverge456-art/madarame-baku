"""The market channel. Every 4 hours a random exclusive item goes on sale at 20% off (a pet by rarity odds, or a shop item;
1% of the time an exotic one). The first buyer gets it. Wishlisted players are tagged under the embed, and the tags are
removed at the next rotation. Players list their pets for sale with the button, and the channel shows every listing."""
import asyncio
import logging
import random
import time

import discord
from discord.ext import commands, tasks

from cogs.pets import find_pet
from config import (EXCLUSIVE_DISCOUNT, EXCLUSIVE_EXOTIC_CHANCE, EXCLUSIVE_PET_SHARE, EXCLUSIVE_ROTATION_SECONDS,
                    EXOTIC_ITEMS, PETS, PET_MARKET_MAX_PRICE, PET_MARKET_PAGE, RARITIES, SHOP_ITEMS, fmt,
                    is_unsellable_pet, item_price, pets_for)

NO_MENTIONS = discord.AllowedMentions.none()


def roll_exclusive(g: int) -> tuple[str, str]:
    """('pet', id) or ('item', id). Exotic 1% of the time. Otherwise a pet, picked by rarity odds, or a normal shop item."""
    exotic = [("pet", p) for p, v in pets_for(g).items() if v[2] == "Exotic"] + [("item", i) for i in EXOTIC_ITEMS]
    if random.random() < EXCLUSIVE_EXOTIC_CHANCE:
        return random.choice(exotic)
    if random.random() < EXCLUSIVE_PET_SHARE:
        pool = {p: v for p, v in pets_for(g).items() if v[2] != "Exotic" and RARITIES[v[2]][0] > 0}
        tiers = sorted({v[2] for v in pool.values()})
        rarity = random.choices(tiers, weights=[RARITIES[t][0] for t in tiers])[0]
        return "pet", random.choice([p for p, v in pool.items() if v[2] == rarity])
    return "item", random.choice([i for i in SHOP_ITEMS if i not in EXOTIC_ITEMS])


def full_price(db, g: int, kind: str, iid: str) -> int:
    if kind == "pet":
        return db.merchant_price(g, iid)
    return item_price(iid, db.settings(g)["base_rate"])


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


class ExclusiveView(discord.ui.View):
    def __init__(self, cog, sold: bool = False):
        super().__init__(timeout=None)
        self.cog = cog
        if sold:
            self.buy.disabled = True

    @discord.ui.button(label="Buy", emoji="🛒", style=discord.ButtonStyle.success, custom_id="exclusive:buy")
    async def buy(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        text = await self.cog.buy(interaction.guild, interaction.user)
        await interaction.followup.send(text, ephemeral=True)

    @discord.ui.button(label="Place item for sale", emoji="🏷️", style=discord.ButtonStyle.primary,
                       custom_id="exclusive:sell")
    async def sell(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(ListingModal(self.cog))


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

    async def rotate(self, g: int):
        async with self.lock:
            db = self.bot.db
            st = await db.exclusive_state_get(g)
            guild = self.bot.get_guild(g)
            channel = guild.get_channel(st["channel_id"]) if guild and st.get("channel_id") else None
            if channel is None:
                return
            await self._delete(channel, st.get("message_id"))
            await self._delete(channel, st.get("tag_message_id"))
            kind, iid = roll_exclusive(g)
            full = full_price(db, g, kind, iid)
            st.update(kind=kind, id=iid, full=full, price=max(1, round(full * (1 - EXCLUSIVE_DISCOUNT))),
                      rotates_at=time.time() + EXCLUSIVE_ROTATION_SECONDS, sold_to=None,
                      message_id=None, tag_message_id=None)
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
            await channel.send(f"🛒 {user.mention} bought {label(kind, iid)} for **{fmt(price, g)}**.",
                               allowed_mentions=NO_MENTIONS)
            if kind == "pet" and PETS[iid][2] == "Exotic":
                await channel.send(f"🔓 **{PETS[iid][0]}** is now unlocked in petdex for everyone on this server.",
                                   allowed_mentions=NO_MENTIONS)
        return f"You bought {label(kind, iid)} for **{fmt(price, g)}**."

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
