import re
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

import config
from activegames import MULTI_SECONDS, SOLO_SECONDS
from config import required_permission
from game_info import CATEGORIES, GAMES
from utils import has_perm
NO_LOBBY = {"quit", "forcequit", "gauntlet", "nim", "closest", "diceduel", "carduel", "oddeven", "quickdraw", "duel", "rock paper scissors", "race", "pet duel", "work", "daily", "exploration", "adventure",
            "crime", "rob", "pets", "petdex", "pet merchant", "pet xp"}   # these already have an opponent or their own lobby


class Info(commands.Cog):
    """A quick overview of how each game works."""

    def __init__(self, bot):
        self.bot = bot

    def find(self, ctx: commands.Context, text: str) -> str | None:
        """'blackjack', 'bj', 'slots', 'slot', a custom alias... -> the game's key in GAMES."""
        p = self.bot.db.prefix(ctx.guild.id)
        key = " ".join(text.strip().removeprefix("/").removeprefix(p).lower().split())
        if not key:
            return None
        key = self.bot.db.aliases(ctx.guild.id).get(key) or config.SHORTCUTS.get(key) or key
        cmd = self.bot.get_command(key)
        name = cmd.qualified_name if cmd else key
        if name in GAMES:
            return name
        matches = [k for k in GAMES if k.startswith(name + " ")]      # 'slot' -> 'slot machine'
        return matches[0] if len(matches) == 1 else None

    @commands.hybrid_command(name="info", description="A quick overview of a game: how it works and what it pays")
    @commands.guild_only()
    @app_commands.describe(game="The game, e.g. blackjack or slot machine (leave empty for the list)")
    async def info(self, ctx: commands.Context, *, game: Optional[str] = None):
        p = self.bot.db.prefix(ctx.guild.id)
        if not game:
            embed = discord.Embed(
                title="Info",
                description=f"Use `{p}info <name>` for how a game or command works and what it pays, e.g. `{p}info blackjack` or `{p}info exploration`.\n"
                            f"Bets are a number like `500`, `2k` or `all` (up to {self.bot.db.bet_limit(ctx.guild.id):,} unless you bet all).\n"
                            f"x is what you get back per coin bet, so 2x doubles your bet.\n\n"
                            f"**Lobbies:** every bet game opens a lobby first. Others press Join to play the same bet "
                            f"(each in their own round with their own cash), then the host presses Start. Start solo "
                            f"plays alone. It starts by itself after {config.GAME_LOBBY_SECONDS}s, up to "
                            f"{config.GAME_LOBBY_MAX} players.\n"
                            f"**Solo:** put `solo` after the game name, like `{p}blackjack solo 500`, to skip the lobby "
                            f"and play alone straight away.\n"
                            f"**Timers:** solo, you have {SOLO_SECONDS}s per move or the game is aborted and your bet is lost. "
                            f"In a multiplayer round you have {MULTI_SECONDS}s, then a random move you can play is made for you. "
                            f"`{p}quit` leaves your game (you lose your bet).")
            for category, names in CATEGORIES.items():
                embed.add_field(name=category, value=" ".join(f"`{n}`" for n in names), inline=False)
            return await ctx.send(embed=embed)
        key = self.find(ctx, game)
        if key is not None and not has_perm(ctx.author, required_permission(key)):
            key = None          # a staff command: people without its permission don't get to see it
        if key is None:
            return await ctx.send("I couldn't find that game. Use `info` on its own to see the list.", ephemeral=False)
        info = GAMES[key]
        usage = info["usage"].split("   ")[0]
        text = f"{info['about']}\n\n**Play:** `{p}{info['usage']}`"
        cmd = self.bot.get_command(key)
        if key == "race" or (cmd and "bet" in cmd.clean_params):
            text += f"\n**Max bet:** {config.fmt(self.bot.db.bet_limit(ctx.guild.id, key), ctx.guild.id)}"
        if key not in NO_LOBBY and (cmd is None or getattr(cmd.callback, "has_lobby", False)):   # only lobby games
            base = re.split(r" [<\[]", usage, maxsplit=1)[0]
            text += f"\n**Skip the lobby:** `{p}{base} solo{usage[len(base):]}`"
        embed = discord.Embed(title=info["title"], description=text)
        if info.get("payouts"):
            embed.add_field(name="Payouts", value=info["payouts"][:1024], inline=False)
        await ctx.send(embed=embed)

    @info.autocomplete("game")
    async def game_autocomplete(self, interaction: discord.Interaction, current: str):
        current = current.lower().strip()
        return [app_commands.Choice(name=k, value=k) for k in GAMES if current in k][:25]


async def setup(bot):
    await bot.add_cog(Info(bot))
