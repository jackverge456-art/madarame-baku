"""Play again: when a bet game finishes, offer a button that starts the same game again with the same bet.

The lobby remembers how each member started their game. When the game ends, offer() posts a 'Play again' button.
Pressing it runs the same command again (same bet and arguments) and goes through the same cooldown and bet checks.
"""
import asyncio
import logging

import discord

import banmatch

PLAY_AGAIN_SECONDS = 60
LAST: dict[tuple[int, int], dict] = {}   # (guild id, user id) -> how that member's latest bet game was started


def remember(ctx, cog, command, args, kwargs, solo: bool):
    """Called by the lobby right before a game runs for this player."""
    LAST[(ctx.guild.id, ctx.author.id)] = {
        "bot": ctx.bot, "cog": cog, "command": command, "args": args, "kwargs": kwargs, "solo": solo,
        "guild": ctx.guild, "user": ctx.author, "channel": ctx.channel,
    }


def offer_for(ctx):
    """For games that finish straight away (coin flip, slots...): offer a replay for this player."""
    offer(ctx.guild.id, ctx.author.id)


def offer(guild_id: int, user_id: int):
    """Post the Play again button for a finished game. Does nothing if the game wasn't started through a lobby."""
    info = LAST.pop((guild_id, user_id), None)
    if info is None:
        return
    try:
        asyncio.get_running_loop().create_task(_post(info))
    except RuntimeError:
        logging.warning("Play again: no running event loop")


async def _post(info):
    await asyncio.sleep(1)     # let the game's own result message land first
    view = PlayAgainView(info)
    try:
        view.message = await info["channel"].send(
            f"🔁 Play **{info['command'].qualified_name}** again with the same bet?", view=view,
            allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException:
        logging.exception("Couldn't post the play again button")


class PlayAgainView(discord.ui.View):
    def __init__(self, info):
        super().__init__(timeout=PLAY_AGAIN_SECONDS)
        self.info = info
        self.user = info["user"]
        self.message: discord.Message | None = None

    @discord.ui.button(label="Play again", emoji="🔁", style=discord.ButtonStyle.success)
    async def again(self, interaction: discord.Interaction, button: discord.ui.Button):
        # Discord needs a reply within 3 seconds, so acknowledge the press before anything else
        command = self.info["command"]
        logging.info("Play again pressed by %s for %s", interaction.user.id, command.qualified_name)
        if interaction.user.id != self.user.id:
            return await interaction.response.send_message("This isn't your game.", ephemeral=True)
        await interaction.response.defer()
        info, bot = self.info, self.info["bot"]
        guild_id = info["guild"].id
        blocked = await banmatch.join_reason(bot.db, guild_id, self.user.id)
        if blocked:
            return await interaction.followup.send(blocked, ephemeral=True)
        if self.is_finished():      # a double click already started the next game
            return
        wait =bot.cooldowns.take(guild_id, self.user.id, command)
        if wait:
            from cooldowns import retry_text
            return await interaction.followup.send(
                f"You can play `{command.qualified_name}` again in **{retry_text(wait)}**.", ephemeral=True)
        self.stop()
        button.disabled = True
        try:
            await self.message.edit(view=self)
        except discord.HTTPException:
            pass
        try:
            # A context that acts as this member, so the game's own messages and checks work as they do for a command
            ctx = await bot.get_context(self.message)
            ctx.author, ctx.command, ctx.invoked_with = self.user, command, command.qualified_name
            await info["command"].callback(info["cog"], ctx, *info["args"], solo=info["solo"], **info["kwargs"])
        except Exception as e:
            logging.exception("Play again failed for %s", command.qualified_name)
            bot.cooldowns.give_back(guild_id, self.user.id, command)
            await info["channel"].send(f"Couldn't start that game again. Try the command.\n"
                                       f"`{type(e).__name__}: {str(e)[:300]}`",
                                       allowed_mentions=discord.AllowedMentions.none())

    async def on_timeout(self):
        for child in self.children:
            child.disabled = True
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass
