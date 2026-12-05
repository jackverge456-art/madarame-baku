from reminders import remind_card
import activity
import random
import re
from typing import Literal, Optional

import discord
from discord import app_commands
from discord.ext import commands

from cogs.economy import human_time
from cogs.pvp import PetDuelView, start_challenge
from cogs.shop import price_button
from config import (ADVENTURE_PAY_MULT, work_range, MAX_CUSTOM_PETS, MERCHANT_OFFERS, MERCHANT_PRICE_MULT,
                    PET_DUEL_STATS, PET_LEVEL_STAT_STEP, PET_MAX_LEVEL, PET_XP_LIMITS, PETS, RARITIES, custom_guild, fmt,
                    pet_level_mult, pets_for, pet_max_level)
from utils import Bet, best_pet, game_cooldown, group_help


RarityName = Literal["Common", "Uncommon", "Rare", "Epic", "Legendary"]


def custom_pets_of(guild_id: int) -> dict:
    return {p: v for p, v in PETS.items() if custom_guild(p) == guild_id}


def find_pet(guild_id: int, name: str) -> str | None:
    wanted = name.strip().casefold()
    return next((p for p, v in pets_for(guild_id).items() if v[0].casefold() == wanted), None)


def find_custom(guild_id: int, name: str) -> str | None:
    pid = find_pet(guild_id, name)
    return pid if pid and custom_guild(pid) == guild_id else None


def new_pet_id(guild_id: int, name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:24] or "pet"
    pid, n = f"c{guild_id}:{slug}", 2
    while pid in PETS:
        pid, n = f"c{guild_id}:{slug}{n}", n + 1
    return pid


def roll_offers(guild_id: int, count: int = MERCHANT_OFFERS) -> list[str]:
    """Random Rare or better pets. Tier odds are the same weights as finding a pet while working."""
    tiers = list(MERCHANT_PRICE_MULT)
    weights = [RARITIES[t][0] for t in tiers]
    offers: list[str] = []
    while len(offers) < count:
        tier = random.choices(tiers, weights=weights)[0]          # exact tier odds, as when finding a pet
        pool = [p for p, v in pets_for(guild_id).items() if v[2] == tier and p not in offers]
        if pool:
            offers.append(random.choice(pool))
    return offers


class MerchantView(discord.ui.LayoutView):
    """The pet merchant's stock for one person. Each pet can be bought once."""

    def __init__(self, db, guild_id: int, user: discord.Member, offers: list[str], base: int):
        super().__init__(timeout=900)
        self.db, self.g, self.user, self.offers = db, guild_id, user, offers
        self.prices = {p: max(1, round(base * MERCHANT_PRICE_MULT[PETS[p][2]])) for p in offers}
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
                                            f"❤️ {hp} ⚔️ +{atk} 🛡️ -{arm} in pet duels at level {PET_MAX_LEVEL}", accessory=button))
        self.add_item(discord.ui.Container(*parts, accent_colour=discord.Colour.gold()))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user.id:
            await interaction.response.send_message("This stock was brought out for someone else. "
                                                    "Use `pet merchant` yourself.", ephemeral=True)
            return False
        return True

    def buy_callback(self, pet_id: str):
        async def callback(interaction: discord.Interaction):
            name, emoji, rarity = PETS[pet_id]
            price = self.prices[pet_id]
            if pet_id in self.sold:
                return await interaction.response.send_message("That one is already sold.", ephemeral=True)
            held, limit = await self.db.pet_slots(self.g, self.user.id)
            if held >= limit:
                return await interaction.response.send_message(
                    f"Your pets are full ({held}/{limit}). Buy a **Pet Pouch** from the shop to hold more.",
                    ephemeral=True)
            if not await self.db.remove(self.g, self.user.id, price):
                return await interaction.response.send_message(
                    f"The {name} costs {fmt(price, self.g)} and you don't have enough.", ephemeral=True)
            owned = await self.db.pet_add(self.g, self.user.id, pet_id)
            activity.other(self.g, f"🛒 {self.user.mention} bought a {RARITIES[rarity][1]} **{name}** from the pet merchant")
            self.sold.add(pet_id)
            self.build()
            await interaction.response.edit_message(view=self)
            extra = f" You now have **{owned}**." if owned > 1 else ""
            await interaction.followup.send(f"{emoji} You bought a {RARITIES[rarity][1]} **{name}** for "
                                            f"{fmt(price, self.g)}!{extra}", ephemeral=True)
        return callback

    async def on_timeout(self):
        self.expired = True
        self.build()
        if self.message:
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
    async def pets(self, ctx: commands.Context, user: Optional[discord.Member] = None):
        user = user or ctx.author
        owned = {pid: n for pid, n in (await self.bot.db.pet_collection(ctx.guild.id, user.id)).items() if pid in pets_for(ctx.guild.id)}
        if not owned:
            who = "You don't" if user == ctx.author else f"**{user.display_name}** doesn't"
            return await ctx.send(f"{who} have any pets yet. Keep exploring, you might find one!")

        levels = await self.bot.db.pet_levels(ctx.guild.id, user.id)
        embed = discord.Embed(title=f"🐾 {user.display_name}'s pets", color=discord.Color.gold())
        for rarity in reversed(list(RARITIES)):
            lines = [f"{PETS[pid][1]} {PETS[pid][0]} ×{n} • Lv {min(levels[pid][0], pet_max_level(rarity))}"
                     for pid, n in owned.items() if PETS[pid][2] == rarity]
            if lines:
                embed.add_field(name=f"{RARITIES[rarity][1]} {rarity}", value="\n".join(sorted(lines)), inline=False)
        held, limit = await self.bot.db.pet_slots(ctx.guild.id, user.id)
        embed.set_footer(text=f"{len(owned)}/{len(pets_for(ctx.guild.id))} different pets • {held}/{limit} held")
        await ctx.send(embed=embed)

    @commands.hybrid_group(name="pet", description="Pet duels and the pet merchant")
    @commands.guild_only()
    async def pet(self, ctx: commands.Context):
        await group_help(ctx)

    @pet.command(name="duel", description="Challenge a member to a duel between your pets for coins")
    @commands.guild_only()
    @game_cooldown()
    async def pet_duel(self, ctx: commands.Context, user: discord.Member, bet: Bet):
        db, g = self.bot.db, ctx.guild.id
        if await best_pet(db, g, ctx.author.id) is None:
            ctx.bot.cooldowns.reset(ctx)
            return await ctx.send("You need a pet to pet duel. You can find one while exploring.", ephemeral=True)
        if not user.bot and await best_pet(db, g, user.id) is None:
            ctx.bot.cooldowns.reset(ctx)
            return await ctx.send(f"**{user.display_name}** doesn't have a pet yet.", ephemeral=True)
        await start_challenge(self.bot, ctx, user, bet, PetDuelView, "🐾 **Pet Duel!**")

    @pet.command(name="merchant", description="Buy a rare, epic or legendary pet from the traveling merchant")
    @commands.guild_only()
    async def pet_merchant(self, ctx: commands.Context):
        db, g, uid = self.bot.db, ctx.guild.id, ctx.author.id
        left = await db.claim(g, uid, "last_merchant", self.bot.cooldowns.seconds(g, "pet merchant"))
        if left:
            return await ctx.send(view=remind_card(ctx, f"The merchant has moved on. He'll be back in **{human_time(left)}**.", left), ephemeral=True)
        view = MerchantView(db, g, ctx.author, roll_offers(), db.settings(g)["base_rate"])
        view.message = await ctx.send(view=view)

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
        if not ctx.author.guild_permissions.manage_guild:
            return await ctx.send("You need the Manage Server permission to change pet XP.", ephemeral=True)
        lo, hi = PET_XP_LIMITS[setting]
        if not lo <= value <= hi:
            return await ctx.send(f"`{setting}` has to be between {lo:g} and {hi:g}.", ephemeral=True)
        await self.bot.db.set_pet_xp_setting(ctx.guild.id, setting, value)
        await ctx.send(f"Pet XP `{setting}` is now **{value:g}**. Use `pet xp` to see how it adds up.")

    @commands.hybrid_command(description="Go on an adventure for coins (pays more than work, takes longer)")
    @commands.guild_only()
    async def adventure(self, ctx: commands.Context):
        db, g, uid = self.bot.db, ctx.guild.id, ctx.author.id
        base = db.settings(g)["base_rate"]
        pay = round(random.randint(*work_range(base)) * ADVENTURE_PAY_MULT)
        left = await db.claim(g, uid, "last_adventure", self.bot.cooldowns.seconds(g, "adventure"), pay)
        if left:
            return await ctx.send(view=remind_card(ctx, f"You're still recovering from your last adventure. Try again in "
                                  f"**{human_time(left)}**.", left), ephemeral=True)
        place = random.choice(["a dark forest", "an abandoned mine", "a sunken ship", "a mountain pass",
                               "a hidden cave", "a ruined castle"])
        await ctx.send(f"🗺️ **Adventure!** You explored {place} and came back with **{fmt(pay, g)}**!")

    @pet.command(name="add", description="Admin: create a custom pet and place it in a rarity")
    @commands.guild_only()
    @app_commands.describe(rarity="The rarity it's found in", emoji="The pet's emoji", name="The pet's name")
    async def pet_add(self, ctx: commands.Context, rarity: RarityName, emoji: str, *, name: str):
        if not ctx.author.guild_permissions.administrator:
            return await ctx.send("You need the Administrator permission to make pets.", ephemeral=True)
        g, name, emoji = ctx.guild.id, name.strip(), emoji.strip()
        if not 1 <= len(name) <= 32 or not 1 <= len(emoji) <= 16 or " " in emoji or "<" in emoji:
            return await ctx.send("The name must be 1-32 characters and the emoji 1-16 characters with no spaces.", ephemeral=True)
        if find_pet(g, name) or len(custom_pets_of(g)) >= MAX_CUSTOM_PETS:
            return await ctx.send("That name is taken, or the server already has 20 custom pets.", ephemeral=True)
        pid = new_pet_id(g, name)
        PETS[pid] = (name, emoji, rarity)
        await self.bot.db.custom_pet_save(g, pid, name, emoji, rarity)
        await ctx.send(f"Added {emoji} **{name}** as a {rarity} pet. It can now be found while exploring.", ephemeral=True)

    @pet.command(name="remove", description="Admin: delete a custom pet (anyone who owns it loses it)")
    @commands.guild_only()
    @app_commands.describe(name="The custom pet's name")
    async def pet_remove(self, ctx: commands.Context, *, name: str):
        if not ctx.author.guild_permissions.administrator:
            return await ctx.send("You need the Administrator permission to remove pets.", ephemeral=True)
        g = ctx.guild.id
        pid = find_custom(g, name)
        if pid is None:
            return await ctx.send("There's no custom pet with that name.", ephemeral=True)
        pname = PETS.pop(pid)[0]
        await self.bot.db.custom_pet_delete(g, pid)
        await ctx.send(f"Removed **{pname}**. Anyone who owned one has lost it.", ephemeral=True)

    @pet.command(name="move", description="Admin: move a custom pet to a different rarity")
    @commands.guild_only()
    @app_commands.describe(rarity="The new rarity", name="The custom pet's name")
    async def pet_move(self, ctx: commands.Context, rarity: RarityName, *, name: str):
        if not ctx.author.guild_permissions.administrator:
            return await ctx.send("You need the Administrator permission to move pets.", ephemeral=True)
        g = ctx.guild.id
        pid = find_custom(g, name)
        if pid is None:
            return await ctx.send("There's no custom pet with that name.", ephemeral=True)
        pname, emoji, _ = PETS[pid]
        PETS[pid] = (pname, emoji, rarity)
        await self.bot.db.custom_pet_save(g, pid, pname, emoji, rarity)
        await ctx.send(f"{emoji} **{pname}** is now a {rarity} pet.", ephemeral=True)

    @pet.command(name="give", description="Admin: give a member a pet (built-in or custom)")
    @commands.guild_only()
    @app_commands.describe(user="The member to give it to", name="The pet's name")
    async def pet_give(self, ctx: commands.Context, user: discord.Member, *, name: str):
        if not ctx.author.guild_permissions.administrator:
            return await ctx.send("You need the Administrator permission to give pets.", ephemeral=True)
        g = ctx.guild.id
        pid = find_pet(g, name)
        if pid is None or user.bot:
            return await ctx.send("I couldn't find that pet, or that member is a bot.", ephemeral=True)
        await self.bot.db.pet_add(g, user.id, pid)   # admins can give past the limit
        await ctx.send(f"Gave {user.display_name} a {PETS[pid][1]} **{PETS[pid][0]}**.", ephemeral=True)

    @pet.command(name="spawn", description="Admin: make a wild pet appear in this channel right now")
    @commands.guild_only()
    @app_commands.describe(rarity="Force this rarity (leave empty for a normal spawn roll)")
    async def pet_spawn(self, ctx: commands.Context, rarity: Optional[RarityName] = None):
        if not ctx.author.guild_permissions.administrator:
            return await ctx.send("You need the Administrator permission to spawn pets.", ephemeral=True)
        spawns = self.bot.get_cog("Spawns")
        if spawns is None:
            return await ctx.send("The spawn system isn't loaded.", ephemeral=True)
        if ctx.channel.id in spawns.live:
            return await ctx.send("A wild pet is already waiting in this channel. Let it be fought or wait for it to wander off.",
                                  ephemeral=True)
        if await spawns.spawn(ctx.channel, rarity) is None:
            return await ctx.send("No pet could spawn. Check that the server has a pet of that rarity.", ephemeral=True)
        await ctx.send("Spawned.", ephemeral=True)

    @commands.hybrid_command(description="List every pet you can find and which ones you have")
    @commands.guild_only()
    async def petdex(self, ctx: commands.Context):
        g = ctx.guild.id
        pool = pets_for(g)
        owned = await self.bot.db.pet_collection(g, ctx.author.id)
        tiers = [r for r in RARITIES if any(p[2] == r for p in pool.values())]
        total_weight = sum(RARITIES[r][0] for r in tiers)
        embed = discord.Embed(title="📖 Petdex", color=discord.Color.gold(), description="Pets are found at random when you explore. ✅ = you have it.")
        for rarity in tiers:
            lines = [f"{'✅' if pid in owned else '▫️'} {emoji} {name}"
                     for pid, (name, emoji, r) in pool.items() if r == rarity]
            share = RARITIES[rarity][0] / total_weight * 100
            embed.add_field(name=f"{RARITIES[rarity][1]} {rarity} ({share:g}% of finds)",
                            value="\n".join(lines), inline=False)
        have = sum(1 for pid in owned if pid in pool)
        embed.set_footer(text=f"You have {have}/{len(pool)}")
        await ctx.send(embed=embed)


async def setup(bot):
    await bot.add_cog(Pets(bot))
