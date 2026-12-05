import logging
import os

import discord
from discord.ext import commands
from dotenv import load_dotenv

from db import Database

load_dotenv()
logging.basicConfig(level=logging.INFO)

EXTENSIONS = ("cogs.economy", "cogs.games", "cogs.pvp", "cogs.shop", "cogs.bank", "cogs.admin")


class CurrencyBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        # Needed for /add-money-role, /remove-money-role and /clean-leaderboard.
        # Also enable "Server Members Intent" in the Developer Portal (Bot tab).
        intents.members = True
        super().__init__(command_prefix=commands.when_mentioned, intents=intents)
        self.db = Database(os.getenv("DB_PATH", "economy.db"))

    async def setup_hook(self):
        await self.db.connect()
        for ext in EXTENSIONS:
            await self.load_extension(ext)

        guild_id = os.getenv("GUILD_ID")
        if guild_id:
            guild = discord.Object(id=int(guild_id))
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
        else:
            await self.tree.sync()

    async def on_ready(self):
        logging.info("Logged in as %s", self.user)

    async def audit(self, guild_id: int, text: str):
        """Post a line to the server's money audit log channel, if one is set."""
        channel_id = self.db.settings(guild_id)["audit_channel"]
        if not channel_id:
            return
        channel = self.get_channel(channel_id)
        if channel is None:
            return
        embed = discord.Embed(description=text, timestamp=discord.utils.utcnow(), color=discord.Color.blurple())
        try:
            await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            logging.warning("Couldn't write to the audit log channel in guild %s", guild_id)

    async def close(self):
        await self.db.close()
        await super().close()


if __name__ == "__main__":
    token = os.getenv("DISCORD_TOKEN")
    if not token:
        raise SystemExit("Set DISCORD_TOKEN in your .env file.")
    CurrencyBot().run(token)
