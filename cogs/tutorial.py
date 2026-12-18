"""A tutorial panel: post it in a channel and players pick a topic from the dropdown. Each reply is only visible to
the person who picked it."""
import discord
from discord import app_commands
from discord.ext import commands

import config
from game_info import CATEGORIES, GAMES

PANEL_TEXT = ("Pick a topic below to learn how things work. Only you can see your answer.\n"
              "Games have a full explanation with examples under **Games: how to play**.")


_PET_LOW = f"{min(config.PET_PAY_BOOST.values()):.0%}"
_PET_HIGH = f"{max(config.PET_PAY_BOOST.values()):.0%}"


def _page(title: str, body: str, color=discord.Color.blurple()) -> discord.Embed:
    return discord.Embed(title=title, description=body[:4096], color=color)


def _topics(p: str) -> dict[str, tuple[str, str, callable]]:
    """key -> (label, description, builder). Builders return a list of embeds (Discord allows up to 10)."""
    def static(title, body):
        return lambda: [_page(title, body)]

    getting_started = (
        "Welcome! You start with coins in your **cash** and your **bank**.\n"
        f"• `{p}money` shows your balance. `{p}inventory` shows your items and pets.\n"
        "• Earn coins with the income commands, then spend them in the shop or gamble them.\n"
        f"• Prefix commands start with `{p}`. Many commands also work as `/` slash commands.\n"
        f"• `{p}info <name>` explains any command or game, e.g. `{p}info blackjack`.\n"
        f"• `{p}help` lists the everyday commands. Staff commands are in `{p}referee help`.")

    income = (
        "Income commands pay coins. Each one has its own cooldown, so you can't spam it.\n"
        f"• `{p}work` and `{p}daily`: the everyday earners. Daily is once a day.\n"
        f"• `{p}collect`: role income, paid for each role you have that's off cooldown.\n"
        f"• `{p}crime` and `{p}slut`: risky earners. You can win a lot or lose some coins.\n"
        f"• `{p}dig`, `{p}fish`, `{p}hunt`: earn by going out. `{p}hunt` is the riskiest.\n"
        f"• `{p}exploration` and `{p}adventure`: go out for coins. Your best pet adds to their pay. Exploring can find pets.\n"
        f"• `{p}train <pet>`: train a pet for coins. Rarer pets earn more.\n"
        f"• `{p}rob @member`: take some of someone's cash. Their bank is safe.\n"
        f"• `{p}chatmoney`: members earn a little for chatting, once per cooldown. Admins set it with `{p}chatmoney set`.\n"
        f"⭐ `{p}all`: runs every income command at once and lists each result. Only roles admins choose can use it.\n\n"
        "Income commands in the general chat wait until it has been quiet. In a channel an admin has blocked for income, "
        "they open after 30 seconds with no chat.\n"
        f"`{p}info <command>` shows the cooldown and what each command pays.")

    pets = (
        "Pets are found while exploring, from wild pets that wander into busy chat, and from the pet merchant.\n"
        f"• `{p}pets` lists your pets. `{p}petdex` shows every pet by rarity, and which ones you have.\n"
        f"• Every pet has a hidden bonus to one income command. While you own it, that command pays a little more. Bonuses from different pets stack, and each pet counts once however many copies you have.\n"
        f"• `{p}transmute <pet> to <new pet>`: turn a pet into another of the same rarity for 10% of its price. The new pet starts at level 1.\n"
        f"• Exploring can find a wild pet. Beat it in a duel to tame it. Wild pets in chat are fought the same way, and the member whose message brought one in gets the first 10 seconds.\n"
        "• A pet levels up with XP from races, duels and training. Higher levels are stronger.\n"
        "• Rarity matters: Common → Uncommon → Rare → Epic → Legendary → Exotic. Exotic pets can't be found, only bought in the exclusive market.\n"
        f"• Your best pet adds {_PET_LOW} to {_PET_HIGH} to exploration and adventure pay, by its rarity.\n"
        f"• `{p}pet favourite <pet>`: protects a pet. Favourites can't be sold, traded or given away.\n"
        f"• `{p}pet give @member <pet>`: offers a pet to a member. It only leaves you when they accept.\n"
        f"• `{p}pet sell <pet>`: sells to the merchant for part of its price.\n"
        f"• `{p}pet xp` shows how XP works on this server. `{p}pet duel` and `{p}race` put pets to use.\n"
        f"• You can hold {config.PET_LIMIT} pets at once (duplicates count). A Pet Pouch from the shop holds 2 more.\n"
    )

    roles = (
        "Some roles come with perks. Admins choose which roles get them.\n"
        "• **Server boosters** get a better chance of finding Epic and Legendary pets, both while exploring and at the pet merchant. "
        f"They can also use `{p}all`, which runs your income commands at once.\n"
        "• **Kakerou members** get the same boost to finding Epic and Legendary pets.\n"
        f"• `{p}collect` pays income from your roles.\n")

    market = (
        f"• **Pet merchant:** `{p}pet merchant` shows pets for sale. Offers change over time.\n"
        f"• **Player market:** `{p}market sell <pet> <price>` lists a pet at your price. `{p}market list` shows the listings.\n"
        f"• `{p}market buy <number>` buys one. `{p}market cancel <number>` takes your listing back.\n"
        "• **Exclusive market:** rotates on a timer in its own channel. Press **Buy** for a dropdown of everything for sale.\n"
        f"• **Trading:** `{p}trade @member <your pet> for <their pet of the same rarity, or coins>`. They have a short time to accept.\n"
        f"• **Wishlist:** `{p}wish <pet>` gets you tagged when that pet goes on sale. `{p}wishlist` shows your list.")

    shop = (
        f"• `{p}shop` opens the store, with tabs for weapons, armour, pet gear and roles & more.\n"
        f"• `{p}buy <item>` buys something. `{p}item info <item>` explains it first.\n"
        "• Weapons add to your attacks and armour reduces the damage you take, in games and fights.\n"
        "• Gear wears down as you use it. When it breaks, your next-best item takes its place.\n"
        f"• `{p}repair <item>` fixes worn gear. You need an **Anvil** for it, and it costs more the more worn the item is.\n"
        "• Pet gear helps your pets in fights. The Pet Pouch adds pet slots.")

    bank = (
        f"• `{p}deposit <amount>` and `{p}withdraw <amount>` move coins between cash and bank.\n"
        "• Cash can be robbed. The bank can't be.\n"
        "• If admins remove money you don't have, the bank can go negative. That's debt: depositing pays it off, and you can't withdraw until it's cleared.\n"
        f"• `{p}give @member <amount>` sends cash to a member. Amounts can be `500`, `2k`, `1.5m`, `half` or `all`.\n"
        "• Admins can limit how much one payment can send. If it's on, going over the limit gets you a warning first.\n"
        f"• `{p}money` shows your cash, bank and net worth. `{p}leaderboard` ranks members. `{p}rate` shows the base rate.")

    invites = (
        "Bring friends in and get paid for it.\n"
        f"• Share your invite link. When someone joins through it, you get the reward admins set for each join.\n"
        f"• A member who leaves and rejoins never pays out again.\n"
        f"• `{p}leaderboard invites` shows who has brought in the most people.\n"
        "• The bot needs to read invites for this to work, so tell an admin if rewards aren't paying out.")

    def games_for(categories):
        out = []
        for cat in categories:
            for name in CATEGORIES.get(cat, []):
                g = GAMES.get(name)
                if g:
                    out.append((name, g))
        return out

    def game_embeds(categories, heading):
        items = games_for(categories)
        embeds, fields = [], []
        for name, g in items:
            value = f"`{p}{g['usage']}`\n{g.get('about', '')}"
            fields.append((g["title"], value[:1024]))
        for i in range(0, len(fields), 10):
            e = _page(heading if i == 0 else f"{heading} (cont.)", "", discord.Color.gold())
            for title, value in fields[i:i + 10]:
                e.add_field(name=title[:256], value=value, inline=False)
            embeds.append(e)
        return embeds

    examples = [
        ("Income", ["work", "daily"]),
        ("Casino", ["blackjack", "roulette", "coinflip", "slot machine"]),
        ("Pets", ["race", "pet duel"]),
        ("Against others", ["duel", "gauntlet"]),
    ]

    def example_embeds():
        e = _page("Examples to try", "", discord.Color.green())
        for heading, names in examples:
            lines = []
            for n in names:
                g = GAMES.get(n)
                if g:
                    lines.append(f"`{p}{g['usage']}`: {g.get('about', '').split('. ')[0]}")
            if lines:
                e.add_field(name=heading, value="\n".join(lines)[:1024], inline=False)
        e.add_field(name="Quick tips",
                    value=f"`{p}blackjack solo 500` plays straight away with no lobby.\n"
                          f"`{p}rr all solo` plays Russian roulette with all your cash.\n"
                          f"Bets can be `500`, `2k`, `1.5m`, `half` or `all`.", inline=False)
        return [e]

    def commands_embeds():
        e = _page("Command list", "", discord.Color.greyple())
        for cat, names in CATEGORIES.items():
            e.add_field(name=cat, value=", ".join(f"`{p}{n}`" for n in names)[:1024] or "—", inline=False)
        return [e]

    channels = (
        "Admins can control the channels:\n"
        f"• `{p}lock` stops every command in a channel. `{p}unlock` opens it again.\n"
        f"• `{p}block #channel <command>` stops one command in one channel. `{p}blocked` lists them.\n"
        f"• `{p}incomechannel #channel` blocks income commands in a channel. It opens after 30 seconds with no chat.\n"
        "• The general chat has a cooldown: income commands wait until the chat has been quiet.\n"
        f"• Staff and admin commands are in `{p}referee help`.")

    return {
        "start": ("Getting started", "The basics for a new player", static("Getting started", getting_started)),
        "income": ("Income commands", "How to earn coins", static("Income commands", income)),
        "pets": ("Pets", "Finding, raising, giving and selling pets", static("Pets", pets)),
        "market": ("Market & trading", "Buying, selling and trading pets", static("Market & trading", market)),
        "shop": ("Shop & gear", "Items, weapons, armour and repairs", static("Shop & gear", shop)),
        "bank": ("Bank & money", "Deposits, paying people and limits", static("Bank & money", bank)),
        "games": ("Games: how to play", "Every game with its command and rules",
                  lambda: game_embeds(["Casino", "Cards", "Dice", "Risk"], "🎰 Games")),
        "others": ("Games against others", "Duels and other player-vs-player games",
                   lambda: game_embeds(["Against others"], "⚔️ Against others")),
        "examples": ("Examples to try", "Commands you can copy and try", example_embeds),
        "commands": ("Command list", "Every command, grouped", commands_embeds),
        "roles": ("Roles", "Booster and Kakerou membership perks", static("Roles", roles)),
        "channels": ("Channel rules", "Locks, blocked commands and the chat cooldown", static("Channel rules", channels)),
        "invites": ("Invites", "Rewards for bringing members in", static("Invites", invites)),
    }


class TutorialSelect(discord.ui.Select):
    def __init__(self, bot):
        self.bot = bot
        options = [discord.SelectOption(label=label, value=key, description=desc)
                   for key, (label, desc, _build) in _topics(",").items()]
        super().__init__(placeholder="Choose what to learn about", custom_id="tutorial:topic", options=options)

    async def callback(self, interaction: discord.Interaction):
        prefix = self.bot.db.prefix(interaction.guild.id) if interaction.guild else ","
        topics = _topics(prefix)
        key = self.values[0]
        _label, _desc, build = topics[key]
        embeds = build()[:10]
        await interaction.response.send_message(embeds=embeds, ephemeral=True)


class TutorialView(discord.ui.View):
    """Persistent: the dropdown keeps working after a restart."""
    def __init__(self, bot=None):
        super().__init__(timeout=None)
        self.add_item(TutorialSelect(bot))


class Tutorial(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_command(name="tutorial", description="Post the tutorial panel in a channel")
    @commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(channel="Channel to post the panel in (this one if left out)")
    async def tutorial(self, ctx: commands.Context, channel: discord.TextChannel | None = None):
        if not ctx.author.guild_permissions.administrator:
            return await ctx.send("You need the Administrator permission to post the tutorial.")
        channel = channel or ctx.channel
        topics_view = TutorialView(self.bot)
        embed = discord.Embed(title="📘 How to play", description=PANEL_TEXT, color=discord.Color.blurple())
        await channel.send(embed=embed, view=topics_view)
        if channel != ctx.channel:
            await ctx.send(f"Tutorial posted in {channel.mention}.")


async def setup(bot):
    await bot.add_cog(Tutorial(bot))
    bot.add_view(TutorialView(bot))     # so the dropdown still works after a restart
