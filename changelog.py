"""What changed in each build. Add a new entry at the top each time you ship a zip.
The bot posts every build newer than the last one a server saw into its updates channel."""

CHANGELOG = {
    199: [
        "Changed: BAN match sign-ups stay open for 24 hours instead of 4. Sign-ups that are already open get the extra time too.",
    ],
    198: [
        "Changed: BAN match players can start `russian roulette` themselves, without a referee. The turn order is random.",
        "Added: `protoporpos match @player <stake>` lets two players run their own match. Both say who won, and it pays out 10 minutes after the loser confirms.",
        "Added: results that look fixed, and ones the players don't agree on, wait for a referee. Without one, the stakes go back after an hour.",
        "Added: `banmatch reflog` picks a channel where referees see every game, with buttons to decide it or undo it. `banref games` lists the latest ones.",
    ],
    197: [
        "Added: anyone who isn't playing can join the Outlaws at any time during a BAN match, with the button under the teams or `protoporpos join`.",
    ],
    196: [
        "Changed: BAN match sign-ups stay open for 4 hours, then the team picking starts by itself. Admins can still close them earlier.",
        "Changed: the Outlaws' leader has to play at least one game every 2 days. Tipa and Azura still need at least one a day each.",
    ],
    195: [
        "Changed: BAN match games can be played in every channel, except the one with the sign-ups and announcements.",
    ],
    194: [
        "Changed: referees can play in a BAN match too. They can't start their own games, decide games their own side is in, or disqualify anyone while they play.",
    ],
    193: [
        "Changed: if a BAN match team loses its leader but has players left, it votes for a new leader with `protoporpos vote @player`. Someone stands in until the vote ends.",
        "Added: a BAN match team whose leader is eliminated loses 20% of its money.",
    ],
    192: [
        "Changed: only people who sign up play in a BAN match. `banmatch start` posts a sign-up button, and `banmatch teams` closes sign-ups and starts the team picking.",
        "Changed: the Outlaws can't win a BAN match any more. Only Team Tipa or Team Azura can.",
        "Added: admins can put people on a side themselves during sign-ups with `banmatch add @user tipa`, or take them out with `banmatch remove @user`.",
    ],
    191: [
        "Changed: the daily bank tax is paused for players in a BAN match. Everyone else still pays it.",
    ],
    190: [
        "Fixed: BAN match players and people outside the match can't play each other for coins, and teammates can't either. Match money stays in the match.",
        "Fixed: `pet sellspares` is closed for BAN match players, like the other ways to sell pets.",
        "Fixed: a BAN match player who leaves the server is out of the match. Before, a leader who left could leave it stuck.",
        "Fixed: invite rewards go to a player's own money during a BAN match, not their match money.",
        "Fixed: `banmatch remove` passes the player's match money to their team's leader. Before, it was lost.",
        "Fixed: if a team loses one of its Protoporos nightmare players, it can pick again after the first game. Before, the nightmare got stuck.",
        "Fixed: `russian roulette` and referee games work in the Protoporos nightmare.",
        "Fixed: with fewer than 14 players picking, both teams get players, so nobody wins at the start against an empty team.",
        "Fixed: undoing an old game no longer makes its players robbable in the middle of a new one, and wild pet fights no longer hold up the end of a match.",
    ],
    189: [
        "Changed: the bot can now work in more than one approved server. Each server has its own money, pets and settings.",
    ],
    188: [
        "Added: the shop has a **Protoporpos** page for Kaiser, which wins the match.",
        "Changed: a role from the shop can be the item that wins the BAN match, e.g. `banmatch start 7 Kaiser`.",
    ],
    187: [
        "Changed: the BAN match is rebuilt. The teams are now **Tipa** and **Azura**, and the 14 richest players pick their team in order, richest first. Everyone else is an Outlaw.",
        "Changed: in a BAN match, everyone's own money is put aside and comes back when it ends. Teams split their starting money, and the Outlaws start with nothing.",
        "Changed: in a BAN match, `russian roulette` opens a match table: players from different sides, everyone agrees to the stakes, and a referee starts it. Outlaws stake everything they have.",
        "Added: players at a BAN match table can stake their lives too. If everyone agrees, the loser is eliminated.",
        "Added: the Protoporos nightmare, a best of three that decides the match once the Outlaws are defeated and the two teams are close.",
        "Added: `protoporpos` shows every BAN match command players can use, with the status, the rules, the Outlaws' vote and the leaders' choices.",
        "Changed: in a BAN match, only Russian roulette and referee games count. Duels and other PvP commands are closed unless an admin turns them on.",
    ],
    186: [
        "Added: `sevens` can be played for coins, e.g. `sevens 500`. Everyone puts in the bet and the winner takes the pot. Before, the bet was ignored. Leave it out to play for free.",
        "Added: pick the bots' level in the `sevens` lobby, or type it: `sevens 500 hard`. Alone against bots, a win pays 1.2x on easy, 2.8x on normal and 4.5x on hard. Hard bots see every card.",
        "Added: `quit` and `resend` work in `sevens`. If you quit, a bot takes your seat and your bet is lost.",
    ],
    185: [
        "Fixed: pressing a button twice quickly no longer sells, trades, buys or bets twice.",
        "Fixed: `duel`, `pet duel`, wild pet fights and `quickdraw` no longer freeze or keep the bets when nobody moves, and `nim` carries on after a slow turn.",
        "Fixed: trading a pet for another player's pet works again with `trade`.",
        "Fixed: `pet give` is open to every player again. `pet grant` is still for admins.",
        "Fixed: the double pay `event` now really doubles `work` and `daily`.",
        "Fixed: a tie in `three card poker` gives both bets back in full, and a `crash` auto cash out of 100 can win.",
        "Fixed: `resend`, `inventory`, `cooldowns`, the market's buy menu and the pet sale prompts, which showed errors or the wrong thing on some servers.",
        "Changed: a command refused by its cooldown no longer counts towards the daily bounties.",
        "Fixed: deleting a custom pet no longer breaks the market, wishlists or the pet merchant.",
    ],
    184: [
        "Fixed: `sevens` now opens the table when the host presses Start. Before, the lobby closed and nothing happened.",
        "Fixed: in `sevens`, your private hand closes after you play, and other people's clicks no longer give a slow player more time.",
    ],
    183: [
        "Added: `sevens` starts a game of Sevens in the channel. Up to 4 people join from the lobby, empty seats are filled with bots, and each turn you play from your private hand. Turns time out after 60 seconds.",
    ],
    182: [
        "Changed: a solo casino game that times out (you stop moving for too long) refunds your bet. Quitting still loses it.",
    ],
    181: [
        "Added: `repair all` repairs everything you own that is worn, straight away, with no confirm. Needs an Anvil. `repairall` still asks first.",
    ],
    180: [
        "Fixed: `roulette <bet> <number>` works again with the number alone, e.g. `roulette 100 17` is the same as `roulette 100 number 17`.",
    ],
    179: [
        "Changed: `download <link>` works in any server the bot is in, not only the home server.",
    ],
    178: [
        "Changed: when your pets are full, the offer lets you pick any of your pets (not favourites or exotics). Sell it for its price, or swap it for the new pet. Swapping pays nothing.",
    ],
    177: [
        "Changed: `adventure` can now turn up a wild pet, the same way `exploration` does. A full inventory sees it wander off.",
        "Changed: in `all`, a wild pet fight is posted below the all card, so you can fight it with its buttons. Each fight is a second embed.",
    ],
    176: [
        "Changed: players sitting in a game lobby can't be robbed until the game starts or they leave.",
        "Changed: when a member leaves the server, their cash is set to 0. Their bank and items are kept.",
    ],
    175: [
        "Changed: `download <link>` has no one-per-minute limit any more, in servers or in DMs. Two downloads still run at once across the bot.",
    ],
    174: [
        "Added: after a duel or pet duel, either player can press Rematch to play again with the same bet. The other player still has to accept.",
        "Added: when a full inventory buys from the pet, roaming or eternal merchant, it offers to sell the worst pet and buy the new one in one step. Nothing is charged unless you press sell.",
        "Changed: `,download` has no cooldown now.",
    ],
    173: [
        "Added: `,help <words>` searches commands by name or description, e.g. `,help poker`.",
        "Added: `,pets` takes options: `level` or `name` to sort, `favourites` or `dupes` to filter. E.g. `,pets level dupes`.",
        "Added: `,pet nickname Fox = Sly` names one of your pets (`= clear` removes it). Nicknames show in `,pets`.",
        "Added: `,pet sellspares` sells every spare copy of your pets after a confirm, keeping one of each. Favourites and exotics are kept.",
        "Added: `,pi <pet>` is a shortcut for `,pet info`.",
        "Added: `,repairall` repairs everything you own that is worn, for one total, after a confirm. Needs an Anvil.",
        "Added: `,buy <item> x5` buys several at once, stopping at the first purchase that fails.",
        "Added: the shop shows your cash, and so does the market list.",
        "Added: `,market history <pet>` shows the latest market sales of a pet.",
        "Added: `,preset save big 50k` saves a bet amount. Then bet with the name, e.g. `,blackjack big`. `,preset list` and `,preset delete` manage them.",
        "Added: `,lobby pingrole @Role` pings a role whenever a game lobby opens. `,lobby pingoff` stops it. Administrators only.",
        "Added: the \"Starts in\" countdown on game lobbies now counts down.",
        "Added: a warning when gear or the Mythic Lure has only a few uses left.",
        "Added: the market stall has First and Last page buttons.",
        "Added: an admin's `,pet grant` shows an Undo button for 60 seconds.",
        "Added: a daily digest in the log channel: games played, money bet, the players' overall result, and money earned in the last 24 hours.",
    ],
    172: [
        "Changed: when you beat a wild pet and your pets are full, you are asked to sell your worst pet (lowest rarity, "
        "then lowest level) to make room. Nothing is sold until you press the button. Favourited and exotic pets are "
        "never offered, and if you have nothing that can be sold, the wild pet wanders off as before.",
    ],
    171: [
        "Changed: gear lasts longer. Each item has at least 10 free uses before it can break. The cheapest gear gets 10 "
        "free uses, the second best tier gets 35, and the tiers in between go up evenly. Exotic gear's minimum uses went "
        "up by 30%.",
        "Changed: a full repair at the Anvil costs 60% of the shop price (it was 50%), so it is 40% cheaper than "
        "buying the item again. The anvil itself never wears out.",
    ],
    170: [
        "Changed: three card poker, poker dice and casino war are now shared games when people join the lobby. Everyone "
        "in the lobby antes or bets the same, one deck or set of dice is used, and the best hand (or highest card) takes "
        "the pot. Ties split it. Playing alone still works as before, against the dealer.",
        "Changed: in a lobby, poker dice ignores the hand you pick, because the best roll wins the pot.",
    ],
    169: [
        "New: `pet info <pet>` shows a pet you own: its level, duel stats (health and attack), and the boosts it gives "
        "you, including its hidden bonus command and share. You can only look at pets in your collection.",
    ],
    168: [
        "New: `download <link>` works in direct messages with the bot as well as in servers. In a DM, uploads use "
        "Discord's default size limit of 10 MB.",
    ],
    167: [
        "Changed: the game lobby (Join, Leave, Start, Start solo) uses the same card layout as the shop and merchant. "
        "The buttons sit in two rows of two, so they are narrower on phones.",
    ],
    166: [
        "Changed: wild pets are harder to beat. A level 5 Uncommon now has 70 health, the same as a player's base duel "
        "health, and the other rarities are stronger too.",
    ],
    165: [
        "Changed: the market no longer sells PvP duel gear (weapons, armour, pet weapons and pet armour). The exotic "
        "PvP items (Excalibur, Titanium Armour, Aegis Barding, Celestial Talons) can still show up, as before.",
    ],
    164: [
        "New: `!chart` takes a period. `!chart 14d` covers the last 2 weeks, `!chart 24h` the last day and `!chart 2w` "
        "the last 2 weeks. It can go before or after `players` / `commands`. The longest is 30d, the limit money changes are kept for.",
        "Changed: the command stats in `!chart` only count games, PvP and gambling (casino, cards, dice, risk and "
        "against-others games). Player gains and losses still count all money.",
    ],
    163: [
        "New: bet a share of your cash with `%`. `15%` bets 15% of your current cash (works for deposits and "
        "withdrawals too, from the right balance). `250k` is 250,000 and `1.5m` is 1,500,000.",
        "Fixed: `solo` now works anywhere after a game's name, like `slots 100 solo` or `cf 50 heads solo`. "
        "Before, slots and other games ignored it there and opened the lobby anyway.",
    ],
    162: [
        "Fixed: odd or even and closest could give away your opponent's pick the same way. Press **Choose your pick** "
        "and pick on a private panel only you can see.",
    ],
    161: [
        "Fixed: in rock paper scissors the button your opponent clicked could light up for you, giving away their pick. "
        "Now you press **Choose your move** and pick on a private panel only you can see.",
    ],
    160: [
        "Your favourite pet is the one you use: `train` with no name, pet duels and pet races now pick your favourite "
        "(set with `pet favourite <pet>`) instead of your highest-level pet. With several favourites, the strongest of "
        "them is used. With none, it's your strongest pet, as before.",
    ],
    159: [
        "Fixed: crash with an auto cash-out could lose when the multiplier jumped past your target and the crash point in "
        "the same step (for example auto 5.00x, crashed at 5.28x). A target below the crash point now always pays.",
    ],
    158: [
        "Mines: every tile is the same size, so the board lines up on phones.",
    ],
    157: [
        "Dashboard: a more formal look, with flatter panels, plainer type and status labels that show a word as well as a colour.",
        "Dashboard tables: filter each table, sort by any column, pick a time range (24 h, 7 days, 30 days) on the audit log and recent joins, filter the audit log by kind, switch to compact rows, and select a row to see it in full.",
        "Dashboard: a loading bar while pages open, a clear error message when the dashboard can't be reached, and a Pause button and last-updated time for the overview's 30-second refresh.",
    ],
    156: [
        "Fixed: the announcement for a new member bounty was deleted as soon as it was posted, because the board re-post wiped the channel straight after. It now posts after the board.",
        "Fixed: the database always fell back to its slower journal mode at start-up because of a locked-table error. It now stays in WAL mode where the host supports it.",
    ],
    155: [
        "The bot only works in the Kakerou server. In any other server, commands reply with an invite to discord.gg/kakerou.",
    ],
    151: [
        "`download` posts just the video file, with no title or uploader name.",
    ],
    150: [
        "`all` now includes `train`. `train` without a name uses your strongest pet that isn't at max level.",
        "`announce` is a text command now (no / version), and `/download` appears as a slash command.",
    ],
    149: [
        "`/download` is now a slash command as well as `download <link>`.",
    ],
    148: [
        "`download <link>` fetches a video from a supported site and posts it in the channel. Videos over 10 minutes, or over the server's upload limit, are refused. One download per minute per person.",
    ],
    147: [
        "Bank tax: every 24 hours, a bank balance pays 2% for every 10 million it holds, up to 10%. Balances under 10 million aren't taxed.",
    ],
    146: [
        "Every 24 hours a random bounty (200k to 600k) goes on a random member for a random game. It's posted on the bounty board channel once one is set.",
    ],
    143: [
        "`history` is coloured: green for a win, red for a loss or a quit. It only records games, gambles and PvP matches now.",
        "Market channel: a reset or economy wipe deletes every message in it. The bounty board is cleared the same way.",
        "The bounty board shows the open bounties on members in a second embed under the server's three. Finishing a bounty no longer posts a message or lists its prize.",
        "Removed: gifts (`gift`, `gifts`, `opengift`), `halloffame` and its seasons, and `servergoal` / `servergoals`.",
        "`inviteboard` is now `leaderboard invites` (also `lb invites`).",
        "Updates post automatically once a build is live, and every server gets the newest build's changes once it sets an updates channel.",
    ],
    136: [
        "Updates are checked every two minutes while the bot runs, so a new build posts into the updates channel as soon as it's live, without a restart.",
        "`all` posts a wild pet it runs into (while exploring) as its own message, so you can fight it straight away.",
    ],
    100: [
        "`history [member]` shows your last 25 game rounds, five per page, with what you bet, what you got back and when. Use the Newer and Older buttons to page through. Only you can page your own history.",
        "History covers games from this build onwards. Each round counts the bet and every payout, including buttons pressed later.",
    ],
    99: [
        "Shop rotation: three shop items are featured each week, 25% off, the same for everyone on the server. They change every Monday (UTC) and show ⭐ in the shop.",
        "`event doublepay <hours>` (admins) doubles work and daily pay for a few hours. `event` shows what's running, `event stop` ends it.",
        "Pet trades: when a player is offered coins for a pet, they can counter once with a new price. The offerer then accepts or declines.",
        "Dashboard: the bulk price preview shows each change as a percentage and the average change, before anything is saved.",
    ],
    98: [
        "`gift @member <amount> [note]` wraps coins for someone. They see it with `gifts` and open it with `opengift` (one number, or all).",
        "Hall of fame: at the start of each month the top members are saved as that season's results. `halloffame` shows the last six months' top three.",
        "Server goal: admins set a weekly target with `servergoal <target>`. Reaching it pays everyone who played that week. `servergoals` shows progress.",
    ],
    97: [
        "Bounty board: three bounties a day, the same for everyone on a server. Finish one for its reward, finish all three for a bonus. Admins post it with `bountyboard #channel`, and `bounties` shows your progress. It resets at midnight UTC.",
        "Daily streak: claim `daily` on consecutive days for a growing bonus (+1x base rate per day in a row, up to 10 days). Miss a day and it starts again.",
    ],
    96: [
        "Invites: `invitereward <amount>` sets the coins paid for each member who joins through someone's invite (0 turns it off). A member who leaves and rejoins never pays twice.",
        "`inviteboard` shows the top inviters. `invitelog` (admins) shows recent joins. `log invites #channel` posts every invite join live, like the other logs.",
        "`undo` (admins) reverses your most recent add money, remove money or remove.",
        "`announce add #channel <minutes> <message>` posts a message on a timer (5 minutes to a week, up to 10 per server). `announce list` and `announce remove <id>` manage them.",
        "Dashboard: invites page (reward, leaderboard, recent joins), audit log page, command usage page, announcements page, and bulk price editing on the store with a review before saving.",
        "Dashboard: the overview refreshes itself every 30 seconds. Changes made from the dashboard need a login from the last 15 minutes. Sessions survive a bot restart.",
        "Dashboard security: login and change attempts are rate limited, sessions end after 30 minutes unused, the login asks only for your identity, and you can log out everywhere. Login attempts, refusals and logouts are posted to the audit log.",
        "Autosave files are encrypted when the BACKUP_KEY setting is set. Keep that key somewhere safe: without it the saves can't be read.",
        "Dashboard sessions are stored as hashes, so a copy of the bot's database can't be used to log in. Admins who were logged in once will need to log in again.",
        "Fixed: buttons on a game that already ended could be clicked again and pay out twice. Those clicks now get a reply instead.",
        "Fixed: the store page crashed when a price couldn't be read.",
        "The tutorial has a new Invites page and explains that admin removals can leave a bank in debt. `info` and the command list cover every new command.",
    ],
    95: [
        "New `doall` command: runs every income command at once (dig, fish, hunt, slut, work, crime, daily, collect, adventure, exploration) and lists each reply and what it gained in one message. Each command's cooldown still applies.",
        "Admins choose which roles can use doall with `doallroles add @role`, `doallroles remove @role` and `doallroles list`.",
    ],
    94: [
        "No more \"didn't respond in time\" on any game, shop, trade or prompt. Slow clicks are acknowledged while they work, and clicks that end without an answer are answered quietly.",
    ],
    93: [
        "Crash: cash out no longer times out (the click is acknowledged before the payment). A click after the round ended gets a reply instead of an error.",
        "Crash: the multiplier follows the clock, and screen updates don't pile up, so the game no longer slows down. A failed update doesn't end the round.",
    ],
    92: [
        "Fixed the bot failing to start: too many / commands. Free commands no longer register a / version while loading.",
        "Admin commands are prefix only now (alias, banmatch, clean leaderboard, cooldown, eternal merchant, exclusive, income, maximum, money audit, rate change, pet xpset, set currency). Same permissions, still on referee help.",
    ],
    91: [
        "Every pet has a hidden bonus to one income command (unicorns help work, frogs help collect, and the rest are spread across the income commands). Learn the mechanic from the tutorial.",
        "New `transmute` command: turn a pet into another pet of the same rarity for 10% of its price. Levels don't carry over.",
        "`petdex` has a rarity dropdown, one page per rarity.",
    ],
    90: [
        "Pet bonuses: each different pet rolls once, and bonuses from different pets all stack. Duplicates don't roll again, and the within-pet stacking from build 89 is removed.",
    ],
    89: [
        "Fixed selling a pet showing \"didn't respond in time\": the sale is acknowledged straight away.",
        "The sell button shows the currency emoji properly.",
        "Exploration and adventure show the coins your pet added instead of a percentage.",
        "Pet bonuses stack: after one pays, that pet's next roll is less likely (halved each time, up to 10 in one command).",
    ],
    88: [
        "Exploration and adventure pay more if you own a pet: your best pet adds 15% (Common) up to 30% (Legendary and Exotic) to the pay.",
        "Info and tutorial text updated: pet bonus and pet spawn details, pet limit, trade rules, and removed commands that don't exist.",
    ],
    87: [
        "Fixed `gauntlet` showing an object address instead of its message when there aren't enough players who can pay.",
        "Can't-join and can't-start replies in game lobbies, races and the gauntlet are private. After one, you wait 10 seconds before the next.",
    ],
    86: [
        "Rarity odds are back to the original rates. Finds roll the rarity first, then a pet from that rarity.",
    ],
    85: [
        "Eight new pets: Turtle, Duck, Snail and Chick (Common), Hedgehog and Pig (Uncommon), Otter and Koala (Rare), Lion (Epic).",
        "Rarity odds are unchanged. A find rolls the rarity first, then picks a pet from that rarity, so each new pet shares its rarity's chance.",
    ],
    84: [
        "Natural wild pet spawns tag the member whose message brought the pet in. They get 10 seconds to fight it before anyone else can.",
    ],
    83: [
        "Wild pets spawn naturally from chat: every message has a 1 in 500 chance to bring one into the channel, and each channel gets at most one every 2 hours.",
    ],
    82: [
        "`referee help` lists its sections from the fewest words to the most.",
    ],
    81: [
        "Code cleanup: unused imports and variables removed. No change to how the bot plays.",
    ],
    80: [
        "Income channels: a channel blocked with `incomechannel` now allows income commands after 30 seconds with no chat in it. Commands, bots and Bakus don't count as chat.",
    ],
    79: [
        "Pets no longer have a base armour stat. Armour in pet duels now only comes from pet gear from the shop (and wild pet armour).",
    ],
    78: [
        "New `resend` command (type `,resend`) re-posts your unfinished game messages, including gauntlets, with working buttons.",
    ],
    77: [
        "New `incomechannel` admin command blocks income commands (work, daily, fish, dig, hunt, crime, slut, adventure, collect, exploration, rob) in a channel. Run it again on the same channel to unblock it.",
        "New `incomemessage` admin command sets the private message a member gets when they use an income command in a blocked channel. Use {command} and {channel} in the text, or `reset` to go back to the default.",
        "Cooldown reminders are sent as a DM when the cooldown is up. If DMs are closed, the reminder is posted in the channel instead.",
    ],
    76: [
        "The exclusive market updates straight away when a shop price or the base rate changes.",
        "The chart is a weekly report with the top 3 in each category.",
    ],
    75: [
        "New `tutorial` admin command posts a tutorial panel in a channel. Pick a topic from the dropdown and only you see the answer. Topics cover income, pets, the market, the shop, the bank, every game, examples and channel rules.",
    ],
    74: [
        "BAN match: teams and Outlaws can use every PvP command (duels, card and dice duels, odd or even, nim, closest, quick draw, rock paper scissors, gauntlet, pet duels). Dead Outlaws still can't.",
    ],
    73: [
        "Every command that needs permissions is in `referee help`, not `help`. This includes `pet grant`, `payrule` and `banmatch`.",
    ],
    72: [
        "The BAN match and pay limit admin commands are in `referee help` instead of `help`.",
    ],
    71: [
        "New `banmatch` admin event: two teams of up to 7 and an Outlaws team, a deadline, a target item and a prize. Teams and Outlaws can't gamble with commands (except Russian roulette), teammates can send money once a day, and only designated robbers can rob.",
    ],
    70: [
        "New `chart` command: the last 7 days of money, showing who gained and lost the most, and which commands are the most profitable for the house and for players.",
    ],
    69: [
        "Animations added to the player-vs-player games: dice duel, card duel, odd or even, closest, nim, rock paper scissors, duels and pet duels. Gauntlet rounds pause to show they're resolving.",
    ],
    68: [
        "Over-limit payments now give a warning first. Set how many warnings come before the penalty with `payrule warnings <count>` (default 1).",
    ],
    67: [
        "New `payrule` admin command: limit each payment to a base amount plus a percent of the receiver's net worth. Turn it on or off, and change the base, percent and penalty.",
        "`pay` works as an alias of `give`.",
    ],
    66: [
        "Only the race bet menus are private to the player. Other replies are public again.",
    ],
    65: [
        "Replies to your own button and menu presses are only visible to you: errors, sold-out notices, lobby and cooldown replies.",
    ],
    64: [
        "Race betting: the Place bet prompts, the bet confirmation and bet errors are only visible to you.",
    ],
    63: [
        "`pet give @player <pet>` now sends an offer. The receiver accepts or declines, and the pet only leaves you when they accept.",
        "The old free admin command is now `pet grant`.",
    ],
    62: [
        "Gauntlet: the boss's health, attack and armour grow with the number of challengers.",
        "Gauntlet: weapons and armour wear down, and break and switch to the next best item.",
        "Gauntlet: the boss gets an 8% bonus on their winnings for taking the hits.",
    ],
    61: [
        "Gauntlet is reworked: one random player is the boss with double stats, and everyone else fights them at once.",
        "When the boss falls, the survivors fight each other from where they stand. The minimum is now 3 players.",
    ],
    60: [
        "Every house game takes an extra 2% of its winnings.",
        "Payout multipliers are no longer shown in games, race odds or info. Bets, pots and results still show coins.",
        "Info describes payouts in general terms instead of exact numbers.",
        "Russian roulette: `rr all solo` works. `solo` can go anywhere after the bet.",
    ],
    59: [
        "New updates channel: set it with `log updates #channel`. Each new build posts what changed.",
    ],
    58: [
        "The Anvil and Pet Pouch are in the shop under \"Roles & more\". The Anvil was hidden before.",
        "The market Buy dropdown shows the currency icon instead of raw emoji text.",
        "Commands that take a member accept a user ID, e.g. `,rob 149137185856894157`.",
    ],
    57: [
        "`info` covers 24 more commands: dig, fish, hunt, collect, train, bank, shop, repair, pet sell, wishlist, trade, market and roll.",
        "`info` shows \"Skip the lobby\" only for games that have a lobby.",
        "The crash info shows the real cash-out cap.",
    ],
    56: [
        "Market buy dropdown: buy the exclusive item or any player's listing from one menu.",
        "Market purchase messages are cleared when the market resets.",
    ],
    55: [
        "Exotic pets: bought exotics stay unlocked after an autosave restore, and show as market-only in petdex.",
        "Admins can create Exotic pets with `pet add` and `pet move`.",
        "Exotic pets no longer appear as wild race lanes.",
    ],
    54: [
        "Race bet button responds straight away, so it no longer times out.",
        "Exotic pets have race, train and work bonus values.",
    ],
    53: [
        "`referee help` splits long lists across pages so it doesn't fail.",
    ],
    52: [
        "Channel locks: `lock` and `unlock` stop all commands in a channel.",
        "`block` and `unblock` stop one command in one channel. `blocked` lists them.",
        "The chat cooldown only applies in the general chat channel.",
        "Fixed the pet race error for Exotic pets.",
    ],
}

# The current build is always the newest entry above, so adding a changelog entry is the only step a new zip needs.
BUILD = max(CHANGELOG)
