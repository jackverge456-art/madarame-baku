import discord
from discord import app_commands
from discord.ext import commands

from config import fmt


class Shop(commands.Cog):
    """Members spend coins on roles. Admins (Manage Roles) stock the shop."""

    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(description="See the roles you can buy")
    @app_commands.guild_only()
    async def shop(self, interaction: discord.Interaction):
        items = await self.bot.db.shop_items(interaction.guild_id)
        lines = []
        for role_id, price in items:
            role = interaction.guild.get_role(role_id)
            if role:
                lines.append(f"{role.mention}: {fmt(price, interaction.guild_id)}")
        embed = discord.Embed(title="Role Shop", description="\n".join(lines) or "The shop is empty.")
        if lines:
            embed.set_footer(text="Use /buy to purchase a role")
        await interaction.response.send_message(embed=embed, allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(description="Buy a role from the shop")
    @app_commands.guild_only()
    async def buy(self, interaction: discord.Interaction, item: str):
        db, g, guild, member = self.bot.db, interaction.guild_id, interaction.guild, interaction.user
        try:
            role_id = int(item)
        except ValueError:
            return await interaction.response.send_message("Pick a role from the list.", ephemeral=True)
        price = await db.shop_price(g, role_id)
        role = guild.get_role(role_id)
        if price is None or role is None:
            return await interaction.response.send_message("That role isn't in the shop.", ephemeral=True)
        if role in member.roles:
            return await interaction.response.send_message("You already have that role.", ephemeral=True)
        me = guild.me
        if not me.guild_permissions.manage_roles or role >= me.top_role:
            return await interaction.response.send_message(
                "I can't hand out that role. An admin needs to give me Manage Roles and move my role above it.",
                ephemeral=True,
            )
        if not await db.remove(g, member.id, price):
            return await interaction.response.send_message(
                f"That costs {fmt(price, interaction.guild_id)} and you don't have enough.", ephemeral=True
            )
        try:
            await member.add_roles(role, reason="Bought from the coin shop")
        except discord.HTTPException:
            await db.add(g, member.id, price)  # refund
            return await interaction.response.send_message(
                "Something went wrong giving you the role, so you were refunded.", ephemeral=True
            )
        await interaction.response.send_message(
            f"🛍️ {member.mention} bought {role.mention} for {fmt(price, interaction.guild_id)}!",
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @buy.autocomplete("item")
    async def buy_autocomplete(self, interaction: discord.Interaction, current: str):
        choices = []
        for role_id, price in await self.bot.db.shop_items(interaction.guild_id):
            role = interaction.guild.get_role(role_id)
            if role and current.lower() in role.name.lower():
                choices.append(app_commands.Choice(name=f"{role.name} ({price:,} coins)", value=str(role_id)))
        return choices[:25]

    @app_commands.command(name="shop-add", description="Admin: add or reprice a role in the shop")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_roles=True)
    async def shop_add(self, interaction: discord.Interaction, role: discord.Role,
                       price: app_commands.Range[int, 1]):
        if not interaction.user.guild_permissions.manage_roles:
            return await interaction.response.send_message("You need Manage Roles for that.", ephemeral=True)
        if role.is_default() or role.managed:
            return await interaction.response.send_message("That role can't be sold.", ephemeral=True)
        await self.bot.db.shop_set(interaction.guild_id, role.id, price)
        await interaction.response.send_message(
            f"Added {role.mention} to the shop for {fmt(price, interaction.guild_id)}.",
            ephemeral=True, allowed_mentions=discord.AllowedMentions.none(),
        )

    @app_commands.command(name="shop-remove", description="Admin: remove a role from the shop")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_roles=True)
    async def shop_remove(self, interaction: discord.Interaction, role: discord.Role):
        if not interaction.user.guild_permissions.manage_roles:
            return await interaction.response.send_message("You need Manage Roles for that.", ephemeral=True)
        removed = await self.bot.db.shop_remove(interaction.guild_id, role.id)
        msg = f"Removed **{role.name}** from the shop." if removed else "That role wasn't in the shop."
        await interaction.response.send_message(msg, ephemeral=True)


async def setup(bot):
    await bot.add_cog(Shop(bot))
