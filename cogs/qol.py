"""Quality-of-life commands: bet presets, a lobby ping role, a ,pi shortcut for pet info, and a daily digest."""
import time
from datetime import datetime, timezone

import discord
from discord.ext import commands, tasks

import activity
from config import fmt
from qol_rules import valid_preset_name
from utils import resolve_amount

DIGEST_SECONDS = 86400


def digest_text(guild_id: int, games: int, wagered: int, net: int, players: int, earned: int) -> str:
    """The daily digest. net is the players' combined result: positive means the players are up overall."""
    if not games:
        return "📰 **Daily digest:** a quiet day. Nobody played a bet game in the last 24 hours."
    result = "the players are up" if net > 0 else "the players are down" if net < 0 else "even"
    return (f"📰 **Daily digest, last 24 hours**\n"
            f"🎮 **{games:,}** game{'s' if games != 1 else ''} played by **{players:,}** player{'s' if players != 1 else ''}\n"
            f"🎲 **{fmt(wagered, guild_id)}** bet in total\n"
            f"📊 Overall {result} ({fmt(net, guild_id)})\n"
            f"💰 **{fmt(earned, guild_id)}** earned from income and wins")


class Qol(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def cog_load(self):
        self.digest_loop.start()

    async def cog_unload(self):
        self.digest_loop.cancel()

    # ----- ,pi: shortcut for ,pet info -----

    @commands.hybrid_command(name="pi", description="Shortcut for ,pet info: ,pi Fox")
    @commands.guild_only()
    @discord.app_commands.describe(name="The pet you own")
    async def pi(self, ctx: commands.Context, *, name: str):
        cog = self.bot.get_cog("Pets")
        if cog is None:
            return
        await ctx.invoke(cog.pet_info, name=name)

    # ----- bet presets -----

    @commands.hybrid_group(name="preset", invoke_without_command=True,
                           description="Save bet amounts under a name, then bet with the name, e.g. ,blackjack big")
    @commands.guild_only()
    async def preset(self, ctx: commands.Context):
        await self.preset_list.callback(self, ctx)

    @preset.command(name="save", description="Save a bet amount under a name, e.g. ,preset save big 50k")
    @commands.guild_only()
    async def preset_save(self, ctx: commands.Context, name: str, *, amount: str):
        g, uid, db = ctx.guild.id, ctx.author.id, self.bot.db
        if not valid_preset_name(name):
            return await ctx.send("Preset names are 1 to 12 letters or digits, and start with a letter.", ephemeral=False)
        ok, _ = await resolve_amount(db, g, uid, amount.strip())
        if not ok:
            return await ctx.send("Enter an amount like `500`, `250k`, `15%`, `half` or `all`.", ephemeral=False)
        await db.preset_set(g, uid, name.lower(), amount.strip())
        await ctx.send(f"Saved **{name.lower()}** as `{amount.strip()}`. Bet with it by writing its name in place of an amount.",
                       ephemeral=False)

    @preset.command(name="delete", description="Remove a saved bet amount")
    @commands.guild_only()
    async def preset_delete(self, ctx: commands.Context, name: str):
        removed = await self.bot.db.preset_delete(ctx.guild.id, ctx.author.id, name.lower())
        await ctx.send(f"Removed **{name.lower()}**." if removed else f"You don't have a preset called **{name}**.",
                       ephemeral=False)

    @preset.command(name="list", description="Your saved bet amounts")
    @commands.guild_only()
    async def preset_list(self, ctx: commands.Context):
        rows = await self.bot.db.preset_list(ctx.guild.id, ctx.author.id)
        if not rows:
            return await ctx.send("You have no presets yet. Save one with `preset save big 50k`.", ephemeral=False)
        lines = "\n".join(f"**{name}**: `{amount}`" for name, amount in rows)
        await ctx.send(embed=discord.Embed(title="Your bet presets", description=lines, colour=discord.Colour.gold()),
                       ephemeral=False)

    # ----- lobby ping role -----

    @commands.hybrid_group(name="lobby", invoke_without_command=True,
                           description="Admin: choose a role that is pinged when a game lobby opens")
    @commands.guild_only()
    async def lobby_group(self, ctx: commands.Context):
        p = self.bot.db.prefix(ctx.guild.id)
        await ctx.send(f"Use `{p}lobby pingrole @Role` to ping a role when a lobby opens, or `{p}lobby pingoff`.",
                       ephemeral=False)

    @lobby_group.command(name="pingrole", description="Admin: ping this role when a game lobby opens")
    @commands.guild_only()
    async def lobby_pingrole(self, ctx: commands.Context, role: discord.Role):
        if not ctx.author.guild_permissions.administrator:
            return await ctx.send("You need the Administrator permission to change that.", ephemeral=False)
        await self.bot.db.lobby_ping_set(ctx.guild.id, role.id)
        await ctx.send(f"{role.mention} will be pinged when a game lobby opens.",
                       allowed_mentions=discord.AllowedMentions.none(), ephemeral=False)

    @lobby_group.command(name="pingoff", description="Admin: stop pinging a role when a lobby opens")
    @commands.guild_only()
    async def lobby_pingoff(self, ctx: commands.Context):
        if not ctx.author.guild_permissions.administrator:
            return await ctx.send("You need the Administrator permission to change that.", ephemeral=False)
        await self.bot.db.lobby_ping_set(ctx.guild.id, None)
        await ctx.send("Lobbies won't ping a role any more.", ephemeral=False)

    # ----- daily digest -----

    @tasks.loop(minutes=15)
    async def digest_loop(self):
        today = datetime.now(timezone.utc).date().isoformat()
        db = self.bot.db
        for guild in self.bot.guilds:
            g = guild.id
            last = await db.digest_last(g)
            if last == today:
                continue
            await db.digest_mark(g, today)
            if last is None:
                continue     # first time we see this server: start counting from today, no digest yet
            since = time.time() - DIGEST_SECONDS
            games, wagered, net, players, earned = await db.digest_stats(g, since)
            if games or earned:
                activity.other(g, digest_text(g, games, wagered, net, players, earned))

    @digest_loop.before_loop
    async def wait_for_bot(self):
        await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(Qol(bot))
