"""Bet history: the last 25 game rounds for a member, five per page. The round data is recorded by the ledger
(see ledger.py): one round is one game command with its buttons, so a bet and its payouts are counted together.
"""
import math

import discord
from discord import app_commands
from discord.ext import commands

from config import fmt
from game_info import GAMES

PER_PAGE = 5
MAX_PAGES = 5          # 5 x 5 = the last 25 games


class HistoryView(discord.ui.View):
    def __init__(self, bot, guild: discord.Guild, member: discord.Member, invoker: discord.Member, pages: int):
        super().__init__(timeout=180)
        self.bot, self.guild, self.member, self.invoker = bot, guild, member, invoker
        self.page, self.pages = 1, pages
        self._sync()

    def _sync(self):
        self.newer.disabled = self.page <= 1
        self.older.disabled = self.page >= self.pages

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.invoker.id:
            await interaction.response.send_message("Run `history` yourself to page through your own games.", ephemeral=True)
            return False
        return True

    async def build(self) -> list[discord.Embed]:
        """One embed per game: a green bar for a win, red for a loss or a quit. Embeds show server emoji, which
        code blocks can't."""
        rows = await self.bot.db.game_history_page(self.guild.id, self.member.id, self.page, PER_PAGE)
        embeds = []
        for game, bet, net, at in rows:
            title = GAMES.get(game, {}).get("title", game)
            colour = discord.Colour.green() if net > 0 else discord.Colour.red() if net < 0 else discord.Colour.greyple()
            sign = "+" if net > 0 else ""
            embeds.append(discord.Embed(description=f"**{title}**\nBet {fmt(bet, self.guild.id)} · "
                                                    f"{sign}{fmt(net, self.guild.id)} · <t:{int(at)}:R>",
                                        colour=colour))
        if not embeds:
            embeds.append(discord.Embed(description="No games yet.", colour=discord.Colour.blurple()))
        embeds[0].title = f"🎲 Game history · {self.member.display_name}"
        embeds[-1].set_footer(text=f"Page {self.page} of {self.pages}")
        return embeds

    @discord.ui.button(label="◀ Newer", style=discord.ButtonStyle.secondary)
    async def newer(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page -= 1
        self._sync()
        await interaction.response.edit_message(embeds=await self.build(), view=self)

    @discord.ui.button(label="Older ▶", style=discord.ButtonStyle.secondary)
    async def older(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page += 1
        self._sync()
        await interaction.response.edit_message(embeds=await self.build(), view=self)


class GameHistory(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_command(name="history", description="Your last 25 games: bet, result and when")
    @commands.guild_only()
    @app_commands.describe(member="Whose history to see (default: yours)")
    async def history(self, ctx: commands.Context, member: discord.Member | None = None):
        member = member or ctx.author
        total = await self.bot.db.game_history_count(ctx.guild.id, member.id)
        if total == 0:
            return await ctx.send(f"{member.display_name} hasn't played any games yet.",
                                  allowed_mentions=discord.AllowedMentions.none())
        pages = min(MAX_PAGES, math.ceil(total / PER_PAGE))
        view = HistoryView(self.bot, ctx.guild, member, ctx.author, pages)
        await ctx.send(embeds=await view.build(), view=view, allowed_mentions=discord.AllowedMentions.none())


async def setup(bot):
    await bot.add_cog(GameHistory(bot))
