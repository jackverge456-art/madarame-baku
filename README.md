# Currency Bot

Per-server currency with cash + bank, games, PvP, a role shop, robbing, pets, 16 extra casino games, custom aliases and admin tools.
Python 3.10+ and discord.py 2.6 or newer (the store uses Discord's newer component layout).

Every command is typed with the prefix: `,work`. Staff commands (admin tools) also work as `/` slash commands. The prefix is set in `config.py` (`PREFIX = ","`).

## Setup
1. Create a bot at https://discord.com/developers/applications and copy its token.
2. In the **Bot** tab, switch on **both** privileged intents:
   - **Server Members Intent** (role commands, ,clean leaderboard)
   - **Message Content Intent** (reading `,work` style commands)
3. `pip install -r requirements.txt`
4. Copy `.env.example` to `.env` and paste your token (and your server ID as GUILD_ID while testing).
5. Invite the bot with the `bot` and `applications.commands` scopes. Permissions: View Channels, Send Messages, Embed Links, Read Message History, **Manage Roles** (shop).
6. `python bot.py`

For the shop, drag the bot's role above any role you want to sell. Balances live in `economy.db` (SQLite), so back it up.

Type `,help` to list every command. Commands that need special permissions are left out of help and listed by `,referee help`.

## Using the prefix
Same options, in order: `,blackjack 500`, `,give money @user 2k`, `,deposit all`,
`,roulette 100 red`, `,roulette 100 number 17`, `,coinflip 50 heads`, `,roll 2d6+3`, `,roll pizza, sushi, tacos`.
Multi word commands are typed with spaces (`,slot machine 100`, `,add money role @Members 500`). Short names also exist (prefix only): `,lb`, `,dep`, `,with`, `,bj`, `,cf`,
`,hl`, `,rr`, `,rps`, `,slots`, plus the ones in the casino table. Admins can add more with ,alias.

## Aliases (Administrator)
| Command | What it does |
|---|---|
| ,alias add name command | `,alias add pay give money` makes `,pay @user 500` work |
| ,alias add name "command + options" | `,alias add b blackjack 500` makes `,b` play blackjack for 500 |
| ,alias remove name | Delete an alias |
| ,alias list | Show all aliases |

Aliases work with the prefix only (Discord can't register slash commands on the fly). They can't reuse a built-in
command name, and they never bypass permissions: an alias for an admin command still needs the admin permission.

## Channel locks and blocked commands (Administrator)
| Command | What it does |
|---|---|
| ,lock [#channel] | No command works in that channel (this one if left out) |
| ,unlock [#channel] | Open it again |
| ,block #channel command | Stop one command (and its subcommands) in that channel: `,block #general blackjack` |
| ,unblock #channel command | Allow it again |
| ,blocked [#channel] | List locked channels and blocked commands |

Staff commands always work, so an admin can't be locked out. The chat cooldown (income commands wait 30s after the
latest chat message) only applies in the general chat channel, and command messages don't count as chat.

## Money
Everyone has **cash** (used for games, robbing, giving) and a **bank** (safe from ,rob).
The leaderboard ranks by net worth (cash + bank).

| Command | What it does |
|---|---|
| ,money view [user] | Cash, bank, net worth and leaderboard position |
| ,deposit, ,withdraw | Move money between cash and bank (`500`, `2k`, `1.5m`, `all`). Too much? It tells you the max you can withdraw. The cash cap is set with /maximum balance |
| ,give coins user amount, ,give money user amount | Give cash to a member (`,give @user 500`, `,give money @user 2k`) |
| ,daily, ,work | Earn coins |
| ,train [pet] | Train your strongest (or a named) pet to earn: 60% of work for a common pet, 100% for a legendary |
| ,collect | Collect income from your roles. Each role has its own cooldown (set by admins with ,income set) |
| ,exploration | Same pay and cooldown as work, but 20% chance to run into a wild pet. Beat it in a duel to catch it |
| ,crime | Like work but riskier: 50% to win 3x-8x the base rate, otherwise a 1.5x-3x fine (1 hour cooldown) |
| ,adventure | No pet needed. Pays 1.8x what work pays, 2 hour cooldown (twice work's) |
| ,rob user | Steal cash (risky). Fines come out of your cash and bank; anything left goes on your debt at 1.5x, repaid from future earnings |
| ,permit add forcequit @role | Admin: let a role use ,forcequit (,permit remove takes it back) |
| ,leaderboard | Top 10 by net worth |
| ,shop view | Opens the store: every item and role with a green button showing its price, click to buy |
| ,buy, ,item buy name | Buy by name instead of the button |
| ,item info name | See what an item does and what it costs |
| ,income set @role amount cooldown | Admin: role income for ,collect, e.g. `,income set @Member 500 1h` (0 for no cooldown) |
| ,income remove @role, ,income | Admin: remove a role's income, or list the roles that pay it |
| ,log transactions #channel | Manage Server: post every money change into a channel (`disable` turns it off) |
| ,log staff #channel | Manage Server: post every staff command that is run |
| ,log other #channel | Manage Server: post pet XP, pet finds, tamed pets and broken gear |
| ,log | Show which logging channels are set |
| ,referee help | Lists the staff commands that need special permissions |

## Games
,blackjack, ,higher lower, ,roulette, ,russian roulette, ,slot machine, ,coinflip, ,roll (free),
and PvP: ,duel, ,rock paper scissors, ,diceduel, ,carduel, ,oddeven, ,quickdraw, ,nim, ,closest, ,gauntlet.

**Higher lower** also has a **Same** button: guess the next card has the same rank and it pays 13x (1 in 13, so fair odds).

**Betting everything:** wherever a game takes a bet you can type `all` (also `2k`, `1.5m`) to bet your whole cash balance, e.g. `,blackjack all`.

**Cooldowns:** every command has a per user cooldown: 30 seconds for game commands (including the casino games and PvP), 3 seconds for everything else, and the usual 1h / 24h / 4h / 36h for work, exploration, daily, crime, rob, adventure and the pet merchant. Admins change any of them per server with `,cooldown set <duration> <command>` (e.g. `,cooldown set 30s blackjack`, `,cooldown set 2h work`, `,cooldown set 0 balance` for none), `,cooldown all <duration>` (every command except work, exploration, daily, crime, rob, adventure and the pet merchant), `,cooldown reset <command|all>` and `,cooldown list`. Defaults are `GAME_COOLDOWN`, `DEFAULT_COOLDOWN` and `COMMAND_COOLDOWNS` in `config.py`. A rejected bet or a typo doesn't use up the cooldown.

**Duel:** `,duel @user 500` is a turn based fight. Both players start with 70 HP and secretly pick a move every round
(Strike, Guard, Heavy, Dodge, Heal). Heavy costs 2 energy, you gain 1 energy per round and each fighter has 2 heals.
Knock your opponent out or have more HP after 8 rounds to win the pot. Rounds time out after 45s, and going quiet for
two rounds forfeits.

## Casino games
Bets are whole numbers of coins. Most games keep a house edge of roughly 5% (shown payouts are total returns).

| Command | Game |
|---|---|
| ,dice over under bet over/under 2-12 (ou) | Two dice vs a target total, fair odds shown in the result |
| ,high low dice bet (hld) | See one die, guess higher or lower |
| ,poker dice bet hand (pd) | Five dice, bet on the exact hand (pair to five of a kind) |
| ,sic bo bet bet_on [number] (sb) | Three dice: big, small, total, single, double, triple, any-triple |
| ,three card poker bet dealer/pair-plus (tcp) | Beat the dealer, or get paid on your hand |
| ,baccarat bet player/banker/tie (bac) | Standard punto banco rules, banker pays 0.95x |
| ,keno bet picks (kn) | Pick 1-10 of 80, `random 5` for a quick pick |
| ,mines bet [mines] | 4x5 tile grid, cash out any time |
| ,crash bet [auto_cashout] | Cash out before the multiplier crashes (max 100x) |
| ,limbo bet target | Win if the random result reaches your target |
| ,wheel of fortune bet (wof) | Spin for a multiplier from 0x to 5x |
| ,plinko bet [low/medium/high] | Ball drops into a multiplier slot |
| ,scratch bet | Scratch 9 cells, match 3 symbols |
| ,war bet | High card wins, ties go to war or surrender |
| ,red dog bet (rd) | Third card between two cards, raise on wide spreads |
| ,guess number bet guess (gn) | Guess 1-100 exactly (95x) or a range like 40-60 |

Game rules and payout tables live in `casino_logic.py`.

## Shop items
The store lists everything cheapest first and has two tabs: **Items** (and roles) and **Pet gear**. Prices are `100 x base rate x the item's multiple`, so they follow `,rate change`. Buy with the button or `,buy iron sword`. Items are bought once. Prices below are at base rate 100.

| Item | Effect | Price |
|---|---|---|
| 🗡️ Iron Sword, 🔱 Spear, 🪓 Steel Axe, 🔨 War Hammer, ⚔️ Dragon Blade | +2 / +3 / +4 / +5 / +7 damage on every duel attack | 1,000 / 1,500 / 2,500 / 3,500 / 5,000 |
| 🥋 Leather Armour, 🦺 Scale Mail, ⛓️ Chainmail, 💠 Mithril Armour, 🛡️ Plate Armour | -2 / -3 / -4 / -5 / -6 damage taken in duels | 1,000 / 1,500 / 2,500 / 3,500 / 5,000 |
| 🦷 Sharpened Claws, 🦴 Steel Fangs, 🔥 Dragon Talons (pet gear) | +2 / +4 / +7 damage for your pet in pet duels | 1,000 / 2,500 / 5,000 |
| 📿 Padded Collar, 🔗 Chain Barding, 🪖 Plate Barding (pet gear) | -2 / -4 / -6 damage to your pet in pet duels | 1,000 / 2,500 / 5,000 |
| 🎒 Pet Pouch | Hold 2 more pets (see Pets below) | 5,000 |
| 🎣 Mythic Lure | Epic and Legendary pets are 3x more likely when you find a pet | 12,000 |

In a duel your best weapon and best armour are used automatically (minimum 1 damage). Items are defined in `config.py` (`SHOP_ITEMS`).

## Pet duels and the pet merchant
`,pet duel @user 500` is the same turn based fight, but each side fights with their favourite pet (`,pet favourite <pet>`), or their strongest pet (rarity and level) if they have no favourite. With several favourites, the strongest of them fights. `train` with no name and pet races pick the same way. Stats at level 20 come from rarity (health / attack bonus): Common 60/0, Uncommon 65/1, Rare 70/2, Epic 80/3, Legendary 90/5, plus any pet gear from the shop. Both players need a pet.

`,pet merchant` shows 3 random Rare, Epic or Legendary pets for sale (15x, 50x and 75x the base rate). The tier odds are the same as finding a pet while exploring (Rare 10 : Epic 4 : Legendary 1). Each person can open the merchant once every 36 hours. Settings are in `config.py` (`MERCHANT_*`, `PET_DUEL_STATS`).

## Timers and quitting
Solo games give you 60s per move: run out and the game is aborted and your bet is lost. In a multiplayer round you get 30s, then a random move you can play is made for you (duels and rock paper scissors work the same way; a wild pet fight gives 60s, then it gets away). `,quit` leaves your game and you lose your bet (in a lobby the host cancels it and nobody loses anything). Staff with Manage Server can use `,forcequit @member` to remove someone from their game.

## Pets
**Pet limit:** you can hold 3 pets at once (duplicates count). Buy a 🎒 Pet Pouch from the shop to hold 2 more. Buying a pet past your limit is refused, and a wild pet you beat while you're full gets away. Admins can still give pets past the limit with `,pet give`.
Every `,exploration` has a 20% chance (`EXPLORE_PET_CHANCE`) to run into a wild pet. You have to duel it and win to catch it. Wild pets fight at their max level stats plus 25% more health and attack. A pet you tame starts at a random level from 1 to 5 (`WILD_PET_MAX_LEVEL`). **Pet levels:** pets go from level 1 to 20 (Legendary to 25). `PET_DUEL_STATS` and `RACE_POWER` are the stats of a level 20 pet and each level below takes off 2.5%, so level 1 has 52.5% of them. A pet earns XP in pet duels and races (double for a win), once per 15 minutes per pet. Admins change the XP gain, win multiplier, cooldown and level requirement with `,pet xpset`, and `,pet xp` shows the current values. Pets come in five rarities
(Common, Uncommon, Rare, Epic, Legendary) and duplicates stack.

**Cash bonuses:** every pet you own gets a roll on each `,work` and `,daily` and can pay a bonus. Rarer pets roll more
often and pay more (Common 5% for up to 0.1x the base rate, up to Legendary 25% for up to 1.5x). Each pet copy rolls,
up to 5 copies per pet. Tune it in `config.py` (`PET_BONUS`).

| Command | What it does |
|---|---|
| ,pets [user] | Show your pet collection (or someone else's) |
| ,petdex | List every pet, its rarity and which ones you have |

Find chance, rarities and the pet list are in `config.py` (`EXPLORE_PET_CHANCE`, `RARITIES`, `PETS`). Set the chance to 1
while testing. Pets are kept by ,reset money and ,reset economy; ,clean leaderboard removes the pets of members who left.

## Economy rate
Work, daily and pet bonuses all scale from one **base rate** per server (default 100): daily is 5x the base and
work pays 0.5x to 2x. `,rate view` shows the current numbers and `,rate change amount` (Manage Server) sets it, e.g.
`,rate change 250` makes daily 1,250 and work 125 to 500. Multipliers are in `config.py`.

## Admin (Manage Server)
| Command | What it does |
|---|---|
| ,set currency | Currency symbol (emoji or text) |
| ,set start balance | Starting cash for new members |
| ,maximum balance [cash] [bank] | Limits per member (0 = no limit; no options = show current) |
| ,money audit log [channel] [disable] | Log admin changes and money transfers to a channel |
| ,add money member, ,remove money member | Change one member's cash or bank |
| ,add money role, ,remove money role | Same, for everyone with a role |
| ,economy stats | Totals, averages, richest member, settings |
| ,rate change amount | Set the economy base rate |
| ,clean leaderboard | Delete accounts of members who left (asks to confirm) |
| ,reset money | Reset one member |
| ,reset economy | Reset everyone (Administrator, asks to confirm) |
| ,shop add, ,shop remove | Stock the role shop (Manage Roles) |

Cooldowns, payouts, rob odds and the prefix are in `config.py`. Currency symbol, starting balance and limits are per server.


**Prefix:** admins change the text prefix per server with `,prefix set <new>` (`,prefix` shows it). Mentioning the bot always works.

**Game lobbies:** every bet game (coinflip, blackjack, slots, mines, crash...) opens a lobby first. Others press Join (same bet, own cash), the host presses Start, or Start solo to play alone. It starts by itself after 30 seconds. Each player plays their own round and results are tagged with their name. Duels, rock paper scissors and races already have their own opponents.

**Shop pages:** weapons, armour, pet gear, and roles and more are separate pages in `,shop`.

**Duel moves:** locking in a move gives a ✅ only you can see, and failed commands reply with the reason as before.

**Shop prices:** admins (Manage Roles) set one item's price with `,shop price <price> <item>` (e.g. `,shop price 5k iron sword`), or `reset` to go back to the default. Role prices still use `,shop add`.

**Custom pets:** admins (Administrator) make pets for their server with `,pet add <rarity> <emoji> <name>` (up to 20). Custom pets are found while exploring, in their rarity. `,pet move <rarity> <name>` changes a custom pet's rarity, `,pet remove <name>` deletes one (owners lose it), and `,pet give @member <name>` gives any pet to a member.

**Game info:** `,info <game>` (e.g. `,info blackjack`, `,info slots`) shows how a game works, its command and its payouts. `,info` alone lists every game and explains lobbies. The rules text that used to appear while playing (footers, duel help, keno pay table) now lives there. The text is in `game_info.py`.

**Animations:** games play a short animation before the result (coin spin, reels stopping one by one, roulette wheel, tumbling dice, dealing cards, keno draws, limbo climbing, wheel spin, plinko drop, bullet loading...) and results are coloured green, red or grey. The helpers are in `animation.py`; change `DELAY` there to speed them up or slow them down.

**Solo:** put `solo` after a game's name to skip the lobby and play alone right away, e.g. `,blackjack solo 500` or `,hl solo 200`. Slash commands have an optional `solo` option.

**Deeper mechanics:** blackjack has double down, split (one split, aces get one card each) and surrender on your first move, and the dealer checks for blackjack first. Three card poker (dealer mode) is now ante and play: see your hand, then play or fold, dealer needs Queen high, ante bonus 1/4/5. Russian roulette takes 1 to 5 bullets (`,rr 500 3`). Roulette has dozens (`1st12`, `2nd12`, `3rd12`) and columns (`column1-3`), paying 3x. `,info <game>` has the full rules.

**Durability:** all shop gear (weapons, armour, pet gear and the Mythic Lure) wears out and breaks for good, and has to be bought again. The ranges are hidden from players and set in `DURABILITY` in `config.py` as (guaranteed uses, most uses): 2-5 for the cheapest items up to 12-24 for the best weapon and armour. A weapon is used each time its owner does a strike or heavy strike, armour each time it takes one (blocked or dodged too), the lure each time you explore. The player is told once when an item reaches its guaranteed uses, then every use has a growing chance to break it. Mid duel breaks play a short animation and the fighter switches to their next best item.

## Updating the bot without losing data

Your data is **never inside the update zip**. These are created by the bot and are not in the zip, so copying the new
files over your bot folder leaves them alone:

| File or folder | What it holds |
|---|---|
| `economy.db` (and `economy.db-wal`, `economy.db-shm`) | Everyone's cash, bank, pets, items and all settings |
| `autosaves/` | The hourly saves, one file per server |
| `backups/` | A copy of the database made every time the bot starts (newest 20) |
| `.env` | Your bot token and settings |

Steps: stop the bot, copy the new files into your bot folder and choose **Replace/Merge** (never delete the old folder
first), then start the bot. On start it makes a database backup and restores anything missing from the autosaves.

**Safest setup:** put the data outside the bot's folder. In `.env` set `DB_PATH` to a full path such as
`C:/botdata/economy.db` (first move `economy.db`, `backups` and `autosaves` there). The backups and autosaves then
follow it automatically, and replacing or even deleting the bot folder can't touch them.

## Autosave

Every hour the bot saves everything about each server to `autosaves/<server id>.json` next to `economy.db`:
- **Player data:** everyone's cash, bank, debt and cooldowns, pets (with counts, levels and xp), items and their wear,
  favourite pets, role income claims, pending reminders and the Eternal Merchant's stock.
- **Settings:** prefix, currency, limits, cooldowns, aliases, shop and pet prices, log channels, permits, role income,
  custom pets, pet XP.

Servers that haven't changed are skipped, the previous save is kept as `.json.bak`, and one last save runs when the
bot shuts down.

Admin commands: `autosave` (status), `autosave now` (save immediately), `autosave restore` (put the saved data back,
with a confirm button). Restoring puts balances, pets and items back as they were at the time of the save, so anything
earned since then is lost. Saves made by older versions only hold settings, and restoring from one leaves balances,
pets and items alone.

**Updating the bot:** the saves are read on every start. If a server has a save but no settings in the database, or no
player data (for example you started a new version with a fresh `economy.db`), the missing part is restored
automatically. Keep the `autosaves` folder (or set `AUTOSAVE_DIR` in `.env` to a folder outside the bot's) when you
replace the code. Settings or player data that are already in the database are never overwritten at startup.
