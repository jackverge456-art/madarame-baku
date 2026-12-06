import discord
from discord import app_commands
from discord.ext import commands

from activegames import quit_member
import config
from utils import lacks_permission

NO_PERM = "You need the Administrator permission to use that."


class QuitGame(commands.Cog):
    """Leave a game early, or make someone else leave."""

    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_command(name="quit", description="Quit the game you're in. You lose your bet")
    @commands.guild_only()
    async def quit_game(self, ctx: commands.Context):
        count = await quit_member(ctx.guild.id, ctx.author.id, "You quit.")
        if not count:
            return await ctx.send("You're not in a game.", ephemeral=False)
        await ctx.send(f"🚪 You quit {count} game{'s' if count > 1 else ''}. Your bet{'s are' if count > 1 else ' is'} lost.")

    @commands.hybrid_command(name="forcequit", description="Force a member out of the game they're in. They lose their bet")
    @commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(member="The member to remove from their game")
    async def forcequit(self, ctx: commands.Context, member: discord.Member):
        if lacks_permission(ctx.author, "forcequit"):
            return await ctx.send(NO_PERM, ephemeral=False)
        count = await quit_member(ctx.guild.id, member.id, f"Forced out by {ctx.author.display_name}.")
        if not count:
            return await ctx.send(f"{member.display_name} isn't in a game.", ephemeral=False)
        await ctx.send(f"🚪 {member.display_name} was forced out of {count} game{'s' if count > 1 else ''}.",
                       allowed_mentions=discord.AllowedMentions.none())


    @commands.hybrid_group(name="permit", description="Let roles use commands that normally need Administrator",
                           fallback="view")
    @commands.guild_only()
    async def permit(self, ctx: commands.Context):
        g = ctx.guild.id
        lines = [f"`{cmd}`: <@&{role}>" for (gid, cmd), roles in config.COMMAND_GRANTS.items() if gid == g
                 for role in roles]
        if not lines:
            return await ctx.send(f"No roles have extra commands yet. Use `{self.bot.db.prefix(g)}permit add`.",
                                  ephemeral=False, allowed_mentions=discord.AllowedMentions.none())
        await ctx.send("Roles with extra commands:\n" + "\n".join(lines), ephemeral=False,
                       allowed_mentions=discord.AllowedMentions.none())

    @permit.command(name="add", description="Admin: let a role use a command that normally needs Administrator")
    @commands.guild_only()
    @app_commands.describe(command="The command (forcequit)", role="The role to allow")
    async def permit_add(self, ctx: commands.Context, command: str, role: discord.Role):
        cmd = command.strip().lower()
        if cmd not in config.GRANTABLE_COMMANDS:
            return await ctx.send(f"Only these can be given to roles: {', '.join(config.GRANTABLE_COMMANDS)}.",
                                  ephemeral=False)
        await self.bot.db.command_grant_add(ctx.guild.id, cmd, role.id)
        await ctx.send(f"{role.mention} can now use `{cmd}`.", allowed_mentions=discord.AllowedMentions.none())

    @permit.command(name="remove", description="Admin: take a command back from a role")
    @commands.guild_only()
    @app_commands.describe(command="The command (forcequit)", role="The role to remove")
    async def permit_remove(self, ctx: commands.Context, command: str, role: discord.Role):
        cmd = command.strip().lower()
        if await self.bot.db.command_grant_remove(ctx.guild.id, cmd, role.id):
            await ctx.send(f"{role.mention} can no longer use `{cmd}`.", allowed_mentions=discord.AllowedMentions.none())
        else:
            await ctx.send(f"{role.mention} doesn't have `{cmd}`.", ephemeral=False,
                           allowed_mentions=discord.AllowedMentions.none())



async def setup(bot):
    await bot.add_cog(QuitGame(bot))
