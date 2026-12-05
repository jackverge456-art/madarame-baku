import discord
from discord import app_commands
from discord.ext import commands

from activegames import quit_member

NO_PERM = "You need the Manage Server permission to use that."


class QuitGame(commands.Cog):
    """Leave a game early, or make someone else leave."""

    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_command(name="quit", description="Quit the game you're in. You lose your bet")
    @commands.guild_only()
    async def quit_game(self, ctx: commands.Context):
        count = await quit_member(ctx.guild.id, ctx.author.id, "You quit.")
        if not count:
            return await ctx.send("You're not in a game.", ephemeral=True)
        await ctx.send(f"🚪 You quit {count} game{'s' if count > 1 else ''}. Your bet{'s are' if count > 1 else ' is'} lost.")

    @commands.hybrid_command(name="forcequit", description="Force a member out of the game they're in. They lose their bet")
    @commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.describe(member="The member to remove from their game")
    async def forcequit(self, ctx: commands.Context, member: discord.Member):
        perms = ctx.author.guild_permissions
        if not (perms.administrator or perms.manage_guild):
            return await ctx.send(NO_PERM, ephemeral=True)
        count = await quit_member(ctx.guild.id, member.id, f"Forced out by {ctx.author.display_name}.")
        if not count:
            return await ctx.send(f"{member.display_name} isn't in a game.", ephemeral=True)
        await ctx.send(f"🚪 {member.display_name} was forced out of {count} game{'s' if count > 1 else ''}.",
                       allowed_mentions=discord.AllowedMentions.none())


async def setup(bot):
    await bot.add_cog(QuitGame(bot))
