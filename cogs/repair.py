"""Repair worn items with an Anvil. The cost depends on how much of the item's durability has been used."""
import random

from discord import app_commands
from discord.ext import commands

from cogs.shop import find_item
from config import DURABILITY, REPAIR_COST_SHARE, SHOP_ITEMS, fmt, item_price, repair_failure_chance


class Repair(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_command(name="repair", description="Repair an item with your Anvil. Costs more the more worn it is")
    @commands.guild_only()
    @app_commands.describe(item="The item to repair")
    async def repair(self, ctx: commands.Context, *, item: str):
        g, db, me = ctx.guild.id, self.bot.db, ctx.author
        iid = find_item(item)
        if iid is None or iid not in DURABILITY:
            return await ctx.send("That item can't be repaired.", ephemeral=True)
        owned = await db.items_owned(g, me.id)
        if "anvil" not in owned:
            return await ctx.send("You need an **Anvil** from the shop to repair items.", ephemeral=True)
        if iid not in owned:
            return await ctx.send(f"You don't own a **{SHOP_ITEMS[iid][0]}**.", ephemeral=True)
        hi = DURABILITY[iid][1]
        uses = min(await db.item_wear_uses(g, me.id, iid), hi)
        if uses == 0:
            return await ctx.send(f"Your **{SHOP_ITEMS[iid][0]}** is already in perfect condition.", ephemeral=True)
        full = item_price(iid, db.settings(g)["base_rate"])
        cost = max(1, round(full * REPAIR_COST_SHARE * uses / hi))
        if not await db.remove(g, me.id, cost):
            return await ctx.send(f"Repairing it costs **{fmt(cost, g)}** and you don't have enough.", ephemeral=True)
        repairs, restored = await db.item_repair_record(g, me.id, iid)
        if random.random() < repair_failure_chance(iid, repairs, restored):
            await db.item_break(g, me.id, iid)
            return await ctx.send(f"💥 The repair failed for **{fmt(cost, g)}** and your **{SHOP_ITEMS[iid][0]}** broke.",
                                  ephemeral=True)
        await db.item_repair(g, me.id, iid, uses)
        await ctx.send(f"🔨 Repaired your **{SHOP_ITEMS[iid][0]}** for **{fmt(cost, g)}**. It's back to full durability.",
                       ephemeral=True)


async def setup(bot):
    await bot.add_cog(Repair(bot))
