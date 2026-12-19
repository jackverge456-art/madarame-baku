"""!download <link>: fetch a video from a link and post it in the channel.

Only sites that have their own yt-dlp extractor are accepted. The generic extractor would fetch any address,
including ones on this machine (the dashboard, for example), so it is refused. Files are kept in a temporary
folder that is deleted straight after the upload, and are capped at the server's upload limit.
"""
import asyncio
import logging
import os
import tempfile
import time
from urllib.parse import urlparse

import discord
from discord import app_commands
from discord.ext import commands

try:
    import yt_dlp
    from yt_dlp.extractor import gen_extractor_classes
except ImportError:          # the bot still starts without it; the command then says so
    yt_dlp = None
    gen_extractor_classes = None

MAX_SECONDS = 10 * 60          # longer videos are refused
COOLDOWN_SECONDS = 60          # per person
MAX_AT_ONCE = 2                # downloads running across the whole bot


def site_supported(url: str) -> bool:
    """True only for http(s) links that a site-specific extractor recognises."""
    if gen_extractor_classes is None:
        return False
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    for cls in gen_extractor_classes():
        if cls.IE_NAME.lower() == "generic":
            continue
        try:
            if cls.suitable(url):
                return True
        except Exception:
            continue
    return False


def _fetch(url: str, limit: int, workdir: str):
    """Blocking: runs in a thread. Returns (path, title), or (None, None) when nothing was saved."""
    opts = {
        # one file with video and sound together, so no ffmpeg merge is needed
        "format": (f"best[vcodec!=none][acodec!=none][ext=mp4][filesize<?{limit}]/"
                   f"best[vcodec!=none][acodec!=none][filesize<?{limit}]/"
                   f"best[vcodec!=none][acodec!=none][filesize_approx<?{limit}]"),
        "outtmpl": os.path.join(workdir, "%(id)s.%(ext)s"),
        "noplaylist": True,
        "max_filesize": limit,
        "match_filter": yt_dlp.utils.match_filter_func(f"duration <= {MAX_SECONDS}"),
        "socket_timeout": 20,
        "retries": 1,
        "quiet": True,
        "no_warnings": True,
        "restrictfilenames": True,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
    if not info:
        return None, None
    files = [os.path.join(workdir, f) for f in os.listdir(workdir)]
    if not files:
        return None, None
    handle = info.get("uploader_id") or info.get("uploader") or info.get("channel")
    return max(files, key=os.path.getsize), handle


class Download(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.slots = asyncio.Semaphore(MAX_AT_ONCE)
        self.last_used: dict[int, float] = {}

    @commands.hybrid_command(name="download", description="Download a video from a link and post it here")
    @commands.guild_only()
    @app_commands.describe(url="A link to a video from a supported site")
    async def download(self, ctx: commands.Context, url: str):
        if yt_dlp is None:
            return await ctx.send("The downloader isn't installed on this bot yet (yt-dlp is missing).")
        url = url.strip()
        if not site_supported(url):
            return await ctx.send("That link isn't from a site I can download from. Send a direct link to a video page.")
        waited = time.monotonic() - self.last_used.get(ctx.author.id, -COOLDOWN_SECONDS)
        if waited < COOLDOWN_SECONDS:
            return await ctx.send(f"Wait {int(COOLDOWN_SECONDS - waited)}s before the next download.")
        self.last_used[ctx.author.id] = time.monotonic()

        await ctx.defer()
        limit = ctx.guild.filesize_limit
        async with self.slots:
            with tempfile.TemporaryDirectory() as workdir:
                try:
                    path, handle = await asyncio.to_thread(_fetch, url, limit, workdir)
                except yt_dlp.utils.DownloadError:
                    return await ctx.send("Couldn't download that link. It may be private, too long or unsupported.")
                except Exception:
                    logging.exception("Download failed for %s", url)
                    return await ctx.send("Something went wrong downloading that link.")
                if not path:
                    return await ctx.send("Couldn't find a video to download at that link.")
                if os.path.getsize(path) > limit:
                    return await ctx.send("That video is bigger than this server's upload limit.")
                name = os.path.basename(path)
                who = f"@{handle}" if handle else "Unknown uploader"
                embed = discord.Embed(description=discord.utils.escape_markdown(who),
                                      colour=discord.Colour.dark_grey())
                await ctx.send(embed=embed, file=discord.File(path, filename=name),
                               allowed_mentions=discord.AllowedMentions.none())


async def setup(bot: commands.Bot):
    await bot.add_cog(Download(bot))
