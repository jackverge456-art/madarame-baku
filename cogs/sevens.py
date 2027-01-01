import asyncio
import logging

import discord
from discord import app_commands
from discord.ext import commands

import banmatch
from activegames import track, untrack
from config import fmt
from gamefmt import plain_embed
from lobby import deny
from sevens_logic import DIFFICULTIES, SUITS, SevensGame, bot_choice, card_name, choose, pot_size, seats_for
from utils import NO_FUNDS, BetConverter, game_cooldown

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

    def __init__(self, host: discord.Member, guild_id: int, db=None, bet: int | None = None, difficulty: str = "normal"):
        super().__init__(timeout=LOBBY_SECONDS)
        self.host, self.g, self.db, self.bet, self.difficulty = host, guild_id, db, bet, difficulty
        self.cancelled = False
        self.show_difficulty()
        self.players: list[discord.Member] = [host]
        self.message: discord.Message | None = None

    def embed(self) -> discord.Embed:
        lines = [f"{i + 1}. {m.display_name}" for i, m in enumerate(self.players)]
        seats = seats_for(len(self.players))
        e = discord.Embed(title="🃏 Sevens", description="\n".join(lines), color=discord.Color.dark_green())
        e.add_field(name="Seats", value=f"{seats} at the table. Empty seats become bots.", inline=False)
        if seats > len(self.players):
            e.add_field(name="Bots", value=f"**{self.difficulty.title()}**: {DIFFICULTIES[self.difficulty]}.", inline=False)
        if self.bet:
            pot = pot_size(self.bet, len(self.players), self.difficulty)
            e.add_field(name="Bet", value=fmt(self.bet, self.g))
            e.add_field(name="Winner gets", value=fmt(pot, self.g))
        e.set_footer(text=f"Starts in {LOBBY_SECONDS}s, or when the host presses Start")
        return e

    def show_difficulty(self):
        for option in self.pick_difficulty.options:
            option.default = option.value == self.difficulty

    async def abort(self, reason: str = "Game aborted.", quitter: int | None = None) -> bool:
        """quit/forcequit while waiting: the host cancels the table, anyone else just leaves it. No bet is taken yet."""
        if self.is_finished():
            return False
        if quitter == self.host.id:
            self.cancelled = True
            self.stop()
            return True
        member = next((m for m in self.players if m.id == quitter), None)
        if member is None:
            return False
        self.players.remove(member)
        untrack(self.g, member.id, self)
        if self.message:
            try:
                await self.message.edit(embed=self.embed(), view=self)
            except discord.HTTPException:
                pass
        return True

    @discord.ui.select(placeholder="Bot difficulty", options=[
        discord.SelectOption(label=f"{name.title()} bots", value=name, description=text) for name, text in DIFFICULTIES.items()])
    async def pick_difficulty(self, interaction: discord.Interaction, select: discord.ui.Select):
        if interaction.user.id != self.host.id:
            return await deny(interaction, "Only the host can pick the difficulty.")
        self.difficulty = select.values[0]
        self.show_difficulty()
        await interaction.response.edit_message(embed=self.embed(), view=self)

    @discord.ui.button(label="Join", emoji="🃏", style=discord.ButtonStyle.success)
    async def join(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.db is not None and (blocked := await banmatch.join_reason(self.db, self.g, interaction.user.id, host=self.host.id)):
            return await deny(interaction, blocked)
        if self.bet and await self.db.balance(self.g, interaction.user.id) < self.bet:
            return await deny(interaction, f"You need {fmt(self.bet, self.g)} in cash to join.")
        if self.is_finished():
            return await deny(interaction, "This game has already started.")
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
        view.stop()
        # the hand went out as an embed, so the embed is what has to be replaced
        await interaction.edit_original_response(
            embed=plain_embed(error or f"You played {card_name((suit, rank))}.", ephemeral=bool(error)), view=None)


class HandView(discord.ui.View):
    """Private to one player: only their own cards are listed here."""

    def __init__(self, table: "SevensTable", seat: int, move_no: int, options):
        super().__init__(timeout=TURN_SECONDS)
        self.table, self.seat, self.move_no = table, seat, move_no
        self.add_item(HandSelect(options))

    async def on_timeout(self):
        self.stop()     # tells the ledger this menu is done, so the round can go into the bet history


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

    def __init__(self, guild_id: int, players: list[discord.Member], message: discord.Message,
                 difficulty: str = "normal", bet: int | None = None):
        self.g, self.difficulty, self.bet = guild_id, difficulty, bet
        self.pot = pot_size(bet, len(players), difficulty) if bet else 0
        self.quitters: set[int] = set()     # seats of people who quit; a bot plays them
        self.failed = False                 # the table couldn't be shown, so nobody lost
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
        seat = self.seat_by_user.get(user_id)
        return None if seat in self.quitters else seat

    def _is_bot(self, seat: int) -> bool:
        return seat >= len(self.players) or seat in self.quitters

    def people(self) -> set[int]:
        """The seats real players still hold."""
        return {i for i in range(len(self.players)) if i not in self.quitters}

    def winner(self) -> discord.Member | None:
        """The person who won, or None if a bot did (or the game didn't get to the end)."""
        seat = self.game.winner
        return None if seat is None or self._is_bot(seat) else self.players[seat]

    async def abort(self, reason: str = "Game aborted.", quitter: int | None = None) -> bool:
        """quit/forcequit: a bot takes the seat and the bet stays in the pot. The game ends if nobody is left."""
        async with self.lock:
            seat = self.seat_of(quitter)
            if seat is None or self.finished.is_set():
                return False
            self.quitters.add(seat)
            untrack(self.g, quitter, self)
            self.log.append(f"{self.game.names[seat]} quit. A bot plays on.")
            if not self.people():
                self.finished.set()
                if self.view is not None:
                    self.view.stop()
                await self._edit(embed=discord.Embed(title="🃏 Sevens", description="Everyone quit, so the game is over."
                                                     + (" The bets are lost." if self.bet else ""),
                                                     color=discord.Color.dark_grey()), view=None)
            elif self.game.turn == seat:
                await self._advance()
            else:
                await self._edit(embed=self.embed(), view=self.view)
            return True

    async def resend(self) -> bool:
        """Post the table again as a new message with working buttons."""
        async with self.lock:
            if self.finished.is_set() or self.view is None:
                return False
            old = self.message
            self.message = await old.channel.send(embed=self.embed(), view=self.view)
            try:
                await old.delete()
            except discord.HTTPException:
                pass
            return True

    def embed(self) -> discord.Embed:
        g = self.game
        table_text = "\n".join(f"{symbol}  {row}" for symbol, row in g.table_rows())
        left = "  ".join(f"{n}: {len(h)}" for n, h in zip(g.names, g.hands))
        e = discord.Embed(title="🃏 Sevens", color=discord.Color.dark_green())
        e.add_field(name="Table", value=f"```\n{table_text}\n```", inline=False)
        e.add_field(name="Cards left", value=left, inline=False)
        e.add_field(name="Recent moves", value="\n".join(self.log[-4:]) or "—", inline=False)
        if self.bet:
            e.add_field(name="Winner gets", value=fmt(self.pot, self.g), inline=False)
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
                card = choose(g, self.difficulty, self.people())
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
        if self.bet:
            winner = self.winner()
            e.description = (f"**{winner.display_name}** takes the pot of **{fmt(self.pot, self.g)}**." if winner else
                             f"A bot won, so the bets of {fmt(self.bet, self.g)} are lost.")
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
            self.failed = self.game.winner is None      # a finished game still pays out
            self.finished.set()
            if self.view is not None:
                self.view.stop()
            try:
                await self.message.channel.send(embed=plain_embed(
                    "❌ The Sevens table couldn't be shown, so the game ended."
                    + (" The bets are returned." if self.bet and self.failed else "")))
            except discord.HTTPException:
                pass


class Sevens(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.active: set[int] = set()     # channels with a table open

    @commands.hybrid_command(description="Play Sevens with up to 4 people. Empty seats are filled with bots")
    @commands.guild_only()
    @app_commands.describe(bet="What everyone puts in. Leave it out to play for free", difficulty="How well the bots play")
    @app_commands.choices(difficulty=[app_commands.Choice(name=d.title(), value=d) for d in DIFFICULTIES])
    @game_cooldown()
    async def sevens(self, ctx: commands.Context, bet: str | None = None, difficulty: str | None = None):
        words = [w.lower() for w in (bet, difficulty) if w]     # either order, and either can be left out
        level = next((w for w in words if w in DIFFICULTIES), None)
        if level is not None:
            words.remove(level)
        if len(words) > 1:
            raise commands.BadArgument("The difficulty is `easy`, `normal` or `hard`.")
        stake = await BetConverter().convert(ctx, words[0]) if words else None
        if stake and await self.bot.db.balance(ctx.guild.id, ctx.author.id) < stake:
            ctx.bot.cooldowns.reset(ctx)
            return await ctx.send(NO_FUNDS)
        if ctx.channel.id in self.active:
            ctx.bot.cooldowns.reset(ctx)
            return await ctx.send("A Sevens game is already running in this channel.")
        self.active.add(ctx.channel.id)
        try:
            await self.run(ctx, stake, level or "normal")
        finally:
            self.active.discard(ctx.channel.id)

    async def run(self, ctx: commands.Context, bet: int | None = None, difficulty: str = "normal"):
        g, db = ctx.guild.id, self.bot.db if bet else None
        lobby = SevensLobby(ctx.author, g, db, bet, difficulty)
        track(g, ctx.author.id, lobby)
        try:
            lobby.message = await ctx.send(embed=lobby.embed(), view=lobby)
            await lobby.wait()
        finally:
            lobby.stop()
            for m in lobby.players:
                untrack(g, m.id, lobby)
        # A slash command's own message can only be edited for 15 minutes, so edit it as a normal channel message
        message = ctx.channel.get_partial_message(lobby.message.id)
        if lobby.cancelled:
            return await self.close(ctx, message, "The host cancelled the game. No bets were taken.")
        players = list(lobby.players)
        if bet:
            paid = [m for m in players if await db.remove(g, m.id, bet)]
            left_out = [m.display_name for m in players if m not in paid]
            if not paid:
                return await self.close(ctx, message, "Nobody could pay the bet, so the game didn't start.")
            if left_out:
                await ctx.send(f"{', '.join(left_out)} couldn't pay the bet and was left out.",
                               allowed_mentions=discord.AllowedMentions.none())
            players = paid
        # The bets are taken and paid here, in the command itself, so they count as one round in the bet history
        table = None
        try:
            table = SevensTable(g, players, message, lobby.difficulty, bet)
            for m in players:
                track(g, m.id, table)
            await table.start()
            await table.finished.wait()
        except Exception:
            if bet:
                for m in players:
                    await db.add(g, m.id, bet)
            raise
        finally:
            for m in players:
                untrack(g, m.id, table)
        if not bet:
            return
        if table.failed:
            for seat in table.people():
                await db.add(g, players[seat].id, bet)
        elif (winner := table.winner()) is not None:
            await db.add(g, winner.id, table.pot)

    async def close(self, ctx: commands.Context, message, text: str):
        """End a table that never started."""
        ctx.bot.cooldowns.reset(ctx)
        try:
            await message.edit(embed=discord.Embed(title="🃏 Sevens", description=text, color=discord.Color.dark_grey()), view=None)
        except discord.HTTPException:
            pass


async def setup(bot):
    await bot.add_cog(Sevens(bot))
