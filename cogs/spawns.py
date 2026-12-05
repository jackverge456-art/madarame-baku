"""Wild pets that wander into active channels. Anyone can take the fight, and it's the usual wild pet duel."""
import asyncio
import logging
import random
import time
from collections import deque

import discord
from discord.ext import commands

import config
from config import PETS, RARITIES, pets_for
from cogs.pvp import WildEncounterView
from gamefmt import LIVE, PUSH, card


def roll_spawn(guild_id: int, rarity: str | None = None) -> str | None:
    """A pet for a spawn. Every rarity above Common has its odds multiplied by SPAWN_RARE_BOOST.
    rarity forces that tier (used by the admin command)."""
    pool = pets_for(guild_id)
    tiers = [r for r in RARITIES if any(p[2] == r for p in pool.values())]
    if rarity is not None:
        if rarity not in tiers:
            return None
        return random.choice([pid for pid, p in pool.items() if p[2] == rarity])
    if not tiers:
        return None
    weights = [RARITIES[r][0] * (config.SPAWN_RARE_BOOST if r != "Common" else 1) for r in tiers]
    tier = random.choices(tiers, weights=weights)[0]
    return random.choice([pid for pid, p in pool.items() if p[2] == tier])


class SpawnView(discord.ui.View):
    """A wild pet waiting in a channel. The first person to press Fight takes the duel."""

    def __init__(self, cog: "Spawns", guild_id: int, channel_id: int, pet_id: str):
        super().__init__(timeout=config.SPAWN_LIFETIME_SECONDS)
        self.cog, self.g, self.channel_id, self.pet_id = cog, guild_id, channel_id, pet_id
        self.taken = False
        self.message: discord.Message | None = None

    @discord.ui.button(label="Fight it!", emoji="⚔️", style=discord.ButtonStyle.success)
    async def fight(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.taken:
            return await interaction.response.send_message("Someone else got there first.", ephemeral=True)
        self.taken = True
        self.cog.live.discard(self.channel_id)
        self.stop()
        for item in self.children:
            item.disabled = True
        owned = await self.cog.bot.db.items_owned(self.g, interaction.user.id)
        duel = WildEncounterView(self.cog.bot.db, self.g, interaction.user, owned, self.pet_id)
        await interaction.response.edit_message(
            content=interaction.user.mention, embed=duel.embed(), view=duel,
        )
        duel.message = interaction.message
        duel.start_timer()

    async def on_timeout(self):
        self.cog.live.discard(self.channel_id)
        if self.taken or self.message is None:
            return
        name, emoji, _ = PETS[self.pet_id]
        for item in self.children:
            item.disabled = True
        try:
            await self.message.edit(content=None, embed=card(None, "🐾 Wild pet", f"{emoji} The wild **{name}** wandered off.",
                                                             color=PUSH), view=self)
        except discord.HTTPException:
            pass


class Spawns(commands.Cog):
    """Wild pets appear in channels that are chatting. Roughly once a day per active channel."""

    def __init__(self, bot):
        self.bot = bot
        self.activity: dict[int, deque] = {}     # channel id -> times of its most recent messages
        self.live: set[int] = set()              # channels with a spawn waiting to be fought
        self.task: asyncio.Task | None = None

    async def cog_load(self):
        self.task = asyncio.create_task(self.loop())

    async def cog_unload(self):
        if self.task:
            self.task.cancel()

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or message.guild is None:
            return
        q = self.activity.setdefault(message.channel.id, deque(maxlen=config.SPAWN_ACTIVE_MESSAGES))
        q.append(time.time())

    def is_active(self, q: deque) -> bool:
        return len(q) == q.maxlen and time.time() - q[0] <= config.SPAWN_ACTIVE_WINDOW

    async def loop(self):
        await self.bot.wait_until_ready()
        while True:
            await asyncio.sleep(config.SPAWN_CHECK_SECONDS)
            try:
                for cid, q in list(self.activity.items()):
                    if not self.is_active(q) or cid in self.live or random.random() >= config.SPAWN_CHANCE:
                        continue
                    channel = self.bot.get_channel(cid)
                    if channel is not None:
                        await self.spawn(channel)
            except Exception:
                logging.exception("Wild pet spawn check failed")

    async def spawn(self, channel: discord.abc.Messageable, rarity: str | None = None) -> str | None:
        """Post a wild pet in the channel. Returns the pet id, or None if nothing spawned."""
        pid = roll_spawn(channel.guild.id, rarity)
        if pid is None:
            return None
        name, emoji, rarity = PETS[pid]
        view = SpawnView(self, channel.guild.id, channel.id, pid)
        try:
            view.message = await channel.send(
                embed=card(None, "🌿 Wild pet", f"{emoji} A wild {RARITIES[rarity][1]} **{rarity} {name}** wandered into the "
                                              f"chat! Press **Fight it!** to duel it. Win to tame it.", color=LIVE),
                view=view,
            )
        except discord.HTTPException:
            return None
        self.live.add(channel.id)
        return pid


async def setup(bot):
    await bot.add_cog(Spawns(bot))
