import os
import discord
from discord.ext import commands, tasks
from discord import app_commands
import asyncio
import random
from datetime import datetime, timezone, timedelta
from database import Database
from keep_alive import keep_alive

# Start keep-alive server for Replit
keep_alive()

intents = discord.Intents.all()
bot = commands.Bot(command_prefix='!', intents=intents, help_command=None)
db = Database()

# Check for Discord token
DISCORD_TOKEN = os.getenv('DISCORD_TOKEN')
if not DISCORD_TOKEN:
    print("ERROR: DISCORD_TOKEN environment variable not set!")
    print("Please set your Discord bot token in the Secrets tab.")
    exit(1)

# Global error handler to prevent crashes
@bot.event
async def on_error(event, *args, **kwargs):
    print(f"Bot error in {event}: {args}")
    # Don't crash the bot, just log the error

COLORS = {
    'red': 0xFF0066,
    'green': 0x00FF7F,
    'blue': 0x5865F2,
    'yellow': 0xFFD700,
    'purple': 0x800080,
    'pink': 0xFF69B4,
    'orange': 0xFFAA00
}

EMOJIS = {
    'wave': '👋',
    'trophy': '🏆',
    'party': '🎉',
    'chart': '📊',
    'arrow_up': '⬆️', 
    'arrow_down': '⬇️',
    'gift': '🎁',
    'tada': '🎊',
    'ticket': '🎫',
    'check': '✅',
    'cross': '❌'
}

TICKET_LINK = "https://discord.com/channels/1369990699042213918/1384085106561515560"

class InviteBot(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.db = db
        self.invite_cache = {}  # guild_id -> {code: uses}
        self.check_giveaways.start()

    def cog_unload(self):
        self.check_giveaways.cancel()

    async def cache_invites(self, guild):
        try:
            invites = await guild.invites()
            self.invite_cache[guild.id] = {i.code: i.uses for i in invites}
            for inv in invites:
                inviter_id = inv.inviter.id if inv.inviter else None
                await self.db.upsert_invite_code(inv.code, guild.id, inviter_id, inv.uses, inv.max_uses)
        except discord.Forbidden:
            print(f"No permission to view invites in {guild.name}")

    @commands.Cog.listener()
    async def on_ready(self):
        print(f"Bot ready: {self.bot.user} (ID: {self.bot.user.id})")
        await self.db.create_tables()
        # Cache invites for all guilds and upsert codes
        for g in self.bot.guilds:
            await self.cache_invites(g)
        # sync commands
        try:
            await self.bot.tree.sync()
            print("Slash commands synced")
        except Exception as e:
            print("Failed to sync:", e)

    @commands.Cog.listener()
    async def on_disconnect(self):
        print("Bot disconnected, will attempt to reconnect...")

    @commands.Cog.listener()
    async def on_resumed(self):
        print("Bot connection resumed")

    @commands.Cog.listener()
    async def on_guild_join(self, guild):
        await self.cache_invites(guild)

    @commands.Cog.listener()
    async def on_invite_create(self, invite):
        self.invite_cache.setdefault(invite.guild.id, {})[invite.code] = invite.uses
        await self.db.upsert_invite_code(invite.code, invite.guild.id, invite.inviter.id if invite.inviter else None, invite.uses, invite.max_uses)

    @commands.Cog.listener()
    async def on_invite_delete(self, invite):
        self.invite_cache.setdefault(invite.guild.id, {}).pop(invite.code, None)
        # we keep DB record for historical reasons

    @commands.Cog.listener()
    async def on_member_join(self, member):
        guild = member.guild
        try:
            current_invites = await guild.invites()
            current_map = {i.code: i.uses for i in current_invites}

            if guild.id not in self.invite_cache:
                await self.cache_invites(guild)

            used = None
            for inv in current_invites:
                old = self.invite_cache.get(guild.id, {}).get(inv.code, 0)
                if inv.uses > old:
                    used = inv
                    break

            # update cache and DB codes
            self.invite_cache[guild.id] = current_map
            for inv in current_invites:
                inviter_id = inv.inviter.id if inv.inviter else None
                await self.db.upsert_invite_code(inv.code, guild.id, inviter_id, inv.uses, inv.max_uses)

            if used and used.inviter:
                inviter = used.inviter
                
                # Enhanced fake detection logic
                account_age = datetime.now(timezone.utc) - member.created_at
                is_self = (inviter.id == member.id)  # Self-invite
                is_new = (account_age < timedelta(days=7))  # New account
                
                # Check if this user was previously invited and left (rejoining)
                was_previously_invited = await self.db.check_previous_invite_relationship(guild.id, inviter.id, member.id)
                
                if is_self or is_new:
                    # Mark as fake invite for self-invites or new accounts
                    await self.db.add_fake_invite(inviter.id, guild.id, member.id)
                elif was_previously_invited:
                    # This is a rejoiner - count as regular invite but the left count will balance it out
                    await self.db.add_invite(inviter.id, guild.id, member.id)
                else:
                    # Valid new invite
                    await self.db.add_invite(inviter.id, guild.id, member.id)
                
                # Send welcome message
                ch_id = await self.db.get_welcome_channel(guild.id)
                if ch_id:
                    ch = guild.get_channel(ch_id)
                    if ch:
                        account_age = datetime.now(timezone.utc) - member.created_at
                        account_age_days = account_age.days
                        
                        # Build welcome message
                        description = f"Welcome to **{guild.name}**,\n{member.mention}!\nInvited by: {inviter.mention}"
                        
                        # Add warning for new accounts (< 7 days)
                        if account_age_days < 7:
                            description += f"\n⚠️ Account is new (< {account_age_days} days old) — counted as a fake invite."
                        
                        embed = discord.Embed(title=f"{EMOJIS['wave']} Welcome!", description=description, color=COLORS['red'])
                        embed.add_field(name="", value=f"Member #{guild.member_count}", inline=False)
                        embed.set_thumbnail(url=member.display_avatar.url)
                        await ch.send(embed=embed)
            else:
                # Unknown inviter - could be vanity URL or direct join
                ch_id = await self.db.get_welcome_channel(guild.id)
                if ch_id:
                    ch = guild.get_channel(ch_id)
                    if ch:
                        description = f"Welcome to **{guild.name}**,\n{member.mention}!"
                        embed = discord.Embed(title=f"{EMOJIS['wave']} Welcome!", description=description, color=COLORS['red'])
                        embed.add_field(name="", value=f"Member #{guild.member_count}", inline=False)
                        embed.set_thumbnail(url=member.display_avatar.url)
                        await ch.send(embed=embed)
        except Exception as e:
            print("on_member_join error:", e)

    @commands.Cog.listener()
    async def on_guild_channel_update(self, before, after):
        """Log channel updates to mod logs"""
        try:
            mod_log_channel_id = await self.db.get_mod_log_channel(after.guild.id)
            if not mod_log_channel_id:
                return
                
            mod_channel = after.guild.get_channel(mod_log_channel_id)
            if not mod_channel:
                return
            
            changes = []
            
            # Check for name changes
            if before.name != after.name:
                changes.append(f"Name changed: #{before.name} -> #{after.name}")
            
            # Check for permission changes
            if before.overwrites != after.overwrites:
                # Find which role/user had permission changes
                before_perms = set(before.overwrites.keys())
                after_perms = set(after.overwrites.keys())
                
                # New overwrites
                for target in after_perms - before_perms:
                    if isinstance(target, discord.Role):
                        changes.append(f"Permissions changed for {target.mention}:")
                        perms = after.overwrites[target]
                        if perms.add_reactions:
                            changes.append("• Add Reactions")
                
                # Modified overwrites
                for target in before_perms & after_perms:
                    before_overwrite = before.overwrites[target]
                    after_overwrite = after.overwrites[target]
                    if before_overwrite != after_overwrite:
                        changes.append(f"Permissions changed for {target.mention}:")
                        # Check specific permission changes
                        if before_overwrite.add_reactions != after_overwrite.add_reactions:
                            if after_overwrite.add_reactions:
                                changes.append("• Add Reactions")
            
            if changes:
                description = f"# {after.mention} was changed:\n\n" + "\n".join(changes)
                description += f"\n\nID: {after.id} • {datetime.now().strftime('%m/%d/%y, %I:%M %p')}"
                
                embed = discord.Embed(
                    title="Channel Updated",
                    description=description,
                    color=0x00FF00,  # Green color like in image
                    timestamp=datetime.now(timezone.utc)
                )
                await mod_channel.send(embed=embed)
                
        except Exception as e:
            print("on_guild_channel_update error:", e)

    @commands.Cog.listener()
    async def on_message_delete(self, message):
        """Log message deletions to mod logs"""
        try:
            if message.author.bot:
                return
                
            mod_log_channel_id = await self.db.get_mod_log_channel(message.guild.id)
            if not mod_log_channel_id:
                return
                
            mod_channel = message.guild.get_channel(mod_log_channel_id)
            if not mod_channel:
                return
            
            # Get message content (truncate if too long)
            content = message.content[:100] if message.content else "No content"
            if len(message.content) > 100:
                content += "..."
            
            description = f"Message sent by {message.author.mention} Deleted in {message.channel.mention}\n{content}\n\nAuthor: {message.author.id} | Message ID: {message.id} • {datetime.now().strftime('%m/%d/%y, %I:%M %p')}"
            
            embed = discord.Embed(
                title="",
                description=description,
                color=0xFF4500,  # Orange color like in image
                timestamp=datetime.now(timezone.utc)
            )
            embed.set_author(name=message.author.name, icon_url=message.author.display_avatar.url)
            await mod_channel.send(embed=embed)
            
        except Exception as e:
            print("on_message_delete error:", e)

    @commands.Cog.listener()
    async def on_member_remove(self, member):
        try:
            await self.db.handle_member_leave(member.guild.id, member.id)
            
            # Send mod log for member leave
            mod_log_channel_id = await self.db.get_mod_log_channel(member.guild.id)
            if mod_log_channel_id:
                mod_channel = member.guild.get_channel(mod_log_channel_id)
                if mod_channel:
                    embed = discord.Embed(
                        title="Member Left",
                        description=f"{member.mention} {member.name}\n\nID: {member.id} • {datetime.now().strftime('%m/%d/%y, %I:%M %p')}",
                        color=0xFF0000,  # Red color like in image
                        timestamp=datetime.now(timezone.utc)
                    )
                    embed.set_author(name=member.name, icon_url=member.display_avatar.url)
                    await mod_channel.send(embed=embed)
        except Exception as e:
            print("on_member_remove error:", e)

    # -------------------- /invites command (preserve original formatting) --------------------
    @app_commands.command(name="invites", description="Check invite statistics for a user")
    async def invites_slash(self, interaction: discord.Interaction, member: discord.Member = None):
        await interaction.response.defer()
        target = member or interaction.user
        if not isinstance(target, discord.Member):
            await interaction.followup.send("This command can only be used in a server!", ephemeral=True)
            return
        stats = await self.db.get_user_invites(target.id, interaction.guild.id)
        embed = discord.Embed(color=0xFF0000)
        embed.title = f"Invite Stats for {target.display_name}"
        embed.description = f"**Joined:** {stats.get('total', 0)}\n**Left:** {stats.get('left', 0)}\n**Fake Invites (accounts < 7 days):** {stats.get('fake', 0)}\n**Net Invites:** {stats.get('net', 0)}"
        embed.set_thumbnail(url=target.display_avatar.url)
        await interaction.followup.send(embed=embed)

    # -------------------- Claims management commands --------------------
    @app_commands.command(name="claimcheck", description="Check how many invites a user has claimed")
    async def claimcheck_slash(self, interaction: discord.Interaction, member: discord.Member = None):
        """Check claimed invites"""
        target_member = member if member else interaction.user
        if not isinstance(target_member, discord.Member):
            await interaction.response.send_message("This command can only be used in a server!", ephemeral=True)
            return
        
        # Get claimed invites from database
        stats = await self.db.get_user_invites(target_member.id, interaction.guild.id)
        claimed = stats.get('claimed', 0)
        
        embed = discord.Embed(
            title="📊 Claim Check",
            description=f"{target_member.mention} has claimed {claimed} invites.",
            color=0x5865F2
        )
        
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="addclaims", description="Add claims to a user")
    @app_commands.describe(member="The member to add claims to", amount="Number of claims to add")
    async def addclaims_slash(self, interaction: discord.Interaction, member: discord.Member, amount: int):
        """Add claims to a user"""
        if not isinstance(interaction.user, discord.Member) or not interaction.user.guild_permissions.manage_guild:
            await interaction.response.send_message("You don't have permission to manage claims!", ephemeral=True)
            return
            
        if amount <= 0:
            await interaction.response.send_message("Amount must be greater than 0!", ephemeral=True)
            return
        
        # Add claims to database
        await self.db.add_claims(member.id, interaction.guild.id, amount)
        
        embed = discord.Embed(
            title="✅ Claims Added",
            description=f"Added **{amount}** claim{'s' if amount != 1 else ''} to {member.mention}",
            color=COLORS['green']
        )
        
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="removeclaims", description="Remove claims from a user")
    @app_commands.describe(member="The member to remove claims from", amount="Number of claims to remove")
    async def removeclaims_slash(self, interaction: discord.Interaction, member: discord.Member, amount: int):
        """Remove claims from a user"""
        if not isinstance(interaction.user, discord.Member) or not interaction.user.guild_permissions.manage_guild:
            await interaction.response.send_message("You don't have permission to manage claims!", ephemeral=True)
            return
            
        if amount <= 0:
            await interaction.response.send_message("Amount must be greater than 0!", ephemeral=True)
            return
        
        # Remove claims from database
        await self.db.remove_claims(member.id, interaction.guild.id, amount)
        
        embed = discord.Embed(
            title="❌ Claims Removed",
            description=f"Removed **{amount}** claim{'s' if amount != 1 else ''} from {member.mention}",
            color=COLORS['red']
        )
        
        await interaction.response.send_message(embed=embed)

    # leaderboard command (keeps name 'leaderboard' as before)
    @app_commands.command(name="leaderboard", description="Display invite leaderboard")
    async def leaderboard_slash(self, interaction: discord.Interaction, limit: int = 10):
        if limit > 25: limit = 25
        lb = await self.db.get_invite_leaderboard(interaction.guild.id, limit)
        if not lb:
            await interaction.response.send_message("No invite data found!", ephemeral=True)
            return
        embed = discord.Embed(title=f"{EMOJIS['trophy']} Invite Leaderboard", color=COLORS['yellow'])
        desc = ""
        for i, e in enumerate(lb, 1):
            desc += f"**{i}.** <@{e['user_id']}> → **{e['net']}** (joined: {e['total']}, left: {e['left']})\n"
        embed.description = desc
        await interaction.response.send_message(embed=embed)

    # -------------------- Giveaway commands (improved) --------------------
    @app_commands.command(name="gcreate", description="Create a new giveaway")
    @app_commands.describe(prize="Prize text", duration="Duration like 1h, 30m, 2d", winners="Number of winners", channel="Channel to host")
    async def giveaway_create(self, interaction: discord.Interaction, prize: str, duration: str, winners: int = 1, channel: discord.TextChannel = None):
        if not interaction.user.guild_permissions.manage_guild:
            await interaction.response.send_message("You don't have permission to create giveaways!", ephemeral=True)
            return
        # parse duration to minutes
        minutes = self.parse_duration(duration)
        if minutes <= 0:
            await interaction.response.send_message("Invalid duration format!", ephemeral=True)
            return
        end_time = datetime.now(timezone.utc) + timedelta(minutes=minutes)
        target = channel or interaction.channel
        
        # Create embed exactly like the image format
        embed = discord.Embed(
            title=prize,
            description=f"**Hosted by:** {interaction.user.mention}\n**Entries:** 0\n**Winners:** {winners}\n**Time:** <t:{int(end_time.timestamp())}:R>",
            color=0xFF0066
        )
        
        # Add the "Enter Giveaway" field with emoji exactly like image
        embed.add_field(name="🎉 Enter Giveaway", value="", inline=False)
        
        msg = await target.send(embed=embed)
        await msg.add_reaction("🎉")
        gid = await self.db.create_giveaway(interaction.guild.id, interaction.user.id, prize, msg.id, target.id, winners, end_time.isoformat())
        await interaction.response.send_message(f"Giveaway created (ID: {gid}) in {target.mention}", ephemeral=True)

    @app_commands.command(name="glist", description="List active giveaways")
    async def giveaway_list(self, interaction: discord.Interaction):
        gvs = await self.db.get_active_giveaways(interaction.guild.id)
        if not gvs:
            await interaction.response.send_message("No active giveaways found!", ephemeral=True)
            return
        embed = discord.Embed(title="🎁 Active Giveaways", color=COLORS['blue'])
        for g in gvs:
            end_ts = int(datetime.fromisoformat(g['end_time']).timestamp())
            embed.add_field(name=f"ID: {g['id']} - {g['prize']}", value=f"Winners: {g['winners']}\nEnds: <t:{end_ts}:R>", inline=False)
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="gend", description="End a giveaway early and pick winners")
    @app_commands.describe(giveaway_id="The giveaway ID to end")
    async def giveaway_end(self, interaction: discord.Interaction, giveaway_id: int):
        if not interaction.user.guild_permissions.manage_guild:
            await interaction.response.send_message("You don't have permission to end giveaways!", ephemeral=True)
            return
        gv = await self.db.get_giveaway(giveaway_id)
        if not gv or gv['guild_id'] != interaction.guild.id:
            await interaction.response.send_message("Giveaway not found!", ephemeral=True)
            return
        if gv['status'] == 'ended':
            await interaction.response.send_message("This giveaway has already ended!", ephemeral=True)
            return
        await self.end_giveaway_logic(gv, interaction.channel)
        await interaction.response.send_message("Giveaway ended!", ephemeral=True)

    @app_commands.command(name="greroll", description="Reroll a giveaway")
    @app_commands.describe(giveaway_id="Giveaway ID to reroll")
    async def giveaway_reroll(self, interaction: discord.Interaction, giveaway_id: int):
        if not interaction.user.guild_permissions.manage_guild:
            await interaction.response.send_message("You don't have permission to reroll giveaways!", ephemeral=True)
            return
        gv = await self.db.get_giveaway(giveaway_id)
        if not gv or gv['guild_id'] != interaction.guild.id:
            await interaction.response.send_message("Giveaway not found!", ephemeral=True)
            return
        if gv['status'] == 'active':
            await interaction.response.send_message("Giveaway is still active!", ephemeral=True)
            return
        # reroll using existing message
        await self.reroll_giveaway(gv, interaction.channel)
        await interaction.response.send_message("Giveaway rerolled!", ephemeral=True)

    @app_commands.command(name="ping", description="Ping a role for giveaway notifications")
    @app_commands.describe(role="The role to ping", user="User who hosted the giveaway")
    async def ping_command(self, interaction: discord.Interaction, role: discord.Role, user: discord.Member = None):
        """Ping command with exact format from image"""
        if not isinstance(interaction.user, discord.Member) or not interaction.user.guild_permissions.manage_guild:
            await interaction.response.send_message("You don't have permission to use ping commands!", ephemeral=True)
            return
            
        host = user or interaction.user
        message = f"{role.mention} Make sure to join! W {host.mention} for hosting a giveaway! 🎉"
        
        await interaction.response.send_message(message)

    # -------------------- Staff Management Commands --------------------
    @app_commands.command(name="promote", description="Promote a user to a specific role")
    @app_commands.describe(member="The member to promote", role="The role to assign")
    async def promote_slash(self, interaction: discord.Interaction, member: discord.Member, role: discord.Role):
        """Promote a user with staff logging"""
        if not isinstance(interaction.user, discord.Member) or not interaction.user.guild_permissions.manage_roles:
            await interaction.response.send_message("You don't have permission to manage roles!", ephemeral=True)
            return
            
        try:
            if role in member.roles:
                await interaction.response.send_message(f"{member.display_name} already has the {role.name} role!", ephemeral=True)
                return
                
            await member.add_roles(role)
            
            # Create embed for promotion
            embed = discord.Embed(
                title="⬆️ Staff Promotion ⬆️",
                description=f"<@{member.id}> Has Been PROMOTED to {role.mention}\nPromoted By: <@{interaction.user.id}>",
                color=0x00FF00,
                timestamp=datetime.now(timezone.utc)
            )
            
            embed.set_thumbnail(url=member.display_avatar.url)
            embed.set_footer(text=f"Updated by {interaction.user.display_name}", icon_url=interaction.user.display_avatar.url)
            
            # Get staff log channel or send to current channel
            staff_log_channel_id = await self.db.get_staff_log_channel(interaction.guild.id)
            if staff_log_channel_id:
                log_channel = interaction.guild.get_channel(staff_log_channel_id)
                if log_channel:
                    await log_channel.send(embed=embed)
                    await interaction.response.send_message(f"✅ {member.display_name} has been promoted to {role.name}!", ephemeral=True)
                else:
                    await interaction.response.send_message(embed=embed)
            else:
                await interaction.response.send_message(embed=embed)
            
        except discord.Forbidden:
            await interaction.response.send_message("I don't have permission to assign that role!", ephemeral=True)
        except Exception as e:
            await interaction.response.send_message(f"An error occurred: {str(e)}", ephemeral=True)

    @app_commands.command(name="demote", description="Remove a role from a user")
    @app_commands.describe(member="The member to demote", role="The role to remove")
    async def demote_slash(self, interaction: discord.Interaction, member: discord.Member, role: discord.Role):
        """Demote a user with staff logging"""
        if not isinstance(interaction.user, discord.Member) or not interaction.user.guild_permissions.manage_roles:
            await interaction.response.send_message("You don't have permission to manage roles!", ephemeral=True)
            return
            
        try:
            if role not in member.roles:
                await interaction.response.send_message(f"{member.display_name} doesn't have the {role.name} role!", ephemeral=True)
                return
                
            await member.remove_roles(role)
            
            # Create embed for demotion
            embed = discord.Embed(
                title="⬇️ Staff Demotion ⬇️",
                description=f"<@{member.id}> Has Been DEMOTED from {role.mention}\nDemoted By: <@{interaction.user.id}>",
                color=0xFF0000,
                timestamp=datetime.now(timezone.utc)
            )
            
            embed.set_thumbnail(url=member.display_avatar.url)
            embed.set_footer(text=f"Updated by {interaction.user.display_name}", icon_url=interaction.user.display_avatar.url)
            
            # Get staff log channel or send to current channel
            staff_log_channel_id = await self.db.get_staff_log_channel(interaction.guild.id)
            if staff_log_channel_id:
                log_channel = interaction.guild.get_channel(staff_log_channel_id)
                if log_channel:
                    await log_channel.send(embed=embed)
                    await interaction.response.send_message(f"✅ {member.display_name} has been demoted from {role.name}!", ephemeral=True)
                else:
                    await interaction.response.send_message(embed=embed)
            else:
                await interaction.response.send_message(embed=embed)
            
        except discord.Forbidden:
            await interaction.response.send_message("I don't have permission to remove that role!", ephemeral=True)
        except Exception as e:
            await interaction.response.send_message(f"An error occurred: {str(e)}", ephemeral=True)

    @app_commands.command(name="setstafflog", description="Set the staff log channel for promotions/demotions")
    @app_commands.describe(channel="The channel for staff logs")
    async def setstafflog_slash(self, interaction: discord.Interaction, channel: discord.TextChannel):
        """Set staff log channel"""
        if not isinstance(interaction.user, discord.Member) or not interaction.user.guild_permissions.manage_guild:
            await interaction.response.send_message("You don't have permission to manage server settings!", ephemeral=True)
            return
            
        await self.db.set_staff_log_channel(interaction.guild.id, channel.id)
        
        embed = discord.Embed(
            title="✅ Staff Log Channel Set",
            description=f"Staff promotion/demotion logs will now be sent to {channel.mention}",
            color=COLORS['green']
        )
        
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="setmodlogs", description="Set the moderation logs channel")
    @app_commands.describe(channel="The channel for moderation logs")
    async def setmodlogs_slash(self, interaction: discord.Interaction, channel: discord.TextChannel):
        """Set moderation logs channel"""
        if not isinstance(interaction.user, discord.Member) or not interaction.user.guild_permissions.manage_guild:
            await interaction.response.send_message("You don't have permission to manage server settings!", ephemeral=True)
            return
            
        await self.db.set_mod_log_channel(interaction.guild.id, channel.id)
        
        embed = discord.Embed(
            title="✅ Moderation Logs Channel Set",
            description=f"Moderation logs will now be sent to {channel.mention}",
            color=COLORS['green']
        )
        
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="syncinvites", description="Sync invite statistics (admin only)")
    async def syncinvites_slash(self, interaction: discord.Interaction):
        """Manually sync invite statistics including historical data"""
        if not isinstance(interaction.user, discord.Member) or not interaction.user.guild_permissions.manage_guild:
            await interaction.response.send_message("You don't have permission to sync invites!", ephemeral=True)
            return
            
        await interaction.response.defer(ephemeral=True)
        
        try:
            # Get current invites with their usage data
            current_invites = await interaction.guild.invites()
            invite_data = {}
            
            for inv in current_invites:
                if inv.inviter:  # Only process invites with valid inviters
                    invite_data[inv.code] = {
                        'inviter_id': inv.inviter.id,
                        'uses': inv.uses,
                        'max_uses': inv.max_uses
                    }
            
            # Sync historical invite data to database
            await self.db.sync_historical_invites(interaction.guild.id, invite_data)
            
            # Cache current invites for future tracking
            await self.cache_invites(interaction.guild)
            
            embed = discord.Embed(
                title="✅ Invites Synced",
                description=f"Successfully synced invite data for **{interaction.guild.name}**\n✓ Historical invite data imported\n✓ Live invite tracking activated\n\nProcessed {len(invite_data)} invite codes",
                color=COLORS['green']
            )
            
            await interaction.followup.send(embed=embed, ephemeral=True)
            
        except Exception as e:
            embed = discord.Embed(
                title="❌ Sync Failed",
                description=f"Failed to sync invites: {str(e)}",
                color=COLORS['red']
            )
            await interaction.followup.send(embed=embed, ephemeral=True)

    @app_commands.command(name="setwelcome", description="Set the welcome channel")
    @app_commands.describe(channel="The channel for welcome messages")
    async def setwelcome_slash(self, interaction: discord.Interaction, channel: discord.TextChannel):
        """Set welcome channel"""
        if not isinstance(interaction.user, discord.Member) or not interaction.user.guild_permissions.manage_guild:
            await interaction.response.send_message("You don't have permission to manage server settings!", ephemeral=True)
            return
            
        await self.db.set_welcome_channel(interaction.guild.id, channel.id)
        
        embed = discord.Embed(
            title="✅ Welcome Channel Set",
            description=f"Welcome messages will now be sent to {channel.mention}",
            color=COLORS['green']
        )
        
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="testwelcome", description="Test the welcome message format")
    @app_commands.describe(member="Member to use for testing (optional)", inviter="Who invited them (optional)")
    async def testwelcome_slash(self, interaction: discord.Interaction, member: discord.Member = None, inviter: discord.Member = None):
        """Test welcome message"""
        if not isinstance(interaction.user, discord.Member) or not interaction.user.guild_permissions.manage_guild:
            await interaction.response.send_message("You don't have permission to test welcome messages!", ephemeral=True)
            return
            
        # Use provided member or default to command user
        test_member = member if member else interaction.user
        test_inviter = inviter if inviter else interaction.user
        
        # Create welcome embed exactly like the real one
        if inviter:
            embed = discord.Embed(
                title=f"{EMOJIS['wave']} Welcome!",
                description=f"Welcome {test_member.mention} to **{interaction.guild.name}**!\n\nInvited by: {test_inviter.mention}",
                color=COLORS['red']
            )
        else:
            embed = discord.Embed(
                title=f"{EMOJIS['wave']} Welcome!",
                description=f"Welcome {test_member.mention} to **{interaction.guild.name}**!",
                color=COLORS['red']
            )
        
        embed.set_thumbnail(url=test_member.display_avatar.url)
        embed.set_footer(text="This is a test welcome message")
        
        await interaction.response.send_message(embed=embed)

    # -------------------- Helper methods --------------------
    async def end_giveaway_logic(self, gv, result_channel):
        # find message and collect participants
        guild = self.bot.get_guild(gv['guild_id'])
        if not guild:
            return
        channel = guild.get_channel(gv['channel_id'])
        if not channel:
            return
        try:
            msg = await channel.fetch_message(gv['message_id'])
        except:
            msg = None
        participants = []
        if msg:
            for reaction in msg.reactions:
                if str(reaction.emoji) == "🎉":
                    async for user in reaction.users():
                        if not user.bot:
                            participants.append(user)
        # dedupe
        participants = list({u.id: u for u in participants}.values())
        if not participants:
            embed = discord.Embed(title="🎉 Congratulations!", description=f"**Prize:** {gv['prize']}\n**Winner(s):** No valid entries!\n**Hosted by:** <@{gv['host_id']}>", color=0xFF0066)
            await channel.send(embed=embed)
            await self.db.end_giveaway(gv['id'])
            return
        winners_count = min(gv['winners'], len(participants))
        winners = random.sample(participants, winners_count)
        mentions = ", ".join(w.mention for w in winners)
        
        # Result message exactly like second image format
        description = f"**Prize:** {gv['prize']}\n**Winner(s):** {mentions}\n**Hosted by:** <@{gv['host_id']}>\n\n{'-' * 25}\n\n• Open a ticket in <#1384085106561515560>\n• Please take a screenshot of this message and send it in your claim ticket!"
        
        embed = discord.Embed(title="🎉 Congratulations!", description=description, color=0xFF0066)
        await channel.send(embed=embed)
        await self.db.end_giveaway(gv['id'])

    async def reroll_giveaway(self, gv, result_channel):
        guild = self.bot.get_guild(gv['guild_id'])
        if not guild:
            return
        channel = guild.get_channel(gv['channel_id'])
        if not channel:
            return
        try:
            msg = await channel.fetch_message(gv['message_id'])
        except:
            msg = None
        participants = []
        if msg:
            for reaction in msg.reactions:
                if str(reaction.emoji) == "🎉":
                    async for user in reaction.users():
                        if not user.bot:
                            participants.append(user)
        participants = list({u.id: u for u in participants}.values())
        if not participants:
            embed = discord.Embed(title="🎉 Congratulations!", description=f"**Prize:** {gv['prize']}\n**Winner(s):** No valid entries!\n**Hosted by:** <@{gv['host_id']}>", color=0xFF0066)
            await channel.send(embed=embed)
            return
        winners_count = min(gv['winners'], len(participants))
        winners = random.sample(participants, winners_count)
        mentions = ", ".join(w.mention for w in winners)
        
        # Reroll message exactly like second image format
        description = f"**Prize:** {gv['prize']}\n**Winner(s):** {mentions}\n**Hosted by:** <@{gv['host_id']}>\n\n{'-' * 25}\n\n• Open a ticket in <#1384085106561515560>\n• Please take a screenshot of this message and send it in your claim ticket!"
        
        embed = discord.Embed(title="🎉 Congratulations!", description=description, color=0xFF0066)
        await channel.send(embed=embed)

    def parse_duration(self, duration_str):
        """Parse duration string like '1h', '30m', '2d' into minutes"""
        duration_str = duration_str.lower().strip()
        if not duration_str:
            return 0
        
        # Extract number and unit
        import re
        match = re.match(r'(\d+)([mhd])', duration_str)
        if not match:
            return 0
            
        amount, unit = match.groups()
        amount = int(amount)
        
        if unit == 'm':  # minutes
            return amount
        elif unit == 'h':  # hours
            return amount * 60
        elif unit == 'd':  # days
            return amount * 60 * 24
        else:
            return 0

    @tasks.loop(minutes=1)
    async def check_giveaways(self):
        """Check for giveaways that should end"""
        try:
            current_time = datetime.now(timezone.utc)
            active_giveaways = await self.db.get_active_giveaways_all()
            
            for gv in active_giveaways:
                end_time = datetime.fromisoformat(gv['end_time'])
                if current_time >= end_time:
                    await self.end_giveaway_logic(gv, None)
        except Exception as e:
            print(f"Error checking giveaways: {e}")

    @check_giveaways.before_loop
    async def before_check_giveaways(self):
        await self.bot.wait_until_ready()

# Add the cog to the bot
async def main():
    await bot.add_cog(InviteBot(bot))
    # Get Discord token from environment
    token = os.getenv("DISCORD_TOKEN")
    if not token:
        print("ERROR: DISCORD_TOKEN environment variable not set!")
        return
    await bot.start(token)

if __name__ == "__main__":
    asyncio.run(main())
