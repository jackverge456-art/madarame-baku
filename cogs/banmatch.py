"""The BAN match commands (rules in banmatch.py, buttons in banviews.py):
banmatch: admins set it up. banref: referees run the games. protoporpos: what players can use."""
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

import activegames
import banlog
import banmatch as BM
import banviews
from cogs.shop import find_item, find_role
from config import fmt
from utils import resolve_amount

NO_MENTIONS = discord.AllowedMentions.none()
NO_ADMIN = "You need the Administrator permission for that."
DEFAULT_TEAM_START = 10_000_000


# ---------------------------------------------------------------- the guide, posted like the tutorial

def guide_topics(p: str, st: dict, g: int) -> dict[str, tuple[str, str, str]]:
    """key -> (label, short description, text). The numbers come from the match that is running (or the last one)."""
    A, B, O = (BM.NAMES[t] for t in BM.SIDES)
    item = BM.item_name(st)
    where = f"any channel except <#{st['channel_id']}>" if st.get("channel_id") else "any channel except the announcements one"
    low = fmt(st["min_bet"], g) if st.get("min_bet") else "a minimum set by the admins"
    games = st.get("daily_matches", 1)
    fund = fmt(st.get("team_start") or DEFAULT_TEAM_START, g)
    return {
        "win": ("How to win", "The four ways the match can end", (
            f"• **Get the item:** the first team whose **leader** owns **{item}** wins.\n"
            f"• **Money:** if time runs out, the team whose leader has the most money wins (cash and bank). Only the leader's "
            "money counts, so send yours to them.\n"
            "• **Elimination:** if everyone on one team is eliminated, the other team wins.\n"
            "• **The Protoporos nightmare:** a best of three that decides everything. See its own topic.\n\n"
            f"Only {A} and {B} can win. {O} can't.\n"
            "Everyone on the winning team gets an equal share of the prize. Disqualified players get nothing.")),
        "teams": ("Teams", "Who is on which side, and leaders", (
            "• **Only people who sign up play.** Press **I want to play** when sign-ups open.\n"
            f"• The {BM.TEAM_SIZE * 2} richest who sign up (by bank) choose **{A}** or **{B}**, richest first. Each team holds "
            f"{BM.TEAM_SIZE}. Admins can also put people on a side themselves.\n"
            f"• The others who sign up are in **{O}**. Anyone who isn't playing can join them at any time with "
            f"`{p}protoporpos join`, until the Outlaws are defeated.\n"
            "• Admins choose the leaders of the two teams.\n"
            f"• The Outlaws vote for a leader and co-leader on day 2 with `{p}protoporpos vote @player`. Most votes leads, second "
            "place is co-leader.\n"
            f"• If a team's leader is out and others are left, the team stays in and votes for a new leader with "
            f"`{p}protoporpos vote @player`. Until the vote ends, the co-leader leads, or else the richest player left.")),
        "money": ("Money", "Starting money, earning and sending", (
            "• Your own money is **put aside** when the match starts and comes back when it ends. Match money is separate.\n"
            f"• Each team starts with **{fund}**, split equally between its players. The Outlaws start with nothing.\n"
            f"• Everyone can earn with the income commands. {A} and {B} players also get the BAN role's daily pay with `{p}collect`.\n"
            f"• You can send money to your own side **once a day** with `{p}give @player <amount>`, and to nobody else.\n"
            "• The daily bank tax is paused for players, so saving up in the bank is safe.\n"
            "• Trading, gifts, and selling pets are closed for players until the match ends.")),
        "gambles": ("Gambling", "Which games count, and the stakes", (
            f"• Casino commands are closed. Only two kinds of game count. Play them in {where}:\n"
            f"  1. **Russian roulette** against other players: `{p}rr <bet> [bullets]`.\n"
            f"  2. **Your own match:** `{p}protoporpos match @player <stake>`. Play any game you agree on, then both press who won. It pays "
            f"out {banlog.REVIEW_SECONDS // 60} minutes after the loser confirms.\n"
            "• You don't need a referee, but they see every game and can undo it. They decide when you don't agree, when one player "
            f"keeps beating the same opponent, when someone loses {banlog.BIG_STAKE}% or more of their money in a day this way, or when "
            f"an Outlaw loses. If no referee decides within {banlog.HELD_SECONDS // 60} minutes, the stakes go back.\n"
            f"• The same two players can run {banlog.PAIR_LIMIT} matches a day without a referee. Russian roulette has no limit.\n"
            f"• The smallest stake is **{low}**.\n"
            "• There have to be players from different sides, and everyone presses **Ready** to agree to the stakes.\n"
            f"• {A} and {B} each have to play at least **{games}** game{'s' if games != 1 else ''} a day. The Outlaws' leader has to "
            "play at least one every 2 days.\n"
            "• Working together with another side, or losing on purpose, gets the game nullified and the players disqualified.")),
        "outlaws": ("The Outlaws", "All or nothing", (
            "• An Outlaw can only gamble **everything they have**. The other players match that stake.\n"
            "• An Outlaw who loses it all is **dead** and out of the match.\n"
            "• Their leader has to play at least one game every 2 days. If the leader dies, the co-leader has to.\n"
            "• If the leader and co-leader are both dead, the Outlaws have lost.\n"
            "• They **can't win** the match. They're there to take the teams' money and knock players out.")),
        "lives": ("Staking lives", "Eliminating each other", (
            "• Before a game starts, any player at the table can press **Stake lives**.\n"
            "• It only counts if **everyone** presses Ready after that. Nobody's life is staked without their agreement.\n"
            "• Whoever loses is eliminated as well as losing their stake. Money they still have goes to their side's leader.\n"
            "• In Russian roulette, everyone who is hit is eliminated. In other games, staking lives takes a referee.\n"
            f"• If **{A}** or **{B}** loses its leader this way, every player left on the team loses **{BM.LEADER_FINE}%** of their money.")),
        "robbing": ("Robbing", "Who can rob, and when", (
            f"• Only robbers picked by their side's leader can rob. A leader picks up to {BM.MAX_ROBBERS}: `{p}protoporpos robber @player`.\n"
            "• You can't rob your own side or people outside the match.\n"
            f"• Nobody can be robbed at a game table, during a game, or for {BM.ROB_SAFE_SECONDS // 60} minutes after it's paid.")),
        "nightmare": ("The Protoporos nightmare", "The best of three", (
            "**It starts when both are true:**\n"
            "• The Outlaws are defeated.\n"
            f"• The second richest team has at least {BM.NIGHTMARE_SHARE:.0%} of the richest team's money (leaders' money).\n\n"
            "**Then:**\n"
            f"1. The richest team's leader picks 3 games: `{p}protoporpos games <game>, <game>, <game>`\n"
            f"2. Both leaders pick 3 players, in order: `{p}protoporpos players @one @two @three`\n"
            "3. The players face each other, one game each. First team to win 2 games wins Protoporos.\n\n"
            "Duels and the other PvP commands are open for it. From then on the item, the money and the deadline no longer matter.")),
    }


def guide_embed(p: str, st: dict, g: int) -> discord.Embed:
    running = bool(st.get("active"))
    e = discord.Embed(title="⚔️ The BAN match", color=discord.Color.gold(), description=(
        f"Everyone who signs up is split into **{BM.NAMES['A']}**, **{BM.NAMES['B']}** and **{BM.NAMES['O']}**. Play the other sides, "
        "build up your leader's money, and be the first to get the item.\n\nPick a topic below to read the rules. Only you can "
        "see your answer."))
    if st.get("item"):
        e.add_field(name="Item to get", value=BM.item_name(st))
        e.add_field(name="Prize", value=fmt(st["prize"], g) if st["prize"] else "None")
        e.add_field(name="Smallest stake", value=fmt(st.get("min_bet", 0), g))
    if running and st.get("end"):
        e.add_field(name="Ends", value=f"<t:{int(st['end'])}:R>")
    if st.get("channel_id"):
        e.add_field(name="Where to play", value=f"Any channel except <#{st['channel_id']}>")
    e.set_footer(text=f"Player commands: {p}protoporpos")
    return e


class GuideSelect(discord.ui.Select):
    def __init__(self, bot):
        self.bot = bot
        super().__init__(placeholder="Choose what to read about", custom_id="banmatch:guide", options=[
            discord.SelectOption(label=label, value=key, description=short)
            for key, (label, short, _text) in guide_topics(",", {}, 0).items()])

    async def callback(self, interaction: discord.Interaction):
        g, db = interaction.guild.id, self.bot.db
        label, _short, text = guide_topics(db.prefix(g), await db.ban_get(g) or {}, g)[self.values[0]]
        await interaction.response.send_message(
            embed=discord.Embed(title=label, description=text, color=discord.Color.gold()), ephemeral=True)


class GuideView(discord.ui.View):
    """Persistent: the dropdown keeps working after a restart."""

    def __init__(self, bot):
        super().__init__(timeout=None)
        self.add_item(GuideSelect(bot))


class ConfirmStart(discord.ui.View):
    def __init__(self, author_id: int):
        super().__init__(timeout=120)
        self.author_id, self.ok = author_id, False

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.author_id:
            return True
        await interaction.response.send_message("Only the admin who typed the command can confirm it.", ephemeral=True)
        return False

    @discord.ui.button(label="Open sign-ups", style=discord.ButtonStyle.danger)
    async def yes(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.ok = True
        await interaction.response.defer()
        self.stop()

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def no(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()
        self.stop()


class BanMatch(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def admin(self, ctx) -> bool:
        if ctx.author.guild_permissions.administrator:
            return True
        await ctx.send(NO_ADMIN, ephemeral=False)
        return False

    async def say(self, ctx, text: str):
        await ctx.send(text, ephemeral=False, allowed_mentions=NO_MENTIONS)

    # ------------------------------------------------------------ admins

    @commands.hybrid_group(name="banmatch", description="Run the BAN match team event")
    @commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    async def banmatch(self, ctx: commands.Context):
        if await self.admin(ctx):
            await self.status(ctx)

    @banmatch.command(name="start", description="Open sign-ups for a BAN match")
    @commands.guild_only()
    @app_commands.describe(days="How long it lasts (usually 7)", item="The item that wins it", channel="Where sign-ups and announcements go. Games work in every other channel",
                           prize="Coins split between the winning team (0 for none)",
                           team_start="Coins each team starts with, split between its players (default 10,000,000)",
                           min_bet="The smallest stake in a game", daily_matches="Games each team has to play a day")
    async def start(self, ctx: commands.Context, days: commands.Range[int, 1, 30], item: str,
                    channel: Optional[discord.TextChannel] = None, prize: commands.Range[int, 0, 10**15] = 0,
                    team_start: commands.Range[int, 0, 10**12] = DEFAULT_TEAM_START,
                    min_bet: Optional[commands.Range[int, 1, 10**12]] = None,
                    daily_matches: commands.Range[int, 1, 50] = 1):
        if not await self.admin(ctx):
            return
        g, db = ctx.guild.id, self.bot.db
        if (await db.ban_get(g) or {}).get("active"):
            return await self.say(ctx, "A BAN match is already running. `banmatch stop` ends it.")
        item_id = find_item(item)
        label = BM.item_name({"item": item_id})
        if item_id is None:         # not an item, so maybe a role the shop sells, like Kaiser
            role = find_role(ctx.guild, dict(await db.shop_items(g)), item)
            if role is None:
                return await self.say(ctx, f"The shop doesn't sell `{item}`. Put names with spaces in quotes.")
            if not ctx.guild.me.guild_permissions.manage_roles or role >= ctx.guild.me.top_role:
                return await self.say(ctx, f"I can't give out {role.mention}, so nobody could buy it. I need Manage Roles, and my "
                                           "role has to be above it.")
            item_id, label = f"role:{role.id}", f"👑 {role.name}"
        channel = channel or ctx.channel
        mine = channel.permissions_for(ctx.guild.me)
        if not (mine.view_channel and mine.send_messages and mine.embed_links):
            return await self.say(ctx, f"I can't post in {channel.mention}. I need View Channel, Send Messages and Embed Links there.")
        share = team_start // BM.TEAM_SIZE
        min_bet = min_bet or max(1, min(db.settings(g)["base_rate"] * 5, share or 10**12))
        if share and min_bet > share:
            return await self.say(ctx, f"With {BM.TEAM_SIZE} players on a team, each starts with {fmt(share, g)}. The smallest stake "
                                       "has to be lower than that.")
        view = ConfirmStart(ctx.author.id)
        prompt = await ctx.send(embed=discord.Embed(title="⚔️ Open sign-ups for the BAN match?", color=discord.Color.orange(), description=(
            f"**{days} days**. Win item: **{label}**. Prize: {fmt(prize, g)}.\n"
            f"Sign-ups and announcements go in {channel.mention}. Games can be played in **every other channel**, but not there.\n"
            f"Each team starts with {fmt(team_start, g)}. Smallest stake: {fmt(min_bet, g)}. Games per team per day: {daily_matches}.\n\n"
            "• People sign up with a button, and nobody else is in the match. Sign-ups close after "
            f"{BM.SIGNUP_SECONDS // 3600} hours, or earlier with `banmatch teams`.\n"
            "• Then the 14 richest who signed up pick a team. The match starts a few minutes after the last pick, "
            "once everyone's open games are finished.\n"
            "• At the start, **every player's cash, bank and debt are put aside** and come back when the match ends. Money they earn in "
            "the match doesn't carry over.\n"
            "• You can't play in it yourself. Referees (`banmatch referee @user`) can sign up like anyone else.")), view=view)
        await view.wait()
        try:
            await prompt.edit(view=None)
        except discord.HTTPException:
            pass
        if not view.ok:
            return await self.say(ctx, "The BAN match wasn't started.")
        problem = await BM.start(self.bot, ctx.guild, ctx.author.id, days, item_id, channel.id, prize, team_start, min_bet,
                                 daily_matches, label)
        if problem:
            return await self.say(ctx, problem)
        await banviews.post_signup(self.bot, ctx.guild, channel)
        p = db.prefix(g)
        await self.say(ctx, f"Sign-ups are open in {channel.mention} for {BM.SIGNUP_SECONDS // 3600} hours. Then team picking "
                            "starts by itself.\n"
                            f"• `{p}banmatch add @user tipa` (or `azura`, `outlaws`) puts someone in yourself, and `{p}banmatch remove "
                            "@user` takes them out.\n"
                            f"• `{p}banmatch referee @user` adds a referee, `{p}banmatch reflog #channel` shows them every game, and `{p}banmatch guide #channel` posts the rules.\n"
                            f"• `{p}banmatch teams` closes sign-ups early.")
        await self.bot.audit(g, f"⚔️ {ctx.author.mention} opened sign-ups for a BAN match.")

    @banmatch.command(name="teams", description="Close the BAN match sign-ups and start the team picking")
    @commands.guild_only()
    async def teams(self, ctx: commands.Context):
        if await self.admin(ctx):
            await self.say(ctx, await banviews.close_signups(self.bot, ctx.guild) or "Sign-ups are closed. Team picking has started.")

    @banmatch.command(name="leader", description="Make someone the leader of their side")
    @commands.guild_only()
    async def leader(self, ctx: commands.Context, member: discord.Member):
        if await self.admin(ctx):
            await self.say(ctx, await BM.set_leader(self.bot, ctx.guild, member.id, "leader"))

    @banmatch.command(name="coleader", description="Make someone the co-leader of their side")
    @commands.guild_only()
    async def coleader(self, ctx: commands.Context, member: discord.Member):
        if await self.admin(ctx):
            await self.say(ctx, await BM.set_leader(self.bot, ctx.guild, member.id, "coleader"))

    @banmatch.command(name="robber", description="Allow or stop someone from robbing during the BAN match")
    @commands.guild_only()
    async def robber(self, ctx: commands.Context, member: discord.Member):
        if await self.admin(ctx):
            await self.say(ctx, await BM.toggle_robber(self.bot.db, ctx.guild, member.id))

    @banmatch.command(name="referee", description="Make someone a BAN match referee, or remove them")
    @commands.guild_only()
    async def referee(self, ctx: commands.Context, member: discord.Member):
        if not await self.admin(ctx):
            return
        g, db = ctx.guild.id, self.bot.db
        async with BM.LOCKS[g]:
            mine = (await db.ban_members(g)).get(member.id)
            if mine is not None and mine["ref"]:
                await db.ban_member_set(g, member.id, ref=0)
                if mine["team"] == BM.REFEREE:
                    await db.ban_member_drop(g, member.id)
                return await self.say(ctx, f"{member.display_name} is no longer a referee.")
            if mine is not None:
                await db.ban_member_set(g, member.id, ref=1)
            else:
                await db.ban_member_set(g, member.id, team=BM.REFEREE, ref=1)
        await self.say(ctx, f"{member.display_name} is now a referee. They can also play, but not decide games their own side is in. "
                            f"Their commands: `{db.prefix(g)}banref`")

    @banmatch.command(name="reflog", description="Choose the channel where referees see every BAN match game")
    @commands.guild_only()
    async def reflog(self, ctx: commands.Context, channel: Optional[discord.TextChannel] = None):
        if not await self.admin(ctx):
            return
        channel = channel or ctx.channel
        mine = channel.permissions_for(ctx.guild.me)
        if not (mine.view_channel and mine.send_messages and mine.embed_links):
            return await self.say(ctx, f"I can't post in {channel.mention}. I need View Channel, Send Messages and Embed Links there.")
        await self.bot.db.ban_set(ctx.guild.id, ref_log=channel.id)
        await self.say(ctx, f"Every BAN match game shows up in {channel.mention}, with buttons to decide it or call it off. "
                            "Keep the channel private to referees.")

    @banmatch.command(name="add", description="Put someone in the BAN match: tipa, azura or outlaws")
    @commands.guild_only()
    async def add(self, ctx: commands.Context, member: discord.Member, team: str):
        if not await self.admin(ctx):
            return
        g, db = ctx.guild.id, self.bot.db
        side = {"tipa": "A", "azura": "B", "outlaws": "O", "outlaw": "O"}.get(team.strip().lower())
        if side is None:
            return await self.say(ctx, "The side is `tipa`, `azura` or `outlaws`.")
        async with BM.LOCKS[g]:
            st, members = await db.ban_get(g), await db.ban_members(g)
            if st and st["active"] and st.get("phase") == "signup":
                mine = members.get(member.id, {}).get("team")
                if member.bot or member.id == st["host"]:
                    return await self.say(ctx, f"{member.display_name} can't play. Bots and whoever started the match don't.")
                if side in BM.TEAMS and mine != side and sum(1 for m in members.values() if m["team"] == side) >= BM.TEAM_SIZE:
                    return await self.say(ctx, f"{BM.NAMES[side]} is full.")
                await BM._sign_locked(db, g, st, members, member.id, True, side)
                await banviews.refresh_signup(self.bot, ctx.guild)
                return await self.say(ctx, f"{member.display_name} is signed up for {BM.NAMES[side]}.")
            st = await BM.running(db, g)
            if st is None:
                return await self.say(ctx, "You can add people during sign-ups, or once the match has begun.")
            if member.bot or members.get(member.id, {}).get("team", BM.REFEREE) != BM.REFEREE:
                return await self.say(ctx, f"{member.display_name} is already part of the match.")
            if side in BM.TEAMS and sum(1 for m in members.values() if m["team"] == side) >= BM.TEAM_SIZE:
                return await self.say(ctx, f"{BM.NAMES[side]} is full.")
            if activegames.ACTIVE.get((g, member.id)):
                return await self.say(ctx, f"{member.display_name} is in a game. Add them when it's finished.")
            await db.ban_join(g, member.id, side)
            if await BM.owns(db, ctx.guild, member.id, st["item"]):
                await db.ban_set(g, owners=[*st.get("owners", []), member.id])
        if side in BM.TEAMS:
            await BM.give_role(ctx.guild, st, member.id, True)
        await self.say(ctx, f"{member.display_name} joined {BM.NAMES[side]} with no money. Their own money is put aside.")

    @banmatch.command(name="remove", description="Take someone out of the BAN match and give them their own money back")
    @commands.guild_only()
    async def remove(self, ctx: commands.Context, member: discord.Member):
        if not await self.admin(ctx):
            return
        g, db = ctx.guild.id, self.bot.db
        async with BM.LOCKS[g]:
            st, members = await db.ban_get(g), await db.ban_members(g)
            if not st or not st["active"]:
                return await self.say(ctx, "No BAN match is running.")
            if st.get("phase") == "signup":
                if member.id not in st["signed"]:
                    return await self.say(ctx, f"{member.display_name} hasn't signed up.")
                await BM._sign_locked(db, g, st, await db.ban_members(g), member.id, False)
                await banviews.refresh_signup(self.bot, ctx.guild)
                return await self.say(ctx, f"{member.display_name} is off the sign-up list.")
            if (g, member.id) in BM.BUSY or BM.in_game(g, [member.id]):
                return await self.say(ctx, f"{member.display_name} is in a game. Let it finish, or call it off first with `banref void`.")
            picking = st.get("phase") == "draft" and member.id in (*st["order"], *st["rest"])
            m = members.get(member.id)
            if not picking and (m is None or m["team"] == BM.REFEREE):
                return await self.say(ctx, f"{member.display_name} isn't playing.")
            if st.get("phase") == "draft":
                if member.id in st["order"] and len(st["order"]) <= 2:
                    return await self.say(ctx, "At least 2 players have to pick teams. Use `banmatch stop` to call it off.")
                await BM.drop_picker(self.bot, ctx.guild, st, member.id)
            lines = []
            if st.get("phase") != "draft":
                if m["team"] in BM.SIDES:       # their match money goes to the team's leader before they get their own back
                    lines = await BM._take_out(self.bot, ctx.guild, members, member.id, pass_money=True)
                await db.ban_remove(g, member.id)
        await BM.give_role(ctx.guild, st, member.id, False)
        if st.get("phase") == "draft":
            await banviews.refresh_draft(self.bot, ctx.guild)
        await self.say(ctx, "\n".join([f"{member.display_name} is out of the match and has their own money back."] + lines))

    @banmatch.command(name="role", description="The BAN role: given to both teams, pays this much a day through collect")
    @commands.guild_only()
    async def role(self, ctx: commands.Context, role: discord.Role, daily: commands.Range[int, 1, 10**12] = 1_000_000):
        if not await self.admin(ctx):
            return
        g, db = ctx.guild.id, self.bot.db
        if not ctx.guild.me.guild_permissions.manage_roles or role >= ctx.guild.me.top_role:
            return await self.say(ctx, f"I can't give out {role.mention}. I need Manage Roles, and my role has to be above it.")
        await db.role_income_set(g, role.id, daily, BM.DAY)
        await db.ban_set(g, role_id=role.id)
        st = await BM.running(db, g)
        if st:
            for uid, m in (await db.ban_members(g)).items():
                if m["team"] in BM.TEAMS:
                    await BM.give_role(ctx.guild, st, uid, True)
        await self.say(ctx, f"{role.mention} pays **{fmt(daily, g)}** a day through `collect`. Both teams get the role while a "
                            "BAN match is running.")

    @banmatch.command(name="set", description="Change a running BAN match: minbet, matches, prize or pvp")
    @commands.guild_only()
    async def change(self, ctx: commands.Context, setting: str, value: str):
        if not await self.admin(ctx):
            return
        g, db, setting = ctx.guild.id, self.bot.db, setting.lower()
        if not (await db.ban_get(g) or {}).get("active"):
            return await self.say(ctx, "No BAN match is running.")
        if setting == "pvp":
            if value.lower() not in ("on", "off"):
                return await self.say(ctx, "Use `on` or `off`. On lets players use duels and the other PvP commands.")
            await db.ban_set(g, pvp=value.lower() == "on")
            return await self.say(ctx, f"PvP commands are now {value.lower()} for BAN match players.")
        key = {"minbet": "min_bet", "matches": "daily_matches", "prize": "prize"}.get(setting)
        if key is None:
            return await self.say(ctx, "You can change `minbet`, `matches`, `prize` or `pvp`.")
        if value == "0" and key == "daily_matches":
            return await self.say(ctx, "Each team has to play at least 1 game a day.")
        if value == "0" and key != "min_bet":
            number = 0
        else:
            ok, number = await resolve_amount(db, g, ctx.author.id, value)
            if not ok or number is None:
                return await self.say(ctx, "Enter a number like `5`, `50k` or `2m`.")
        await db.ban_set(g, **{key: number})
        await self.say(ctx, f"`{setting}` is now {number:,}.")

    @banmatch.command(name="guide", description="Post the BAN match guide, with a menu of topics, in a channel", aliases=["post", "tutorial"])
    @commands.guild_only()
    async def guide(self, ctx: commands.Context, channel: Optional[discord.TextChannel] = None):
        if not await self.admin(ctx):
            return
        g, db = ctx.guild.id, self.bot.db
        channel = channel or ctx.channel
        await channel.send(embed=guide_embed(db.prefix(g), await db.ban_get(g) or {}, g), view=GuideView(self.bot))
        if channel != ctx.channel:
            await self.say(ctx, f"BAN match guide posted in {channel.mention}.")

    @banmatch.command(name="stop", description="End the BAN match early with no winner. Everyone gets their own money back")
    @commands.guild_only()
    async def stop(self, ctx: commands.Context):
        if not await self.admin(ctx):
            return
        if BM.in_game(ctx.guild.id, await self.bot.db.ban_members(ctx.guild.id)):
            return await self.say(ctx, "A player is still in a game. Stop the match when it's finished.")
        if not await BM.stop(self.bot, ctx.guild):
            return await self.say(ctx, "No BAN match is running.")
        await self.say(ctx, "The BAN match was stopped. No winner. Everyone has their own money back.")
        await self.bot.audit(ctx.guild.id, f"⚔️ {ctx.author.mention} stopped the BAN match.")

    @banmatch.command(name="status", description="Show the BAN match: teams, leaders and standings")
    @commands.guild_only()
    async def status_cmd(self, ctx: commands.Context):
        if await self.admin(ctx):
            await self.status(ctx)

    async def status(self, ctx: commands.Context):
        g, db = ctx.guild.id, self.bot.db
        st = await db.ban_get(g)
        if not st or not st["active"]:
            last = BM.NAMES.get(st["winner"], st["winner"]) if st and st["winner"] else None
            return await self.say(ctx, "No BAN match is running." + (f" Last result: {last}." if last else ""))
        members = await db.ban_members(g)
        if st.get("phase") == "signup":
            return await ctx.send(embed=await banviews.signup_embed(self.bot, ctx.guild), allowed_mentions=NO_MENTIONS)
        if st.get("phase") == "draft":
            return await ctx.send(embed=discord.Embed(title="⚔️ BAN match: picking teams", color=discord.Color.orange(),
                                                      description=BM.draft_text(ctx.guild, st, members)), allowed_mentions=NO_MENTIONS)
        e = discord.Embed(title=f"⚔️ BAN match: day {BM.day_no(st)}", color=discord.Color.orange())
        e.description = (f"Ends <t:{int(st['end'])}:R> • Win item: **{BM.item_name(st)}** • "
                         f"Prize: {fmt(st['prize'], g)}")
        if st.get("proto"):
            e.description += "\n\n**🌑 The Protoporos nightmare**" + BM.lineup_text(ctx.guild, st["proto"])
        money, day = await BM.leader_money(db, g, members), str(BM.day_no(st))
        for team in BM.SIDES:
            ids = [uid for uid, m in members.items() if m["team"] == team]
            co = next((uid for uid in BM.alive(members, team) if members[uid]["role"] == "coleader"), None)
            leader = BM.acting_leader(members, team)
            lines = [f"Alive: {len(BM.alive(members, team))} of {len(ids)}",
                     f"Leader: {BM.who(ctx.guild, leader) if leader else 'not set'}"]
            if co is not None and co != leader:
                lines.append(f"Co-leader: {BM.who(ctx.guild, co)}")
            lines.append(f"Leader's money: {fmt(money[team], g)}")
            if team in BM.TEAMS:
                lines.append(f"Games today: {await db.ban_daily_get(g, 0, f'match_{team}', day)} of {st.get('daily_matches', 0)}")
            elif BM.outlaws_defeated(st, members):
                lines.append("💀 Defeated")
            e.add_field(name=BM.NAMES[team], value="\n".join(lines), inline=True)
        await ctx.send(embed=e, allowed_mentions=NO_MENTIONS)

    # ------------------------------------------------------------ referees

    async def refereeing(self, ctx) -> bool:
        if not BM.is_referee(await self.bot.db.ban_members(ctx.guild.id), ctx.author):
            await self.say(ctx, "Only BAN match referees can use that.")
            return False
        if await BM.running(self.bot.db, ctx.guild.id) is None:
            await self.say(ctx, "No BAN match is being played right now.")
            return False
        return True

    async def biased(self, ctx, game_id: int) -> bool:
        db, g = self.bot.db, ctx.guild.id
        game = await db.ban_game(g, game_id)
        reason = BM.takes_sides(await db.ban_members(g), ctx.author.id, game["stakes"]) if game else None
        if reason:
            await self.say(ctx, reason)
        return reason is not None

    @commands.group(name="banref", invoke_without_command=True, hidden=True, description="BAN match referee commands")
    @commands.guild_only()
    async def banref(self, ctx: commands.Context):
        if not BM.is_referee(await self.bot.db.ban_members(ctx.guild.id), ctx.author):
            return await self.say(ctx, "Only BAN match referees can use that.")
        p = self.bot.db.prefix(ctx.guild.id)
        await ctx.send(embed=discord.Embed(title="⚔️ Referee commands", color=discord.Color.gold(), description=(
            f"`{p}banref match @one @two <stake> [life]`: open a game between two players. They press Ready, then you start it. "
            "Add `life` to stake their lives too.\n"
            f"`{p}banref result <game number> @winner`: say who won, if the buttons are gone.\n"
            f"`{p}banref void <game number>`: call a game off, or undo a finished one for cheating.\n"
            f"`{p}banref dq @player`: disqualify someone.\n"
            f"`{p}banref open`: the games that aren't finished.\n"
            f"`{p}banref round @winner`: record the winner of the next Protoporos game.\n"
            f"`{p}banref games`: the latest games, with links.\n\n"
            "Players start Russian roulette and their own matches without you. You're pinged in the log channel when one needs you.\n"
            "If you're playing too, you can't start your own games, decide games your side is in, or disqualify anyone.")))

    @banref.command(name="match")
    async def ref_match(self, ctx: commands.Context, one: discord.Member, two: discord.Member, stake: str, life: str = ""):
        if not await self.refereeing(ctx):
            return
        g, db = ctx.guild.id, self.bot.db
        st = await BM.running(db, g)
        reason = BM.wrong_channel(st, ctx.channel.id)
        if reason:
            return await self.say(ctx, reason)
        if one.id == two.id or ctx.author.id in (one.id, two.id):
            return await self.say(ctx, "Pick two different players, and not yourself.")
        ok, amount = await resolve_amount(db, g, ctx.author.id, stake)
        if not ok or amount is None:
            return await self.say(ctx, "Enter the stake as a number like `500k` or `2m`.")
        if amount < st.get("min_bet", 0):
            return await self.say(ctx, f"The smallest stake is {fmt(st['min_bet'], g)}.")
        reason = BM.takes_sides(await db.ban_members(g), ctx.author.id, [one.id, two.id])
        if reason:
            return await self.say(ctx, reason)
        await banviews.play_referee_game(ctx, one, two, amount, life.lower() in ("life", "lives"))

    @banref.command(name="result")
    async def ref_result(self, ctx: commands.Context, game: int, winner: discord.Member):
        if await self.refereeing(ctx):
            if await self.biased(ctx, game):
                return
            await self.say(ctx, await banviews.finish_referee_game(self.bot, ctx.guild, game, winner.id))

    @banref.command(name="void")
    async def ref_void(self, ctx: commands.Context, game: int):
        if await self.refereeing(ctx):
            if await self.biased(ctx, game):
                return
            await self.say(ctx, await banviews.call_off(self.bot, ctx.guild, game))
            await self.bot.audit(ctx.guild.id, f"⚔️ {ctx.author.mention} voided BAN match game #{game}.")

    @banref.command(name="dq")
    async def ref_dq(self, ctx: commands.Context, member: discord.Member):
        if await self.refereeing(ctx):
            mine = (await self.bot.db.ban_members(ctx.guild.id)).get(ctx.author.id)
            if mine is not None and mine["team"] in BM.SIDES:
                return await self.say(ctx, "You're playing, so you can't disqualify anyone. Ask an admin or a referee who isn't playing.")
            if (ctx.guild.id, member.id) in BM.BUSY:
                return await self.say(ctx, f"{member.display_name} is in a game. Void it first with `banref void`.")
            await self.say(ctx, await BM.disqualify(self.bot, ctx.guild, member.id))
            await self.bot.audit(ctx.guild.id, f"⚔️ {ctx.author.mention} disqualified {member.mention} from the BAN match.")

    @banref.command(name="open")
    async def ref_open(self, ctx: commands.Context):
        if await self.refereeing(ctx):
            games = await self.bot.db.ban_games_open(ctx.guild.id)
            lines = [f"**#{x['id']}** ({x['kind']}): " + ", ".join(BM.who(ctx.guild, uid) for uid in x["stakes"])
                     + f", pot {fmt(sum(x['stakes'].values()), ctx.guild.id)}" for x in games]
            await self.say(ctx, "\n".join(lines)[:1900] or "No games are open.")

    @banref.command(name="games")
    async def ref_games(self, ctx: commands.Context):
        if await self.refereeing(ctx):
            text = await banlog.recent(self.bot, ctx.guild)
            await ctx.send(embed=discord.Embed(title="⚔️ Latest games", color=discord.Color.gold(),
                                               description=text[:4000] or "No games have been played yet."))

    @banref.command(name="round")
    async def ref_round(self, ctx: commands.Context, winner: discord.Member):
        if await self.refereeing(ctx):
            members = await self.bot.db.ban_members(ctx.guild.id)
            if members.get(ctx.author.id, {}).get("team") in BM.TEAMS:
                return await self.say(ctx, "Your own team is in the nightmare. Another referee has to record the result.")
            await self.say(ctx, await BM.nightmare_result(self.bot, ctx.guild, winner.id))

    # ------------------------------------------------------------ players

    @commands.hybrid_group(name="protoporpos", aliases=["protoporos"], fallback="help",
                           description="The BAN match commands players can use")
    @commands.guild_only()
    async def protoporpos(self, ctx: commands.Context):
        p = self.bot.db.prefix(ctx.guild.id)
        e = discord.Embed(title="🌑 Protoporpos", color=discord.Color.gold(),
                          description="Everything you can use as a player in the BAN match.")
        e.add_field(name="Everyone", inline=False, value=(
            f"`{p}protoporpos join`: join the Outlaws, even after the match has begun\n"
            f"`{p}protoporpos status`: teams, leaders, money and time left\n"
            f"`{p}protoporpos rules`: read the rules by topic\n"
            f"`{p}rr <bet> [bullets]`: open a Russian roulette table against other sides\n"
            f"`{p}protoporpos match @player <stake>`: play any game against someone on another side\n"
            f"`{p}give @teammate <amount>`: send money to your own side, once a day\n"
            f"`{p}collect`, `{p}work`, `{p}daily` and the other income commands: earn money\n"
            f"`{p}buy <item>`: a team leader who buys the target item wins the match"))
        e.add_field(name="At a game table", inline=False, value=(
            "**Ready**: agree to the stakes shown\n**Stake lives**: the loser is also eliminated, if everyone agrees\n"
            "**Start**: begin once everyone is ready"))
        e.add_field(name="Voting", inline=False, value=(
            f"`{p}protoporpos vote @player`: vote for a leader. Outlaws vote on day 2, and a team votes when its leader is out"))
        e.add_field(name="Picked robbers", inline=False, value=f"`{p}rob @player`: rob someone on another side")
        e.add_field(name="Leaders", inline=False, value=(
            f"`{p}protoporpos robber @player`: pick or remove a robber (up to {BM.MAX_ROBBERS})\n"
            f"`{p}protoporpos games <game>, <game>, <game>`: pick the games for the nightmare\n"
            f"`{p}protoporpos players @one @two @three`: pick your players for the nightmare"))
        await ctx.send(embed=e)

    @protoporpos.command(name="status", description="The BAN match: teams, leaders and time left", hidden=True)
    @commands.guild_only()
    async def player_status(self, ctx: commands.Context):
        await self.status(ctx)

    @protoporpos.command(name="rules", description="The BAN match rules by topic", hidden=True)
    @commands.guild_only()
    async def player_rules(self, ctx: commands.Context):
        g, db = ctx.guild.id, self.bot.db
        await ctx.send(embed=guide_embed(db.prefix(g), await db.ban_get(g) or {}, g), view=GuideView(self.bot))

    @protoporpos.command(name="match", description="Play your own match against someone on another side", hidden=True)
    @commands.guild_only()
    async def player_match(self, ctx: commands.Context, opponent: discord.Member, stake: str):
        ok, amount = await resolve_amount(self.bot.db, ctx.guild.id, ctx.author.id, stake)
        if not ok:
            return await self.say(ctx, "Enter the stake as a number like `500k` or `2m`, or `all`.")
        if amount is None:
            amount = await self.bot.db.balance(ctx.guild.id, ctx.author.id)
        problem = await banlog.open_match(ctx, opponent, amount)
        if problem:
            await self.say(ctx, problem)

    @protoporpos.command(name="join", description="Join the Outlaws, even after the match has begun", hidden=True)
    @commands.guild_only()
    async def player_join(self, ctx: commands.Context):
        await self.say(ctx, await BM.join_outlaws(self.bot.db, ctx.guild.id, ctx.author.id))

    @protoporpos.command(name="vote", description="Vote for your side's leader", hidden=True)
    @commands.guild_only()
    async def player_vote(self, ctx: commands.Context, member: discord.Member):
        await self.say(ctx, await BM.vote(self.bot.db, ctx.guild, ctx.author.id, member.id))

    @protoporpos.command(name="robber", description="Leaders: pick or remove one of your robbers", hidden=True)
    @commands.guild_only()
    async def player_robber(self, ctx: commands.Context, member: discord.Member):
        if await BM.running(self.bot.db, ctx.guild.id) is None:
            return await self.say(ctx, "No BAN match is being played right now.")
        await self.say(ctx, await BM.toggle_robber(self.bot.db, ctx.guild, member.id, by_leader=ctx.author.id))

    @protoporpos.command(name="games", description="Richest team's leader: pick the 3 nightmare games", hidden=True)
    @commands.guild_only()
    async def player_games(self, ctx: commands.Context, *, games: str):
        await self.say(ctx, await BM.nightmare_games(self.bot.db, ctx.guild, ctx.author.id, games.split(",")))

    @protoporpos.command(name="players", description="Team leaders: pick 3 nightmare players, in order", hidden=True)
    @commands.guild_only()
    async def player_players(self, ctx: commands.Context, one: discord.Member, two: discord.Member, three: discord.Member):
        await self.say(ctx, await BM.nightmare_players(self.bot.db, ctx.guild, ctx.author.id, [one.id, two.id, three.id]))


async def setup(bot):
    await bot.add_cog(BanMatch(bot))
    bot.add_dynamic_items(banlog.GameButton)
    bot.add_view(GuideView(bot))                # so the menus still work after a restart
    bot.add_view(banviews.SignupView(bot))
    bot.add_view(banviews.DraftView(bot))
    bot.add_view(banviews.OutlawView(bot))
