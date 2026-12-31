"""Repair worn items with an Anvil. The cost depends on how much of the item's durability has been used."""
import random

import discord
from discord import app_commands
from discord.ext import commands

from cogs.shop import find_item
from config import DURABILITY, REPAIR_COST_SHARE, SHOP_ITEMS, fmt, repair_failure_chance
from gamefmt import INFO, PUSH
from lobby import closing_view
from qol_rules import repair_cost


class Repair(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_command(name="repair", description="Repair an item with your Anvil. Costs more the more worn it is")
    @commands.guild_only()
    @app_commands.describe(item="The item to repair")
    async def repair(self, ctx: commands.Context, *, item: str):
        g, db, me = ctx.guild.id, self.bot.db, ctx.author
        if item.strip().lower() == "all":
            return await self.repair_everything(ctx)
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
        full = db.item_shop_price(g, iid)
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

    async def repair_everything(self, ctx: commands.Context):
        """`repair all`: repairs everything worn straight away, no confirm. Same rules as `repair <item>`."""
        g, me = ctx.guild.id, ctx.author
        owned = await self.bot.db.items_owned(g, me.id)
        if "anvil" not in owned:
            return await ctx.send("You need an **Anvil** from the shop to repair items.", ephemeral=True)
        lines = await repair_worn_items(self.bot.db, g, me.id)
        await ctx.send("\n".join(lines) or "Everything you own is in perfect condition.", ephemeral=True)

    @commands.hybrid_command(name="repairall", description="Repair every worn item you own in one go. Needs an Anvil")
    @commands.guild_only()
    async def repair_all(self, ctx: commands.Context):
        g, db, me = ctx.guild.id, self.bot.db, ctx.author
        owned = await db.items_owned(g, me.id)
        if "anvil" not in owned:
            return await ctx.send("You need an **Anvil** from the shop to repair items.", ephemeral=True)
        plan = []
        for iid in sorted(owned):
            if iid not in DURABILITY:
                continue
            hi = DURABILITY[iid][1]
            uses = min(await db.item_wear_uses(g, me.id, iid), hi)
            if uses:
                plan.append((iid, repair_cost(db.item_shop_price(g, iid), REPAIR_COST_SHARE, uses, hi)))
        if not plan:
            return await ctx.send("Everything you own is in perfect condition.", ephemeral=True)
        view = RepairAllView(self, g, me, plan, sum(cost for _, cost in plan))
        view.message = await ctx.send(view=view, ephemeral=True)


async def repair_worn_items(db, guild_id: int, uid: int) -> list[str]:
    """Repairs every worn item the user owns, most of them in one pass. Costs are worked out per item at the time
    of the repair. Stops when the user runs out of money. Returns one line per item."""
    owned = await db.items_owned(guild_id, uid)
    lines = []
    for iid in sorted(owned):
        if iid not in DURABILITY:
            continue
        hi = DURABILITY[iid][1]
        uses = min(await db.item_wear_uses(guild_id, uid, iid), hi)
        if not uses:
            continue
        cost = repair_cost(db.item_shop_price(guild_id, iid), REPAIR_COST_SHARE, uses, hi)
        if not await db.remove(guild_id, uid, cost):
            lines.append(f"Ran out of money before **{SHOP_ITEMS[iid][0]}**.")
            break
        repairs, restored = await db.item_repair_record(guild_id, uid, iid)
        if random.random() < repair_failure_chance(iid, repairs, restored):
            await db.item_break(guild_id, uid, iid)
            lines.append(f"💥 The repair of your **{SHOP_ITEMS[iid][0]}** failed and it broke.")
        else:
            await db.item_repair(guild_id, uid, iid, uses)
            lines.append(f"🔨 Repaired your **{SHOP_ITEMS[iid][0]}** for {fmt(cost, guild_id)}.")
    return lines


class RepairAllView(discord.ui.LayoutView):
    """Asked before ,repairall. Nothing is charged until the button is pressed. The costs are worked out again on the
    press, because the wear may have changed since the prompt."""

    def __init__(self, cog: Repair, guild_id: int, user: discord.Member, plan: list[tuple[str, int]], total: int):
        super().__init__(timeout=60)
        self.cog, self.g, self.user = cog, guild_id, user
        self.done = False
        self.message: discord.Message | None = None
        rows = "\n".join(f"{SHOP_ITEMS[iid][1]} **{SHOP_ITEMS[iid][0]}**: {fmt(cost, guild_id)}" for iid, cost in plan)
        text = f"## Repair everything?\n{rows}\n**Total: {fmt(total, guild_id)}**"
        go = discord.ui.Button(label=f"Repair all for {total:,}", style=discord.ButtonStyle.success)
        later = discord.ui.Button(label="Not now", style=discord.ButtonStyle.secondary)
        go.callback = self._go
        later.callback = self._later
        self.add_item(discord.ui.Container(discord.ui.TextDisplay(text), discord.ui.ActionRow(go, later),
                                           accent_colour=discord.Colour.gold()))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user.id:
            await interaction.response.send_message("This repair is for someone else.", ephemeral=False)
            return False
        return True

    async def _go(self, interaction: discord.Interaction):
        if self.done:
            return await interaction.response.send_message("This offer is over.", ephemeral=False)
        self.done = True
        self.stop()
        await interaction.response.defer()
        lines = await repair_worn_items(self.cog.bot.db, self.g, self.user.id)
        # an empty edit is refused on this kind of message, so the prompt becomes a card with the result
        await interaction.response.edit_message(
            view=closing_view("\n".join(lines) or "Nothing needed repairing any more.", INFO))

    async def _later(self, interaction: discord.Interaction):
        if self.done:
            return await interaction.response.send_message("This offer is over.", ephemeral=False)
        self.done = True
        self.stop()
        await interaction.response.edit_message(view=closing_view("👋 Nothing repaired.", PUSH))

    async def on_timeout(self):
        if self.done:
            return
        self.done = True
        if self.message is not None:
            try:
                await self.message.edit(view=closing_view("⌛ That offer expired. Nothing was repaired.", PUSH))
            except discord.HTTPException:
                pass


async def setup(bot):
    await bot.add_cog(Repair(bot))
