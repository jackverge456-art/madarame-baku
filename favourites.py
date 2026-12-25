"""Pet favourites and the make-room prompt.

- A favourited pet can never be sold, and whoever favourited it is pinged when it appears in the wild.
- When a full member wins a wild pet fight, they're offered to sell their worst pet to make room for the new one.
  Nothing is sold until they press the button. Only pets found in the wild offer this (not admin gives or the merchant).
  Exotic pets can't be sold, so they are never offered."""
import discord

import activity
from config import PETS, RARITIES, fmt, is_unsellable_pet, pet_sell_value, pets_for


def tier(rarity: str) -> int:
    return list(RARITIES).index(rarity)


async def sell_candidates(db, guild_id: int, user_id: int) -> list[tuple[str, int, int]]:
    """Pets the member could sell to make room: (pet id, count, level), worst first (lowest rarity, then lowest level).
    Favourites and exotic pets are never included."""
    favourites = await db.user_favourites(guild_id, user_id)
    known = pets_for(guild_id)
    rows = [r for r in await db.pet_list(guild_id, user_id)
            if r[0] in known and r[0] not in favourites and not is_unsellable_pet(r[0])]
    rows.sort(key=lambda r: (tier(known[r[0]][2]), r[2]))
    return rows


async def sell_value(db, guild_id: int, pet_id: str, level: int) -> int:
    return pet_sell_value(db.settings(guild_id)["base_rate"], pet_id, level, db.merchant_price(guild_id, pet_id))


class MakeRoomView(discord.ui.LayoutView):
    """Asked when a full member wins a wild pet. Nothing changes until they press the button."""

    def __init__(self, db, guild_id: int, user: discord.Member, new_pet_id: str, new_level: int, held: int, limit: int,
                 worst: tuple[str, int, int], value: int, verb: str = "caught", price: int = 0,
                 claim=None, release=None, on_buy=None):
        """price, claim, release and on_buy are for merchant purchases: the pet is only bought, and its price only
        taken, once the member presses sell. claim() must return True to take the pet off sale; release() undoes it."""
        super().__init__(timeout=60)
        self.db, self.g, self.user = db, guild_id, user
        self.new_pet_id, self.new_level = new_pet_id, new_level
        self.worst_id, self.worst_level, self.value = worst[0], worst[2], value
        self.price, self.claim, self.release, self.on_buy = price, claim, release, on_buy
        self.done = False
        self.message: discord.Message | None = None
        new_name, new_emoji, new_rarity = PETS[new_pet_id]
        out_name, out_emoji, out_rarity = PETS[self.worst_id]
        text = (f"## 🐾 Your pets are full ({held}/{limit})\n"
                f"You {verb} {new_emoji} **{new_name}** ({RARITIES[new_rarity][1]} {new_rarity}). "
                f"Sell your worst pet, {out_emoji} **{out_name}** (level {self.worst_level}, "
                f"{RARITIES[out_rarity][1]} {out_rarity}), for **{fmt(value, guild_id)}** to make room?\n"
                f"This can't be undone.")
        label = (f"Sell for {value:,} and buy {new_name} for {price:,}" if price
                 else f"Sell for {value:,} and keep {new_name}")
        sell = discord.ui.Button(label=label[:80], style=discord.ButtonStyle.danger)
        keep = discord.ui.Button(label="Let it go", style=discord.ButtonStyle.secondary)
        sell.callback = self._sell
        keep.callback = self._keep
        self.add_item(discord.ui.Container(discord.ui.TextDisplay(text), discord.ui.ActionRow(sell, keep),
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

    async def _sell(self, interaction: discord.Interaction):
        if self.done:
            return await interaction.response.send_message("This offer is over.", ephemeral=False)
        await interaction.response.defer()
        # check again: the pet may have been favourited, sold or given away since the prompt
        cands = await sell_candidates(self.db, self.g, self.user.id)
        if not cands or cands[0][0] != self.worst_id:
            return await self._finish(interaction, f"The {PETS[self.new_pet_id][0]} wandered off: your pets changed "
                                                   f"before you chose.")
        if self.claim and not self.claim():
            return await self._finish(interaction, f"The {PETS[self.new_pet_id][0]} has just been sold.")
        if self.price and not await self.db.remove(self.g, self.user.id, self.price):
            if self.release:
                self.release()
            return await self._finish(interaction, f"The {PETS[self.new_pet_id][0]} costs {fmt(self.price, self.g)} "
                                                   f"and you don't have enough.")
        value = await sell_value(self.db, self.g, self.worst_id, cands[0][2])
        await self.db.pet_remove_one(self.g, self.user.id, self.worst_id)
        await self.db.add(self.g, self.user.id, value)
        await self.db.pet_add(self.g, self.user.id, self.new_pet_id, level=self.new_level)
        if self.on_buy:
            await self.on_buy()
        new_name, new_emoji, _ = PETS[self.new_pet_id]
        out_name, out_emoji, _ = PETS[self.worst_id]
        activity.other(self.g, f"💰 {self.user.mention} sold a level {cands[0][2]} {out_name} for {fmt(value, self.g)} "
                               f"to make room for a wild {new_name} (level {self.new_level})")
        await self._finish(interaction, f"💰 Sold {out_emoji} **{out_name}** for **{fmt(value, self.g)}** and kept "
                                        f"{new_emoji} **{new_name}** (level {self.new_level}).")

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


async def offer_make_room(interaction, db, guild_id: int, user, pet_id: str, held: int, limit: int, price: int,
                          claim, release, on_buy, deferred: bool) -> bool:
    """A merchant's buyer has a full inventory: offer to sell their worst pet and buy this one. Returns False, and
    sends nothing, when there is no pet they could sell. deferred says the interaction was already answered."""
    cands = await sell_candidates(db, guild_id, user.id)
    if not cands:
        return False
    value = await sell_value(db, guild_id, cands[0][0], cands[0][2])
    offer = MakeRoomView(db, guild_id, user, pet_id, 1, held, limit, cands[0], value, verb="can buy", price=price,
                         claim=claim, release=release, on_buy=on_buy)
    if deferred:
        offer.message = await interaction.followup.send(view=offer, wait=True)
    else:
        await interaction.response.send_message(view=offer)
        offer.message = await interaction.original_response()
    return True


async def ping_favourites(channel, db, guild_id: int, pet_id: str):
    """Tag everyone who favourited this pet, because it just appeared in the wild."""
    uids = await db.favourited_by(guild_id, pet_id)
    if not uids:
        return
    name, emoji, _ = PETS[pet_id]
    mentions = " ".join(f"<@{u}>" for u in uids)
    await channel.send(f"⭐ {mentions} your favourite {emoji} **{name}** just appeared in the wild!",
                       allowed_mentions=discord.AllowedMentions(users=[discord.Object(id=u) for u in uids]))
