"""
Bot API Server - Exposes statistics and control endpoints
"""
import asyncio
import json
import time
import os
from datetime import datetime
from aiohttp import web
from aiohttp_cors import setup as cors_setup, ResourceOptions
import threading

class BotAPIServer:
    def __init__(self, cli, bot, port=8080):
        self.cli = cli
        self.bot = bot
        self.port = int(os.environ.get("PORT", port))  # Use Render's PORT env var
        self.app = web.Application()
        self.runner = None
        self.site = None
        
        # Statistics
        self.stats = {
            "start_time": time.time(),
            "total_runs": 0,
            "messages_sent": 0,
            "channels_created": 0,
            "channels_deleted": 0,
            "webhooks_created": 0,
            "errors": 0,
            "current_operation": "idle",
            "last_error": None
        }
        
        # Setup CORS for web access
        self.setup_cors()
        # Setup routes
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
            self.app.router.add_get('/stats', self.get_stats),
            self.app.router.add_get('/bot', self.get_bot_info),
            self.app.router.add_post('/command', self.execute_command),
            self.app.router.add_get('/servers', self.get_servers),
            self.app.router.add_get('/target', self.get_target),
            self.app.router.add_get('/logs', self.get_logs),
            self.app.router.add_post('/stop', self.stop_operations),
            self.app.router.add_get('/health', self.health_check),
        ]
        
        # Add CORS to all routes
        for route in routes:
            self.cors.add(route)
    
    async def get_stats(self, request):
        """Return current bot statistics"""
        uptime = time.time() - self.stats["start_time"]
        
        return web.json_response({
            "uptime_seconds": int(uptime),
            "uptime_formatted": self.format_uptime(uptime),
            "total_runs": self.stats["total_runs"],
            "messages_sent": self.stats["messages_sent"],
            "channels_created": self.stats["channels_created"],
            "channels_deleted": self.stats["channels_deleted"],
            "webhooks_created": self.stats["webhooks_created"],
            "errors": self.stats["errors"],
            "current_operation": self.stats["current_operation"],
            "last_error": self.stats["last_error"],
            "spam_active": self.cli.spam_active,
            "active_tasks": len(self.cli.spam_tasks) + len(self.cli.webhook_tasks)
        })
    
    async def get_bot_info(self, request):
        """Return bot information"""
        if not self.bot.user:
            return web.json_response({"error": "Bot not ready"}, status=503)
        
        return web.json_response({
            "username": str(self.bot.user),
            "id": str(self.bot.user.id),
            "discriminator": self.bot.user.discriminator,
            "server_count": len(self.bot.guilds),
            "ready": self.bot.is_ready()
        })
    
    async def get_servers(self, request):
        """Return list of servers"""
        servers = []
        for guild in self.bot.guilds:
            servers.append({
                "id": str(guild.id),
                "name": guild.name,
                "member_count": guild.member_count,
                "channel_count": len(guild.channels),
                "owner_id": str(guild.owner_id)
            })
        
        return web.json_response({"servers": servers})
    
    async def get_target(self, request):
        """Return current target server"""
        if not self.cli.target_guild:
            return web.json_response({"target": None})
        
        return web.json_response({
            "target": {
                "id": str(self.cli.target_guild.id),
                "name": self.cli.target_guild.name,
                "member_count": self.cli.target_guild.member_count,
                "channel_count": len(self.cli.target_guild.channels)
            }
        })
    
    async def get_logs(self, request):
        """Return recent logs"""
        limit = int(request.query.get('limit', 20))
        return web.json_response({
            "logs": self.cli.nuke_logs[-limit:] if self.cli.nuke_logs else []
        })
    
    async def execute_command(self, request):
        """Execute a bot command"""
        try:
            data = await request.json()
            command = data.get('command', '')
            
            if not command:
                return web.json_response({"error": "No command provided"}, status=400)
            
            # Execute command in bot's event loop
            command_parts = command.strip().split()
            asyncio.create_task(self.cli.execute_command(command_parts))
            
            return web.json_response({
                "success": True,
                "command": command,
                "timestamp": datetime.utcnow().isoformat()
            })
        
        except Exception as e:
            self.stats["errors"] += 1
            self.stats["last_error"] = str(e)
            return web.json_response({"error": str(e)}, status=500)
    
    async def stop_operations(self, request):
        """Stop all active operations"""
        self.cli.spam_active = False
        for task in self.cli.spam_tasks + self.cli.webhook_tasks:
            try:
                task.cancel()
            except:
                pass
        self.cli.spam_tasks.clear()
        self.cli.webhook_tasks.clear()
        
        self.stats["current_operation"] = "idle"
        
        return web.json_response({
            "success": True,
            "message": "All operations stopped"
        })
    
    async def health_check(self, request):
        """Health check for Render"""
        return web.json_response({
            "status": "online",
            "timestamp": datetime.utcnow().isoformat()
        })
    
    def format_uptime(self, seconds):
        """Format uptime in human-readable format"""
        days = int(seconds // 86400)
        hours = int((seconds % 86400) // 3600)
        minutes = int((seconds % 3600) // 60)
        secs = int(seconds % 60)
        
        parts = []
        if days > 0:
            parts.append(f"{days}d")
        if hours > 0:
            parts.append(f"{hours}h")
        if minutes > 0:
            parts.append(f"{minutes}m")
        parts.append(f"{secs}s")
        
        return " ".join(parts)
    
    def increment_stat(self, stat_name):
        """Increment a statistic counter"""
        if stat_name in self.stats:
            self.stats[stat_name] += 1
    
    def set_operation(self, operation):
        """Set current operation status"""
        self.stats["current_operation"] = operation
        if operation != "idle":
            self.stats["total_runs"] += 1
    
    async def start(self):
        """Start the API server"""
        self.runner = web.AppRunner(self.app)
        await self.runner.setup()
        self.site = web.TCPSite(self.runner, '0.0.0.0', self.port)  # Bind to all interfaces for Render
        await self.site.start()
        print(f"  • API server running on http://0.0.0.0:{self.port}")
    
    async def stop(self):
        """Stop the API server"""
        if self.site:
            await self.site.stop()
        if self.runner:
            await self.runner.cleanup()
