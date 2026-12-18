"""Bet history: the last 25 game rounds for a member, five per page. The round data is recorded by the ledger
(see ledger.py): one round is one game command with its buttons, so a bet and its payouts are counted together.
"""
import datetime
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

    async def build(self) -> discord.Embed:
        rows = await self.bot.db.game_history_page(self.guild.id, self.member.id, self.page, PER_PAGE)
        # a diff block colours each line: "+" lines are green (a win), "-" lines are red (a loss or a quit)
        lines = []
        for game, bet, net, at in rows:
            title = GAMES.get(game, {}).get("title", game)
            mark = "+" if net > 0 else "-" if net < 0 else " "
            when = datetime.datetime.fromtimestamp(at, datetime.timezone.utc).strftime("%d %b %Y %H:%M UTC")
            lines.append(f"{mark} {title} · bet {fmt(bet, self.guild.id)} · "
                         f"{'+' if net > 0 else ''}{fmt(net, self.guild.id)} · {when}")
        body = "\n".join(lines) or "No games yet."
        return discord.Embed(title=f"🎲 Game history · {self.member.display_name}",
                             description=f"```diff\n{body}\n```",
                             colour=discord.Color.blurple()).set_footer(text=f"Page {self.page} of {self.pages}")

    @discord.ui.button(label="◀ Newer", style=discord.ButtonStyle.secondary)
    async def newer(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page -= 1
        self._sync()
        await interaction.response.edit_message(embed=await self.build(), view=self)

    @discord.ui.button(label="Older ▶", style=discord.ButtonStyle.secondary)
    async def older(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page += 1
        self._sync()
        await interaction.response.edit_message(embed=await self.build(), view=self)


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
        await ctx.send(embed=await view.build(), view=view, allowed_mentions=discord.AllowedMentions.none())


async def setup(bot):
    await bot.add_cog(GameHistory(bot))
