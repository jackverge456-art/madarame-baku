import asyncio


import discord
from discord.ext import commands

from casino_logic import payout
import banmatch
from config import (MAX_BET, PETS, RACE_BET_SECONDS, RACE_LOBBY_SECONDS, RACE_WIN_PURSE_MULT, RARITIES, fmt)
from race_logic import LANES, TRACK, fill_lineup, finishing_order, multipliers, race_frames, win_chances
from gamefmt import safe_emoji
from lobby import deny
from utils import NO_FUNDS, award_pet_xp, best_pet_level, game_cooldown, resolve_amount

DIGITS = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣"]
NO_MENTIONS = discord.AllowedMentions.none()


def pet_label(pet_id: str, level: int) -> str:
    name, emoji, rarity = PETS[pet_id]
    return f"{emoji} **{name}** Lv {level} ({RARITIES[rarity][1]} {rarity})"


class LobbyView(discord.ui.View):
    """Players join with their best pet. Empty lanes are filled with random pets when the race starts."""
    one_at_a_time = True        # two people joining at once must not both get the last lane

    def __init__(self, host: discord.Member, db, guild_id: int):
        super().__init__(timeout=RACE_LOBBY_SECONDS)
        self.host, self.db, self.g = host, db, guild_id
        self.joined: dict[int, tuple[str, str, int]] = {}     # user id -> (pet id, display name, pet level)
        self.message: discord.Message | None = None

    def embed(self) -> discord.Embed:
        lines = []
        for lane in range(LANES):
            if lane < len(self.joined):
                uid, (pet_id, name, level) = list(self.joined.items())[lane]
                lines.append(f"{DIGITS[lane]} {pet_label(pet_id, level)}: {name}")
            else:
                lines.append(f"{DIGITS[lane]} *open: a random pet fills in*")
        e = discord.Embed(title="🏁 Pet Race", description="\n".join(lines), color=discord.Color.orange())
        e.set_footer(text=f"Starts in {RACE_LOBBY_SECONDS}s")
        return e

    @discord.ui.button(label="Join with my pet", emoji="🐾", style=discord.ButtonStyle.success)
    async def join(self, interaction: discord.Interaction, button: discord.ui.Button):
        uid = interaction.user.id
        if uid in self.joined:
            return await deny(interaction, "You're already in this race.")
        if len(self.joined) >= LANES:
            return await deny(interaction, "The race is full.")
        best = await best_pet_level(self.db, self.g, uid)
        if best is None:
            return await interaction.response.send_message(
                "You need a pet to race. You can still bet once the race opens.", ephemeral=False)
        self.joined[uid] = (best[0], interaction.user.display_name, best[1])
        await interaction.response.edit_message(embed=self.embed())
        if len(self.joined) >= LANES:
            self.stop()

    @discord.ui.button(label="Start now", style=discord.ButtonStyle.primary)
    async def start(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.host.id:
            return await deny(interaction, "Only the host can start the race early.")
        await interaction.response.defer()
        self.stop()


class RunnerSelect(discord.ui.Select):
    def __init__(self, race: "BetView"):
        options = [discord.SelectOption(label=f"{i + 1}. {PETS[pet][0]} Lv {level}", value=str(i),
                                        emoji=safe_emoji(PETS[pet][1])) for i, (pet, _, level) in enumerate(race.lineup)]
        super().__init__(placeholder="Choose the pet you think will win", options=options)
        self.race = race

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.send_modal(AmountModal(self.race, int(self.values[0])))


class AmountModal(discord.ui.Modal):
    amount = discord.ui.TextInput(label="Bet amount", placeholder="500, 2k, half or all", max_length=12)

    def __init__(self, race: "BetView", lane: int):
        super().__init__(title=f"Bet on lane {lane + 1}")
        self.race, self.lane = race, lane

    async def on_submit(self, interaction: discord.Interaction):
        r, uid = self.race, interaction.user.id
        if not r.open:
            return await interaction.response.send_message("Betting is closed.", ephemeral=True)
        if uid in r.bets:
            return await interaction.response.send_message("You already placed a bet on this race.", ephemeral=True)
        blocked = await banmatch.join_reason(r.db, r.g, uid)
        if blocked:
            return await interaction.response.send_message(blocked, ephemeral=True)
        ok, value = await resolve_amount(r.db, r.g, uid, self.amount.value)
        if not ok:
            return await interaction.response.send_message("Enter a bet like `500`, `2k`, `half` or `all`.", ephemeral=True)
        if value is None:
            value = await r.db.balance(r.g, uid)
            if value < 1:
                return await interaction.response.send_message("You don't have any cash to bet.", ephemeral=True)
        elif value > r.db.bet_limit(r.g, "race"):
            return await interaction.response.send_message(
                f"The maximum bet is {r.db.bet_limit(r.g, 'race'):,}. Use `all` to bet everything.", ephemeral=True)
        if not await r.db.remove(r.g, uid, value):
            return await interaction.response.send_message(NO_FUNDS, ephemeral=True)
        if not r.open or uid in r.bets:     # the race started, or another bet of theirs landed, while this one was taken
            await r.db.add(r.g, uid, value)
            return await interaction.response.send_message(
                "Betting has closed, or you already have a bet on this race. You weren't charged.", ephemeral=True)
        r.bets[uid] = (self.lane, value)
        pet_id, _, level = r.lineup[self.lane]
        await interaction.response.send_message(
            f"Bet {fmt(value, r.g)} on {pet_label(pet_id, level)}.", ephemeral=True)
        if r.message:
            await r.message.edit(embed=r.embed())


class BetView(discord.ui.View):
    """Betting phase: the line-up and odds are fixed, anyone can bet on one pet."""

    def __init__(self, db, guild_id: int, lineup, owner_names: dict[int, str]):
        super().__init__(timeout=RACE_BET_SECONDS)
        self.db, self.g, self.lineup, self.owner_names = db, guild_id, lineup, owner_names
        self.mults = multipliers(lineup)
        self.chances = win_chances(lineup)
        self.bets: dict[int, tuple[int, int]] = {}      # user id -> (lane, amount)
        self.open = True
        self.message: discord.Message | None = None

    def owner_text(self, lane: int) -> str:
        owner = self.lineup[lane][1]
        return self.owner_names.get(owner, "wild") if owner else "wild"

    def embed(self) -> discord.Embed:
        lines = [f"{DIGITS[i]} {pet_label(pet, level)}: {self.owner_text(i)} | {self.chances[i]:.0%} to win"
                 for i, (pet, _, level) in enumerate(self.lineup)]
        e = discord.Embed(title="🏁 Pet Race: place your bets", description="\n".join(lines),
                          color=discord.Color.orange())
        pool = sum(amount for _, amount in self.bets.values())
        e.set_footer(text=f"{len(self.bets)} bet(s) • {pool:,} wagered • closes in {RACE_BET_SECONDS}s")
        return e

    @discord.ui.button(label="Place bet", emoji="💰", style=discord.ButtonStyle.success)
    async def place(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id in self.bets:
            return await interaction.response.send_message("You already placed a bet on this race.", ephemeral=True)
        # Acknowledge straight away: Discord drops the click if nothing answers within 3 seconds
        await interaction.response.defer()
        picker = discord.ui.View(timeout=60)
        picker.add_item(RunnerSelect(self))
        await interaction.followup.send("Pick the pet you think will win:", view=picker, ephemeral=True)


class Race(commands.Cog):
    """Six pets race. Join with your pets, bet on the winner."""

    def __init__(self, bot):
        self.bot = bot
        self.active: set[int] = set()

    def track_embed(self, lineup, frame: list[int], owner_names, title: str, footer: str | None = None) -> discord.Embed:
        lines = []
        for lane, (pet_id, owner, _) in enumerate(lineup):
            pos = frame[lane]
            lines.append(f"{DIGITS[lane]} " + "▫️" * pos + PETS[pet_id][1] + "▫️" * (TRACK - pos) + "🏁")
        e = discord.Embed(title=title, description="\n".join(lines), color=discord.Color.orange())
        if footer:
            e.set_footer(text=footer)
        return e

    @commands.hybrid_command(description="Start a pet race. Join with your best pet and bet on the winner")
    @commands.guild_only()
    @game_cooldown()
    async def race(self, ctx: commands.Context):
        if ctx.channel.id in self.active:
            ctx.bot.cooldowns.reset(ctx)
            return await ctx.send("A race is already running in this channel.", ephemeral=False)
        self.active.add(ctx.channel.id)
        try:
            await self.run(ctx)
        finally:
            self.active.discard(ctx.channel.id)

    async def run(self, ctx: commands.Context):
        db, g = self.bot.db, ctx.guild.id
        lobby = LobbyView(ctx.author, db, g)
        host_pet = await best_pet_level(db, g, ctx.author.id)
        if host_pet:
            lobby.joined[ctx.author.id] = (host_pet[0], ctx.author.display_name, host_pet[1])
        lobby.message = message = await ctx.send(embed=lobby.embed(), view=lobby)
        await lobby.wait()

        lineup = fill_lineup([(pet, uid, level) for uid, (pet, _, level) in lobby.joined.items()], g)
        owner_names = {uid: name for uid, (_, name, _) in lobby.joined.items()}
        betting = BetView(db, g, lineup, owner_names)
        betting.message = message
        await message.edit(embed=betting.embed(), view=betting)
        await betting.wait()
        betting.open = False

        order = finishing_order(lineup)
        try:
            for i, frame in enumerate(race_frames(order)):
                await message.edit(embed=self.track_embed(lineup, frame, owner_names, "🏁 They're off!"
                                                          if i == 0 else "🏁 Racing..."), view=None)
                await asyncio.sleep(1.5)
        except Exception:
            for uid, (_, amount) in betting.bets.items():     # something broke: give every bet back
                await db.add(g, uid, amount)
            raise

        winner = order[0]
        lines = [f"🏆 {pet_label(lineup[winner][0], lineup[winner][2])} wins! (lane {winner + 1}, {betting.owner_text(winner)})"]
        medals = ["🥇", "🥈", "🥉"]
        lines.append(" ".join(f"{medals[r] if r < 3 else f'{r + 1}.'} {PETS[lineup[lane][0]][1]}"
                              for r, lane in enumerate(order)))
        winners = [(uid, amount) for uid, (lane, amount) in betting.bets.items() if lane == winner]
        for uid, amount in winners:
            ret = payout(amount, betting.mults[winner])
            await db.add(g, uid, ret)
            lines.append(f"<@{uid}> bet {fmt(amount, g)} and won {fmt(ret - amount, g)}!")
        lost = [uid for uid, (lane, _) in betting.bets.items() if lane != winner]
        if lost:
            lines.append("Lost their bets: " + ", ".join(f"<@{u}>" for u in lost))
        if not betting.bets:
            lines.append("Nobody placed a bet.")
        owner = lineup[winner][1]
        if owner and RACE_WIN_PURSE_MULT:
            purse = max(1, round(db.settings(g)["base_rate"] * RACE_WIN_PURSE_MULT))
            await db.add(g, owner, purse)
            lines.append(f"<@{owner}> earns a {fmt(purse, g)} purse for the winning pet!")
        xp_lines = []
        for uid, (pet_id, name, _) in lobby.joined.items():       # every racing pet earns XP, double for the winner
            line = await award_pet_xp(db, g, uid, pet_id, lineup[winner][1] == uid, owner=name)
            if line:
                xp_lines.append(line)
        e = self.track_embed(lineup, race_frames(order)[-1], owner_names, "🏁 Finished!")
        e.add_field(name="Results", value="\n".join(lines)[:1024], inline=False)
        if xp_lines:
            e.add_field(name="Pet XP", value="\n".join(xp_lines)[:1024], inline=False)
        await message.edit(embed=e, view=None, allowed_mentions=NO_MENTIONS)


async def setup(bot):
    await bot.add_cog(Race(bot))
