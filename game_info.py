"""Rules and payouts for every game, shown by the info command. Numbers come from the game code so they stay in sync.
x = what you get back per coin bet (your bet included), so 2x doubles it."""
from collections import Counter

import config

from casino_logic import (CRASH_CAP, GUESS_MAX, GUESS_MAX_WIDTH, KENO_DRAWN, KENO_MAX_PICKS, KENO_POOL, KENO_TABLES, PAIR_PLUS_RETURN,
                          PLINKO_ROWS, PLINKO_TABLES, POKER_HANDS, SCRATCH_PRIZES, SICBO_TOTALS, TCP_NAMES, WHEEL,
                          mines_multiplier, poker_dice_multiplier, red_dog_odds)
from sevens_logic import DIFFICULTIES, pot_size
from duel_logic import HELP as DUEL_HELP, MAX_ENERGY, MAX_ROUNDS, START_HEALS, START_HP

E = config.HOUSE_EDGE
SAME, CHAMBERS = 13, 6


def _x(n: float) -> str:
    return f"{n:g}x"


def _rr() -> str:
    lines = []
    for k in range(1, CHAMBERS):
        parts, chance = [], 1.0
        for n in range(1, CHAMBERS - k + 1):
            chance *= (CHAMBERS - k - (n - 1)) / (CHAMBERS - (n - 1))
            parts.append(f"{E / chance:.2f}x")
        lines.append(f"{k} bullet{'s' if k > 1 else ''}: " + ", ".join(parts))
    return "\n".join(lines)


def _wheel() -> str:
    counts = Counter(WHEEL)
    return ", ".join(f"{_x(m)} ×{counts[m]}" for m in sorted(counts)) + f" ({len(WHEEL)} slices)"


def _keno() -> str:
    return "\n".join(f"{n} pick{'s' if n > 1 else ''}: " + ", ".join(f"{h} hit{'s' if h > 1 else ''} {_x(m)}"
                                                                for h, m in sorted(t.items(), reverse=True))
                     for n, t in KENO_TABLES.items())


def _sicbo_totals() -> str:
    by_pay: dict[int, list[int]] = {}
    for total, pay in SICBO_TOTALS.items():
        by_pay.setdefault(pay + 1, []).append(total)
    return "; ".join(f"{'/'.join(map(str, sorted(t)))} = {_x(p)}" for p, t in sorted(by_pay.items(), reverse=True))


def _hours(seconds: int) -> str:
    h = seconds / 3600
    return f"{h:g} hour{'s' if h != 1 else ''}"


_PET_PAY_LOW = f"{min(config.PET_PAY_BOOST.values()):.0%}"
_PET_PAY_HIGH = f"{max(config.PET_PAY_BOOST.values()):.0%}"

def _rarity_total(only=None) -> int:
    return sum(w for r, (w, _) in config.RARITIES.items() if only is None or r in only)


# key = the command's full name. fields: title, usage, about, payouts (optional)
GAMES = {
    "coinflip": dict(
        title="🪙 Coin flip", usage="coinflip <bet> <heads|tails>",
        about="Pick a side and flip. It's a 50/50 call.",
        payouts="Right call: a win. Wrong call: you lose your bet."),
    "slot machine": dict(
        title="🎰 Slot machine", usage="slot machine <bet>   (shortcut: slots)",
        about="Three reels spin once.",
        payouts="Three 7s pay the most. Any other three of a kind pays well. Two of a kind pays a little. No match: you lose your bet."),
    "blackjack": dict(
        title="🃏 Blackjack", usage="blackjack <bet>   (alias: bj)",
        about="Get closer to 21 than the dealer without going over. Aces count 1 or 11, face cards 10. The dealer draws "
              "until 17 and checks for blackjack before you start.\n"
              "**Hit** draws a card. **Stand** stops.\n"
              "**Double down** (first two cards of a hand): doubles that hand's bet, you get one card and stand.\n"
              "**Split** (two cards of the same value): matches your bet and plays them as two hands. Split aces get one card each.\n"
              "**Surrender** (very first move only): give up and get half your bet back.",
        payouts="Win: a normal win. Blackjack: a bigger win. Push (same total): your bet back.\nDoubled and split hands pay on their own bet.\nDealer blackjack: you lose, unless you have one too (push).\nBust or dealer wins: you lose that hand's bet."),
    "higher lower": dict(
        title="🔼 Higher or lower", usage="higher lower <bet>   (shortcut: hl)",
        about="A card from Ace (low) to King (high) is shown. Guess if the next card is higher or lower; ties lose. "
              "Every correct guess grows your pot and you can cash out any time. A wrong guess loses the lot.",
        payouts="Safer guesses pay less, riskier ones pay more. Same card: the biggest payout.\nCash out any time."),
    "russian roulette": dict(
        title="🔫 Russian roulette", usage="russian roulette <bet> [bullets 1-5]   (shortcut: rr)",
        about=f"{CHAMBERS} chambers hold 1 to 5 bullets (1 by default). Each pull that survives raises your cash out value. "
              f"Cash out after any pull, or keep going. A bullet means you lose your bet. Pulling every safe chamber "
              f"pays out automatically. More bullets means a bigger payout per pull and a bigger risk.",
        payouts="Each survived pull raises the cash out value. More bullets means bigger payouts per pull and more risk."),
    "roulette": dict(
        title="🎡 Roulette", usage="roulette <bet> <bet on> [number]",
        about="A single zero wheel, 0 to 36. Zero is green and loses on everything except green and its own number. "
              "Bet on red, black, even, odd, low (1-18), high (19-36), a range (1-12, 12-24 or 24-36), "
              "a column (a third of the numbers, see below), green (0), or number (give a number 0-36).",
        payouts="Most bets pay about even. Columns and ranges pay a bit more. Green and single numbers pay the most."),
    "dice over under": dict(
        title="🎲 Dice over/under", usage="dice over under <bet> <over|under> <target 2-12>   (shortcut: ou)",
        about="Two dice are rolled. Bet the total lands over or under your target. Landing exactly on the target loses. "
              "Bets that would pay too little are refused.",
        payouts="Tighter targets pay more. Landing exactly on the target loses."),
    "poker dice": dict(
        title="🎲 Poker dice", usage="poker dice <bet> <hand>",
        about="Five dice are rolled. Bet on the exact poker hand you will get: " + ", ".join(POKER_HANDS) + ". "
              "Only that exact hand wins, so rarer hands pay more. In a lobby everyone rolls, and the best hand takes "
              "the pot (ties split it), so the hand you pick doesn't matter there.",
        payouts="Rarer hands pay more. Only the exact hand wins. In a lobby the best hand wins the pot."),
    "sic bo": dict(
        title="🎲 Sic bo", usage="sic bo <bet> <big|small|total|single|double|triple|any-triple> [number]",
        about="Three dice are rolled. Big is a total of 11-17 and small is 4-10 (both lose to any triple). Total bets "
              "on the exact total. Single, double and triple bet on a die number (1-6).",
        payouts="Big and small pay about even. Single numbers pay more the more dice show them. Totals, doubles and triples pay the most."),
    "three card poker": dict(
        title="🃏 Three card poker", usage="three card poker <bet> <dealer|pair-plus>   (shortcut: tcp)",
        about="**Dealer mode (ante and play):** your bet is the ante. You see your three cards, then press Play (match your ante) "
              "or Fold (lose the ante). The dealer needs Queen high or better to qualify.\n"
              "**Pair-plus mode:** paid on your hand alone, no decision to make.\n"
              "Hands from best: straight flush, three of a kind, straight, flush, pair, high card.",
        payouts="Dealer mode:\nDealer doesn't qualify: your ante pays, play pushes.\nYou beat the dealer: ante and play both pay.\nTie: both push. Dealer wins: you lose both bets.\nAnte bonus (paid whenever you play, even if you lose): better hands pay more.\nPair-plus: better hands pay more. High card loses."),
    "baccarat": dict(
        title="🃏 Baccarat", usage="baccarat <bet> <player|banker|tie>   (alias: bac)",
        about="Player and banker each get cards by the standard punto banco rules, closest to 9 wins. Bet on who wins.",
        payouts="Player and banker pay about even, and the banker has a small commission. Tie pays a lot. Player and banker bets push (bet back) on a tie."),
    "keno": dict(
        title="🔢 Keno", usage="keno <bet> <numbers>   or   keno <bet> random <how many>   (alias: kn)",
        about=f"Pick 1-{KENO_MAX_PICKS} numbers from 1-{KENO_POOL}. {KENO_DRAWN} numbers are drawn and you are paid by "
              f"how many of yours were drawn.",
        payouts="More of your picks drawn pays more. Matching all your picks pays the most."),
    "limbo": dict(
        title="🚀 Limbo", usage="limbo <bet> <target 1.01-1000>",
        about="Choose a target multiplier. A random result is rolled and you win if it reaches your target. "
              "The higher the target, the less likely a win.",
        payouts="Higher targets pay more but hit less often."),
    "wheel of fortune": dict(
        title="🎡 Wheel of fortune", usage="wheel of fortune <bet>",
        about="Spin the wheel. You get back the multiplier it lands on, and you see the slices around it.",
        payouts="Slices pay from small to large. You see the slices around your result."),
    "plinko": dict(
        title="⚪ Plinko", usage="plinko <bet> [low|medium|high]",
        about=f"A ball drops through {PLINKO_ROWS} rows of pegs into a multiplier slot. The middle slots are the most "
              f"likely. Higher risk means bigger edges and a worse middle.",
        payouts="Middle slots pay least and edge slots pay most. Higher risk is more extreme."),
    "guess number": dict(
        title="🔮 Guess the number", usage="guess number <bet> <number or range>",
        about=f"A secret number from 1-{GUESS_MAX} is picked. Guess one number (like 42) or a range of up to "
              f"{GUESS_MAX_WIDTH} numbers (like 40-60). The smaller your guess, the more it pays.",
        payouts="Smaller guesses pay more."),
    "high low dice": dict(
        title="🎲 High-low dice", usage="high low dice <bet>   (shortcut: hld)",
        about="One die is rolled and shown. Guess if the next roll is higher or lower. Ties lose.",
        payouts="Safer guesses pay less, riskier ones pay more."),
    "mines": dict(
        title="💣 Mines", usage="mines <bet> [mines 1-10]",
        about="A board of 20 tiles hides mines (3 by default, up to 10). Reveal safe tiles to raise your multiplier and "
              "cash out any time. Hitting a mine loses your bet.",
        payouts="Each safe tile raises the return. More mines means faster growth. Hitting a mine loses your bet."),
    "crash": dict(
        title="📈 Crash", usage="crash <bet> [auto cashout 1.01-100]",
        about="A multiplier climbs. Press Cash out before it crashes. Set an auto cash out and it cashes out for you "
              "when the multiplier gets there. If it crashes first you lose your bet.",
        payouts="The multiplier climbs until it crashes, and each step up is less likely to survive. There is a maximum."),
    "scratch": dict(
        title="🎟️ Scratch card", usage="scratch <bet>",
        about="Nine hidden cells. Scratch them and match three of the same symbol to win. Only the winning symbol can "
              "appear three times.",
        payouts="Some symbols pay more and are rarer."),
    "war": dict(
        title="⚔️ Casino war", usage="war <bet>",
        about="You and the dealer each draw a card and the higher card wins. On a tie you can go to war or surrender. "
              "In a lobby everyone draws a card and the highest takes the pot (ties split it).",
        payouts="Win: a win. Go to war on a tie to keep your bet in play. Surrender on a tie: part of your bet back."),
    "red dog": dict(
        title="🐕 Red dog", usage="red dog <bet>   (shortcut: rd)",
        about="Two cards are dealt. Bet that a third card lands between them. The wider the spread, the lower the "
              "payout. With a wide spread you can raise (double your bet) before the third card.",
        payouts="Wider spreads pay more. Consecutive cards push (bet back). Pair: the third card decides. Three of a kind pays the most, anything else pushes."),
    "duel": dict(
        title="⚔️ Duel", usage="duel <member> <bet>",
        about=f"Challenge a member to a turn based fight. You both bet the same amount and the winner takes the pot. "
              f"Both players pick a move each round. {START_HP} HP, {MAX_ENERGY} max energy, {START_HEALS} heals, "
              f"{MAX_ROUNDS} rounds. Your best owned weapon adds damage and your best armour reduces damage "
              f"(buy them in the shop). Gear wears out: a weapon each time you strike or heavy strike, armour each time you are "
              f"struck. You are warned once when an item is badly worn, after that it can break at any time, even mid fight. "
              f"If it breaks you switch to your next best item. Picks stay hidden until you've both picked, and a round "
              f"times out after 30s (a random move is played for whoever is too slow).\n\n{DUEL_HELP}",
        payouts="The winner takes the pot. A tie or a timeout returns both bets."),
    "rock paper scissors": dict(
        title="✊ Rock paper scissors", usage="rock paper scissors <member> <bet>   (shortcut: rps)",
        about="Challenge a member. You both lock in rock, paper or scissors. Your pick stays hidden until you've both locked in. "
              "After 30s a random pick is made for whoever is too slow.",
        payouts="The winner takes the pot. A tie or a timeout returns both bets."),
    "race": dict(
        title="🏁 Pet race", usage="race",
        about=f"Join the lobby with your favourite pet, or your best if you have no favourite (up to 6 players, wild pets fill the open lanes), then everyone bets "
              f"on the winner. The race starts after {config.RACE_LOBBY_SECONDS}s or when the host presses Start, "
              f"and betting stays open for {config.RACE_BET_SECONDS}s. "
              f"Rarer pets and higher levels are faster. You race with your strongest "
                f"pet (rarity and level). Open lanes get wild pets at their max level. Every "
                f"racing pet earns XP, double for the winner.",
        payouts="Each lane has a chance to win, shown on the bet screen. Rarer and higher level pets have better chances. If your pet wins you also earn a bonus."),
    "pet duel": dict(
        title="🐾 Pet duel", usage="pet duel <member> <bet>",
        about="Your favourite pet (or your strongest, by rarity and level, if you have no favourite) fights theirs, with the same moves as a duel. Stats come from the "
              "pet's rarity and level plus any pet gear from the shop. Both pets earn XP, double for the winner.\n"
              f"Stats at level {config.PET_MAX_LEVEL} (a lower level pet is weaker, and each "
              f"level adds a bit more):\n" + "\n".join(
                  f"{r}: {hp} HP, +{atk} attack" for r, (hp, atk) in config.PET_DUEL_STATS.items())
              + f"\n\nPicks stay hidden until you've both picked, and a round times out after 30s (a random move is played for whoever is too slow).\n\n{DUEL_HELP}",
        payouts="The winner takes the pot. A tie or a timeout returns both bets."),
    # ----- economy and pet commands (not games, but explained the same way) -----
    "work": dict(
        title="💼 Work", usage="work",
        about="Work a quick job for coins. Your pets also roll for a cash bonus each time you work.",
        payouts=f"A random amount based on the base rate. Cooldown: {_hours(config.WORK_COOLDOWN)}. Check this server's base rate with `rate`."),
    "daily": dict(
        title="🎁 Daily", usage="daily",
        about="Claim your daily coins once a day. Your pets also roll for a cash bonus.",
        payouts=f"A set amount based on the base rate. Cooldown: {_hours(config.DAILY_COOLDOWN)}."),
    "exploration": dict(
        title="🧭 Exploration", usage="exploration",
        about=f"Explore the area for coins, with the same pay and cooldown as work. Each exploration has a "
              f"chance to run into a wild pet. You must fight it and win to catch it: "
              f"you fight with your own weapon and armour, and the wild pet is tougher "
              f"than a pet of the same rarity at its max level. If you tame it, it starts at a random "
              f"level from 1 to {config.WILD_PET_MAX_LEVEL}. If you lose or draw, it gets away. You pick a move each round like a "
              f"duel (60s per round, or it gets away). If your pets are full, it wanders off before the fight. "
              f"Rarer pets are less likely to show up. A Mythic Lure makes Epic and Legendary pets more likely, "
              f"and it wears out with each exploration.",
        payouts=f"Pay: the same as work, plus a pet bonus: your best pet adds {_PET_PAY_LOW} to {_PET_PAY_HIGH} to the pay, by its rarity. "
                f"Cooldown: {_hours(config.WORK_COOLDOWN)}.\nWild pet odds: rarer pets show up less often."),
    "adventure": dict(
        title="🗺️ Adventure", usage="adventure",
        about="Go on an adventure for coins. You don't need a pet. It pays more than work but takes longer.",
        payouts=f"More than work, with a longer cooldown: {_hours(config.ADVENTURE_COOLDOWN)}. Your best pet adds "
                f"{_PET_PAY_LOW} to {_PET_PAY_HIGH} to the pay, by its rarity."),
    "slut": dict(
        title="💸 Slut", usage="slut",
        about="A quick hustle. Safer than crime, but it pays less on average.",
        payouts=f"A chance to earn a good amount, otherwise a fine. Cooldown: {_hours(config.SLUT_COOLDOWN)}."),
    "crime": dict(
        title="🦹 Crime", usage="crime",
        about="Commit a crime for big money, but you might get caught.",
        payouts=f"A chance to earn a lot, otherwise a fine. Anything you can't cover from cash and bank goes on your debt, repaid from future earnings. Cooldown: {_hours(config.CRIME_COOLDOWN)}."),
    "rob": dict(
        title="🕵️ Rob", usage="rob <member>",
        about=f"Try to steal coins from another member. They need at least {config.ROB_MIN_VICTIM} cash.",
        payouts=f"Success: you take part of their cash. A failed attempt has no penalty. Members with the rob immunity role can't be robbed. Cooldown: {_hours(config.ROB_COOLDOWN)}."),
    "pets": dict(
        title="🐾 Pets", usage="pets [member]",
        about="Shows the pets you own (or someone else's) grouped by rarity, with each pet's level. Each pet you own can "
              f"pay a cash bonus on work, daily, exploration, crime and slut. Each different pet rolls once, and bonuses from "
              f"different pets all stack. You can hold {config.PET_LIMIT} pets at once (duplicates count). "
              "A Pet Pouch from the shop adds 2 slots.",
        payouts="Each pet you own can pay a bonus on work, daily, exploration, crime and slut. Rarer pets pay more."),
    "petdex": dict(
        title="📖 Petdex", usage="petdex",
        about="Lists every pet that can be found, grouped by rarity, and shows which ones you have. Pets are found "
              "while exploring, and wild pets sometimes wander into busy chat."),
    "pet xp": dict(
        title="⭐ Pet levels", usage="pet xp",
        about=f"Pets level up from 1 to {config.PET_MAX_LEVEL} (Legendary pets to {config.pet_max_level('Legendary')}, Exotic to {config.pet_max_level('Exotic')}). "
              f"Each level makes a pet stronger in pet duels and "
              f"races, so a low level pet is much weaker. A pet earns XP when it takes part in a "
              f"pet duel or a race (double for a win), at most once per cooldown. Admins change the XP rates and "
              f"requirements with `pet xpset`.",
        payouts="Each pet earns XP at a set rate. Admins can change it with `pet xpset`. `pet xp` shows this server's values."),
    "all": dict(
        title="⭐ All", usage="all",
        about="Runs every income command at once (dig, fish, hunt, slut, work, crime, daily, collect, adventure, exploration) "
              "and shows each result and what it gained in one message. Each command's own cooldown still applies. "
              "Only members with a role admins set for all can use it. Rob is left out, since it needs a target.",
        payouts="Each command pays what it would on its own."),
    "allroles": dict(
        title="⭐ All roles", usage="allroles add|remove @role, or allroles list",
        about="Admin: choose which roles can use all. Nobody can use all until a role is added.",
        payouts="None."),
    "transmute": dict(
        title="🔁 Transmute", usage="transmute <your pet> to <new pet>",
        about="Turn a pet into another pet of the same rarity. It costs 10% of your pet's merchant price, and the new pet "
              "starts at level 1 (levels don't carry over). Exotic pets can't be transmuted.",
        payouts="Cost: 10% of the pet's merchant price, taken from your cash."),
    "pet merchant": dict(
        title="🐾 Pet merchant", usage="pet merchant",
        about=f"A traveling merchant offers {config.MERCHANT_OFFERS} random Rare, Epic or Legendary pets. Each pet "
              f"can be bought once. He comes back after {_hours(config.MERCHANT_COOLDOWN)}.",
        payouts="Prices go up with rarity. Offers change over time."),
    "quit": dict(
        title="🚪 Quit", usage="quit",
        about="Leave the game you're in. The game is aborted and your bet is lost. In a duel or rock paper scissors the "
              "other player wins the pot, and in a wild pet fight the pet gets away. In a lobby the host cancels the game "
              "and anyone else leaves it (nothing is lost, no bet was taken yet)."),
    "forcequit": dict(
        title="🚪 Force quit", usage="forcequit <member>",
        about="Staff only (Administrator). Forces a member out of the game they are in, exactly as if they used quit: "
              "their bet is lost, and in a duel the other player wins the pot."),
}

GAMES.update({
    "inviteboard": dict(
        title="📨 Invite leaderboard", usage="inviteboard",
        about="The members who have brought in the most people, most first.",
        payouts="Invites pay the reward set by admins for each new member who joins through your link. Rejoins don't pay again."),
    "invitereward": dict(
        title="🎁 Invite reward", usage="invitereward [amount]",
        about="Admins only. Sets how many coins the inviter gets for each new member. With no amount, shows the current reward. 0 turns it off.",
        payouts="Paid to the inviter when the member joins. Taken back if they leave. A member only ever counts once, so a rejoin through someone else pays nobody."),
    "invitelog": dict(
        title="📜 Invite log", usage="invitelog [count]",
        about="Admins only. The latest members who joined through an invite, and who invited them. Up to 25 entries."),
    "undo": dict(
        title="↩️ Undo", usage="undo",
        about="Admins only. Reverses your most recent add money, remove money or remove. Only your own changes, one at a time."),
    "announce": dict(
        title="📣 Announcements", usage="announce add <#channel> <minutes> <message>  ·  announce list  ·  announce remove <id>",
        about="Admins only. Post a message in a channel on a timer, every 5 minutes to a week. Up to 10 per server."),
})

GAMES.update({
    "bounties": dict(
        title="📋 Bounties", usage="bounties",
        about="Today's three bounties and your progress. Finish one for its reward, all three for a bonus. The same bounties for everyone, reset at midnight UTC."),
    "bountyboard": dict(
        title="📋 Bounty board", usage="bountyboard [#channel] [disable]",
        about="Admins only. Posts the daily bounty board in a channel, and shows each bounty as it's finished."),
})

GAMES.update({
    "gift": dict(
        title="🎁 Gift", usage="gift <member> <amount> [message]",
        about="Wrap coins for another member with a short note. The coins leave your cash now; they open it with opengift."),
    "gifts": dict(title="🎁 Gifts", usage="gifts", about="See the gifts waiting for you."),
    "opengift": dict(title="🎁 Open gift", usage="opengift [id]",
                     about="Open one gift by its number, or all of them if you leave the number out."),
    "halloffame": dict(title="🏆 Hall of fame", usage="halloffame",
                       about="The top members of each of the last six months. Recorded at the start of each month."),
    "servergoals": dict(title="🎯 Server goal", usage="servergoals",
                        about="How close the server is to this week's goal of income commands. Reaching it pays everyone who played that week."),
    "servergoal": dict(title="🎯 Server goal (admin)", usage="servergoal [target]",
                       about="Admins only. Sets the weekly goal of income commands used across the server. 0 turns it off."),
})

GAMES.update({
    "event": dict(
        title="🎉 Event (admin)", usage="event [doublepay <hours> | stop]",
        about="Admins only. Runs a mini-event for a few hours. doublepay makes work and daily pay twice. `event` on its own shows what's running."),
})

GAMES.update({
    "history": dict(
        title="🎲 Game history", usage="history [member]",
        about="Your last 25 games, five per page: what you bet, what you got back, and when. Use the buttons to page through."),
})

GAMES.update({
    "diceduel": dict(
        title="🎲 Dice duel", usage="diceduel <member> <bet>",
        about="Challenge a member. Once they accept, you both roll 2d6 and the higher total wins the pot. A tie returns both bets."),
    "carduel": dict(
        title="🃏 Card duel", usage="carduel <member> <bet>",
        about="Challenge a member. Once they accept, you both draw a card and the higher rank wins the pot. Ace is high. "
              "Same rank returns both bets."),
    "oddeven": dict(
        title="🔢 Odd or even", usage="oddeven <member> <bet>",
        about="Challenge a member. Once they accept, you each secretly pick odd or even. Then 2d6 is rolled, and whoever's "
              "pick matches the total wins the pot. If you both pick the same, the bets are returned. After 30s a random pick "
              "is made for whoever is too slow."),
    "incomechannel": dict(
        title="💰 Income channel", usage="incomechannel <channel>",
        about="Admin: block income commands (work, daily, fish, dig, hunt, crime, slut, adventure, collect, exploration, "
              "rob) in a channel. Run it on a channel to block it, and again to unblock it. A member who uses one there "
              "gets a private message. A blocked channel opens for income commands after 30 seconds with no chat in it "
              "(commands and bots don't count)."),
    "incomemessage": dict(
        title="💰 Income message", usage="incomemessage [text | reset]",
        about="Admin: set the private message for an income command used where it's blocked. Use {command} for the "
              "command and {channel} for the channel. Run it with no text to see the current message, or with reset to "
              "go back to the default."),
    "chart": dict(
        title="📊 Chart", usage="chart [players|commands]",
        about="A weekly report of the last 7 days of money, showing the top 3 in each category. Players: who gained and lost "
              "the most. Commands: which commands earn the house the most, and which pay players the most. Data starts from the latest build and is kept for 30 days."),
    "resend": dict(
        title="🔁 Resend", usage="resend",
        about="Posts your unfinished game messages again, as new messages with working buttons. Use it if a game's message got lost."),
    "gauntlet": dict(
        title="👑 PvP gauntlet", usage="gauntlet <bet>",
        about="A group of 3 or more players, one bet each. One random player is the boss. The boss's health, attack and "
              "armour grow with the number of challengers. Everyone else fights the boss at the same time: each challenger "
              "fights the boss, and the boss strikes each of them, so the boss takes a lot of hits. When the boss falls, the "
              "survivors fight each other from where they stand, with their health, energy, heals and gear carried over. "
              "Weapons and armour wear down as you use them, and break when they run out. The champion takes most of the pot "
              "and the runner-up takes the rest. The boss gets a small bonus on their winnings for taking the hits. "
              "Quit ends you in the fight: you fall and the others carry on."),
    "nim": dict(
        title="🪵 Nim", usage="nim <member> <bet>",
        about="Challenge a member. There are 15 sticks, and you take turns taking 1 to 3. Whoever takes the last stick loses "
              "and the other player wins the pot. Each turn has 30s, and a random take is made if you're too slow."),
    "closest": dict(
        title="🎯 Closest", usage="closest <member> <bet>",
        about="Challenge a member. Once they accept, you each secretly pick a number from 1 to 5. Then a hidden target from "
              "1 to 5 is rolled and the pick closest to it wins the pot. Equal distance returns both bets. After 30s a random "
              "pick is made for whoever is too slow."),
    "protoporpos": dict(
        title="🌑 Protoporpos", usage="protoporpos",
        about="The BAN match commands players can use: status, rules, the Outlaws' vote, and the leaders' choices."),
    "sevens": dict(
        title="🃏 Sevens", usage="sevens [bet] [easy|normal|hard]",
        about="A card game for up to 4 players, with bots in the empty seats. Join from the lobby, then play from "
              "your private hand on your turn. Each suit starts at its 7 and is built outwards one card at a time. The "
              "first to run out of cards wins. If you're too slow (60 seconds), a card is played for you.\n"
              "**Bots:** the host picks the level in the lobby. Easy bots play any card they can, normal bots play to "
              "empty their hand, and hard bots see every card and work to stop you.\n"
              "Leave the bet out to play for free. If you quit, a bot takes your seat and your bet is lost.",
        payouts="Everyone puts in the same bet and the winner takes the pot. Bots add to the pot too, more at harder "
                "levels. Alone against two bots a win pays " + ", ".join(
                    f"{_x(pot_size(1000, 1, d) / 1000)} on {d}" for d in DIFFICULTIES) + ". If a bot wins, the bets are lost."),
    "quickdraw": dict(
        title="🔫 Quick draw", usage="quickdraw <member> <bet>",
        about="Challenge a member. Once they accept, the button says Wait. After a few seconds it changes to DRAW. Press it "
              "first to win the pot. Pressing before DRAW appears loses. If nobody presses within 10s, the bets are returned."),
})

_TRAIN_SHARES = ", ".join(f"{r} {f:.0%}" for r, f in config.TRAIN_FACTOR.items())

GAMES.update({
    "dig": dict(
        title="⛏️ Dig", usage="dig",
        about="Dig for ore and treasure and sell what you find.",
        payouts=f"A random amount based on the base rate. Cooldown: {_hours(config.DIG_COOLDOWN)}."),
    "fish": dict(
        title="🎣 Fish", usage="fish",
        about="Go fishing and sell your catch.",
        payouts=f"A random amount based on the base rate. Cooldown: {_hours(config.FISH_COOLDOWN)}."),
    "hunt": dict(
        title="🏹 Hunt", usage="hunt",
        about="Go hunting and sell what you catch. A big risk and a big reward: some hunts barely pay.",
        payouts=f"A random amount based on the base rate, with a big spread. Cooldown: {_hours(config.HUNT_COOLDOWN)}."),
    "collect": dict(
        title="💵 Collect", usage="collect",
        about="Collect the income of the roles you have. Each role has its own amount and cooldown, set by the staff.",
        payouts="You are paid for every role that is off cooldown at once."),
    "train": dict(
        title="🏋️ Train", usage="train [pet]",
        about="Train one of your pets to earn coins. Without a name your favourite pet trains (or your strongest, "
              "if you have no favourite).",
        payouts=f"Pets earn a share of work pay, and rarer pets earn more. Cooldown: {_hours(config.TRAIN_COOLDOWN)}."),
    "money": dict(
        title="💰 Money", usage="money [member]",
        about="Shows cash, bank, net worth and leaderboard position, yours or another member's."),
    "deposit": dict(
        title="🏦 Deposit", usage="deposit <amount>",
        about="Move cash into your bank, where ,rob can't touch it. Use a number like `500`, `2k`, `1.5m`, `half` or `all`."),
    "withdraw": dict(
        title="🏧 Withdraw", usage="withdraw <amount>",
        about="Move money from your bank back to cash. Asking for too much tells you the most you can withdraw."),
    "give": dict(
        title="🎁 Give", usage="give money <member> <amount>",
        about="Give some of your cash to another member. Amounts like `500`, `2k`, `half` and `all` work."),
    "give money": dict(
        title="🎁 Give", usage="give money <member> <amount>",
        about="Give some of your cash to another member. Amounts like `500`, `2k`, `half` and `all` work."),
    "rate": dict(
        title="📊 Rate", usage="rate",
        about="Shows this server's economy base rate. Work, daily, crime and the other earners scale from it."),
    "leaderboard cash": dict(
        title="🏆 Cash leaderboard", usage="leaderboard cash",
        about="The richest members by cash on hand. The normal leaderboard ranks by net worth (cash + bank)."),
    "inventory": dict(
        title="🎒 Inventory", usage="inventory [member]",
        about="The items and pets you own, or another member's."),
    "shop": dict(
        title="🛍️ Shop", usage="shop",
        about="Opens the store. Items are sorted cheapest first, with separate pages for weapons, armour and pet gear."),
    "buy": dict(
        title="🛒 Buy", usage="buy <item>",
        about="Buy a role or item from the shop by name. Gear wears out with use and can be fixed with `repair`."),
    "item buy": dict(
        title="🛒 Buy", usage="item buy <item>",
        about="Buy a role or item from the shop by name. Gear wears out with use and can be fixed with `repair`."),
    "item info": dict(
        title="🔎 Item info", usage="item info <item>",
        about="See what an item does before you buy it."),
    "repair": dict(
        title="🔧 Repair", usage="repair <item>",
        about="Repair a worn item. You need an Anvil, and the more worn the item is the more it costs. A repair can fail, "
              "and every repair makes the next one more likely to fail."),
    "pet info": dict(
        title="🔎 Pet info", usage="pet info <pet>",
        about="See a pet you own: its level, duel stats and the boosts it gives you. You can only look at pets you have."),
    "pet sell": dict(
        title="💸 Sell a pet", usage="pet sell <pet>",
        about="Sell one of your pets to the merchant for part of its price. Favourites and Exotic pets can't be sold."),
    "pet favourite": dict(
        title="⭐ Favourite", usage="pet favourite <pet>",
        about="Favourite a pet you own. It can't be sold to make room when you win a wild pet, and you are pinged when it appears."),
    "wish": dict(
        title="🌠 Wish", usage="wish <pet>",
        about="Add a pet to your wishlist. You are tagged when it goes on sale in the market channel."),
    "unwish": dict(
        title="🌠 Unwish", usage="unwish <pet>",
        about="Remove a pet from your wishlist."),
    "wishlist": dict(
        title="🌠 Wishlist", usage="wishlist",
        about="The pets on your wishlist."),
    "trade": dict(
        title="🔁 Trade", usage="trade <member> <your pet> for <their pet or coins>",
        about="Offer a pet to a member for one of theirs of the same rarity, or for coins. "
              f"They have {config.PET_TRADE_SECONDS}s to accept. Exotic pets can't be traded.",
        payouts="A pet's worth in coins grows with its level."),
    "market list": dict(
        title="🏪 Market", usage="market list [page]",
        about="Pets other players have put up for sale, cheapest first."),
    "market sell": dict(
        title="🏷️ Market sell", usage="market sell <pet> <price>",
        about="List one of your pets for sale at your own price. You get all of it when someone buys. Favourites and Exotic pets can't be listed."),
    "market buy": dict(
        title="🛒 Market buy", usage="market buy <listing number>",
        about="Buy a listed pet. The Buy button in the market channel does the same from a dropdown."),
    "market cancel": dict(
        title="↩️ Market cancel", usage="market cancel <listing number>",
        about="Take one of your listed pets back off the market."),
    "roll": dict(
        title="🎲 Roll", usage="roll [dice] [options]",
        about="Roll dice like `roll 2d6+3`, or pick at random from options like `roll pizza, sushi, tacos`."),
})


CATEGORIES = {
    "Economy": ["work", "daily", "exploration", "adventure", "crime", "slut", "rob", "dig", "fish", "hunt", "collect", "train", "all"],
    "Bank": ["money", "deposit", "withdraw", "give", "rate", "leaderboard cash", "leaderboard invites", "inventory"],
    "Shop": ["shop", "buy", "item info", "repair"],
    "Pets": ["pets", "petdex", "pet xp", "pet merchant", "pet info", "pet sell", "pet favourite", "transmute", "wish", "unwish", "wishlist"],
    "Trading": ["trade", "market list", "market sell", "market buy", "market cancel"],
    "Other": ["roll", "chart", "bounties", "history", "download"],
    "Casino": ["coinflip", "slot machine", "roulette", "wheel of fortune", "plinko", "keno", "scratch", "limbo"],
    "Cards": ["blackjack", "higher lower", "three card poker", "baccarat", "war", "red dog"],
    "Dice": ["dice over under", "poker dice", "sic bo", "high low dice", "guess number"],
    "Risk": ["russian roulette", "mines", "crash"],
    "Against others": ["resend", "duel", "rock paper scissors", "race", "pet duel", "diceduel", "carduel", "oddeven", "quickdraw", "gauntlet", "nim", "closest", "sevens", "quit"],
}
