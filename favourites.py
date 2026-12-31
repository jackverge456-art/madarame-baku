"""Pet favourites and the make-room prompt.

- A favourited pet can never be sold, and whoever favourited it is pinged when it appears in the wild.
- When a full member wins a wild pet fight, they're offered to sell their worst pet to make room for the new one.
  Nothing is sold until they press the button. Only pets found in the wild offer this (not admin gives or the merchant).
  Exotic pets can't be sold, so they are never offered."""
import discord

import activity
from config import PETS, RARITIES, fmt, is_unsellable_pet, pet_sell_value, pets_for
from gamefmt import INFO, PUSH, safe_emoji
from lobby import closing_view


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
    one_at_a_time = True        # a double click must not sell and add a pet twice

    def __init__(self, db, guild_id: int, user: discord.Member, new_pet_id: str, new_level: int, held: int, limit: int,
                 worst: tuple[str, int, int], value: int, verb: str = "caught", price: int = 0,
                 claim=None, release=None, on_buy=None, options=None):
        """options: the pets the member may pick to sell or swap (rows of pet id, count, level); worst is the default.
        price, claim, release and on_buy are for merchant purchases: the pet is only bought, and its price only
        taken, once the member presses sell or swap. claim() must return True to take the pet off sale; release() undoes it."""
        super().__init__(timeout=60)
        self.db, self.g, self.user = db, guild_id, user
        self.new_pet_id, self.new_level = new_pet_id, new_level
        self.options = list(options) if options else [worst]
        # the pet picked to sell or swap, and what selling it would pay (swapping pays nothing)
        self.out_id, self.out_level, self.out_value = worst[0], worst[2], value
        self.price, self.claim, self.release, self.on_buy = price, claim, release, on_buy
        self.done = False
        self.message: discord.Message | None = None
        new_name, new_emoji, new_rarity = PETS[new_pet_id]
        text = (f"## 🐾 Your pets are full ({held}/{limit})\n"
                f"You {verb} {new_emoji} **{new_name}** ({RARITIES[new_rarity][1]} {new_rarity}).\n"
                f"Pick a pet of yours below, then **sell** it for its price, or **swap** it for the new one. "
                f"This can't be undone.")
        self.picker = discord.ui.Select(
            placeholder="Choose the pet to sell or swap", min_values=1, max_values=1,
            options=[discord.SelectOption(label=f"{PETS[pid][0]} (level {lvl})"[:100], value=pid,
                                          emoji=safe_emoji(PETS[pid][1]), default=pid == worst[0])
                     for pid, _, lvl in self.options][:25])
        self.picker.callback = self._pick
        self.sell_btn = discord.ui.Button(label=self._sell_label(), style=discord.ButtonStyle.danger)
        swap_label = f"Swap for {new_name}" + (f" ({price:,})" if price else "")
        self.swap_btn = discord.ui.Button(label=swap_label[:80], style=discord.ButtonStyle.primary)
        keep = discord.ui.Button(label="Let it go", style=discord.ButtonStyle.secondary)
        self.sell_btn.callback = self._do_sell
        self.swap_btn.callback = self._do_swap
        keep.callback = self._keep
        self.add_item(discord.ui.Container(discord.ui.TextDisplay(text), discord.ui.ActionRow(self.picker),
                                           discord.ui.ActionRow(self.sell_btn, self.swap_btn, keep),
                                           accent_colour=discord.Colour.gold()))

    def _sell_label(self) -> str:
        return f"Sell {PETS[self.out_id][0]} for {self.out_value:,}"[:80]

    async def _pick(self, interaction: discord.Interaction):
        if self.done:
            return await interaction.response.send_message("This offer is over.", ephemeral=False)
        pid = self.picker.values[0]
        self.out_id = pid
        self.out_level = next(lvl for p, _, lvl in self.options if p == pid)
        self.out_value = await sell_value(self.db, self.g, pid, self.out_level)
        for opt in self.picker.options:
            opt.default = opt.value == pid
        self.sell_btn.label = self._sell_label()
        await interaction.response.edit_message(view=self)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user.id:
            await interaction.response.send_message("This offer is for someone else.", ephemeral=False)
            return False
        return True

    async def _finish(self, interaction: discord.Interaction, text: str):
        self.done = True
        self.stop()
        # The prompt is one card with nothing outside it, so taking the card away would leave an empty message, which
        # Discord refuses. Replace it with a card that has the result.
        await interaction.response.edit_message(view=closing_view(text, INFO))

    async def _do_sell(self, interaction: discord.Interaction):
        await self._settle(interaction, swap=False)

    async def _do_swap(self, interaction: discord.Interaction):
        await self._settle(interaction, swap=True)

    async def _settle(self, interaction: discord.Interaction, swap: bool):
        """Sell the picked pet for its price, or swap it for the new pet. Either way the new pet is added."""
        if self.done:
            return await interaction.response.send_message("This offer is over.", ephemeral=False)
        self.done = True        # before any database work, so the prompt can't expire or be used again meanwhile
        await interaction.response.defer()
        # check again: the pet may have been favourited, sold or given away since the prompt
        cands = await sell_candidates(self.db, self.g, self.user.id)
        level_of = {c[0]: c[2] for c in cands}
        if self.out_id not in level_of:
            return await self._finish(interaction, f"The {PETS[self.new_pet_id][0]} wandered off: your pets changed "
                                                   f"before you chose.")
        level = level_of[self.out_id]
        if self.claim and not self.claim():
            return await self._finish(interaction, f"The {PETS[self.new_pet_id][0]} has just been sold.")
        if self.price and not await self.db.remove(self.g, self.user.id, self.price):
            if self.release:
                self.release()
            return await self._finish(interaction, f"The {PETS[self.new_pet_id][0]} costs {fmt(self.price, self.g)} "
                                                   f"and you don't have enough.")
        value = 0 if swap else await sell_value(self.db, self.g, self.out_id, level)
        if await self.db.pet_take(self.g, self.user.id, self.out_id) is None:      # it went somewhere else just now
            if self.price:
                await self.db.add(self.g, self.user.id, self.price)
            if self.release:
                self.release()
            return await self._finish(interaction, f"The {PETS[self.new_pet_id][0]} wandered off: your pets changed "
                                                   f"before you chose.")
        if value:
            await self.db.add(self.g, self.user.id, value)
        await self.db.pet_add(self.g, self.user.id, self.new_pet_id, level=self.new_level)
        if self.on_buy:
            await self.on_buy()
        new_name, new_emoji, _ = PETS[self.new_pet_id]
        out_name, out_emoji, _ = PETS[self.out_id]
        if swap:
            activity.other(self.g, f"🔁 {self.user.mention} swapped a level {level} {out_name} for a wild {new_name} "
                                   f"(level {self.new_level})")
            return await self._finish(interaction, f"🔁 Swapped {out_emoji} **{out_name}** for {new_emoji} "
                                                   f"**{new_name}** (level {self.new_level}).")
        activity.other(self.g, f"💰 {self.user.mention} sold a level {level} {out_name} for {fmt(value, self.g)} "
                               f"to make room for a wild {new_name} (level {self.new_level})")
        await self._finish(interaction, f"💰 Sold {out_emoji} **{out_name}** for **{fmt(value, self.g)}** and kept "
                                        f"{new_emoji} **{new_name}** (level {self.new_level}).")

    async def _keep(self, interaction: discord.Interaction):
        if self.done:
            return await interaction.response.send_message("This offer is over.", ephemeral=False)
        await self._finish(interaction, f"👋 You let the {PETS[self.new_pet_id][0]} wander off.")

    async def on_timeout(self):
        if self.done:
            return
        self.done = True
        if self.message:
            try:
                await self.message.edit(view=closing_view(f"⌛ Too slow: the {PETS[self.new_pet_id][0]} wandered off.", PUSH))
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
                         claim=claim, release=release, on_buy=on_buy, options=cands)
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
