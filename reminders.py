"""'Remind me' cards for cooldown messages. The button sits inside a coloured card, under the message text. When the
cooldown is up, the bot DMs the member (or posts in the channel where they ran the command if their DMs are closed). Reminders are stored in the
database, so they still fire after a restart."""
import asyncio
import logging
import time

import discord

from gamefmt import tone


class RemindCard(discord.ui.LayoutView):
    """A cooldown message with a 'Remind me' button inside its card."""

    def __init__(self, bot, guild_id: int, channel_id: int, user_id: int, command: str, seconds: float, text: str):
        super().__init__(timeout=600)
        self.bot = bot
        self.guild_id = guild_id
        self.channel_id = channel_id
        self.user_id = user_id
        self.command = command
        self.seconds = seconds
        self.text = text
        self.button = discord.ui.Button(label="Remind me", emoji="⏰", style=discord.ButtonStyle.secondary)
        self.button.callback = self._remind
        card = discord.ui.Container(accent_colour=tone(text))
        card.add_item(discord.ui.TextDisplay(text))
        card.add_item(discord.ui.ActionRow(self.button))
        self.add_item(card)

    async def _remind(self, interaction: discord.Interaction):
        if interaction.user.id != self.user_id:
            return await interaction.response.send_message("That cooldown isn't yours.", ephemeral=False)
        self.button.disabled = True
        await interaction.response.edit_message(view=self)
        db = self.bot.db
        if await db.reminder_exists(self.guild_id, self.user_id, self.command):
            return await interaction.followup.send(f"You already have a reminder for `{self.command}`.", ephemeral=False)
        due = time.time() + self.seconds
        rid = await db.reminder_add(self.guild_id, self.channel_id, self.user_id, self.command, due)
        schedule(self.bot, rid, self.guild_id, self.channel_id, self.user_id, self.command, due)
        await interaction.followup.send(f"⏰ I'll DM you when `{self.command}` is ready.", ephemeral=False)


def cooldown_card(bot, guild_id: int, channel_id: int, user_id: int, command: str, seconds: float,
                  text: str) -> RemindCard:
    """The card for a cooldown message when the command's context isn't available (e.g. a button press)."""
    return RemindCard(bot, guild_id, channel_id, user_id, command, seconds, text)


def remind_card(ctx, text: str, seconds: float, label: str | None = None) -> RemindCard:
    """A cooldown card for a command: the text, then a 'Remind me' button inside the card."""
    ctx.refused = True      # the command did nothing, so it doesn't count towards a daily bounty (cogs/bounties.py)
    return RemindCard(ctx.bot, ctx.guild.id, ctx.channel.id, ctx.author.id, label or ctx.command.qualified_name,
                      seconds, text)


def schedule(bot, rid: int, guild_id: int, channel_id: int, user_id: int, command: str, due: float):
    asyncio.get_running_loop().create_task(_fire(bot, rid, guild_id, channel_id, user_id, command, due))


async def _fire(bot, rid: int, guild_id: int, channel_id: int, user_id: int, command: str, due: float):
    await asyncio.sleep(max(0.0, due - time.time()))
    if not await bot.db.reminder_delete(rid):   # already fired or removed
        return
    prefix = bot.db.prefix(guild_id)
    text = f"⏰ Your **{command}** cooldown is up! Use `{prefix}{command}` to go again."
    try:
        user = bot.get_user(user_id) or await bot.fetch_user(user_id)
        await user.send(text)
        return
    except discord.HTTPException:
        logging.info("Couldn't DM the %s reminder to user %s, so it goes in the channel", command, user_id)
    # DMs are closed: post it in the channel where the command was run, so the reminder isn't lost
    channel = bot.get_channel(channel_id)
    if channel is None:
        try:
            channel = await bot.fetch_channel(channel_id)
        except discord.HTTPException:
            return
    try:
        await channel.send(f"<@{user_id}> {text}",
                           allowed_mentions=discord.AllowedMentions(users=[discord.Object(id=user_id)]))
    except discord.HTTPException:
        logging.warning("Couldn't send the %s reminder in channel %s", command, channel_id)


async def resume(bot):
    """Schedule every reminder that was saved before a restart."""
    for row in await bot.db.reminders_all():
        schedule(bot, *row)
