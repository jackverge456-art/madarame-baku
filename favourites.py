"""Pet favourites and the swap prompt.

- A favourited pet can never be swapped out, and whoever favourited it is pinged when it appears in the wild.
- When a member at their pet limit tames a wild pet of a higher rarity than their lowest pet, they're offered a swap.
  Only pets found in the wild offer a swap (not admin gives or the merchant)."""
import discord

import activity
from config import PETS, RARITIES, pets_for


def tier(rarity: str) -> int:
    return list(RARITIES).index(rarity)


async def swap_candidates(db, guild_id: int, user_id: int, new_pet_id: str) -> list[tuple[str, int, int]]:
    """Pets the member could give up for new_pet_id: (pet id, count, level), lowest tier and level first.
    Favourites are never included, and the pet must be a lower rarity than the new one."""
    favourites = await db.user_favourites(guild_id, user_id)
    new_tier = tier(PETS[new_pet_id][2])
    known = pets_for(guild_id)
    rows = [r for r in await db.pet_list(guild_id, user_id)
            if r[0] in known and r[0] not in favourites and tier(known[r[0]][2]) < new_tier]
    rows.sort(key=lambda r: (tier(known[r[0]][2]), r[2]))
    return rows


class SwapView(discord.ui.LayoutView):
    """Asked when a full member tames a higher-rarity pet. Nothing changes until they press Swap."""

    def __init__(self, db, guild_id: int, user: discord.Member, new_pet_id: str, new_level: int, held: int, limit: int):
        super().__init__(timeout=60)
        self.db, self.g, self.user = db, guild_id, user
        self.new_pet_id, self.new_level = new_pet_id, new_level
        self.done = False
        self.message: discord.Message | None = None
        new_name, new_emoji, new_rarity = PETS[new_pet_id]
        text = (f"## 🐾 Your pets are full ({held}/{limit})\n"
                f"You caught {new_emoji} **{new_name}** ({RARITIES[new_rarity][1]} {new_rarity}). "
                f"Swap out your lowest pet for it?")
        swap = discord.ui.Button(label=f"Swap for {new_name}", emoji=new_emoji, style=discord.ButtonStyle.success)
        keep = discord.ui.Button(label="Let it go", style=discord.ButtonStyle.secondary)
        swap.callback = self._swap
        keep.callback = self._keep
        self.add_item(discord.ui.Container(discord.ui.TextDisplay(text), discord.ui.ActionRow(swap, keep),
                                           accent_colour=discord.Colour.gold()))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user.id:
            await interaction.response.send_message("This offer is for someone else.", ephemeral=False)
            return False
        return True

    async def _finish(self, interaction: discord.Interaction, text: str):
        self.done = True
        self.stop()
        await interaction.response.edit_message(view=None)
        await interaction.followup.send(text, ephemeral=False)

    async def _swap(self, interaction: discord.Interaction):
        if self.done:
            return await interaction.response.send_message("This offer is over.", ephemeral=False)
        cands = await swap_candidates(self.db, self.g, self.user.id, self.new_pet_id)   # re-check: things may have changed
        if not cands:
            return await self._finish(interaction, f"The {PETS[self.new_pet_id][0]} wandered off: you have no lower "
                                                   f"pet left to swap out.")
        out_id = cands[0][0]
        await self.db.pet_remove_one(self.g, self.user.id, out_id)
        await self.db.pet_add(self.g, self.user.id, self.new_pet_id, level=self.new_level)
        new_name = PETS[self.new_pet_id][0]
        out_name, out_emoji, _ = PETS[out_id]
        activity.other(self.g, f"🔁 {self.user.mention} swapped {out_name} for a wild {new_name} (level {self.new_level})")
        await self._finish(interaction, f"✅ Swapped **{out_name}** for **{new_name}** (level {self.new_level}).")

    async def _keep(self, interaction: discord.Interaction):
        if self.done:
            return await interaction.response.send_message("This offer is over.", ephemeral=False)
        await self._finish(interaction, f"👋 You let the {PETS[self.new_pet_id][0]} wander off.")

    async def on_timeout(self):
        self.done = True
        if self.message:
            try:
                await self.message.edit(view=None)
            except discord.HTTPException:
                pass


async def ping_favourites(channel, db, guild_id: int, pet_id: str):
    """Tag everyone who favourited this pet, because it just appeared in the wild."""
    uids = await db.favourited_by(guild_id, pet_id)
    if not uids:
        return
    name, emoji, _ = PETS[pet_id]
    mentions = " ".join(f"<@{u}>" for u in uids)
    await channel.send(f"⭐ {mentions} your favourite {emoji} **{name}** just appeared in the wild!",
                       allowed_mentions=discord.AllowedMentions(users=[discord.Object(id=u) for u in uids]))
