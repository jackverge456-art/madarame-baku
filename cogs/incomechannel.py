"""Income channel: pick one channel where income commands (work, daily, fish and the rest) work, and any channels
where they should not. Typed in a restricted channel, an income command doesn't run and the member is pointed to the
income channel. Needs Administrator."""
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

    @commands.hybrid_group(name="incomechannel", invoke_without_command=True,
                           description="Admin: send income commands (work, daily, fish...) to one channel")
    @commands.guild_only()
    async def incomechannel(self, ctx: commands.Context):
        await self._show(ctx)

    @incomechannel.command(name="channel", description="Admin: pick the channel where income commands work")
    @app_commands.describe(channel="The income channel")
    async def channel(self, ctx: commands.Context, channel: discord.TextChannel):
        if not self._allowed(ctx):
            return await self._deny(ctx)
        g = ctx.guild.id
        enabled, _ = self.bot.db.income_rule(g)
        await self.bot.db.income_rule_set(g, enabled, channel.id)
        await ctx.send(f"💰 Income commands work in {channel.mention}.")

    @incomechannel.command(name="on", description="Admin: turn the income channel rule on")
    async def on(self, ctx: commands.Context):
        if not self._allowed(ctx):
            return await self._deny(ctx)
        g = ctx.guild.id
        enabled, income = self.bot.db.income_rule(g)
        if income is None:
            return await ctx.send("Set the income channel first with `incomechannel channel #channel`.")
        if enabled:
            return await ctx.send("The income channel rule is already on.")
        await self.bot.db.income_rule_set(g, True, income)
        note = ("" if self.bot.db.income_restricted(g) else
                " No channels are restricted yet, so add some with `incomechannel add #channel`.")
        await ctx.send(f"💰 On. Income commands only work in <#{income}>.{note}")

    @incomechannel.command(name="off", description="Admin: turn the income channel rule off")
    async def off(self, ctx: commands.Context):
        if not self._allowed(ctx):
            return await self._deny(ctx)
        g = ctx.guild.id
        enabled, income = self.bot.db.income_rule(g)
        if not enabled:
            return await ctx.send("The income channel rule is already off.")
        await self.bot.db.income_rule_set(g, False, income)
        await ctx.send("💰 Off. Income commands work in every channel again.")

    @incomechannel.command(name="add", description="Admin: keep income commands out of a channel")
    @app_commands.describe(channel="Channel where income commands should not work")
    async def add(self, ctx: commands.Context, channel: discord.TextChannel):
        if not self._allowed(ctx):
            return await self._deny(ctx)
        g = ctx.guild.id
        _, income = self.bot.db.income_rule(g)
        if channel.id == income:
            return await ctx.send(f"{channel.mention} is the income channel, so income commands always work there.")
        if channel.id in self.bot.db.income_restricted(g):
            return await ctx.send(f"Income commands are already kept out of {channel.mention}.")
        await self.bot.db.income_restrict(g, channel.id, True)
        await ctx.send(f"🚫 Income commands no longer work in {channel.mention}.")

    @incomechannel.command(name="remove", description="Admin: let income commands work in a channel again")
    @app_commands.describe(channel="Channel to remove from the list")
    async def remove(self, ctx: commands.Context, channel: discord.TextChannel):
        if not self._allowed(ctx):
            return await self._deny(ctx)
        g = ctx.guild.id
        if channel.id not in self.bot.db.income_restricted(g):
            return await ctx.send(f"Income commands aren't kept out of {channel.mention}.")
        await self.bot.db.income_restrict(g, channel.id, False)
        await ctx.send(f"✅ Income commands work in {channel.mention} again.")

    @incomechannel.command(name="view", description="Admin: show the income channel rule")
    async def view(self, ctx: commands.Context):
        await self._show(ctx)

    async def _show(self, ctx: commands.Context):
        if not self._allowed(ctx):
            return await self._deny(ctx)
        g = ctx.guild.id
        enabled, income = self.bot.db.income_rule(g)
        restricted = sorted(self.bot.db.income_restricted(g))
        lines = [f"**Status:** {'On' if enabled else 'Off'}",
                 f"**Income channel:** {f'<#{income}>' if income else 'Not set'}",
                 "**Kept out of:** " + (", ".join(f"<#{c}>" for c in restricted) if restricted else "Nothing"),
                 "**Income commands:** " + ", ".join(sorted(config.INCOME_COMMANDS))]
        await ctx.send("\n".join(lines), allowed_mentions=discord.AllowedMentions.none())


async def setup(bot):
    await bot.add_cog(IncomeChannel(bot))
