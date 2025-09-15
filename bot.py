import os
import asyncio
import sys
from typing import Optional, Union
from dotenv import load_dotenv
import discord
from discord.ext import commands, tasks
import aiohttp
import yt_dlp
import functools

load_dotenv()
TOKEN = os.getenv("DISCORD_TOKEN")
OWNER_ID = int(os.getenv("OWNER_ID", "0"))
WEBHOOK_URL = os.getenv("WEBHOOK_URL", None)

# เปิด intents ที่จำเป็น
intents = discord.Intents.default()
intents.message_content = True
intents.members = False
intents.voice_states = True  # จำเป็นสำหรับ music bot

bot = commands.Bot(command_prefix="/", intents=intents,
                   description="Discord Bot with Slash Commands & Music")

# Global variables สำหรับ music bot
music_channels = {}  # {guild_id: channel_id}
ping_messages = {}  # {message_id: task}

# YT-DLP options
ytdl_format_options = {
    'format': 'bestaudio/best',
    'outtmpl': '%(extractor)s-%(id)s-%(title)s.%(ext)s',
    'restrictfilenames': True,
    'noplaylist': True,
    'nocheckcertificate': True,
    'ignoreerrors': False,
    'logtostderr': False,
    'quiet': True,
    'no_warnings': True,
    'default_search': 'auto',
    'source_address': '0.0.0.0',
    'extractaudio': True,
    'audioformat': 'mp3',
    'audioquality': '192K'
}

ffmpeg_options = {
    'before_options': '-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5 -nostdin',
    'options': '-vn'
}

ffmpeg_exe = 'ffmpeg'

ytdl = yt_dlp.YoutubeDL(ytdl_format_options)

class YTDLSource(discord.PCMVolumeTransformer):
    def __init__(self, source, *, data, volume=0.5):
        super().__init__(source, volume)
        self.data = data
        self.title = data.get('title')
        self.url = data.get('url')
        self.duration = data.get('duration')

    @classmethod
    async def from_url(cls, url, *, loop=None, stream=False):
        loop = loop or asyncio.get_event_loop()
        data = await loop.run_in_executor(None, lambda: ytdl.extract_info(url, download=not stream))
        
        if data is None:
            raise Exception("Could not extract data from URL")
            
        if 'entries' in data and data['entries']:
            # playlist
            data = data['entries'][0]
        
        filename = data['url'] if stream else ytdl.prepare_filename(data)
        # Create FFmpegPCMAudio with proper options
        audio_source = discord.FFmpegPCMAudio(
            filename, 
            executable='ffmpeg',
            before_options=ffmpeg_options.get('before_options', ''),
            options=ffmpeg_options.get('options', '')
        )
        return cls(audio_source, data=data)

# ----- Events -----
@bot.event
async def on_ready():
    if bot.user:
        print(f"Logged in as {bot.user} (ID: {bot.user.id})")
    print("------")
    await bot.change_presence(activity=discord.Game("🎵 Music Bot Ready"))
    # Sync slash commands
    try:
        synced = await bot.tree.sync()
        print(f"Synced {len(synced)} commands")
    except Exception as e:
        print(f"Failed to sync commands: {e}")

@bot.event
async def on_reaction_add(reaction, user):
    if user.bot:
        return
    
    # ตรวจสอบว่าเป็นการกด ❌ บน ping message หรือไม่
    if str(reaction.emoji) == "❌" and reaction.message.id in ping_messages:
        task = ping_messages[reaction.message.id]
        if task and not task.cancelled():
            task.cancel()
        
        # ลบ message และ task ออกจาก dict
        del ping_messages[reaction.message.id]
        
        embed = discord.Embed(
            title="🛑 Ping หยุดทำงาน",
            description="การอัปเดต ping ถูกหยุดเรียบร้อยแล้ว",
            color=discord.Color.red()
        )
        await reaction.message.edit(embed=embed)
        await reaction.message.clear_reactions()

@bot.event
async def on_app_command_error(interaction: discord.Interaction, error: discord.app_commands.AppCommandError):
    if isinstance(error, discord.app_commands.MissingPermissions):
        await interaction.response.send_message("คุณไม่มีสิทธิ์ในการใช้คำสั่งนี้", ephemeral=True)
    elif isinstance(error, discord.app_commands.CommandOnCooldown):
        await interaction.response.send_message(f"คำสั่งอยู่ในช่วงรอ กรุณารอ {error.retry_after:.2f} วินาที", ephemeral=True)
    else:
        await interaction.response.send_message("เกิดข้อผิดพลาด กรุณาลองใหม่อีกครั้ง", ephemeral=True)
        owner = bot.get_user(OWNER_ID)
        if owner:
            await owner.send(f"Error in slash command:\n```\n{error}\n```")

# ----- Helper Functions -----
async def update_ping_message(interaction, message):
    """อัปเดต ping message ทุกวินาที"""
    try:
        while True:
            await asyncio.sleep(1)
            latency_ms = round(bot.latency * 1000)
            embed = discord.Embed(
                title="🏓 Ping Auto-Update",
                description=f"**Latency:** {latency_ms}ms",
                color=discord.Color.green() if latency_ms < 100 else discord.Color.yellow() if latency_ms < 300 else discord.Color.red()
            )
            embed.add_field(name="สถานะ", 
                           value="🟢 ดี" if latency_ms < 100 else "🟡 ปานกลาง" if latency_ms < 300 else "🔴 ช้า", 
                           inline=True)
            embed.add_field(name="การควบคุม", value="กด ❌ เพื่อหยุดการอัปเดต", inline=False)
            embed.set_footer(text=f"อัปเดตล่าสุด: {discord.utils.utcnow().strftime('%H:%M:%S UTC')}")
            await message.edit(embed=embed)
    except asyncio.CancelledError:
        pass
    except Exception as e:
        print(f"Error updating ping: {e}")

def is_owner_or_guild_owner():
    """ตรวจสอบว่าเป็นเจ้าของบอทหรือเจ้าของ guild"""
    def predicate(interaction: discord.Interaction) -> bool:
        if interaction.guild is None:
            return False
        guild_owner_id = interaction.guild.owner.id if interaction.guild.owner else None
        return interaction.user.id == OWNER_ID or (guild_owner_id is not None and interaction.user.id == guild_owner_id)
    return discord.app_commands.check(predicate)

# ----- Basic Slash Commands -----

@bot.tree.command(name="ping", description="ตรวจสอบ latency ของบอท (อัปเดทอัตโนมัติ)")
async def ping(interaction: discord.Interaction):
    """ตรวจสอบ latency ของบอท พร้อมอัปเดททุกวินาที"""
    latency_ms = round(bot.latency * 1000)
    embed = discord.Embed(
        title="🏓 Ping Auto-Update",
        description=f"**Latency:** {latency_ms}ms",
        color=discord.Color.green() if latency_ms < 100 else discord.Color.yellow() if latency_ms < 300 else discord.Color.red()
    )
    embed.add_field(name="สถานะ", 
                   value="🟢 ดี" if latency_ms < 100 else "🟡 ปานกลาง" if latency_ms < 300 else "🔴 ช้า", 
                   inline=True)
    embed.add_field(name="การควบคุม", value="กด ❌ เพื่อหยุดการอัปเดต", inline=False)
    embed.set_footer(text=f"อัปเดตล่าสุด: {discord.utils.utcnow().strftime('%H:%M:%S UTC')}")
    
    await interaction.response.send_message(embed=embed)
    message = await interaction.original_response()
    
    # เพิ่ม reaction
    await message.add_reaction("❌")
    
    # สร้าง task สำหรับอัปเดต ping
    task = asyncio.create_task(update_ping_message(interaction, message))
    ping_messages[message.id] = task

@bot.tree.command(name="restart", description="รีสตาร์ทบอท (เฉพาะเจ้าของ)")
async def restart(interaction: discord.Interaction):
    """รีสตาร์ทบอท - เฉพาะเจ้าของ"""
    if interaction.user.id != OWNER_ID:
        await interaction.response.send_message("คุณไม่มีสิทธิ์ใช้คำสั่งนี้", ephemeral=True)
        return
    
    embed = discord.Embed(
        title="🔄 กำลังรีสตาร์ท",
        description="บอทกำลังทำการรีสตาร์ท กรุณารอสักครู่...",
        color=discord.Color.orange()
    )
    await interaction.response.send_message(embed=embed)
    
    # ปิดการเชื่อมต่อ voice ทั้งหมด
    for guild in bot.guilds:
        if guild.voice_client:
            await guild.voice_client.disconnect(force=True)
    
    # รีสตาร์ทโดยการ restart process
    await bot.close()
    os.execv(sys.executable, ['python'] + sys.argv)

@bot.tree.command(name="serverinfo", description="แสดงข้อมูลเซิฟเวอร์")
async def serverinfo(interaction: discord.Interaction):
    """แสดงข้อมูลเซิฟเวอร์ Discord"""
    guild = interaction.guild
    if not guild:
        await interaction.response.send_message("คำสั่งนี้ใช้ได้เฉพาะในเซิฟเวอร์เท่านั้น", ephemeral=True)
        return
    
    embed = discord.Embed(
        title=f"ข้อมูลเซิฟเวอร์: {guild.name}",
        color=discord.Color.blue()
    )
    embed.set_thumbnail(url=guild.icon.url if guild.icon else None)
    embed.add_field(name="👑 เจ้าของ", value=guild.owner.mention if guild.owner else "ไม่ทราบ", inline=True)
    embed.add_field(name="📅 สร้างเมื่อ", value=guild.created_at.strftime("%d/%m/%Y"), inline=True)
    embed.add_field(name="👥 สมาชิก", value=guild.member_count, inline=True)
    embed.add_field(name="📂 แชนแนล", value=len(guild.channels), inline=True)
    embed.add_field(name="😄 อีโมจิ", value=len(guild.emojis), inline=True)
    embed.add_field(name="🛡️ ระดับการตรวจสอบ", value=guild.verification_level.name, inline=True)
    
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="say", description="ส่งข้อความผ่านบอท (เฉพาะเจ้าของ)")
async def say(interaction: discord.Interaction, message: str):
    """เจ้าของบอทเท่านั้น: ส่งข้อความผ่านบอท"""
    if interaction.user.id != OWNER_ID:
        await interaction.response.send_message("คุณไม่มีสิทธิ์ใช้คำสั่งนี้", ephemeral=True)
        return
    
    await interaction.response.send_message(message)

@bot.tree.command(name="embed", description="สร้าง embed")
async def embed(interaction: discord.Interaction, title: str, description: str):
    """สร้าง embed (ต้องมีสิทธิ์จัดการข้อความ)"""
    if not interaction.guild or not isinstance(interaction.user, discord.Member) or not interaction.user.guild_permissions.manage_messages:
        await interaction.response.send_message("คุณต้องมีสิทธิ์จัดการข้อความเพื่อใช้คำสั่งนี้", ephemeral=True)
        return
    
    embed = discord.Embed(title=title, description=description, color=discord.Color.blurple())
    embed.set_footer(text=f"สร้างโดย {interaction.user.display_name}", 
                    icon_url=interaction.user.display_avatar.url)
    
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="botstatus", description="แสดงสถานะบอท")
async def botstatus(interaction: discord.Interaction):
    """แสดงสถานะของบอท"""
    embed = discord.Embed(
        title="🤖 สถานะบอท",
        color=discord.Color.green()
    )
    embed.add_field(name="⚡ Latency", value=f"{round(bot.latency * 1000)}ms", inline=True)
    embed.add_field(name="🖥️ เซิฟเวอร์", value=len(bot.guilds), inline=True)
    embed.add_field(name="👥 ผู้ใช้", value=len(bot.users), inline=True)
    embed.add_field(name="🏷️ เวอร์ชัน Discord.py", value=discord.__version__, inline=True)
    embed.add_field(name="🎵 Voice Connections", value=len([g for g in bot.guilds if g.voice_client]), inline=True)
    
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="setstatus", description="เปลี่ยนสถานะบอท (เฉพาะเจ้าของ)")
async def setstatus(interaction: discord.Interaction, status: str):
    """เจ้าของบอทเท่านั้น: เปลี่ยนสถานะบอท"""
    if interaction.user.id != OWNER_ID:
        await interaction.response.send_message("คุณไม่มีสิทธิ์ใช้คำสั่งนี้", ephemeral=True)
        return
    
    await bot.change_presence(activity=discord.Game(status))
    await interaction.response.send_message(f"เปลี่ยนสถานะเป็น: {status}")

@bot.tree.command(name="shutdown", description="ปิดบอท (เฉพาะเจ้าของ)")
async def shutdown(interaction: discord.Interaction):
    """เจ้าของบอทเท่านั้น: ปิดบอท"""
    if interaction.user.id != OWNER_ID:
        await interaction.response.send_message("คุณไม่มีสิทธิ์ใช้คำสั่งนี้", ephemeral=True)
        return
    
    await interaction.response.send_message("กำลังปิดบอท...")
    await bot.close()

# ----- Music Bot Commands -----

@bot.tree.command(name="setup_music", description="ตั้งค่าช่องเสียงสำหรับเล่นเพลง (เฉพาะเจ้าของเซิฟเวอร์)")
@is_owner_or_guild_owner()
async def setup_music(interaction: discord.Interaction, channel: discord.VoiceChannel):
    """ตั้งค่าช่องเสียงสำหรับ Music Bot"""
    if interaction.guild is None:
        await interaction.response.send_message("คำสั่งนี้ใช้ได้เฉพาะในเซิฟเวอร์เท่านั้น", ephemeral=True)
        return
    music_channels[interaction.guild.id] = channel.id
    embed = discord.Embed(
        title="🎵 ตั้งค่า Music Bot สำเร็จ",
        description=f"ช่องเสียงสำหรับเล่นเพลง: {channel.mention}",
        color=discord.Color.green()
    )
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="change_music_channel", description="เปลี่ยนช่องเสียงสำหรับเล่นเพลง (เฉพาะเจ้าของเซิฟเวอร์)")
@is_owner_or_guild_owner()
async def change_music_channel(interaction: discord.Interaction, channel: discord.VoiceChannel):
    """เปลี่ยนช่องเสียงสำหรับ Music Bot"""
    if interaction.guild is None:
        await interaction.response.send_message("คำสั่งนี้ใช้ได้เฉพาะในเซิฟเวอร์เท่านั้น", ephemeral=True)
        return
    music_channels[interaction.guild.id] = channel.id
    embed = discord.Embed(
        title="🔄 เปลี่ยนช่องเสียงเพลงสำเร็จ",
        description=f"ช่องเสียงใหม่สำหรับเล่นเพลง: {channel.mention}",
        color=discord.Color.blue()
    )
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="join", description="เรียกบอทเข้าช่องเสียง")
async def join(interaction: discord.Interaction, channel: Optional[discord.VoiceChannel] = None):
    """เชื่อมต่อเข้าช่องเสียง"""
    if not interaction.guild:
        await interaction.response.send_message("คำสั่งนี้ใช้ได้เฉพาะในเซิฟเวอร์เท่านั้น", ephemeral=True)
        return
        
    if channel is None:
        if isinstance(interaction.user, discord.Member) and interaction.user.voice and interaction.user.voice.channel:
            user_channel = interaction.user.voice.channel
            if isinstance(user_channel, discord.VoiceChannel):
                channel = user_channel
            else:
                await interaction.response.send_message("คุณต้องอยู่ในช่องเสียงปกติ", ephemeral=True)
                return
        else:
            await interaction.response.send_message("คุณต้องอยู่ในช่องเสียงหรือระบุช่องเสียงที่ต้องการ", ephemeral=True)
            return
    
    voice_client = interaction.guild.voice_client
    if voice_client:
        # Try to move to the channel, fallback to reconnect if needed
        try:
            if hasattr(voice_client, 'move_to') and callable(getattr(voice_client, 'move_to', None)):
                await voice_client.move_to(channel)
            else:
                await voice_client.disconnect(force=True)
                await channel.connect()
        except Exception:
            await voice_client.disconnect(force=True)
            await channel.connect()
        embed = discord.Embed(
            title="🔄 ย้ายช่องเสียง",
            description=f"ย้ายไป {channel.mention} สำเร็จ",
            color=discord.Color.blue()
        )
    else:
        await channel.connect()
        embed = discord.Embed(
            title="✅ เชื่อมต่อสำเร็จ",
            description=f"เชื่อมต่อกับ {channel.mention} สำเร็จ",
            color=discord.Color.green()
        )
    
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="leave", description="ให้บอทออกจากช่องเสียง")
async def leave(interaction: discord.Interaction):
    """ตัดการเชื่อมต่อจากช่องเสียง"""
    if not interaction.guild:
        await interaction.response.send_message("คำสั่งนี้ใช้ได้เฉพาะในเซิฟเวอร์เท่านั้น", ephemeral=True)
        return
        
    if interaction.guild.voice_client:
        await interaction.guild.voice_client.disconnect(force=True)
        embed = discord.Embed(
            title="👋 ออกจากช่องเสียง",
            description="ตัดการเชื่อมต่อจากช่องเสียงแล้ว",
            color=discord.Color.orange()
        )
        await interaction.response.send_message(embed=embed)
    else:
        await interaction.response.send_message("บอทไม่ได้เชื่อมต่อกับช่องเสียงใดๆ", ephemeral=True)

@bot.tree.command(name="play", description="เล่นเพลงจาก URL")
async def play(interaction: discord.Interaction, url: str):
    """เล่นเพลงจาก URL (YouTube, SoundCloud, etc.)"""
    await interaction.response.defer()
    
    # ตรวจสอบว่าผู้ใช้อยู่ในช่องเสียงหรือไม่
    if not isinstance(interaction.user, discord.Member) or not interaction.user.voice or not interaction.user.voice.channel:
        await interaction.followup.send("คุณต้องอยู่ในช่องเสียงเพื่อเล่นเพลง", ephemeral=True)
        return
    
    if not interaction.guild:
        await interaction.followup.send("คำสั่งนี้ใช้ได้เฉพาะในเซิฟเวอร์เท่านั้น", ephemeral=True)
        return
        
    channel = interaction.user.voice.channel
    if not isinstance(channel, discord.VoiceChannel):
        await interaction.followup.send("คุณต้องอยู่ในช่องเสียงปกติ", ephemeral=True)
        return
    
    # ตรวจสอบช่องเสียงที่ตั้งค่าไว้
    if interaction.guild.id in music_channels:
        configured_channel_id = music_channels[interaction.guild.id]
        configured_channel = bot.get_channel(configured_channel_id)
        if configured_channel and isinstance(configured_channel, discord.VoiceChannel):
            if channel != configured_channel:
                await interaction.followup.send(f"กรุณาเข้าช่องเสียงที่ตั้งค่าไว้: {configured_channel.mention}", ephemeral=True)
                return
            channel = configured_channel

    # เชื่อมต่อกับช่องเสียงหากยังไม่ได้เชื่อมต่อ
    voice_client = interaction.guild.voice_client
    if not voice_client:
        await channel.connect()
    elif voice_client and hasattr(voice_client, 'channel') and getattr(voice_client, 'channel', None) != channel:
        try:
            if hasattr(voice_client, 'move_to') and callable(getattr(voice_client, 'move_to', None)):
                await voice_client.move_to(channel)
            else:
                await voice_client.disconnect(force=True)
                await channel.connect()
        except Exception:
            await voice_client.disconnect(force=True)
            await channel.connect()
    
    try:
        # ดาวน์โหลดและเตรียมเสียง
        player = await YTDLSource.from_url(url, stream=True)
        
        # หยุดเพลงปัจจุบันหากมี
        voice_client = interaction.guild.voice_client
        if voice_client:
            # Stop current playback if any
            try:
                if hasattr(voice_client, 'is_playing') and callable(getattr(voice_client, 'is_playing', None)):
                    if voice_client.is_playing():
                        if hasattr(voice_client, 'stop') and callable(getattr(voice_client, 'stop', None)):
                            voice_client.stop()
            except Exception:
                pass
            
            # Play new song
            try:
                if hasattr(voice_client, 'play') and callable(getattr(voice_client, 'play', None)):
                    voice_client.play(player, after=lambda e: print(f'Player error: {e}') if e else None)
                else:
                    await interaction.followup.send("ไม่สามารถเล่นเพลงได้", ephemeral=True)
                    return
            except Exception as e:
                await interaction.followup.send(f"เกิดข้อผิดพลาดในการเล่น: {str(e)}", ephemeral=True)
                return
        else:
            await interaction.followup.send("ไม่มีการเชื่อมต่อกับช่องเสียง", ephemeral=True)
            return
        
        embed = discord.Embed(
            title="🎵 กำลังเล่น",
            description=f"**{player.title}**",
            color=discord.Color.green()
        )
        embed.add_field(name="🔗 URL", value=url, inline=False)
        if hasattr(interaction.user, 'mention'):
            embed.add_field(name="🎤 ผู้ขอ", value=interaction.user.mention, inline=True)
        embed.add_field(name="📻 ช่องเสียง", value=channel.mention, inline=True)
        
        if player.duration:
            duration_str = f"{player.duration//60}:{player.duration%60:02d}"
            embed.add_field(name="⏱️ ความยาว", value=duration_str, inline=True)
        
        await interaction.followup.send(embed=embed)
        
    except Exception as e:
        error_embed = discord.Embed(
            title="❌ ข้อผิดพลาด",
            description=f"ไม่สามารถเล่นเพลงได้: {str(e)}",
            color=discord.Color.red()
        )
        await interaction.followup.send(embed=error_embed)

@bot.tree.command(name="stop", description="หยุดเล่นเพลง")
async def stop(interaction: discord.Interaction):
    """หยุดเล่นเพลง"""
    if not interaction.guild:
        await interaction.response.send_message("คำสั่งนี้ใช้ได้เฉพาะในเซิฟเวอร์เท่านั้น", ephemeral=True)
        return
        
    voice_client = interaction.guild.voice_client
    if voice_client:
        try:
            if hasattr(voice_client, 'is_playing') and callable(getattr(voice_client, 'is_playing', None)) and voice_client.is_playing():
                if hasattr(voice_client, 'stop') and callable(getattr(voice_client, 'stop', None)):
                    voice_client.stop()
        except Exception:
            pass
        embed = discord.Embed(
            title="⏹️ หยุดเล่นเพลง",
            description="หยุดเล่นเพลงแล้ว",
            color=discord.Color.orange()
        )
        await interaction.response.send_message(embed=embed)
    else:
        await interaction.response.send_message("ไม่มีเพลงที่กำลังเล่นอยู่", ephemeral=True)

@bot.tree.command(name="pause", description="หยุดเล่นเพลงชั่วคราว")
async def pause(interaction: discord.Interaction):
    """หยุดเล่นเพลงชั่วคราว"""
    if not interaction.guild:
        await interaction.response.send_message("คำสั่งนี้ใช้ได้เฉพาะในเซิฟเวอร์เท่านั้น", ephemeral=True)
        return
        
    voice_client = interaction.guild.voice_client
    if voice_client:
        try:
            if hasattr(voice_client, 'is_playing') and callable(getattr(voice_client, 'is_playing', None)) and voice_client.is_playing():
                if hasattr(voice_client, 'pause') and callable(getattr(voice_client, 'pause', None)):
                    voice_client.pause()
        except Exception:
            pass
        embed = discord.Embed(
            title="⏸️ หยุดชั่วคราว",
            description="หยุดเล่นเพลงชั่วคราวแล้ว",
            color=discord.Color.yellow()
        )
        await interaction.response.send_message(embed=embed)
    else:
        await interaction.response.send_message("ไม่มีเพลงที่กำลังเล่นอยู่", ephemeral=True)

@bot.tree.command(name="resume", description="เล่นเพลงต่อ")
async def resume(interaction: discord.Interaction):
    """เล่นเพลงต่อ"""
    if not interaction.guild:
        await interaction.response.send_message("คำสั่งนี้ใช้ได้เฉพาะในเซิฟเวอร์เท่านั้น", ephemeral=True)
        return
        
    voice_client = interaction.guild.voice_client
    if voice_client:
        try:
            if hasattr(voice_client, 'is_paused') and callable(getattr(voice_client, 'is_paused', None)) and voice_client.is_paused():
                if hasattr(voice_client, 'resume') and callable(getattr(voice_client, 'resume', None)):
                    voice_client.resume()
        except Exception:
            pass
        embed = discord.Embed(
            title="▶️ เล่นต่อ",
            description="เริ่มเล่นเพลงต่อแล้ว",
            color=discord.Color.green()
        )
        await interaction.response.send_message(embed=embed)
    else:
        await interaction.response.send_message("ไม่มีเพลงที่หยุดชั่วคราวอยู่", ephemeral=True)

@bot.tree.command(name="volume", description="ปรับระดับเสียง (0-100)")
async def volume(interaction: discord.Interaction, vol: int):
    """ปรับระดับเสียง"""
    if not 0 <= vol <= 100:
        await interaction.response.send_message("ระดับเสียงต้องอยู่ระหว่าง 0-100", ephemeral=True)
        return
    
    if not interaction.guild:
        await interaction.response.send_message("คำสั่งนี้ใช้ได้เฉพาะในเซิฟเวอร์เท่านั้น", ephemeral=True)
        return
        
    voice_client = interaction.guild.voice_client
    if voice_client:
        volume_set = False
        try:
            if hasattr(voice_client, 'source'):
                source = getattr(voice_client, 'source', None)
                if source and hasattr(source, 'volume'):
                    source.volume = vol / 100
                    volume_set = True
        except Exception:
            pass
        
        if 'volume_set' in locals() and volume_set:
            embed = discord.Embed(
                title="🔊 ปรับระดับเสียง",
                description=f"ปรับระดับเสียงเป็น {vol}% แล้ว",
                color=discord.Color.blue()
            )
            await interaction.response.send_message(embed=embed)
        else:
            await interaction.response.send_message("ไม่สามารถปรับระดับเสียงได้สำหรับเพลงนี้", ephemeral=True)
    else:
        await interaction.response.send_message("ไม่มีการเชื่อมต่อกับช่องเสียง", ephemeral=True)

# ----- Background Tasks -----
@tasks.loop(minutes=60.0)
async def hourly_announce():
    channel_id = int(os.getenv("ANNOUNCE_CHANNEL", "0"))
    if channel_id:
        channel = bot.get_channel(channel_id)
        if channel and hasattr(channel, 'send') and callable(getattr(channel, 'send', None)):
            embed = discord.Embed(
                title="💓 Heartbeat Check",
                description="บอทยังทำงานอยู่ปกติ",
                color=discord.Color.green()
            )
            try:
                await channel.send(embed=embed)
            except (AttributeError, TypeError):
                pass  # Channel doesn't support sending messages

@hourly_announce.before_loop
async def before_hourly():
    await bot.wait_until_ready()

# เริ่ม tasks หากตั้งค่าใน env
if os.getenv("ENABLE_HOURLY", "false").lower() in ("1", "true", "yes"):
    hourly_announce.start()

# ----- Error Handlers -----
@setup_music.error
@change_music_channel.error
async def music_setup_error(interaction: discord.Interaction, error):
    if isinstance(error, discord.app_commands.CheckFailure):
        await interaction.response.send_message("เฉพาะเจ้าของเซิฟเวอร์หรือเจ้าของบอทเท่านั้นที่สามารถตั้งค่า Music Bot ได้", ephemeral=True)

# ----- Run -----
if __name__ == "__main__":
    if not TOKEN:
        raise RuntimeError("DISCORD_TOKEN not set in .env")
    bot.run(TOKEN)