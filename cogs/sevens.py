import asyncio
import logging

import discord
from discord.ext import commands

from activegames import track, untrack
from gamefmt import plain_embed
from lobby import deny
from sevens_logic import SUITS, SevensGame, bot_choice, card_name, seats_for
from utils import game_cooldown

LOBBY_SECONDS = 60     # how long the table stays open for people to join before it starts
TURN_SECONDS = 60      # a person who is too slow has a random legal move played for them
MAX_PEOPLE = 4         # real people per table; empty seats are filled with bots


def unique_name(name: str, taken: list[str]) -> str:
    base, n = name, 2
    while name in taken:
        name = f"{base} ({n})"
        n += 1
    return name


def hand_text(game: SevensGame, seat: int) -> str:
    lines = []
    for suit, symbol in enumerate(SUITS):
        cards = [card_name(c) for c in game.hands[seat] if c[0] == suit]
        if cards:
            lines.append("  ".join(cards))
    return "**Your hand**\n" + "\n".join(lines) + "\n\nPick a playable card below."


class SevensLobby(discord.ui.View):
    """Players join, then the host starts the game. Empty seats are filled with bots when it starts."""
    is_lobby = True   # activegames.in_lobby() reads this, so players here can't be robbed

    def __init__(self, host: discord.Member, guild_id: int):
        super().__init__(timeout=LOBBY_SECONDS)
        self.host, self.g = host, guild_id
        self.players: list[discord.Member] = [host]
        self.message: discord.Message | None = None

    def embed(self) -> discord.Embed:
        lines = [f"{i + 1}. {m.display_name}" for i, m in enumerate(self.players)]
        seats = seats_for(len(self.players))
        e = discord.Embed(title="🃏 Sevens", description="\n".join(lines), color=discord.Color.dark_green())
        e.add_field(name="Seats", value=f"{seats} at the table. Empty seats become bots.", inline=False)
        e.set_footer(text=f"Starts in {LOBBY_SECONDS}s, or when the host presses Start")
        return e

    @discord.ui.button(label="Join", emoji="🃏", style=discord.ButtonStyle.success)
    async def join(self, interaction: discord.Interaction, button: discord.ui.Button):
        if any(m.id == interaction.user.id for m in self.players):
            return await deny(interaction, "You're already at this table.")
        if len(self.players) >= MAX_PEOPLE:
            return await deny(interaction, "The table is full.")
        self.players.append(interaction.user)
        track(self.g, interaction.user.id, self)
        await interaction.response.edit_message(embed=self.embed())
        if len(self.players) >= MAX_PEOPLE:
            self.stop()

    @discord.ui.button(label="Leave", style=discord.ButtonStyle.secondary)
    async def leave(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id == self.host.id:
            return await deny(interaction, "The host can't leave. Start the game or let the lobby time out.")
        member = next((m for m in self.players if m.id == interaction.user.id), None)
        if member is None:
            return await deny(interaction, "You're not at this table.")
        self.players.remove(member)
        untrack(self.g, member.id, self)
        await interaction.response.edit_message(embed=self.embed())

    @discord.ui.button(label="Start now", style=discord.ButtonStyle.primary)
    async def start(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.host.id:
            return await deny(interaction, "Only the host can start the game.")
        await interaction.response.defer()
        self.stop()


class HandSelect(discord.ui.Select):
    def __init__(self, options):
        super().__init__(
            placeholder="Pick a card to play",
            options=[discord.SelectOption(label=card_name(c), value=f"{c[0]}-{c[1]}") for c in options][:25])

    async def callback(self, interaction: discord.Interaction):
        view = self.view
        suit, rank = map(int, self.values[0].split("-"))
        await interaction.response.defer()
        error = await view.table.human_move(view.seat, view.move_no, (suit, rank))
        # the hand went out as an embed, so the embed is what has to be replaced
        await interaction.edit_original_response(
            embed=plain_embed(error or f"You played {card_name((suit, rank))}.", ephemeral=bool(error)), view=None)


class HandView(discord.ui.View):
    """Private to one player: only their own cards are listed here."""

    def __init__(self, table: "SevensTable", seat: int, move_no: int, options):
        super().__init__(timeout=TURN_SECONDS)
        self.table, self.seat, self.move_no = table, seat, move_no
        self.add_item(HandSelect(options))


class BoardView(discord.ui.View):
    """The public table message for one turn. It is replaced each time the turn moves on."""

    def __init__(self, table: "SevensTable", move_no: int):
        super().__init__(timeout=TURN_SECONDS)
        self.table, self.move_no = table, move_no

    async def on_timeout(self):
        await self.table.auto_move(self.move_no)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        """Refused clicks don't restart the turn timer, so other people can't keep a slow player's turn alive."""
        seat = self.table.seat_of(interaction.user.id)
        if seat is None:
            await deny(interaction, "You're not playing at this table.")
            return False
        if self.table.finished.is_set() or self.move_no != self.table.move_no or seat != self.table.game.turn:
            await deny(interaction, "It's not your turn.")
            return False
        return True

    # Only real emoji work on buttons. Discord refuses the whole message for other symbols, like the card back U+1F0A0.
    @discord.ui.button(label="Play a card", emoji="🃏", style=discord.ButtonStyle.primary)
    async def play(self, interaction: discord.Interaction, button: discord.ui.Button):
        seat = self.table.seat_of(interaction.user.id)
        options = self.table.game.playable_cards(seat)
        if not options:
            return await deny(interaction, "You have no playable card. Press Pass.")
        await interaction.response.send_message(
            embed=discord.Embed(description=hand_text(self.table.game, seat), color=discord.Color.dark_green()),
            view=HandView(self.table, seat, self.move_no, options), ephemeral=True)

    @discord.ui.button(label="Pass", style=discord.ButtonStyle.secondary)
    async def pass_turn(self, interaction: discord.Interaction, button: discord.ui.Button):
        seat = self.table.seat_of(interaction.user.id)
        if self.table.game.playable_cards(seat):
            return await deny(interaction, "You have a playable card, so you must play one.")
        await interaction.response.defer()
        error = await self.table.human_move(seat, self.move_no, None)
        if error:
            await interaction.followup.send(error, ephemeral=True)


class SevensTable:
    """One game. Holds the rules state, the public message and the turn timer."""

    def __init__(self, guild_id: int, players: list[discord.Member], message: discord.Message):
        self.g = guild_id
        self.players = players
        names = []
        for m in players:
            names.append(unique_name(m.display_name, names))
        names += [f"Bot {i + 1}" for i in range(seats_for(len(players)) - len(players))]
        self.game = SevensGame(names)
        self.seat_by_user = {m.id: i for i, m in enumerate(players)}
        self.log = [f"{names[self.game.turn]} was picked to start."]
        self.message = message
        self.move_no = 0
        self.view: BoardView | None = None
        self.lock = asyncio.Lock()
        self.finished = asyncio.Event()

    def seat_of(self, user_id: int) -> int | None:
        return self.seat_by_user.get(user_id)

    def _is_bot(self, seat: int) -> bool:
        return seat >= len(self.players)

    def embed(self) -> discord.Embed:
        g = self.game
        table_text = "\n".join(f"{symbol}  {row}" for symbol, row in g.table_rows())
        left = "  ".join(f"{n}: {len(h)}" for n, h in zip(g.names, g.hands))
        e = discord.Embed(title="🃏 Sevens", color=discord.Color.dark_green())
        e.add_field(name="Table", value=f"```\n{table_text}\n```", inline=False)
        e.add_field(name="Cards left", value=left, inline=False)
        e.add_field(name="Recent moves", value="\n".join(self.log[-4:]) or "—", inline=False)
        if g.winner is None:
            e.set_footer(text=f"Turn: {g.names[g.turn]}  ·  each turn has {TURN_SECONDS}s")
        return e

    async def start(self):
        async with self.lock:
            await self._advance()

    async def human_move(self, seat: int, move_no: int, card) -> str | None:
        """Play a card (a (suit, rank) tuple) or pass (card None) for a person. Returns an error for them, or None."""
        async with self.lock:
            g = self.game
            if self.finished.is_set() or move_no != self.move_no or seat != g.turn:
                return "It's not your turn any more."
            name = g.names[seat]
            if card is None:
                if g.playable_cards(seat):
                    return "You have a playable card, so you must play one."
                g.pass_turn()
                self.log.append(f"{name} passed.")
            else:
                if card not in g.hands[seat] or not g.is_playable(card):
                    return "That card can't be played."
                g.play(card)
                self.log.append(f"{name} played {card_name(card)}.")
            await self._advance()
            return None

    async def auto_move(self, move_no: int):
        """Called when a person runs out of time: play a good move for them, or pass."""
        async with self.lock:
            g = self.game
            if self.finished.is_set() or move_no != self.move_no:
                return
            name = g.names[g.turn]
            if g.playable_cards(g.turn):
                card = bot_choice(g)
                g.play(card)
                self.log.append(f"{name} ran out of time and played {card_name(card)}.")
            else:
                g.pass_turn()
                self.log.append(f"{name} ran out of time and passed.")
            await self._advance()

    async def _advance(self):
        """Lock must be held. Plays the bots' turns, then either ends the game or shows the next person's turn."""
        g = self.game
        while g.winner is None and self._is_bot(g.turn):
            name = g.names[g.turn]
            if g.playable_cards(g.turn):
                card = bot_choice(g)
                g.play(card)
                self.log.append(f"{name} played {card_name(card)}.")
            else:
                g.pass_turn()
                self.log.append(f"{name} passed.")
        if g.winner is not None:
            return await self._finish()
        self.move_no += 1
        if self.view is not None:
            self.view.stop()
        self.view = BoardView(self, self.move_no)
        await self._edit(embed=self.embed(), view=self.view)

    async def _finish(self):
        g = self.game
        self.finished.set()
        if self.view is not None:
            self.view.stop()
        table_text = "\n".join(f"{symbol}  {row}" for symbol, row in g.table_rows())
        e = discord.Embed(title=f"🏆 {g.names[g.winner]} wins!", color=discord.Color.gold())
        e.add_field(name="Table", value=f"```\n{table_text}\n```", inline=False)
        e.add_field(name="Final ranking", value="\n".join(
            f"{place}. {name} ({left} card{'' if left == 1 else 's'} left)" for place, name, left in g.ranking()),
            inline=False)
        e.add_field(name="Recent moves", value="\n".join(self.log[-4:]) or "—", inline=False)
        await self._edit(embed=e, view=None)

    async def _edit(self, embed: discord.Embed, view: discord.ui.View | None):
        """Show the table. If it was deleted, post it again. If Discord refuses it, end the game and say so, rather than
        leaving a game nobody can see that also blocks the channel."""
        try:
            try:
                await self.message.edit(embed=embed, view=view)
            except discord.NotFound:
                extra = {"view": view} if view is not None else {}
                self.message = await self.message.channel.send(embed=embed, **extra)
        except discord.HTTPException:
            logging.exception("Sevens: could not show the table, ending the game")
            self.finished.set()
            if self.view is not None:
                self.view.stop()
            try:
                await self.message.channel.send(embed=plain_embed("❌ The Sevens table couldn't be shown, so the game ended."))
            except discord.HTTPException:
                pass


class Sevens(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.active: set[int] = set()     # channels with a table open

    @commands.hybrid_command(description="Play Sevens with up to 4 people. Empty seats are filled with bots")
    @commands.guild_only()
    @game_cooldown()
    async def sevens(self, ctx: commands.Context):
        if ctx.channel.id in self.active:
            ctx.bot.cooldowns.reset(ctx)
            return await ctx.send("A Sevens game is already running in this channel.")
        self.active.add(ctx.channel.id)
        try:
            await self.run(ctx)
        finally:
            self.active.discard(ctx.channel.id)

    async def run(self, ctx: commands.Context):
        lobby = SevensLobby(ctx.author, ctx.guild.id)
        track(ctx.guild.id, ctx.author.id, lobby)
        lobby.message = message = await ctx.send(embed=lobby.embed(), view=lobby)
        try:
            await lobby.wait()
        finally:
            for m in lobby.players:
                untrack(ctx.guild.id, m.id, lobby)
        # A slash command's own message can only be edited for 15 minutes, so edit it as a normal channel message
        table = SevensTable(ctx.guild.id, list(lobby.players), ctx.channel.get_partial_message(message.id))
        await table.start()
        await table.finished.wait()


async def setup(bot):
    await bot.add_cog(Sevens(bot))
