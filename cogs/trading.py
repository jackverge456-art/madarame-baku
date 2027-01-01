"""Pet trading and the pet market. Trade a pet with another player for one of theirs of the same rarity, or for coins
(worth its level-scaled price). List a pet on the market for your own price and anyone can buy it."""
import asyncio
import math

import discord
from discord import app_commands
from discord.ext import commands

from cogs.exclusive import label as exclusive_label

import activity
import banmatch
from cogs.pets import find_pet
import config
from config import PETS, RARITIES, PET_MARKET_MAX_PRICE, PET_MARKET_PAGE, PET_TRADE_SECONDS, fmt, is_unsellable_pet, pet_trade_value

NO_MENTIONS = discord.AllowedMentions.none()
STALL_PAGE = 5                 # player listings per page of the market stall
STALL_RESET_SECONDS = 300      # after this long with no page turns, the stall goes back to page 1


class StallView(discord.ui.View):
    """The market stall: the exclusive item at the top, then player listings 5 to a page. Anyone can turn the pages.
    After STALL_RESET_SECONDS with no page turns, it goes back to the first page."""

    def __init__(self, bot, guild: discord.Guild, listings: list, exclusive: dict):
        super().__init__(timeout=None)
        self.bot, self.guild = bot, guild
        self.listings, self.exclusive = listings, exclusive
        self.page = 0
        self.pages = max(1, math.ceil(len(listings) / STALL_PAGE))
        self.message: discord.Message | None = None
        self._reset_task: asyncio.Task | None = None
        self._sync_buttons()

    def restart_timer(self):
        if self._reset_task is not None:
            self._reset_task.cancel()
        self._reset_task = asyncio.get_running_loop().create_task(self._reset_later())

    async def _reset_later(self):
        try:
            await asyncio.sleep(STALL_RESET_SECONDS)
        except asyncio.CancelledError:
            return
        self.page = 0
        self._sync_buttons()
        if self.message is not None:
            try:
                await self.message.edit(embed=self.embed(), view=self)
            except discord.HTTPException:
                pass

    def _sync_buttons(self):
        self.prev_page.disabled = self.page == 0
        self.next_page.disabled = self.page >= self.pages - 1
        self.first_page.disabled = self.page == 0
        self.last_page.disabled = self.page >= self.pages - 1
        self.buy_exclusive.disabled = not self.exclusive.get("kind") or bool(self.exclusive.get("sold_to"))

    def embed(self) -> discord.Embed:
        g = self.guild.id
        emb = discord.Embed(title="🏪 Market stall", colour=discord.Colour.gold())
        ex = self.exclusive
        if ex.get("kind"):
            if ex.get("sold_to"):
                status = f"Sold to <@{ex['sold_to']}>"
            else:
                status = f"Rotates <t:{int(ex['rotates_at'])}:R> • first buyer gets it"
            emb.add_field(name=f"🌟 EXCLUSIVE • {int(config.EXCLUSIVE_DISCOUNT * 100)}% OFF 🌟", inline=False,
                          value=f"> {exclusive_label(ex['kind'], ex['id'])}\n> **{fmt(ex['price'], g)}** ~~{fmt(ex['full'], g)}~~\n> {status}")
        else:
            emb.add_field(name="🌟 EXCLUSIVE 🌟", inline=False, value="> Nothing is on sale right now.")
        chunk = self.listings[self.page * STALL_PAGE:(self.page + 1) * STALL_PAGE]
        lines = []
        for lid, seller, pid, level, price in chunk:
            name, emoji, _rarity = PETS[pid]
            lines.append(f"`#{lid}` {emoji} **{name}** Lv {level} • **{fmt(price, g)}** • <@{seller}>")
        emb.add_field(name=f"For sale by players ({len(self.listings)})", inline=False,
                      value="\n".join(lines) if lines else "Nothing listed yet. List a pet with the market channel's button.")
        prefix = self.bot.db.prefix(g)
        emb.set_footer(text=f"Page {self.page + 1}/{self.pages} • buy a listing with {prefix}market buy <number>")
        return emb

    async def _turn(self, interaction: discord.Interaction, step: int):
        await self._jump(interaction, self.page + step)

    async def _jump(self, interaction: discord.Interaction, page: int):
        self.message = interaction.message
        self.page = min(max(page, 0), self.pages - 1)
        self._sync_buttons()
        self.restart_timer()
        await interaction.response.edit_message(embed=self.embed(), view=self)

    @discord.ui.button(label="Previous", style=discord.ButtonStyle.secondary)
    async def prev_page(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._turn(interaction, -1)

    @discord.ui.button(label="Next", style=discord.ButtonStyle.secondary)
    async def next_page(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._turn(interaction, 1)

    @discord.ui.button(label="First", style=discord.ButtonStyle.secondary)
    async def first_page(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._jump(interaction, 0)

    @discord.ui.button(label="Last", style=discord.ButtonStyle.secondary)
    async def last_page(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._jump(interaction, self.pages - 1)

    @discord.ui.button(label="Buy exclusive", emoji="🛒", style=discord.ButtonStyle.success)
    async def buy_exclusive(self, interaction: discord.Interaction, button: discord.ui.Button):
        cog = interaction.client.get_cog("ExclusiveMarket")
        if cog is None:
            return await interaction.response.send_message("The exclusive market is off.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        text = await cog.buy(interaction.guild, interaction.user)
        await interaction.followup.send(text, ephemeral=True)


def owned_level(rows: list, pet_id: str) -> int | None:
    """The level of a pet from db.pet_list rows, or None if the member doesn't own it."""
    for pid, _count, level in rows:
        if pid == pet_id:
            return level
    return None


class CounterModal(discord.ui.Modal, title="Counter-offer"):
    coins = discord.ui.TextInput(label="Coins you'll pay", placeholder="e.g. 5000", max_length=15)

    def __init__(self, trade: "TradeView"):
        super().__init__()
        self.trade = trade

    async def on_submit(self, interaction: discord.Interaction):
        try:
            amount = int(str(self.coins).replace(",", "").strip())
        except ValueError:
            return await interaction.response.send_message("Type a whole number of coins.", ephemeral=True)
        if not 1 <= amount <= 10**12:
            return await interaction.response.send_message("The price must be between 1 and 1,000,000,000,000.", ephemeral=True)
        await self.trade.send_counter(interaction, amount)


class TradeView(discord.ui.View):
    """An offer from one player to another. The target accepts or declines. The offerer can cancel it.
    A coin offer can be countered once: the target names a new price and the offerer accepts or declines it."""
    one_at_a_time = True        # a double click on Accept must not run the trade twice

    def __init__(self, bot, guild_id: int, offerer: discord.Member, target: discord.Member, give_pet: str,
                 give_level: int, want_pet: str | None = None, want_level: int = 0, coins: int = 0,
                 decider: discord.Member | None = None, counterable: bool = True):
        super().__init__(timeout=PET_TRADE_SECONDS)
        self.bot, self.db, self.g = bot, bot.db, guild_id
        self.offerer, self.target = offerer, target
        self.decider = decider or target          # the player who accepts or declines this offer
        self.give_pet, self.give_level = give_pet, give_level
        self.want_pet, self.want_level, self.coins = want_pet, want_level, coins
        self.done = False
        self.message: discord.Message | None = None
        if not (counterable and want_pet is None):
            self.remove_item(self.counter)

    def describe(self) -> str:
        offer = f"{PETS[self.give_pet][1]} **{PETS[self.give_pet][0]}** (level {self.give_level})"
        if self.want_pet:
            want = f"{PETS[self.want_pet][1]} **{PETS[self.want_pet][0]}** (level {self.want_level})"
        else:
            want = f"**{fmt(self.coins, self.g)}**"
        return f"🤝 {self.offerer.mention} offers {offer} to {self.target.mention} for {want}."

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id not in (self.offerer.id, self.target.id):
            await interaction.response.send_message("This trade isn't yours.", ephemeral=True)
            return False
        return True

    async def send_counter(self, interaction: discord.Interaction, amount: int):
        """Replace this offer with a new price. The offerer now decides, and it can't be countered again."""
        if self.done:
            return await interaction.response.send_message("This trade is over.", ephemeral=True)
        self.done = True
        self.stop()
        new = TradeView(self.bot, self.g, self.offerer, self.target, self.give_pet, self.give_level, coins=amount,
                        decider=self.offerer, counterable=False)
        await interaction.response.send_message("↩️ Counter-offer sent.", ephemeral=True)
        if self.message is not None:
            try:
                await self.message.edit(content=f"↩️ {self.target.mention} counter-offered **{fmt(amount, self.g)}**.", view=None)
            except discord.HTTPException:
                pass
        text = (f"🤝 {self.target.mention} counter-offers **{fmt(amount, self.g)}** for {PETS[self.give_pet][1]} "
                f"**{PETS[self.give_pet][0]}** (level {self.give_level}). {self.offerer.mention}, accept or decline.")
        new.message = await interaction.channel.send(content=text, view=new)

    async def _finish(self, interaction: discord.Interaction, text: str):
        self.done = True
        self.stop()
        await interaction.response.edit_message(content=text, view=None)

    async def _execute(self) -> str:
        """Move the pets and coins. Returns the result text."""
        g, db = self.g, self.db
        if await banmatch.join_reason(db, g, self.offerer.id) or await banmatch.join_reason(db, g, self.target.id):
            return "One of you is playing in the BAN match, so this trade can't go through."
        if self.want_pet:
            if not await db.pet_swap(g, self.offerer.id, self.give_pet, self.target.id, self.want_pet,
                                     expected=(self.give_level, self.want_level)):
                return "The trade failed. One of you no longer has that pet at that level, or it's a favourite."
            activity.other(g, f"🔁 {self.offerer.mention} traded a {PETS[self.give_pet][0]} to {self.target.mention} "
                              f"for a {PETS[self.want_pet][0]}")
            return (f"🔁 Trade done: {self.offerer.mention} got {PETS[self.want_pet][1]} **{PETS[self.want_pet][0]}** "
                    f"and {self.target.mention} got {PETS[self.give_pet][1]} **{PETS[self.give_pet][0]}**.")
        held, limit = await db.pet_slots(g, self.target.id)
        if held >= limit:
            return f"{self.target.mention}'s pets are full ({held}/{limit})."
        level = await db.pet_take(g, self.offerer.id, self.give_pet)
        if level is None:
            return "The trade failed. That pet is no longer available."
        if level != self.give_level:
            await db.pet_give(g, self.offerer.id, self.give_pet, level)
            return "The trade failed. That pet's level changed since the offer."
        if not await db.remove(g, self.target.id, self.coins):
            await db.pet_give(g, self.offerer.id, self.give_pet, level)
            return f"{self.target.mention} can't pay **{fmt(self.coins, g)}**."
        await db.add(g, self.offerer.id, self.coins)
        await db.pet_give(g, self.target.id, self.give_pet, level)
        activity.other(g, f"💰 {self.offerer.mention} sold a level {level} {PETS[self.give_pet][0]} to "
                          f"{self.target.mention} for {fmt(self.coins, g)}")
        return (f"💰 Trade done: {self.target.mention} paid **{fmt(self.coins, g)}** for "
                f"{PETS[self.give_pet][1]} **{PETS[self.give_pet][0]}**.")

    @discord.ui.button(label="Accept", style=discord.ButtonStyle.success)
    async def accept(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.done:
            return await interaction.response.send_message("This trade is over.", ephemeral=True)
        if interaction.user.id != self.decider.id:
            return await interaction.response.send_message("Only the player being offered the trade can accept.",
                                                           ephemeral=True)
        self.done = True        # before anything moves, so a counter-offer or a timeout can't act on this offer meanwhile
        text = await self._execute()
        await self._finish(interaction, text)

    @discord.ui.button(label="Decline", style=discord.ButtonStyle.danger)
    async def decline(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.done:
            return await interaction.response.send_message("This trade is over.", ephemeral=True)
        who = "declined" if interaction.user.id == self.decider.id else "cancelled"
        await self._finish(interaction, f"❌ Trade {who}.")

    @discord.ui.button(label="Counter", style=discord.ButtonStyle.secondary)
    async def counter(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.done:
            return await interaction.response.send_message("This trade is over.", ephemeral=True)
        if interaction.user.id != self.decider.id:
            return await interaction.response.send_message("Only the player being offered the trade can counter.",
                                                           ephemeral=True)
        await interaction.response.send_modal(CounterModal(self))

    async def on_timeout(self):
        if self.done:
            return
        self.done = True
        if self.message is not None:
            try:
                await self.message.edit(content="⌛ That trade offer expired.", view=None)
            except discord.HTTPException:
                pass


class Trading(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_command(name="trade", description="Offer a pet to a player for one of theirs of the same rarity, or for coins")
    @commands.guild_only()
    @app_commands.describe(member="The player to trade with",
                           text="Your pet, then 'for' and their pet or 'coins', e.g. Fox for Raccoon")
    async def trade(self, ctx: commands.Context, member: discord.Member, *, text: str):
        g, db, me = ctx.guild.id, self.bot.db, ctx.author
        if member.bot or member.id == me.id:
            return await ctx.send("Pick someone else to trade with.", ephemeral=False)
        give_name, _, receive = text.partition(" for ")
        if not receive.strip():
            return await ctx.send(f"Write it as `{db.prefix(g)}trade @player Fox for Raccoon` or "
                                  f"`{db.prefix(g)}trade @player Fox for coins`.", ephemeral=False)
        give_pid = find_pet(g, give_name.strip())
        if give_pid is None:
            return await ctx.send(f"No pet called **{give_name.strip()}**.", ephemeral=False)
        if is_unsellable_pet(give_pid):
            return await ctx.send(f"**{PETS[give_pid][0]}** is exotic and can't be traded.", ephemeral=False)
        give_level = owned_level(await db.pet_list(g, me.id), give_pid)
        if give_level is None:
            return await ctx.send(f"You don't own a **{PETS[give_pid][0]}**.", ephemeral=False)
        if give_pid in await db.user_favourites(g, me.id):
            return await ctx.send(f"**{PETS[give_pid][0]}** is a favourite. Unfavourite it to trade it.", ephemeral=False)

        if receive.strip().lower() == "coins":
            coins = pet_trade_value(db.merchant_price(g, give_pid), give_pid, give_level)
            view = TradeView(self.bot, g, me, member, give_pid, give_level, coins=coins)
        else:
            want_pid = find_pet(g, receive.strip())
            if want_pid is None:
                return await ctx.send(f"No pet called **{receive.strip()}**.", ephemeral=False)
            if is_unsellable_pet(want_pid):
                return await ctx.send(f"**{PETS[want_pid][0]}** is exotic and can't be traded.", ephemeral=False)
            if PETS[want_pid][2] != PETS[give_pid][2]:
                return await ctx.send("Pets can only be traded for pets of the same rarity. You can trade for coins instead.",
                                      ephemeral=False)
            want_level = owned_level(await db.pet_list(g, member.id), want_pid)
            if want_level is None:
                return await ctx.send(f"{member.display_name} doesn't own a **{PETS[want_pid][0]}**.", ephemeral=False)
            if want_pid in await db.user_favourites(g, member.id):
                return await ctx.send(f"**{PETS[want_pid][0]}** is a favourite, so it can't be traded.", ephemeral=False)
            view = TradeView(self.bot, g, me, member, give_pid, give_level, want_pet=want_pid, want_level=want_level)
        view.message = await ctx.send(content=view.describe(), view=view, allowed_mentions=NO_MENTIONS)

    @commands.hybrid_group(name="market", description="Sell your pets to any player for your own price",
                           invoke_without_command=True)
    @commands.guild_only()
    async def market(self, ctx: commands.Context):
        await self.market_list.callback(self, ctx, 1)

    @market.command(name="list", description="Pets for sale from other players")
    @app_commands.describe(page="Page number")
    async def market_list(self, ctx: commands.Context, page: commands.Range[int, 1, 10000] = 1):
        g, db = ctx.guild.id, self.bot.db
        rows, total = await db.market_page(g, page - 1)
        if total == 0:
            return await ctx.send("Nothing is for sale right now. List one with `"
                                  f"{db.prefix(g)}market sell <pet> <price>`.", ephemeral=False)
        if not rows:
            return await ctx.send("There's no listing on that page.", ephemeral=False)
        lines = []
        for listing_id, seller, pid, level, price in rows:
            name, emoji, rarity = PETS[pid]
            lines.append(f"`#{listing_id}` {emoji} **{name}** Lv {level} {RARITIES[rarity][1]} • "
                         f"**{fmt(price, g)}** • sold by <@{seller}>")
        pages = max(1, math.ceil(total / PET_MARKET_PAGE))
        embed = discord.Embed(title="🏪 Pet market", description="\n".join(lines))
        cash = await db.balance(g, ctx.author.id)
        embed.set_footer(text=f"Page {page}/{pages} • your cash {fmt(cash, g)} • buy with {db.prefix(g)}market buy <number>")
        await ctx.send(embed=embed, allowed_mentions=NO_MENTIONS)

    @commands.hybrid_command(name="stall", description="Browse the market: the exclusive item first, then listings 5 to a page")
    @commands.guild_only()
    async def stall(self, ctx: commands.Context):
        if not ctx.author.guild_permissions.administrator:
            return await ctx.send("Only administrators can open the market stall.", ephemeral=True)
        g, db = ctx.guild.id, self.bot.db
        listings = await db.market_all(g)
        exclusive = await db.exclusive_state_get(g) or {}
        view = StallView(self.bot, ctx.guild, listings, exclusive)
        view.message = await ctx.send(embed=view.embed(), view=view, allowed_mentions=NO_MENTIONS)
        view.restart_timer()

    @market.command(name="sell", description="List one of your pets for sale at your price")
    @app_commands.describe(text="The pet's name, then your price, e.g. Fox 5000000")
    async def market_sell(self, ctx: commands.Context, *, text: str):
        g, db, me = ctx.guild.id, self.bot.db, ctx.author
        name, _, price_text = text.strip().rpartition(" ")
        try:
            price = int(price_text.replace(",", ""))
        except ValueError:
            return await ctx.send(f"Write it as `{db.prefix(g)}market sell Fox 5000000`.", ephemeral=False)
        if not name or not 1 <= price <= PET_MARKET_MAX_PRICE:
            return await ctx.send(f"The price must be between 1 and {fmt(PET_MARKET_MAX_PRICE, g)}.", ephemeral=False)
        pid = find_pet(g, name)
        if pid is None:
            return await ctx.send(f"No pet called **{name}**.", ephemeral=False)
        if is_unsellable_pet(pid):
            return await ctx.send(f"**{PETS[pid][0]}** is exotic and can't be listed.", ephemeral=False)
        level = owned_level(await db.pet_list(g, me.id), pid)
        if level is None:
            return await ctx.send(f"You don't own a **{PETS[pid][0]}**.", ephemeral=False)
        if pid in await db.user_favourites(g, me.id):
            return await ctx.send(f"**{PETS[pid][0]}** is a favourite. Unfavourite it to sell it.", ephemeral=False)
        listing = await db.market_list(g, me.id, pid, price)
        if listing is None:
            return await ctx.send("You can't list that one right now.", ephemeral=False)
        activity.other(g, f"🏪 {me.mention} listed a level {level} {PETS[pid][0]} for {fmt(price, g)}")
        await ctx.send(f"🏪 Listed {PETS[pid][1]} **{PETS[pid][0]}** (level {level}) for **{fmt(price, g)}** as "
                       f"`#{listing}`. Cancel it with `{db.prefix(g)}market cancel {listing}`.", ephemeral=False)

    @market.command(name="buy", description="Buy a pet from the market")
    @app_commands.describe(listing="The listing number, shown in the market")
    async def market_buy(self, ctx: commands.Context, listing: commands.Range[int, 1, 10**12]):
        g, db, me = ctx.guild.id, self.bot.db, ctx.author
        held, limit = await db.pet_slots(g, me.id)
        if held >= limit:
            return await ctx.send(f"Your pets are full ({held}/{limit}). Buy a **Pet Pouch** from the shop to hold more.",
                                  ephemeral=False)
        row = await db.market_take(g, listing)
        if row is None:
            return await ctx.send("That listing is gone.", ephemeral=False)
        seller, pid, level, price = row
        if seller == me.id:
            await db.market_restore(g, listing, seller, pid, level, price)
            return await ctx.send("You can't buy your own pet. Cancel the listing to take it back.", ephemeral=False)
        if await banmatch.join_reason(db, g, seller):        # a sale would be extra match money
            await db.market_restore(g, listing, seller, pid, level, price)
            return await ctx.send("That seller is playing in the BAN match, so their pets can't be bought right now.", ephemeral=False)
        if not await db.remove(g, me.id, price):
            await db.market_restore(g, listing, seller, pid, level, price)
            return await ctx.send(f"That costs **{fmt(price, g)}** and you don't have enough.", ephemeral=False)
        await db.add(g, seller, price)
        await db.pet_give(g, me.id, pid, level)
        await db.sale_record(g, pid, level, price)
        activity.other(g, f"🏪 {me.mention} bought a level {level} {PETS[pid][0]} from <@{seller}> for {fmt(price, g)}")
        await ctx.send(f"🏪 You bought {PETS[pid][1]} **{PETS[pid][0]}** (level {level}) for **{fmt(price, g)}**.",
                       ephemeral=False)

    @market.command(name="history", description="The latest market sales of a pet: level and price")
    @app_commands.describe(name="The pet's name")
    async def market_history(self, ctx: commands.Context, *, name: str):
        g, db = ctx.guild.id, self.bot.db
        pid = find_pet(g, name)
        if pid is None:
            return await ctx.send(f"No pet called **{name}**.", ephemeral=False)
        rows = await db.sales_recent(g, pid)
        if not rows:
            return await ctx.send(f"No **{PETS[pid][0]}** has sold on the market yet.", ephemeral=False)
        lines = [f"Lv {level} • **{fmt(price, g)}** • <t:{int(at)}:R>" for level, price, at in rows]
        embed = discord.Embed(title=f"{PETS[pid][1]} {PETS[pid][0]}: latest market sales",
                              description="\n".join(lines), colour=discord.Colour.gold())
        await ctx.send(embed=embed, allowed_mentions=NO_MENTIONS)

    @market.command(name="cancel", description="Take one of your listed pets back off the market")
    @app_commands.describe(listing="The listing number, shown when you listed it")
    async def market_cancel(self, ctx: commands.Context, listing: commands.Range[int, 1, 10**12]):
        g, db, me = ctx.guild.id, self.bot.db, ctx.author
        row = await db.market_take(g, listing, seller=me.id)
        if row is None:
            return await ctx.send("You don't have a listing with that number.", ephemeral=False)
        _seller, pid, level, _price = row
        await db.pet_give(g, me.id, pid, level)
        await ctx.send(f"Took {PETS[pid][1]} **{PETS[pid][0]}** (level {level}) back off the market.", ephemeral=False)


async def setup(bot):
    await bot.add_cog(Trading(bot))
