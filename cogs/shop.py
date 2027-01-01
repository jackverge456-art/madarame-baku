import re

import discord
from discord import app_commands
from discord.ext import commands

from config import EXOTIC_ITEMS, SHOP_ITEMS, fmt, pets_for, symbol
from qol_rules import parse_quantity
from utils import group_help, parse_amount

NO_MENTIONS = discord.AllowedMentions.none()

# item kind -> shop page
SHOP_CATEGORY = {"weapon": "weapons", "armour": "armour", "pet_weapon": "pet", "pet_armour": "pet",
                 "pet_slot": "other", "tool": "other"}   # Anvil and Pet Pouch sit under "Roles & more"

MATCH_ROLE = "kaiser"       # the shop role that wins the BAN match has a shop page of its own


def find_role(guild: discord.Guild, items: dict[int, int], text: str) -> discord.Role | None:
    """Find a shop role from an id, a @mention or a (partial) name."""
    text = text.strip()
    m = re.fullmatch(r"<@&(\d+)>", text)
    if m:
        text = m.group(1)
    if text.isdigit():
        return guild.get_role(int(text)) if int(text) in items else None
    wanted = text.casefold()
    roles = [r for r in (guild.get_role(rid) for rid in items) if r]
    for role in roles:
        if role.name.casefold() == wanted:
            return role
    for role in roles:
        if role.name.casefold().startswith(wanted):
            return role
    return None


def find_item(text: str) -> str | None:
    """Find a shop item id from its id or (partial) name, e.g. 'iron sword'."""
    text = text.strip().casefold().replace(" ", "_")
    if text in SHOP_ITEMS:
        return text
    for item_id, v in SHOP_ITEMS.items():
        if v[0].casefold().replace(" ", "_") == text:
            return item_id
    return None


PAGE_SIZE = 6       # Discord allows 40 components in one message
CUSTOM_EMOJI = re.compile(r"<a?:\w+:\d+>")


def price_button(guild_id: int, price: int) -> dict:
    """Button arguments showing the currency icon and price."""
    sym = symbol(guild_id)
    if CUSTOM_EMOJI.fullmatch(sym):
        return {"emoji": discord.PartialEmoji.from_str(sym), "label": f"{price:,}"}
    return {"label": f"{sym} {price:,}"}


class StoreView(discord.ui.LayoutView):
    """The shop: one row per item with a green buy button showing the price, cheapest first.
    One page per category: weapons, armour, pet gear, and roles and other items."""

    TABS = {"weapons": "Weapons", "armour": "Armour", "pet": "Pet gear", "other": "Roles & more",
            "protoporpos": "Protoporpos"}

    def __init__(self, cog, guild: discord.Guild, entries: list[dict], balance: int | None = None):
        super().__init__(timeout=None)
        self.cog, self.guild, self.entries, self.page, self.tab = cog, guild, entries, 0, "weapons"
        self.balance = balance   # cash when the shop was opened, shown in the header
        self.build()

    def build(self):
        self.clear_items()
        g = self.guild.id
        shown = sorted((e for e in self.entries if e["cat"] == self.tab), key=lambda e: (e["price"], e["name"]))
        pages = max(1, -(-len(shown) // PAGE_SIZE))
        cash = f"Your cash: **{fmt(self.balance, g)}**\n" if self.balance is not None else ""
        parts = [discord.ui.TextDisplay(
            f"## Store\n{cash}Click a button below to instantly buy an item.\n"
            "For more details before purchasing, use the prefix with `item info <name>`.")]
        for entry in shown[self.page * PAGE_SIZE:(self.page + 1) * PAGE_SIZE]:
            button = discord.ui.Button(style=discord.ButtonStyle.success, **price_button(g, entry["price"]))
            button.callback = self.buy_callback(entry["key"])
            parts.append(discord.ui.Separator())
            parts.append(discord.ui.Section(f"{entry['emoji']} **{entry['name']}**\n-# {entry['desc']}",
                                            accessory=button))
        if not shown:
            parts.append(discord.ui.TextDisplay("Nothing is for sale here yet."))
        controls, paging = [], []
        for key, label in self.TABS.items():
            if key == "protoporpos" and not any(e["cat"] == key for e in self.entries):
                continue            # this server doesn't sell the role
            tab = discord.ui.Button(label=label, style=discord.ButtonStyle.primary if key == self.tab
                                    else discord.ButtonStyle.secondary, disabled=key == self.tab)
            tab.callback = self.tab_callback(key)
            controls.append(tab)
        if pages > 1:
            prev = discord.ui.Button(label="Previous", style=discord.ButtonStyle.secondary, disabled=self.page == 0)
            nxt = discord.ui.Button(label=f"Next ({self.page + 1}/{pages})", style=discord.ButtonStyle.secondary,
                                    disabled=self.page >= pages - 1)
            prev.callback, nxt.callback = self.page_callback(-1), self.page_callback(1)
            paging = [prev, nxt]
        parts.append(discord.ui.Separator())
        parts.append(discord.ui.ActionRow(*controls))
        if paging:
            parts.append(discord.ui.ActionRow(*paging))
        self.add_item(discord.ui.Container(*parts, accent_colour=discord.Colour.blue()))

    def tab_callback(self, key: str):
        async def callback(interaction: discord.Interaction):
            self.tab, self.page = key, 0
            self.build()
            await interaction.response.edit_message(view=self)
        return callback

    def buy_callback(self, key: str):
        async def callback(interaction: discord.Interaction):
            _, text = await self.cog.purchase(interaction.guild, interaction.user, key)
            await interaction.response.send_message(text, ephemeral=False, allowed_mentions=NO_MENTIONS)
        return callback

    def page_callback(self, step: int):
        async def callback(interaction: discord.Interaction):
            self.page += step
            self.build()
            await interaction.response.edit_message(view=self)
        return callback


def fit_lines(lines: list[str], limit: int = 1024) -> str:
    """Join lines into one embed field. Discord refuses a field over 1024 characters, so the rest become 'and N more'."""
    text, keep = "\n".join(lines), len(lines)
    while len(text) > limit:
        keep -= 1
        text = "\n".join([*lines[:keep], f"…and {len(lines) - keep} more"])
    return text


class Shop(commands.Cog):
    """Members spend coins on roles and items. Admins stock the shop."""

    def __init__(self, bot):
        self.bot = bot
        self.buying_roles: set[tuple[int, int, int]] = set()     # (guild, member, role) being bought right now

    # ----- helpers -----

    def price_of(self, guild_id: int, item_id: str) -> int:
        """An admin's price from /shop price, else the default from the server's base rate."""
        return self.bot.db.item_shop_price(guild_id, item_id)

    async def refresh_market(self, guild_id: int):
        """Tell the market channel a shop price changed so its exclusive item shows the new price."""
        market = self.bot.get_cog("ExclusiveMarket")
        if market is not None:
            await market.refresh(guild_id)

    async def entries(self, guild: discord.Guild) -> list[dict]:

        from db import featured_items
        featured = featured_items(guild.id)
        out = [{"key": f"item:{i}", "emoji": v[1], "name": v[0],
                "desc": v[5] + (" ⭐ Featured this week: 25% off." if i in featured else ""),
                "price": self.price_of(guild.id, i), "cat": SHOP_CATEGORY.get(v[2], "other")}
               for i, v in SHOP_ITEMS.items() if i not in EXOTIC_ITEMS]
        for role_id, price in await self.bot.db.shop_items(guild.id):
            role = guild.get_role(role_id)
            if role:
                match = role.name.strip().casefold() == MATCH_ROLE
                out.append({"key": f"role:{role.id}", "emoji": "👑" if match else "🏷️", "name": role.name,
                            "desc": "Win Protoporpos" if match else f"Grants the {role.name} role", "price": price,
                            "cat": "protoporpos" if match else "other"})
        return out

    async def resolve(self, guild: discord.Guild, text: str) -> str | None:
        """Turn typed text (or an autocomplete value) into 'item:<id>' or 'role:<id>'."""
        if text.startswith(("item:", "role:")):
            return text
        item_id = find_item(text)
        if item_id:
            return f"item:{item_id}"
        roles = dict(await self.bot.db.shop_items(guild.id))
        role = find_role(guild, roles, text)
        return f"role:{role.id}" if role else None

    async def purchase(self, guild: discord.Guild, member: discord.Member, key: str) -> tuple[bool, str]:
        """Buy an item or role. Returns (success, message)."""
        db = self.bot.db
        kind, _, ident = key.partition(":")
        if kind == "item":
            if ident not in SHOP_ITEMS or ident in EXOTIC_ITEMS:
                return False, "That item doesn't exist."
            name, emoji, _k, _v, _m, desc = SHOP_ITEMS[ident]
            if ident in await db.items_owned(guild.id, member.id):
                return False, f"You already own the {name}."
            price = self.price_of(guild.id, ident)
            if not await db.remove(guild.id, member.id, price):
                return False, f"The {name} costs {fmt(price, guild.id)} and you don't have enough."
            if not await db.item_add(guild.id, member.id, ident):       # a double click already bought it
                await db.add(guild.id, member.id, price)
                return False, f"You already own the {name}."
            return True, f"🛍️ You bought {emoji} **{name}** for {fmt(price, guild.id)}!\n{desc}"
        roles = dict(await db.shop_items(guild.id))
        role = guild.get_role(int(ident)) if ident.isdigit() and int(ident) in roles else None
        if role is None:
            return False, "That isn't for sale. Check the shop for what's available."
        price = roles[role.id]
        if role in member.roles:
            return False, "You already have that role."
        me = guild.me
        if not me.guild_permissions.manage_roles or role >= me.top_role:
            return False, "I can't hand out that role. An admin needs to give me Manage Roles and move my role above it."
        buying = (guild.id, member.id, role.id)
        if buying in self.buying_roles:         # a double click: the first one is still handing the role out
            return False, "You're already buying that role."
        self.buying_roles.add(buying)
        try:
            if not await db.remove(guild.id, member.id, price):
                return False, f"That costs {fmt(price, guild.id)} and you don't have enough."
            try:
                await member.add_roles(role, reason="Bought from the coin shop")
            except discord.HTTPException:
                await db.add(guild.id, member.id, price)  # refund
                return False, "Something went wrong giving you the role, so you were refunded."
        finally:
            self.buying_roles.discard(buying)
        return True, f"🛍️ You bought **{role.name}** for {fmt(price, guild.id)}!"

    async def autocomplete(self, interaction: discord.Interaction, current: str):
        choices = []
        for e in await self.entries(interaction.guild):
            if current.lower() in e["name"].lower():
                choices.append(app_commands.Choice(name=f"{e['name'][:65]} ({e['price']:,} coins)", value=e["key"]))
        return choices[:25]

    # ----- commands -----

    @commands.hybrid_group(name="shop", description="Open the store", fallback="view")
    @commands.guild_only()
    async def shop(self, ctx: commands.Context):
        cash = await self.bot.db.balance(ctx.guild.id, ctx.author.id)
        await ctx.send(view=StoreView(self, ctx.guild, await self.entries(ctx.guild), balance=cash))

    @commands.hybrid_command(name="inventory", aliases=["inv"], description="See the items and pets you own")
    @commands.guild_only()
    async def inventory(self, ctx: commands.Context, user: discord.Member | None = None):
        user = user or ctx.author
        g, uid = ctx.guild.id, user.id
        db = self.bot.db

        owned_items = await db.items_owned(g, uid)
        pet_rows = await db.pet_list(g, uid)
        pet_levels = await db.pet_levels(g, uid)
        known_pets = pets_for(g)

        embed = discord.Embed(title=f"🎒 {user.display_name}'s inventory",
                              color=discord.Color.blurple())

        item_lines = [
            f"{SHOP_ITEMS[item_id][1]} **{SHOP_ITEMS[item_id][0]}**"
            for item_id in sorted(owned_items)
            if item_id in SHOP_ITEMS
        ]
        embed.add_field(name=f"Items ({len(item_lines)})",
                        value=fit_lines(item_lines) or "No items owned.",
                        inline=False)

        pet_lines = []
        for pet_id, count, level in sorted(pet_rows, key=lambda row: known_pets.get(row[0], (row[0],))[0].casefold()):
            if pet_id not in known_pets:
                continue
            name, emoji, rarity = known_pets[pet_id]
            level = pet_levels.get(pet_id, (level, 0, 0))[0]
            pet_lines.append(f"{emoji} **{name}** ×{count} • Lv {level} • {rarity}")

        embed.add_field(name=f"Pets ({sum(row[1] for row in pet_rows)})",
                        value=fit_lines(pet_lines) or "No pets owned.",
                        inline=False)
        held, limit = await db.pet_slots(g, uid)
        embed.set_footer(text=f"Pet capacity: {held}/{limit}")
        await ctx.send(embed=embed)

    @commands.hybrid_command(description="Buy a role or item from the shop")
    @commands.guild_only()
    @app_commands.describe(item="The role or item to buy (pick from the list)")
    async def buy(self, ctx: commands.Context, *, item: str):
        await self.do_buy(ctx, item)

    async def do_buy(self, ctx: commands.Context, text: str):
        # "Pet Pouch x5" buys five, stopping at the first purchase that fails (no quantity means one)
        name, quantity = parse_quantity(text)
        key = await self.resolve(ctx.guild, name)
        if key is None:
            return await ctx.send("That isn't in the shop. Check the shop command for what's for sale.", ephemeral=False)
        if quantity == 1:
            ok, msg = await self.purchase(ctx.guild, ctx.author, key)
            return await ctx.send(msg, ephemeral=not ok, allowed_mentions=NO_MENTIONS)
        bought, reason = 0, ""
        for _ in range(quantity):
            ok, msg = await self.purchase(ctx.guild, ctx.author, key)
            if not ok:
                reason = msg
                break
            bought += 1
        if not bought:
            return await ctx.send(reason, ephemeral=True, allowed_mentions=NO_MENTIONS)
        summary = f"Bought **{bought}** of {quantity}." + (f" {reason}" if reason else "")
        await ctx.send(summary, ephemeral=False, allowed_mentions=NO_MENTIONS)

    buy.autocomplete("item")(autocomplete)

    @commands.hybrid_group(name="item", description="Buy items or see their details")
    @commands.guild_only()
    async def item(self, ctx: commands.Context):
        await group_help(ctx)

    @item.command(name="buy", description="Buy a role or item from the shop")
    @commands.guild_only()
    @app_commands.describe(name="The role or item to buy (pick from the list)")
    async def item_buy(self, ctx: commands.Context, *, name: str):
        await self.do_buy(ctx, name)

    @item.command(name="info", description="See what an item does before you buy it")
    @commands.guild_only()
    @app_commands.describe(name="The role or item (pick from the list)")
    async def item_info(self, ctx: commands.Context, *, name: str):
        g = ctx.guild.id
        key = await self.resolve(ctx.guild, name)
        entry = next((e for e in await self.entries(ctx.guild) if e["key"] == key), None)
        if entry is None:
            return await ctx.send("I couldn't find that item or role in the shop.", ephemeral=False)
        owned = ""
        if key.startswith("item:"):
            kind = SHOP_ITEMS[key[5:]][2]
            owned = "\nYou own this." if key[5:] in await self.bot.db.items_owned(g, ctx.author.id) else ""
            entry = dict(entry, desc=f"{entry['desc']}\nType: {kind}")
        embed = discord.Embed(title=f"{entry['emoji']} {entry['name']}", description=f"{entry['desc']}{owned}")
        embed.add_field(name="Price", value=fmt(entry["price"], g))
        await ctx.send(embed=embed)

    item_info.autocomplete("name")(autocomplete)
    item_buy.autocomplete("name")(autocomplete)

    @shop.command(name="price", description="Admin: set or reset the price of a shop item")
    @commands.guild_only()
    @app_commands.describe(price="New price, e.g. 5000 or 2k. Type reset to go back to the default",
                           item="The item (pick from the list)")
    async def shop_price(self, ctx: commands.Context, price: str, *, item: str):
        if not ctx.author.guild_permissions.administrator:
            return await ctx.send("You need the Administrator permission to change shop prices.", ephemeral=False)
        g = ctx.guild.id
        ident = find_item(item)
        if ident is None:
            return await ctx.send("I couldn't find that item. Pick one from the list.", ephemeral=False)
        name, emoji = SHOP_ITEMS[ident][0], SHOP_ITEMS[ident][1]
        if price.strip().lower() == "reset":
            await self.bot.db.item_price_reset(g, ident)
            await self.refresh_market(g)
            return await ctx.send(f"{emoji} **{name}** is back to its default price of "
                                  f"{fmt(self.price_of(g, ident), g)}.", ephemeral=False)
        ok, value = parse_amount(price)
        if not ok or value is None:
            return await ctx.send("The price must be a number like 5000 or 2k, or reset.", ephemeral=False)
        await self.bot.db.item_price_set(g, ident, value)
        await self.refresh_market(g)
        await ctx.send(f"{emoji} **{name}** now costs {fmt(value, g)}.", ephemeral=False)

    async def item_autocomplete(self, interaction: discord.Interaction, current: str):
        return [app_commands.Choice(name=f"{v[0]} ({self.price_of(interaction.guild.id, k):,})", value=k)
                for k, v in SHOP_ITEMS.items() if current.lower() in v[0].lower() and k not in EXOTIC_ITEMS][:25]

    shop_price.autocomplete("item")(item_autocomplete)

    @shop.command(name="add", description="Admin: add or reprice a role in the shop")
    @commands.guild_only()
    async def shop_add(self, ctx: commands.Context, role: discord.Role, price: commands.Range[int, 1, 10**12]):
        if not ctx.author.guild_permissions.administrator:
            return await ctx.send("You need Administrator for that.", ephemeral=False)
        if role.is_default() or role.managed:
            return await ctx.send("That role can't be sold.", ephemeral=False)
        await self.bot.db.shop_set(ctx.guild.id, role.id, price)
        await ctx.send(f"Added {role.mention} to the shop for {fmt(price, ctx.guild.id)}.",
                       ephemeral=False, allowed_mentions=NO_MENTIONS)

    @shop.command(name="remove", description="Admin: remove a role from the shop")
    @commands.guild_only()
    async def shop_remove(self, ctx: commands.Context, role: discord.Role):
        if not ctx.author.guild_permissions.administrator:
            return await ctx.send("You need Administrator for that.", ephemeral=False)
        removed = await self.bot.db.shop_remove(ctx.guild.id, role.id)
        msg = f"Removed **{role.name}** from the shop." if removed else "That role wasn't in the shop."
        await ctx.send(msg, ephemeral=False)


async def setup(bot):
    await bot.add_cog(Shop(bot))
