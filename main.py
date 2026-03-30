import discord
from discord.ext import commands, tasks
from discord import app_commands
import json
import os
import time
import asyncio
from datetime import datetime, timezone

# ─────────────────────────────────────────────
#  CONFIG
# ─────────────────────────────────────────────
BOT_OWNER_ID = 253335267618848778
DATA_FILE = "data.json"
START_TIME = time.time()

DANGEROUS_PERMISSIONS = [
    "administrator",
    "manage_guild",
    "manage_roles",
    "manage_channels",
    "kick_members",
    "ban_members",
    "manage_webhooks",
    "manage_expressions",
    "mention_everyone",
    "moderate_members",
]

# ─────────────────────────────────────────────
#  DATA HELPERS
# ─────────────────────────────────────────────
def load_data():
    if not os.path.exists(DATA_FILE):
        return {}
    with open(DATA_FILE, "r") as f:
        return json.load(f)

def save_data(data):
    with open(DATA_FILE, "w") as f:
        json.dump(data, f, indent=2)

def get_guild_data(guild_id: int):
    data = load_data()
    gid = str(guild_id)
    if gid not in data:
        data[gid] = {
            "admins": [],
            "whitelist": [],
            "isolate_role_id": None,
            "action_counts": {}
        }
        save_data(data)
    return data[gid], data

def save_guild_data(guild_id: int, guild_data: dict):
    data = load_data()
    data[str(guild_id)] = guild_data
    save_data(data)

def is_whitelisted(guild_id: int, user_id: int) -> bool:
    gd, _ = get_guild_data(guild_id)
    return user_id in gd.get("whitelist", [])

def is_admin(guild_id: int, user_id: int) -> bool:
    gd, _ = get_guild_data(guild_id)
    return user_id in gd.get("admins", [])

def increment_action(guild_id: int, user_id: int, action: str) -> int:
    gd, data = get_guild_data(guild_id)
    uid = str(user_id)
    if uid not in gd["action_counts"]:
        gd["action_counts"][uid] = {}
    gd["action_counts"][uid][action] = gd["action_counts"][uid].get(action, 0) + 1
    save_guild_data(guild_id, gd)
    return gd["action_counts"][uid][action]

# ─────────────────────────────────────────────
#  EMBED BUILDER
# ─────────────────────────────────────────────
def make_embed(title: str, description: str, color=0xFF0000, fields: list = None, footer: str = None):
    embed = discord.Embed(title=title, description=description, color=color, timestamp=datetime.now(timezone.utc))
    if fields:
        for name, value, inline in fields:
            embed.add_field(name=name, value=value, inline=inline)
    embed.set_footer(text=footer or "Security Bot")
    return embed

# ─────────────────────────────────────────────
#  BOT SETUP
# ─────────────────────────────────────────────
intents = discord.Intents.all()
bot = commands.Bot(command_prefix="!", intents=intents, help_command=None)

# ─────────────────────────────────────────────
#  CHECKS
# ─────────────────────────────────────────────
def admin_only():
    async def predicate(interaction: discord.Interaction):
        uid = interaction.user.id
        gid = interaction.guild_id

        # Bot owner always passes
        if uid == BOT_OWNER_ID:
            return True

        # Must be an admin in our system
        if not is_admin(gid, uid):
            await interaction.response.send_message(
                embed=make_embed("❌ Access Denied", "You must be a **Security Bot Admin** to use this command."),
                ephemeral=True
            )
            return False

        # User must be ABOVE the bot in role hierarchy
        member = interaction.user
        bot_member = interaction.guild.get_member(bot.user.id)
        if bot_member and member.top_role <= bot_member.top_role:
            await interaction.response.send_message(
                embed=make_embed("❌ Access Denied", "Your highest role must be **above** the bot's role to use commands."),
                ephemeral=True
            )
            return False

        return True
    return app_commands.check(predicate)

def owner_only():
    async def predicate(interaction: discord.Interaction):
        if interaction.user.id != BOT_OWNER_ID:
            await interaction.response.send_message(
                embed=make_embed("❌ Access Denied", "Only the **Bot Owner** can use this command."),
                ephemeral=True
            )
            return False
        return True
    return app_commands.check(predicate)

# ─────────────────────────────────────────────
#  DM LOGGER
# ─────────────────────────────────────────────
async def dm_owner(embed: discord.Embed):
    try:
        owner = await bot.fetch_user(BOT_OWNER_ID)
        await owner.send(embed=embed)
    except Exception:
        pass

# ─────────────────────────────────────────────
#  ISOLATE ROLE SETUP
# ─────────────────────────────────────────────
async def setup_isolate_role(guild: discord.Guild) -> discord.Role:
    gd, _ = get_guild_data(guild.id)
    role_id = gd.get("isolate_role_id")

    # Check if role still exists
    role = guild.get_role(role_id) if role_id else None

    if not role:
        # Create role
        role = await guild.create_role(
            name="Isolated",
            color=discord.Color.dark_red(),
            reason="Security Bot: Quarantine role setup"
        )
        gd["isolate_role_id"] = role.id
        save_guild_data(guild.id, gd)

    # Fix guild-level permissions (deny everything for this role)
    try:
        await guild.edit(
            reason="Security Bot: Isolate role permission fix"
        )
    except Exception:
        pass

    # Fix permissions in every channel
    for channel in guild.channels:
        try:
            await channel.set_permissions(
                role,
                send_messages=False,
                read_messages=False,
                connect=False,
                speak=False,
                add_reactions=False,
                create_public_threads=False,
                create_private_threads=False,
                send_messages_in_threads=False,
                reason="Security Bot: Isolate role lockout"
            )
        except Exception:
            pass

    return role

# ─────────────────────────────────────────────
#  ON READY
# ─────────────────────────────────────────────
@bot.event
async def on_ready():
    print(f"[+] Logged in as {bot.user} ({bot.user.id})")
    try:
        synced = await bot.tree.sync()
        print(f"[+] Synced {len(synced)} slash commands")
    except Exception as e:
        print(f"[-] Sync error: {e}")

    # Setup isolate roles on all guilds
    for guild in bot.guilds:
        try:
            await setup_isolate_role(guild)
        except Exception as e:
            print(f"[-] Could not setup isolate role in {guild.name}: {e}")

    embed = make_embed(
        "🟢 Bot Online",
        f"Security Bot is now online and active across **{len(bot.guilds)}** server(s).",
        color=0xFF0000
    )
    await dm_owner(embed)

@bot.event
async def on_guild_join(guild: discord.Guild):
    try:
        await setup_isolate_role(guild)
    except Exception as e:
        print(f"[-] Could not setup isolate role in {guild.name}: {e}")

    embed = make_embed(
        "📥 Joined New Server",
        f"Joined **{guild.name}** (`{guild.id}`)\nIsolate role has been created and configured.",
        color=0xFF0000
    )
    await dm_owner(embed)

# ─────────────────────────────────────────────
#  AUTO-MOD EVENTS
# ─────────────────────────────────────────────
async def kick_user(guild: discord.Guild, user: discord.Member, reason: str):
    try:
        embed = make_embed(
            "🔨 Automatic Action — Kick",
            f"You were **kicked** from **{guild.name}**.\n**Reason:** {reason}",
            color=0xFF0000
        )
        await user.send(embed=embed)
    except Exception:
        pass
    try:
        await user.kick(reason=f"Security Bot: {reason}")
    except Exception:
        pass

    log_embed = make_embed(
        "⚠️ Auto-Kick Executed",
        f"**User:** {user} (`{user.id}`)\n**Server:** {guild.name} (`{guild.id}`)\n**Reason:** {reason}",
        color=0xFF0000
    )
    await dm_owner(log_embed)

# BOT ADDED
@bot.event
async def on_member_join(member: discord.Member):
    if not member.bot:
        return

    guild = member.guild

    # Find who added the bot via audit log
    adder = None
    try:
        await asyncio.sleep(1)
        async for entry in guild.audit_logs(limit=10, action=discord.AuditLogAction.bot_add):
            if entry.target.id == member.id:
                adder = entry.user
                break
    except Exception:
        pass

    if adder and is_whitelisted(guild.id, adder.id):
        return  # Allowed

    # Kick the bot
    try:
        await member.kick(reason="Security Bot: Unauthorized bot addition")
    except Exception:
        pass

    # Ban the adder
    if adder:
        try:
            await guild.ban(adder, reason="Security Bot: Added unauthorized bot", delete_message_days=0)
        except Exception:
            pass

    log_embed = make_embed(
        "🤖 Unauthorized Bot Detected",
        f"**Bot Added:** {member} (`{member.id}`)\n**Added By:** {adder} (`{adder.id if adder else 'Unknown'}`)\n**Server:** {guild.name}\n**Action:** Bot kicked, user banned.",
        color=0xFF0000
    )
    await dm_owner(log_embed)

# ROLE DELETE
@bot.event
async def on_guild_role_delete(role: discord.Role):
    guild = role.guild
    try:
        await asyncio.sleep(1)
        async for entry in guild.audit_logs(limit=5, action=discord.AuditLogAction.role_delete):
            user = entry.user
            if user.bot:
                return
            if is_whitelisted(guild.id, user.id):
                return
            count = increment_action(guild.id, user.id, "role_delete")
            if count >= 2:
                member = guild.get_member(user.id)
                if member:
                    await kick_user(guild, member, f"Deleted {count} roles (threshold reached)")
            break
    except Exception:
        pass

# BAN
@bot.event
async def on_member_ban(guild: discord.Guild, user: discord.User):
    try:
        await asyncio.sleep(1)
        async for entry in guild.audit_logs(limit=5, action=discord.AuditLogAction.ban):
            actor = entry.user
            if actor.bot:
                return
            if is_whitelisted(guild.id, actor.id):
                return
            count = increment_action(guild.id, actor.id, "ban")
            if count >= 2:
                member = guild.get_member(actor.id)
                if member:
                    await kick_user(guild, member, f"Banned {count} members (threshold reached)")
            break
    except Exception:
        pass

# KICK
@bot.event
async def on_member_remove(member: discord.Member):
    guild = member.guild
    try:
        await asyncio.sleep(1)
        async for entry in guild.audit_logs(limit=5, action=discord.AuditLogAction.kick):
            if entry.target.id == member.id:
                actor = entry.user
                if actor.bot:
                    return
                if is_whitelisted(guild.id, actor.id):
                    return
                count = increment_action(guild.id, actor.id, "kick")
                if count >= 2:
                    m = guild.get_member(actor.id)
                    if m:
                        await kick_user(guild, m, f"Kicked {count} members (threshold reached)")
                break
    except Exception:
        pass

# CHANNEL DELETE
@bot.event
async def on_guild_channel_delete(channel: discord.abc.GuildChannel):
    guild = channel.guild
    try:
        await asyncio.sleep(1)
        async for entry in guild.audit_logs(limit=5, action=discord.AuditLogAction.channel_delete):
            actor = entry.user
            if actor.bot:
                return
            if is_whitelisted(guild.id, actor.id):
                return
            count = increment_action(guild.id, actor.id, "channel_delete")
            if count >= 2:
                member = guild.get_member(actor.id)
                if member:
                    await kick_user(guild, member, f"Deleted {count} channels (threshold reached)")
            break
    except Exception:
        pass

# CHANNEL CREATE
@bot.event
async def on_guild_channel_create(channel: discord.abc.GuildChannel):
    guild = channel.guild
    # Fix isolate role perms on new channel
    gd, _ = get_guild_data(guild.id)
    role = guild.get_role(gd.get("isolate_role_id"))
    if role:
        try:
            await channel.set_permissions(
                role,
                send_messages=False,
                read_messages=False,
                connect=False,
                speak=False,
                add_reactions=False,
                reason="Security Bot: Isolate role lockout on new channel"
            )
        except Exception:
            pass

    try:
        await asyncio.sleep(1)
        async for entry in guild.audit_logs(limit=5, action=discord.AuditLogAction.channel_create):
            actor = entry.user
            if actor.bot:
                return
            if is_whitelisted(guild.id, actor.id):
                return
            count = increment_action(guild.id, actor.id, "channel_create")
            if count >= 2:
                member = guild.get_member(actor.id)
                if member:
                    await kick_user(guild, member, f"Created {count} channels (threshold reached)")
            break
    except Exception:
        pass

# ROLE CREATE
@bot.event
async def on_guild_role_create(role: discord.Role):
    guild = role.guild
    try:
        await asyncio.sleep(1)
        async for entry in guild.audit_logs(limit=5, action=discord.AuditLogAction.role_create):
            actor = entry.user
            if actor.bot:
                return
            if is_whitelisted(guild.id, actor.id):
                return
            count = increment_action(guild.id, actor.id, "role_create")
            if count >= 2:
                member = guild.get_member(actor.id)
                if member:
                    await kick_user(guild, member, f"Created {count} roles (threshold reached)")
            break
    except Exception:
        pass

# GUILD UPDATE (server settings, pfp, etc.)
@bot.event
async def on_guild_update(before: discord.Guild, after: discord.Guild):
    guild = after
    try:
        await asyncio.sleep(1)
        async for entry in guild.audit_logs(limit=5, action=discord.AuditLogAction.guild_update):
            actor = entry.user
            if actor.bot:
                return
            if is_whitelisted(guild.id, actor.id):
                return
            member = guild.get_member(actor.id)
            if member:
                await kick_user(guild, member, "Modified server settings")
            break
    except Exception:
        pass

# AUTO MOD RULE UPDATE
@bot.event
async def on_automod_rule_create(rule: discord.AutoModRule):
    guild = rule.guild
    try:
        await asyncio.sleep(1)
        async for entry in guild.audit_logs(limit=5, action=discord.AuditLogAction.automod_rule_create):
            actor = entry.user
            if actor.bot:
                return
            if is_whitelisted(guild.id, actor.id):
                return
            member = guild.get_member(actor.id)
            if member:
                await kick_user(guild, member, "Touched AutoMod rules")
            break
    except Exception:
        pass

@bot.event
async def on_automod_rule_update(rule: discord.AutoModRule):
    guild = rule.guild
    try:
        await asyncio.sleep(1)
        async for entry in guild.audit_logs(limit=5, action=discord.AuditLogAction.automod_rule_update):
            actor = entry.user
            if actor.bot:
                return
            if is_whitelisted(guild.id, actor.id):
                return
            member = guild.get_member(actor.id)
            if member:
                await kick_user(guild, member, "Modified AutoMod rules")
            break
    except Exception:
        pass

@bot.event
async def on_automod_rule_delete(rule: discord.AutoModRule):
    guild = rule.guild
    try:
        await asyncio.sleep(1)
        async for entry in guild.audit_logs(limit=5, action=discord.AuditLogAction.automod_rule_delete):
            actor = entry.user
            if actor.bot:
                return
            if is_whitelisted(guild.id, actor.id):
                return
            member = guild.get_member(actor.id)
            if member:
                await kick_user(guild, member, "Deleted AutoMod rules")
            break
    except Exception:
        pass

# ROLE POSITION UPDATE (moving roles)
@bot.event
async def on_guild_role_update(before: discord.Role, after: discord.Role):
    guild = after.guild
    if before.position == after.position and before.permissions == after.permissions:
        return
    try:
        await asyncio.sleep(1)
        async for entry in guild.audit_logs(limit=5, action=discord.AuditLogAction.role_update):
            if entry.target.id != after.id:
                continue
            actor = entry.user
            if actor.bot:
                return
            if is_whitelisted(guild.id, actor.id):
                return
            member = guild.get_member(actor.id)
            if member:
                await kick_user(guild, member, "Moved or edited roles")
            break
    except Exception:
        pass

# DANGEROUS ROLE GIVEN
@bot.event
async def on_member_update(before: discord.Member, after: discord.Member):
    guild = after.guild
    added_roles = [r for r in after.roles if r not in before.roles]
    if not added_roles:
        return

    for role in added_roles:
        perms = role.permissions
        dangerous = any([
            perms.administrator,
            perms.manage_guild,
            perms.manage_roles,
            perms.manage_channels,
            perms.kick_members,
            perms.ban_members,
            perms.manage_webhooks,
            perms.mention_everyone,
            perms.moderate_members,
        ])
        if not dangerous:
            continue

        # Find who gave the role
        try:
            await asyncio.sleep(1)
            async for entry in guild.audit_logs(limit=5, action=discord.AuditLogAction.member_role_update):
                if entry.target.id != after.id:
                    continue
                actor = entry.user
                if actor.bot:
                    return
                if is_whitelisted(guild.id, actor.id):
                    return

                # Remove the dangerous role from the recipient
                try:
                    await after.remove_roles(role, reason="Security Bot: Dangerous role removal")
                except Exception:
                    pass

                # Strip all roles from actor
                giver = guild.get_member(actor.id)
                if giver:
                    removable = [r for r in giver.roles if r != guild.default_role]
                    try:
                        await giver.remove_roles(*removable, reason="Security Bot: Punished for giving dangerous role")
                    except Exception:
                        pass

                log_embed = make_embed(
                    "🚨 Dangerous Role Attempt Blocked",
                    f"**Offender:** {actor} (`{actor.id}`)\n**Target:** {after} (`{after.id}`)\n**Role:** {role.name} (`{role.id}`)\n**Action:** Dangerous role removed from target, offender's roles cleared.",
                    color=0xFF0000
                )
                await dm_owner(log_embed)
                break
        except Exception:
            pass

# ─────────────────────────────────────────────
#  SLASH COMMANDS
# ─────────────────────────────────────────────

# /ping
@bot.tree.command(name="ping", description="Check the bot's latency.")
async def ping(interaction: discord.Interaction):
    latency = round(bot.latency * 1000)
    embed = make_embed(
        "🏓 Pong!",
        f"> **Websocket Latency:** `{latency}ms`",
        color=0xFF0000
    )
    await interaction.response.send_message(embed=embed)

# /uptime
@bot.tree.command(name="uptime", description="Check how long the bot has been online.")
async def uptime(interaction: discord.Interaction):
    elapsed = int(time.time() - START_TIME)
    hours, remainder = divmod(elapsed, 3600)
    minutes, seconds = divmod(remainder, 60)
    embed = make_embed(
        "⏱️ Uptime",
        f"> **Online for:** `{hours}h {minutes}m {seconds}s`",
        color=0xFF0000
    )
    await interaction.response.send_message(embed=embed)

# /isolate
@bot.tree.command(name="isolate", description="Quarantine a user.")
@app_commands.describe(user="The user to isolate")
@admin_only()
async def isolate(interaction: discord.Interaction, user: discord.Member):
    await interaction.response.defer(ephemeral=False)
    guild = interaction.guild
    gd, _ = get_guild_data(guild.id)
    isolate_role = guild.get_role(gd.get("isolate_role_id"))

    if not isolate_role:
        isolate_role = await setup_isolate_role(guild)

    # Save old roles and strip them
    old_roles = [r for r in user.roles if r != guild.default_role]
    try:
        await user.remove_roles(*old_roles, reason="Security Bot: Isolating user")
    except Exception:
        pass
    try:
        await user.add_roles(isolate_role, reason="Security Bot: Isolating user")
    except Exception:
        pass

    embed = make_embed(
        "🔒 User Isolated",
        f"> **User:** {user.mention} (`{user.id}`)\n> **Moderator:** {interaction.user.mention}\n> **Status:** Quarantined — all roles removed.",
        color=0xFF0000,
        fields=[("Roles Removed", str(len(old_roles)), True)]
    )
    await interaction.followup.send(embed=embed)

    log_embed = make_embed(
        "🔒 Isolate Used",
        f"**User:** {user} (`{user.id}`)\n**By:** {interaction.user} (`{interaction.user.id}`)\n**Server:** {guild.name}",
        color=0xFF0000
    )
    await dm_owner(log_embed)

# /unisolate
@bot.tree.command(name="unisolate", description="Remove a user from quarantine.")
@app_commands.describe(user="The user to unisolate")
@admin_only()
async def unisolate(interaction: discord.Interaction, user: discord.Member):
    await interaction.response.defer()
    guild = interaction.guild
    gd, _ = get_guild_data(guild.id)
    isolate_role = guild.get_role(gd.get("isolate_role_id"))

    if isolate_role and isolate_role in user.roles:
        try:
            await user.remove_roles(isolate_role, reason="Security Bot: Unisolating user")
        except Exception:
            pass

    embed = make_embed(
        "🔓 User Unisolated",
        f"> **User:** {user.mention} (`{user.id}`)\n> **Moderator:** {interaction.user.mention}\n> **Status:** Released from quarantine.",
        color=0xFF0000
    )
    await interaction.followup.send(embed=embed)

    log_embed = make_embed(
        "🔓 Unisolate Used",
        f"**User:** {user} (`{user.id}`)\n**By:** {interaction.user} (`{interaction.user.id}`)\n**Server:** {guild.name}",
        color=0xFF0000
    )
    await dm_owner(log_embed)

# /whitelist (add)
@bot.tree.command(name="whitelist", description="Whitelist a user or list whitelisted users.")
@app_commands.describe(user="User to whitelist (leave empty to list)")
@admin_only()
async def whitelist(interaction: discord.Interaction, user: discord.Member = None):
    guild = interaction.guild
    gd, _ = get_guild_data(guild.id)

    if user is None:
        wl = gd.get("whitelist", [])
        if not wl:
            desc = "> No whitelisted users."
        else:
            desc = "\n".join([f"> <@{uid}> (`{uid}`)" for uid in wl])
        embed = make_embed("📋 Whitelist", desc, color=0xFF0000)
        await interaction.response.send_message(embed=embed)
        return

    if user.id in gd.get("whitelist", []):
        await interaction.response.send_message(
            embed=make_embed("⚠️ Already Whitelisted", f"{user.mention} is already whitelisted.", color=0xFF0000),
            ephemeral=True
        )
        return

    gd["whitelist"].append(user.id)
    save_guild_data(guild.id, gd)

    embed = make_embed(
        "✅ User Whitelisted",
        f"> **User:** {user.mention} (`{user.id}`)\n> **By:** {interaction.user.mention}",
        color=0xFF0000
    )
    await interaction.response.send_message(embed=embed)

# /unwhitelist
@bot.tree.command(name="unwhitelist", description="Remove a user from the whitelist.")
@app_commands.describe(user="User to remove from whitelist")
@admin_only()
async def unwhitelist(interaction: discord.Interaction, user: discord.Member):
    guild = interaction.guild
    gd, _ = get_guild_data(guild.id)

    if user.id not in gd.get("whitelist", []):
        await interaction.response.send_message(
            embed=make_embed("⚠️ Not Whitelisted", f"{user.mention} is not in the whitelist.", color=0xFF0000),
            ephemeral=True
        )
        return

    gd["whitelist"].remove(user.id)
    save_guild_data(guild.id, gd)

    embed = make_embed(
        "🗑️ User Removed from Whitelist",
        f"> **User:** {user.mention} (`{user.id}`)\n> **By:** {interaction.user.mention}",
        color=0xFF0000
    )
    await interaction.response.send_message(embed=embed)

# /admin group
admin_group = app_commands.Group(name="admin", description="Manage Security Bot admins.")

@admin_group.command(name="add", description="Add a Security Bot admin. (Bot Owner only)")
@app_commands.describe(user="User to add as admin")
@owner_only()
async def admin_add(interaction: discord.Interaction, user: discord.Member):
    guild = interaction.guild
    gd, _ = get_guild_data(guild.id)

    if user.id in gd.get("admins", []):
        await interaction.response.send_message(
            embed=make_embed("⚠️ Already Admin", f"{user.mention} is already an admin.", color=0xFF0000),
            ephemeral=True
        )
        return

    gd["admins"].append(user.id)
    save_guild_data(guild.id, gd)

    embed = make_embed(
        "✅ Admin Added",
        f"> **User:** {user.mention} (`{user.id}`)\n> Added as Security Bot Admin.",
        color=0xFF0000
    )
    await interaction.response.send_message(embed=embed)

@admin_group.command(name="remove", description="Remove a Security Bot admin. (Bot Owner only)")
@app_commands.describe(user="User to remove from admins")
@owner_only()
async def admin_remove(interaction: discord.Interaction, user: discord.Member):
    guild = interaction.guild
    gd, _ = get_guild_data(guild.id)

    if user.id not in gd.get("admins", []):
        await interaction.response.send_message(
            embed=make_embed("⚠️ Not an Admin", f"{user.mention} is not an admin.", color=0xFF0000),
            ephemeral=True
        )
        return

    gd["admins"].remove(user.id)
    save_guild_data(guild.id, gd)

    embed = make_embed(
        "🗑️ Admin Removed",
        f"> **User:** {user.mention} (`{user.id}`)\n> Removed from Security Bot Admins.",
        color=0xFF0000
    )
    await interaction.response.send_message(embed=embed)

@admin_group.command(name="list", description="List all Security Bot admins.")
@owner_only()
async def admin_list(interaction: discord.Interaction):
    guild = interaction.guild
    gd, _ = get_guild_data(guild.id)
    admins = gd.get("admins", [])

    if not admins:
        desc = "> No admins configured."
    else:
        desc = "\n".join([f"> <@{uid}> (`{uid}`)" for uid in admins])

    embed = make_embed("👑 Security Bot Admins", desc, color=0xFF0000)
    await interaction.response.send_message(embed=embed)

bot.tree.add_command(admin_group)

# ─────────────────────────────────────────────
#  RUN
# ─────────────────────────────────────────────
TOKEN = os.environ.get("DISCORD_TOKEN")
if not TOKEN:
    raise ValueError("DISCORD_TOKEN environment variable not set!")

bot.run(TOKEN)
