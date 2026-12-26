"""
Authentication Bot - Generates 24-hour access keys for panel
"""
import discord
from discord.ext import commands
import asyncio
import secrets
import string
import json
import time
import os
from datetime import datetime, timedelta
from aiohttp import web
from aiohttp_cors import setup as cors_setup, ResourceOptions

# Configuration
AUTH_BOT_TOKEN = ""  # Set your auth bot token here
AUTH_BOT_PREFIX = "!"
AUTH_API_PORT = 8081
AUTHORIZED_USER_IDS = []  # Add Discord user IDs who can generate keys

class KeyManager:
    def __init__(self):
        self.keys = {}  # {key: {"created": timestamp, "expires": timestamp, "user_id": id, "username": str}}
        self.load_keys()
    
    def generate_key(self, user_id, username):
        """Generate a new 24-hour key"""
        # Generate secure random key (32 characters)
        key = ''.join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(32))
        
        now = time.time()
        expires = now + (24 * 60 * 60)  # 24 hours from now
        
        self.keys[key] = {
            "created": now,
            "expires": expires,
            "user_id": user_id,
            "username": username,
            "created_formatted": datetime.fromtimestamp(now).isoformat(),
            "expires_formatted": datetime.fromtimestamp(expires).isoformat()
        }
        
        self.save_keys()
        return key
    
    def validate_key(self, key):
        """Check if a key is valid and not expired"""
        if key not in self.keys:
            return False, "Invalid key"
        
        key_data = self.keys[key]
        now = time.time()
        
        if now > key_data["expires"]:
            # Key expired, remove it
            del self.keys[key]
            self.save_keys()
            return False, "Key expired"
        
        time_left = key_data["expires"] - now
        hours_left = int(time_left // 3600)
        minutes_left = int((time_left % 3600) // 60)
        
        return True, {
            "valid": True,
            "user": key_data["username"],
            "time_left": f"{hours_left}h {minutes_left}m",
            "expires": key_data["expires_formatted"]
        }
    
    def revoke_key(self, key):
        """Revoke a key"""
        if key in self.keys:
            del self.keys[key]
            self.save_keys()
            return True
        return False
    
    def cleanup_expired(self):
        """Remove all expired keys"""
        now = time.time()
        expired = [k for k, v in self.keys.items() if v["expires"] < now]
        for key in expired:
            del self.keys[key]
        if expired:
            self.save_keys()
        return len(expired)
    
    def list_keys(self):
        """List all active keys"""
        self.cleanup_expired()
        return self.keys
    
    def save_keys(self):
        """Save keys to file"""
        with open("auth_keys.json", "w") as f:
            json.dump(self.keys, f, indent=2)
    
    def load_keys(self):
        """Load keys from file"""
        if os.path.exists("auth_keys.json"):
            try:
                with open("auth_keys.json", "r") as f:
                    self.keys = json.load(f)
                self.cleanup_expired()
            except:
                self.keys = {}

class AuthAPIServer:
    def __init__(self, key_manager, port=8081):
        self.key_manager = key_manager
        self.port = int(os.environ.get("PORT", port))  # Use Render's PORT env var
        self.app = web.Application()
        self.runner = None
        self.site = None
        
        self.setup_cors()
        self.setup_routes()
    
    def setup_cors(self):
        """Setup CORS to allow web access"""
        cors = cors_setup(self.app, defaults={
            "*": ResourceOptions(
                allow_credentials=True,
                expose_headers="*",
                allow_headers="*",
                allow_methods="*"
            )
        })
        self.cors = cors
    
    def setup_routes(self):
        routes = [
            self.app.router.add_post('/validate', self.validate_key),
            self.app.router.add_get('/health', self.health_check),
        ]
        
        # Add CORS to all routes
        for route in routes:
            self.cors.add(route)
    
    async def validate_key(self, request):
        """Validate a key via API"""
        try:
            data = await request.json()
            key = data.get('key', '')
            
            if not key:
                return web.json_response({"valid": False, "error": "No key provided"}, status=400)
            
            is_valid, result = self.key_manager.validate_key(key)
            
            if is_valid:
                return web.json_response(result)
            else:
                return web.json_response({"valid": False, "error": result}, status=401)
        
        except Exception as e:
            return web.json_response({"valid": False, "error": str(e)}, status=500)
    
    async def health_check(self, request):
        """Health check endpoint"""
        return web.json_response({
            "status": "online",
            "active_keys": len(self.key_manager.keys),
            "timestamp": datetime.utcnow().isoformat()
        })
    
    async def start(self):
        """Start the API server"""
        self.runner = web.AppRunner(self.app)
        await self.runner.setup()
        self.site = web.TCPSite(self.runner, '0.0.0.0', self.port)  # Bind to all interfaces
        await self.site.start()
        print(f"Auth API server running on http://0.0.0.0:{self.port}")
    
    async def stop(self):
        """Stop the API server"""
        if self.site:
            await self.site.stop()
        if self.runner:
            await self.runner.cleanup()

def run_auth_bot():
    # Load config from environment or file
    token = os.environ.get("DISCORD_TOKEN")
    authorized_users_env = os.environ.get("AUTHORIZED_USERS")
    
    if authorized_users_env:
        # Parse comma-separated user IDs from environment
        authorized_users = [int(uid.strip()) for uid in authorized_users_env.split(",") if uid.strip().isdigit()]
    else:
        authorized_users = []
    
    # Try loading from file if no env vars
    config_file = "auth_config.json"
    if not token and os.path.exists(config_file):
        with open(config_file, "r") as f:
            config = json.load(f)
            token = config.get("token", "")
            authorized_users = config.get("authorized_users", [])
    elif not token:
        # Interactive setup (for local development)
        print("\n=== Auth Bot Setup ===")
        token = input("Enter auth bot token: ").strip()
        
        authorized_users = []
        print("\nEnter Discord user IDs who can generate keys (one per line, empty line to finish):")
        while True:
            user_id = input("User ID: ").strip()
            if not user_id:
                break
            try:
                authorized_users.append(int(user_id))
            except ValueError:
                print("Invalid user ID, skipping")
        
        # Save config
        with open(config_file, "w") as f:
            json.dump({
                "token": token,
                "authorized_users": authorized_users
            }, f, indent=2)
        
        print("\nConfig saved to auth_config.json")
    
    if not token:
        print("Error: No bot token provided")
        return
    
    # Setup bot
    intents = discord.Intents.default()
    intents.message_content = True
    bot = commands.Bot(command_prefix=AUTH_BOT_PREFIX, intents=intents)
    
    key_manager = KeyManager()
    
    @bot.event
    async def on_ready():
        print(f"\nAuth bot logged in as {bot.user}")
        print(f"Bot ID: {bot.user.id}")
        print(f"Authorized users: {authorized_users}")
        print(f"Command prefix: {AUTH_BOT_PREFIX}")
        
        # Start API server
        api_server = AuthAPIServer(key_manager, AUTH_API_PORT)
        await api_server.start()
        
        # Start cleanup task
        bot.loop.create_task(cleanup_task())
    
    async def cleanup_task():
        """Periodic cleanup of expired keys"""
        while True:
            await asyncio.sleep(3600)  # Run every hour
            removed = key_manager.cleanup_expired()
            if removed > 0:
                print(f"Cleaned up {removed} expired keys")
    
    @bot.command(name="genkey")
    async def generate_key(ctx):
        """Generate a 24-hour access key"""
        # Check if user is authorized
        if authorized_users and ctx.author.id not in authorized_users:
            embed = discord.Embed(
                title="Access Denied",
                description="You are not authorized to generate keys.",
                color=0xff5555
            )
            embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)
            embed.set_footer(text="CURE GO | Auth Bot")
            await ctx.send(embed=embed)
            return
        
        # Generate key
        key = key_manager.generate_key(ctx.author.id, str(ctx.author))
        
        # Send key via DM
        try:
            dm_embed = discord.Embed(
                title="Access Key Generated",
                description=f"**Key:** `{key}`\n**Valid for:** 24 hours\n**Expires:** {key_manager.keys[key]['expires_formatted']}\n\nKeep this key private! Anyone with this key can access the panel.",
                color=0x4bd18f
            )
            dm_embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)
            dm_embed.set_footer(text="CURE GO | Auth Bot")
            await ctx.author.send(embed=dm_embed)
            
            success_embed = discord.Embed(
                title="Success",
                description="Key generated and sent to your DMs!",
                color=0x4bd18f
            )
            success_embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)
            success_embed.set_footer(text="CURE GO | Auth Bot")
            await ctx.send(embed=success_embed)
            
            print(f"Key generated for {ctx.author} ({ctx.author.id})")
        
        except discord.Forbidden:
            error_embed = discord.Embed(
                title="DM Failed",
                description="Could not DM you. Enable DMs and try again.",
                color=0xff5555
            )
            error_embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)
            error_embed.set_footer(text="CURE GO | Auth Bot")
            await ctx.send(embed=error_embed)
    
    @bot.command(name="listkeys")
    async def list_keys(ctx):
        """List all active keys (admin only)"""
        if authorized_users and ctx.author.id not in authorized_users:
            embed = discord.Embed(
                title="Access Denied",
                description="You are not authorized to view keys.",
                color=0xff5555
            )
            embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)
            embed.set_footer(text="CURE GO | Auth Bot")
            await ctx.send(embed=embed)
            return
        
        keys = key_manager.list_keys()
        
        if not keys:
            embed = discord.Embed(
                title="Active Keys",
                description="No active keys.",
                color=0x64c8ff
            )
            embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)
            embed.set_footer(text="CURE GO | Auth Bot")
            await ctx.send(embed=embed)
            return
        
        key_list = ""
        for key, data in keys.items():
            time_left = data["expires"] - time.time()
            hours = int(time_left // 3600)
            key_list += f"`{key[:8]}...` | User: {data['username']} | Expires in: {hours}h\n"
        
        embed = discord.Embed(
            title="Active Keys",
            description=key_list,
            color=0x64c8ff
        )
        embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)
        embed.set_footer(text="CURE GO | Auth Bot")
        await ctx.send(embed=embed)
    
    @bot.command(name="revokekey")
    async def revoke_key(ctx, key: str):
        """Revoke a specific key"""
        if authorized_users and ctx.author.id not in authorized_users:
            embed = discord.Embed(
                title="Access Denied",
                description="You are not authorized to revoke keys.",
                color=0xff5555
            )
            embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)
            embed.set_footer(text="CURE GO | Auth Bot")
            await ctx.send(embed=embed)
            return
        
        if key_manager.revoke_key(key):
            embed = discord.Embed(
                title="Key Revoked",
                description=f"Key `{key[:8]}...` has been revoked.",
                color=0x4bd18f
            )
            embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)
            embed.set_footer(text="CURE GO | Auth Bot")
            await ctx.send(embed=embed)
        else:
            embed = discord.Embed(
                title="Key Not Found",
                description="Key not found in active keys.",
                color=0xff5555
            )
            embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)
            embed.set_footer(text="CURE GO | Auth Bot")
            await ctx.send(embed=embed)
    
    @bot.command(name="cleanup")
    async def cleanup(ctx):
        """Manually cleanup expired keys"""
        if authorized_users and ctx.author.id not in authorized_users:
            embed = discord.Embed(
                title="Access Denied",
                description="You are not authorized to cleanup keys.",
                color=0xff5555
            )
            embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)
            embed.set_footer(text="CURE GO | Auth Bot")
            await ctx.send(embed=embed)
            return
        
        removed = key_manager.cleanup_expired()
        embed = discord.Embed(
            title="Cleanup Complete",
            description=f"Removed {removed} expired keys.",
            color=0x4bd18f
        )
        embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)
        embed.set_footer(text="CURE GO | Auth Bot")
        await ctx.send(embed=embed)
    
    @bot.command(name="authstats")
    async def auth_stats(ctx):
        """Show auth bot statistics"""
        keys = key_manager.list_keys()
        
        embed = discord.Embed(
            title="Auth Bot Statistics",
            color=0x64c8ff
        )
        embed.add_field(name="Active Keys", value=str(len(keys)), inline=True)
        embed.add_field(name="API Port", value=str(AUTH_API_PORT), inline=True)
        embed.add_field(name="Authorized Users", value=str(len(authorized_users)), inline=True)
        embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)
        embed.set_footer(text="CURE GO | Auth Bot")
        
        await ctx.send(embed=embed)
    
    # Run bot
    try:
        bot.run(token)
    except discord.LoginFailure:
        print("Error: Invalid bot token")
    except Exception as e:
        print(f"Error: {e}")

if __name__ == "__main__":
    run_auth_bot()
