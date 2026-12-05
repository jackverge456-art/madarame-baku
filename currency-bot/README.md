# Currency Bot

Per-server currency with cash + bank, games, PvP, a role shop, robbing and admin tools.
Python 3.10+ and discord.py 2.x.

## Setup
1. Create a bot at https://discord.com/developers/applications and copy its token.
2. In the **Bot** tab, switch on **Server Members Intent** (needed for the role commands and /clean-leaderboard).
3. `pip install -r requirements.txt`
4. Copy `.env.example` to `.env` and paste your token (and your server ID as GUILD_ID while testing).
5. Invite the bot with the `bot` and `applications.commands` scopes. Permissions: Send Messages, Embed Links, **Manage Roles** (shop).
6. `python bot.py`

For the shop, drag the bot's role above any role you want to sell. Balances live in `economy.db` (SQLite), so back it up.

## Money
Everyone has **cash** (used for games, robbing, giving) and a **bank** (safe from /rob).
The leaderboard ranks by net worth (cash + bank).

| Command | What it does |
|---|---|
| /money [user] | Cash, bank, net worth and leaderboard position |
| /balance [user] | Quick cash check |
| /deposit, /withdraw | Move money between cash and bank (`500`, `2k`, `1.5m`, `all`) |
| /give-money user amount, /give | Give cash to a member |
| /daily, /work | Earn coins |
| /rob user | Steal cash (risky) |
| /leaderboard | Top 10 by net worth |
| /shop, /buy | Browse and buy roles |

## Games
/blackjack, /higher-lower, /roulette, /russian-roulette, /slot-machine, /coinflip, /roll (free),
and PvP: /duel, /rock-paper-scissors.

## Admin (Manage Server)
| Command | What it does |
|---|---|
| /set-currency | Currency symbol (emoji or text) |
| /set-start-balance | Starting cash for new members |
| /maximum-balance [cash] [bank] | Limits per member (0 = no limit; no options = show current) |
| /money-audit-log [channel] [disable] | Log admin changes and money transfers to a channel |
| /add-money, /remove-money | Change one member's cash or bank |
| /add-money-role, /remove-money-role | Same, for everyone with a role |
| /economy-stats | Totals, averages, richest member, settings |
| /clean-leaderboard | Delete accounts of members who left (asks to confirm) |
| /reset-money | Reset one member |
| /reset-economy | Reset everyone (Administrator, asks to confirm) |
| /shop-add, /shop-remove | Stock the role shop (Manage Roles) |

Cooldowns, payouts and rob odds are in `config.py`. Currency symbol, starting balance and limits are per server, set with the commands above.
