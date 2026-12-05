import random

import discord
from discord import app_commands
from discord.ext import commands

from config import fmt
from utils import NO_FUNDS, Bet


class ChallengeView(discord.ui.View):
    """Base for 'X challenges Y' prompts: only the opponent can answer. Subclasses implement start()."""

    def __init__(self, db, guild_id: int, challenger: discord.Member, opponent: discord.Member, bet: int):
        super().__init__(timeout=60)
        self.db, self.guild_id = db, guild_id
        self.challenger, self.opponent, self.bet = challenger, opponent, bet
        self.message: discord.Message | None = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.opponent.id:
            await interaction.response.send_message("This challenge isn't for you.", ephemeral=True)
            return False
        return True

    async def start(self, interaction: discord.Interaction):
        raise NotImplementedError

    @discord.ui.button(label="Accept", style=discord.ButtonStyle.success)
    async def accept(self, interaction: discord.Interaction, button: discord.ui.Button):
        # Hold both stakes up front so nobody can spend them mid-game
        if not await self.db.remove(self.guild_id, self.opponent.id, self.bet):
            return await interaction.response.send_message(NO_FUNDS, ephemeral=True)
        if not await self.db.remove(self.guild_id, self.challenger.id, self.bet):
            await self.db.add(self.guild_id, self.opponent.id, self.bet)  # refund
            self.stop()
            return await interaction.response.edit_message(
                content=f"{self.challenger.mention} can no longer afford this challenge.", view=None
            )
        self.stop()
        await self.start(interaction)

    @discord.ui.button(label="Decline", style=discord.ButtonStyle.danger)
    async def decline(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(content=f"{self.opponent.mention} declined.", view=None)

    async def on_timeout(self):
        if self.message:
            await self.message.edit(content="The challenge expired.", view=None)


class DuelView(ChallengeView):
    async def start(self, interaction: discord.Interaction):
        winner = random.choice([self.challenger, self.opponent])
        await self.db.add(self.guild_id, winner.id, self.bet * 2)
        await interaction.response.edit_message(
            content=f"⚔️ {self.challenger.mention} vs {self.opponent.mention}\n"
                    f"🏆 **{winner.display_name}** wins {fmt(self.bet * 2, self.guild_id)}!",
            view=None,
        )


# ---------- Rock paper scissors ----------

BEATS = {"rock": "scissors", "paper": "rock", "scissors": "paper"}
EMOJI = {"rock": "🪨", "paper": "📄", "scissors": "✂️"}


class RPSPlayView(discord.ui.View):
    """Both players secretly lock in a choice; the result is revealed when both have."""

    def __init__(self, db, guild_id: int, p1: discord.Member, p2: discord.Member, bet: int):
        super().__init__(timeout=60)
        self.db, self.guild_id, self.p1, self.p2, self.bet = db, guild_id, p1, p2, bet
        self.choices: dict[int, str] = {}
        self.message: discord.Message | None = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id not in (self.p1.id, self.p2.id):
            await interaction.response.send_message("You're not in this match.", ephemeral=True)
            return False
        return True

    async def pick(self, interaction: discord.Interaction, choice: str):
        uid = interaction.user.id
        if uid in self.choices:
            return await interaction.response.send_message("You already locked in your pick.", ephemeral=True)
        self.choices[uid] = choice
        if len(self.choices) < 2:
            return await interaction.response.send_message(
                f"You locked in {EMOJI[choice]} **{choice}**. Waiting for your opponent...", ephemeral=True
            )

        self.stop()
        c1, c2 = self.choices[self.p1.id], self.choices[self.p2.id]
        head = (f"{self.p1.mention} {EMOJI[c1]} vs {EMOJI[c2]} {self.p2.mention}\n")
        if c1 == c2:
            await self.db.add(self.guild_id, self.p1.id, self.bet)
            await self.db.add(self.guild_id, self.p2.id, self.bet)
            text = head + "🤝 It's a tie! Both bets are returned."
        else:
            winner = self.p1 if BEATS[c1] == c2 else self.p2
            await self.db.add(self.guild_id, winner.id, self.bet * 2)
            text = head + f"🏆 **{winner.display_name}** wins {fmt(self.bet * 2, self.guild_id)}!"
        await interaction.response.edit_message(content=text, view=None)

    @discord.ui.button(label="Rock", emoji="🪨", style=discord.ButtonStyle.secondary)
    async def rock(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.pick(interaction, "rock")

    @discord.ui.button(label="Paper", emoji="📄", style=discord.ButtonStyle.secondary)
    async def paper(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.pick(interaction, "paper")

    @discord.ui.button(label="Scissors", emoji="✂️", style=discord.ButtonStyle.secondary)
    async def scissors(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.pick(interaction, "scissors")

    async def on_timeout(self):
        await self.db.add(self.guild_id, self.p1.id, self.bet)
        await self.db.add(self.guild_id, self.p2.id, self.bet)
        if self.message:
            await self.message.edit(content="Time's up! Both bets were refunded.", view=None)


class RPSChallengeView(ChallengeView):
    async def start(self, interaction: discord.Interaction):
        play = RPSPlayView(self.db, self.guild_id, self.challenger, self.opponent, self.bet)
        await interaction.response.edit_message(
            content=f"✊ {self.challenger.mention} vs {self.opponent.mention} for {fmt(self.bet * 2, self.guild_id)}!\n"
                    f"Both players, pick your move (your choice stays hidden until you've both picked).",
            view=play,
        )
        play.message = interaction.message


class PvP(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def challenge(self, interaction: discord.Interaction, user: discord.Member, bet: int,
                        view_cls, text: str):
        if user.bot or user.id == interaction.user.id:
            return await interaction.response.send_message("Pick a different member.", ephemeral=True)
        db, g = self.bot.db, interaction.guild_id
        if await db.balance(g, interaction.user.id) < bet:
            return await interaction.response.send_message(NO_FUNDS, ephemeral=True)
        view = view_cls(db, g, interaction.user, user, bet)
        await interaction.response.send_message(
            f"{text}\n{user.mention}, {interaction.user.mention} bets {fmt(bet, interaction.guild_id)} each. Do you accept?", view=view
        )
        view.message = await interaction.original_response()

    @app_commands.command(description="Challenge another member to a 50/50 duel for coins")
    @app_commands.guild_only()
    async def duel(self, interaction: discord.Interaction, user: discord.Member, bet: Bet):
        await self.challenge(interaction, user, bet, DuelView, "⚔️ **Duel!**")

    @app_commands.command(name="rock-paper-scissors", description="Play rock paper scissors against another member")
    @app_commands.guild_only()
    async def rock_paper_scissors(self, interaction: discord.Interaction, user: discord.Member, bet: Bet):
        await self.challenge(interaction, user, bet, RPSChallengeView, "✊ **Rock Paper Scissors!**")


async def setup(bot):
    await bot.add_cog(PvP(bot))
