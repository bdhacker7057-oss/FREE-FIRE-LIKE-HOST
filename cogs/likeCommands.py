import discord
from discord.ext import commands, tasks
import aiohttp
from datetime import datetime
import json
import os
from dotenv import load_dotenv

load_dotenv()
API_URL = os.getenv("API_URL")
CONFIG_FILE = "like_channels.json"
AUTO_FILE = "auto_likes.json"


class LikeCommands(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.api_host = API_URL
        self.config_data = self.load_json(CONFIG_FILE, {"servers": {}})
        self.auto_data = self.load_json(AUTO_FILE, {"servers": {}, "auto": []})
        self.session = aiohttp.ClientSession()
        self.auto_like_loop.start()

    # =========================================================
    # JSON HELPERS
    # =========================================================
    def load_json(self, file, default):
        if os.path.exists(file):
            try:
                with open(file, "r") as f:
                    return json.load(f)
            except json.JSONDecodeError:
                print(f"⚠️ {file} corrupted. Resetting.")
        self.save_json(file, default)
        return default

    def save_json(self, file, data):
        with open(file, "w") as f:
            json.dump(data, f, indent=4)

    # =========================================================
    # CHANNEL CHECK
    # =========================================================
    async def check_channel(self, ctx):
        if ctx.guild is None:
            return True
        guild_id = str(ctx.guild.id)
        like_channels = self.config_data["servers"].get(guild_id, {}).get("like_channels", [])
        return not like_channels or str(ctx.channel.id) in like_channels

    # =========================================================
    # /LIKE COMMAND
    # =========================================================
    @commands.hybrid_command(name="like", description="Send a like to a Free Fire UID.")
    async def like(self, ctx, uid: str, server: str):
        if not await self.check_channel(ctx):
            await ctx.send("❌ You can’t use this command in this channel.", ephemeral=True)
            return
        await self.send_like(ctx, uid, server)

    # =========================================================
    # SET LIKE CHANNEL COMMAND
    # =========================================================
    @commands.hybrid_command(name="setlikechannel", description="Add or remove allowed channels for /like command.")
    @commands.has_permissions(administrator=True)
    async def set_like_channel(self, ctx, channel: discord.TextChannel):
        guild_id = str(ctx.guild.id)
        server_config = self.config_data["servers"].setdefault(guild_id, {})
        like_channels = server_config.setdefault("like_channels", [])

        cid = str(channel.id)
        if cid in like_channels:
            like_channels.remove(cid)
            msg = f"❌ {channel.mention} removed from allowed list."
        else:
            like_channels.append(cid)
            msg = f"✅ {channel.mention} added to allowed list."

        self.save_json(CONFIG_FILE, self.config_data)
        await ctx.reply(msg, mention_author=False)

    # =========================================================
    # SET AUTO LIKE CHANNEL COMMAND
    # =========================================================
    @commands.hybrid_command(name="setautolikechannel", description="Set a channel for Auto Like logs.")
    @commands.has_permissions(administrator=True)
    async def set_auto_like_channel(self, ctx, channel: discord.TextChannel):
        guild_id = str(ctx.guild.id)
        server_config = self.auto_data["servers"].setdefault(guild_id, {})
        server_config["auto_like_channel"] = str(channel.id)
        self.save_json(AUTO_FILE, self.auto_data)
        await ctx.reply(f"✅ Auto Like logs will be sent to {channel.mention}", mention_author=False)

    # =========================================================
    # AUTO LIKE COMMANDS
    # =========================================================
    @commands.hybrid_command(name="autolike", description="Automatically send likes every 24 hours.")
    async def autolike(self, ctx, uid: str, server: str):
        for entry in self.auto_data["auto"]:
            if entry["uid"] == uid and entry["server"].lower() == server.lower():
                await ctx.reply("⚠️ Already added for auto-like.", mention_author=False)
                return

        entry = {"uid": uid, "server": server, "last_run": str(datetime.now())}
        self.auto_data["auto"].append(entry)
        self.save_json(AUTO_FILE, self.auto_data)
        await ctx.reply(f"✅ Auto Like added for `{uid}` ({server}).", mention_author=False)

    @commands.hybrid_command(name="autolike-list", description="Show all Auto Likes.")
    async def autolike_list(self, ctx):
        if not self.auto_data["auto"]:
            await ctx.reply("📭 No active auto-likes.", mention_author=False)
            return
        embed = discord.Embed(title="💚 Active Auto Likes", color=discord.Color.green())
        for i, e in enumerate(self.auto_data["auto"], start=1):
            embed.add_field(
                name=f"{i}. UID: {e['uid']} ({e['server']})",
                value=f"⏱️ Last Run: {e['last_run']}",
                inline=False
            )
        await ctx.reply(embed=embed, mention_author=False)

    @commands.hybrid_command(name="autolike-remove", description="Remove a UID from auto-like list.")
    async def autolike_remove(self, ctx, uid: str):
        before = len(self.auto_data["auto"])
        self.auto_data["auto"] = [e for e in self.auto_data["auto"] if e["uid"] != uid]
        after = len(self.auto_data["auto"])
        self.save_json(AUTO_FILE, self.auto_data)
        if before == after:
            await ctx.reply("❌ UID not found in auto-like list.", mention_author=False)
        else:
            await ctx.reply(f"✅ UID `{uid}` removed from auto-like list.", mention_author=False)

    # =========================================================
    # AUTO LIKE LOOP (Every Hour)
    # =========================================================
    @tasks.loop(minutes=60)
    async def auto_like_loop(self):
        now = datetime.now()
        for entry in self.auto_data["auto"]:
            try:
                last = datetime.fromisoformat(entry["last_run"])
            except:
                last = now

            if (now - last).total_seconds() >= 86400:
                for guild_id, cfg in self.auto_data["servers"].items():
                    cid = cfg.get("auto_like_channel")
                    if cid:
                        channel = self.bot.get_channel(int(cid))
                        if channel:
                            embed = discord.Embed(
                                title="🔁 Auto Like Running",
                                description=f"UID: `{entry['uid']}` ({entry['server']})",
                                color=discord.Color.blurple(),
                                timestamp=now
                            )
                            await channel.send(embed=embed)
                            fake_ctx = await self.bot.get_context(await channel.send("..."))
                            await self.send_like(fake_ctx, entry["uid"], entry["server"], auto=True)
                            entry["last_run"] = str(now)
        self.save_json(AUTO_FILE, self.auto_data)

    # =========================================================
    # !!UID REGION SHORTCUT COMMAND
    # =========================================================
    @commands.Cog.listener()
    async def on_message(self, msg):
        if msg.author.bot or not msg.guild:
            return

        if msg.content.startswith("!!"):
            try:
                parts = msg.content[2:].strip().split()
                if len(parts) < 2:
                    await msg.reply("⚠️ Format: `!!uid region` (e.g. `!!123456 BD`)")
                    return

                uid, region = parts[0], parts[1]

                guild_id = str(msg.guild.id)
                allowed_channels = self.config_data["servers"].get(guild_id, {}).get("like_channels", [])
                if allowed_channels and str(msg.channel.id) not in allowed_channels:
                    await msg.reply("🚫 You can’t use this command in this channel.")
                    return

                ctx = await self.bot.get_context(msg)
                await self.send_like(ctx, uid, region)

            except Exception as e:
                print(f"!! command error: {e}")
                await msg.reply("⚠️ Format: `!!uid region` (e.g. `!!123456 BD`)")

        await self.bot.process_commands(msg)

    # =========================================================
    # BOT INFO COMMAND
    # =========================================================
    @commands.hybrid_command(name="botinfo", description="Show bot information and stats.")
    async def botinfo(self, ctx):
        embed = discord.Embed(
            title="🤖 DARK GHOST BOT INFO",
            color=discord.Color.gold(),
            timestamp=datetime.now()
        )
        embed.add_field(name="🧠 Developer", value="</> Rony Vai 👑", inline=False)
        embed.add_field(name="💻 Servers", value=str(len(self.bot.guilds)))
        embed.add_field(name="👥 Users", value=str(len(self.bot.users)))
        embed.add_field(name="⚡ Latency", value=f"{round(self.bot.latency * 1000)} ms")
        embed.set_thumbnail(url=self.bot.user.display_avatar.url)
        embed.set_footer(text="🔰 STAY WITH DARK GHOST • HAPPY GAMING 🎮")
        await ctx.reply(embed=embed, mention_author=False)

    # =========================================================
    # SEND LIKE FUNCTION
    # =========================================================
    async def send_like(self, ctx, uid, server, auto=False):
        try:
            url = f"{self.api_host}/like?uid={uid}&server={server}"
            async with self.session.get(url) as resp:
                if resp.status != 200:
                    await ctx.send("⚠️ API Error. Try again later.")
                    return
                data = await resp.json()

            embed = discord.Embed(
                title="**DARK GHOST CHEATS**",
                color=0x00FF7F if data.get("status") == 1 else 0xE74C3C,
                timestamp=datetime.now()
            )
            embed.set_thumbnail(url=ctx.author.display_avatar.url if not auto else self.bot.user.display_avatar.url)

            if data.get("status") == 1:
                embed.add_field(name="✅ ID Name", value=data.get("player", "Unknown"), inline=False)
                embed.add_field(name="🆔 UID", value=uid)
                embed.add_field(name="🌍 Server", value=server)
                embed.add_field(name="👍 Before Likes", value=data.get("likes_before", "N/A"))
                embed.add_field(name="✨ After Likes", value=data.get("likes_after", "N/A"))
                embed.add_field(name="🎯 Added Likes", value=data.get("likes_added", 0))
                embed.add_field(name="👨‍💻 Credited By", value="</> Rony Vai 👑", inline=False)
                embed.set_image(url="https://cdn.discordapp.com/attachments/1407457246811787284/1430243662389841991/standard_1.gif")
            else:
                embed.description = "⚠️ Already Liked Today. Try after 24 hours."
                embed.set_image(url="https://media.discordapp.net/attachments/1407457246811787284/1430243662792757258/standard.gif")

            embed.set_footer(text="🔰 STAY WITH DARK GHOST • HAPPY GAMING 🎮")
            await ctx.send(embed=embed)

        except Exception as e:
            print(f"Error in send_like: {e}")
            await ctx.send("❌ Something went wrong. Try again later.")

    def cog_unload(self):
        self.bot.loop.create_task(self.session.close())
        self.auto_like_loop.cancel()


async def setup(bot):
    await bot.add_cog(LikeCommands(bot))
