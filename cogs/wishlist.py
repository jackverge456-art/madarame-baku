"""Wishlists: members wish for pets. When a wished-for pet is the rotating exclusive item, the wishers are tagged."""
import discord
from discord.ext import commands

from cogs.pets import find_pet
from config import PETS, WISHLIST_MAX

NO_MENTIONS = discord.AllowedMentions.none()


class Wishlist(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_command(name="wish", description="Add a pet to your wishlist")
    @commands.guild_only()
    async def wish(self, ctx: commands.Context, *, pet: str):
        g, db, me = ctx.guild.id, self.bot.db, ctx.author
        pid = find_pet(g, pet.strip())
        if pid is None:
            return await ctx.send(f"No pet called **{pet.strip()}**.", ephemeral=True)
        current = await db.wishes(g, me.id)
        if pid in current:
            return await ctx.send(f"**{PETS[pid][0]}** is already on your wishlist.", ephemeral=True)
        if len(current) >= WISHLIST_MAX:
            return await ctx.send(f"Your wishlist is full ({WISHLIST_MAX}). Remove one with `{db.prefix(g)}unwish`.",
                                  ephemeral=True)
        await db.wish_add(g, me.id, pid)
        await ctx.send(f"⭐ Added {PETS[pid][1]} **{PETS[pid][0]}** to your wishlist.", ephemeral=True)

    @commands.hybrid_command(name="unwish", description="Remove a pet from your wishlist")
    @commands.guild_only()
    async def unwish(self, ctx: commands.Context, *, pet: str):
        g, db, me = ctx.guild.id, self.bot.db, ctx.author
        pid = find_pet(g, pet.strip())
        if pid is None or not await db.wish_remove(g, me.id, pid):
            return await ctx.send(f"**{pet.strip()}** isn't on your wishlist.", ephemeral=True)
        await ctx.send(f"Removed **{PETS[pid][0]}** from your wishlist.", ephemeral=True)

    @commands.hybrid_command(name="wishlist", description="See the pets on your wishlist")
    @commands.guild_only()
    async def wishlist(self, ctx: commands.Context):
        g, db, me = ctx.guild.id, self.bot.db, ctx.author
        wished = await db.wishes(g, me.id)
        if not wished:
            return await ctx.send(f"Your wishlist is empty. Add a pet with `{db.prefix(g)}wish <pet>`.", ephemeral=True)
        lines = [f"{PETS[pid][1]} **{PETS[pid][0]}** ({PETS[pid][2]})" for pid in wished]
        embed = discord.Embed(title=f"⭐ {me.display_name}'s wishlist", description="\n".join(lines))
        embed.set_footer(text=f"{len(wished)}/{WISHLIST_MAX} pets")
        await ctx.send(embed=embed, ephemeral=True)


async def setup(bot):
    await bot.add_cog(Wishlist(bot))
