"""Income commands in chosen channels: an admin can block income commands (work, daily, fish...) in a channel, and set
the private message a member gets when they try one there. Needs Administrator."""
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

import config


class IncomeChannel(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @staticmethod
    def _allowed(ctx: commands.Context) -> bool:
        return ctx.author.guild_permissions.administrator

    async def _deny(self, ctx):
        await ctx.send("You need the Administrator permission to use that.")

    @commands.hybrid_command(name="incomechannel", description="Admin: block income commands in a channel, or unblock it")
    @commands.guild_only()
    @app_commands.describe(channel="Channel where income commands are blocked (run again to unblock)")
    async def incomechannel(self, ctx: commands.Context, channel: discord.TextChannel):
        if not self._allowed(ctx):
            return await self._deny(ctx)
        g = ctx.guild.id
        blocked = channel.id in self.bot.db.income_restricted(g)
        await self.bot.db.income_restrict(g, channel.id, not blocked)
        if blocked:
            await ctx.send(f"✅ Income commands work in {channel.mention} again.")
        else:
            await ctx.send(f"🚫 Income commands are blocked in {channel.mention}. Run this again to unblock it.")

    @commands.hybrid_command(name="incomemessage",
                             description="Admin: set the private message for income commands used where they're blocked")
    @commands.guild_only()
    @app_commands.describe(text="Message. Use {command} and {channel}. Leave empty to see it, or type reset")
    async def incomemessage(self, ctx: commands.Context, *, text: Optional[str] = None):
        if not self._allowed(ctx):
            return await self._deny(ctx)
        g = ctx.guild.id
        if text is None:
            current = self.bot.db.income_notice(g) or config.INCOME_NOTICE_DEFAULT
            return await ctx.send(f"Current message:\n{current}\nChange it with `incomemessage <text>`, "
                                  f"or `incomemessage reset` for the default.",
                                  allowed_mentions=discord.AllowedMentions.none())
        text = text.strip()
        if text.lower() == "reset":
            await self.bot.db.income_notice_set(g, None)
            return await ctx.send("✅ The income message is back to the default.")
        if not text:
            return await ctx.send("❌ The message can't be empty.")
        if len(text) > 300:
            return await ctx.send("❌ Keep the message under 300 characters.")
        await self.bot.db.income_notice_set(g, text)
        preview = text.replace("{command}", "work").replace("{channel}", ctx.channel.mention)
        await ctx.send(f"✅ Saved. A member would now see:\n{preview}", allowed_mentions=discord.AllowedMentions.none())


async def setup(bot):
    await bot.add_cog(IncomeChannel(bot))
