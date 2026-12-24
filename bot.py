import asyncio
import os
import shlex
from dataclasses import dataclass, field
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands
import yt_dlp

TOKEN = os.environ["DISCORD_TOKEN"]

intents = discord.Intents.default()
bot = commands.Bot(command_prefix="!", intents=intents)

# Resolve YouTube pages at request time, but resolve the short-lived media URL
# again immediately before playback. Keep yt-dlp current via requirements.txt.
YTDL_OPTIONS = {
    "format": "bestaudio/best",
    "quiet": True,
    "no_warnings": True,
    "noplaylist": True,
    "default_search": "ytsearch1",
    "extract_flat": False,
    "cachedir": False,
}
FFMPEG_OPTIONS = "-vn"

@dataclass
class Track:
    title: str
    webpage_url: str

@dataclass
class GuildPlayer:
    queue: list[Track] = field(default_factory=list)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    text_channel_id: Optional[int] = None

players: dict[int, GuildPlayer] = {}

def get_player(guild_id: int) -> GuildPlayer:
    return players.setdefault(guild_id, GuildPlayer())

def extract_track(query: str) -> Track:
    with yt_dlp.YoutubeDL(YTDL_OPTIONS) as ydl:
        info = ydl.extract_info(query, download=False)
    if "entries" in info:
        entries = info.get("entries") or []
        if not entries:
            raise RuntimeError("No results found.")
        info = entries[0]
    page = info.get("webpage_url") or info.get("original_url") or query
    return Track(title=info.get("title") or "Unknown title", webpage_url=page)

def resolve_audio(page_url: str):
    """Return a fresh media URL and the HTTP headers required by its host."""
    with yt_dlp.YoutubeDL(YTDL_OPTIONS) as ydl:
        info = ydl.extract_info(page_url, download=False)
    if "entries" in info:
        info = next((item for item in (info.get("entries") or []) if item), None)
        if not info:
            raise RuntimeError("No playable audio stream was returned.")
    media_url = info.get("url")
    if not media_url:
        raise RuntimeError("yt-dlp did not return an audio URL.")
    headers = info.get("http_headers") or {}
    header_text = "\r\n".join(f"{key}: {value}" for key, value in headers.items())
    before = "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5"
    if header_text:
        before += " -headers " + shlex.quote(header_text + "\r\n")
    return media_url, before

async def start_next(guild: discord.Guild):
    player = get_player(guild.id)
    async with player.lock:
        voice = guild.voice_client
        if voice is None or voice.is_playing() or voice.is_paused() or not player.queue:
            return
        track = player.queue.pop(0)
        try:
            media_url, before_options = await asyncio.to_thread(resolve_audio, track.webpage_url)
            source = discord.FFmpegPCMAudio(
                media_url,
                before_options=before_options,
                options=FFMPEG_OPTIONS,
            )
        except Exception as exc:
            print(f"Could not prepare audio for {track.title}: {exc}")
            channel = bot.get_channel(player.text_channel_id) if player.text_channel_id else None
            if channel:
                asyncio.create_task(channel.send(f"❌ Audio stream error for **{track.title}**. Try another song. Details: `{exc}`"))
            if player.queue:
                asyncio.create_task(start_next(guild))
            return

        def after_play(error):
            if error:
                print(f"Playback error in guild {guild.id}: {error}")
            future = asyncio.run_coroutine_threadsafe(start_next(guild), bot.loop)
            try:
                future.result()
            except Exception as exc:
                print(f"Queue callback error: {exc}")

        voice.play(source, after=after_play)
        channel = bot.get_channel(player.text_channel_id) if player.text_channel_id else None
        if channel:
            asyncio.create_task(channel.send(f"🎵 **Now playing:** {track.title}"))

async def ensure_voice(interaction: discord.Interaction) -> discord.VoiceClient:
    if not interaction.guild:
        raise app_commands.AppCommandError("Use this command inside a server.")
    if not isinstance(interaction.user, discord.Member):
        raise app_commands.AppCommandError("Could not identify your server member.")
    if not interaction.user.voice or not interaction.user.voice.channel:
        raise app_commands.AppCommandError("First join a voice channel.")
    voice = interaction.guild.voice_client
    if voice is None:
        voice = await interaction.user.voice.channel.connect()
    elif voice.channel != interaction.user.voice.channel:
        await voice.move_to(interaction.user.voice.channel)
    return voice

async def respond_error(interaction: discord.Interaction, message: str):
    if interaction.response.is_done():
        await interaction.followup.send(f"❌ {message}", ephemeral=True)
    else:
        await interaction.response.send_message(f"❌ {message}", ephemeral=True)

@bot.event
async def on_ready():
    try:
        synced = await bot.tree.sync()
        print(f"Synced {len(synced)} slash commands.")
    except Exception as exc:
        print(f"Slash command sync failed: {exc}")
    print(f"Logged in as {bot.user} (Discord VC Music Bot ready)")

@bot.tree.command(name="play", description="Play a song or add it to the queue")
@app_commands.describe(query="Song name or YouTube URL")
async def play(interaction: discord.Interaction, query: str):
    await interaction.response.defer(thinking=True)
    try:
        voice = await ensure_voice(interaction)
        track = await asyncio.to_thread(extract_track, query)
        player = get_player(interaction.guild_id)
        player.text_channel_id = interaction.channel_id
        async with player.lock:
            player.queue.append(track)
            position = len(player.queue)
            already_active = voice.is_playing() or voice.is_paused()
        if already_active:
            await interaction.followup.send(f"➕ Added to queue (#{position}): **{track.title}**")
        else:
            await interaction.followup.send(f"🔎 Found: **{track.title}**. Starting playback...")
            await start_next(interaction.guild)
    except Exception as exc:
        await respond_error(interaction, str(exc))

@bot.tree.command(name="skip", description="Skip the current song")
async def skip(interaction: discord.Interaction):
    voice = interaction.guild.voice_client if interaction.guild else None
    if not voice or not (voice.is_playing() or voice.is_paused()):
        return await respond_error(interaction, "Nothing is playing.")
    voice.stop()
    await interaction.response.send_message("⏭️ Skipped.")

@bot.tree.command(name="pause", description="Pause the current song")
async def pause(interaction: discord.Interaction):
    voice = interaction.guild.voice_client if interaction.guild else None
    if not voice or not voice.is_playing():
        return await respond_error(interaction, "Nothing is playing.")
    voice.pause()
    await interaction.response.send_message("⏸️ Paused.")

@bot.tree.command(name="resume", description="Resume playback")
async def resume(interaction: discord.Interaction):
    voice = interaction.guild.voice_client if interaction.guild else None
    if not voice or not voice.is_paused():
        return await respond_error(interaction, "Playback is not paused.")
    voice.resume()
    await interaction.response.send_message("▶️ Resumed.")

@bot.tree.command(name="stop", description="Stop playback and clear the queue")
async def stop(interaction: discord.Interaction):
    if not interaction.guild:
        return await respond_error(interaction, "Use this command inside a server.")
    player = get_player(interaction.guild.id)
    async with player.lock:
        player.queue.clear()
    voice = interaction.guild.voice_client
    if voice and (voice.is_playing() or voice.is_paused()):
        voice.stop()
    await interaction.response.send_message("⏹️ Stopped and cleared the queue.")

@bot.tree.command(name="queue", description="Show the upcoming songs")
async def queue(interaction: discord.Interaction):
    if not interaction.guild:
        return await respond_error(interaction, "Use this command inside a server.")
    player = get_player(interaction.guild.id)
    async with player.lock:
        tracks = list(player.queue)
    if not tracks:
        return await interaction.response.send_message("📭 Queue is empty.")
    lines = [f"{i}. {track.title}" for i, track in enumerate(tracks[:15], 1)]
    await interaction.response.send_message("**🎶 Music queue**\n" + "\n".join(lines))

@bot.tree.command(name="leave", description="Disconnect the bot from voice chat")
async def leave(interaction: discord.Interaction):
    if not interaction.guild:
        return await respond_error(interaction, "Use this command inside a server.")
    player = get_player(interaction.guild.id)
    async with player.lock:
        player.queue.clear()
    voice = interaction.guild.voice_client
    if voice:
        await voice.disconnect()
        await interaction.response.send_message("👋 Left the voice channel.")
    else:
        await interaction.response.send_message("I am not in a voice channel.")

@bot.event
async def on_voice_state_update(member, before, after):
    if bot.user and member.id == bot.user.id and after.channel is None:
        player = players.get(member.guild.id)
        if player:
            async with player.lock:
                player.queue.clear()

bot.run(TOKEN)
