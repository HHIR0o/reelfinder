"""Bounded local media extraction and optional ShazamIO catalogue matching."""
import asyncio
import io
import inspect
import math
import re
import shutil
import subprocess
import wave
from pathlib import Path
from tempfile import TemporaryDirectory

MAX_SECONDS = 180
MAX_FRAMES = 30
MAX_SHZ_WINDOWS = 8
CLIP_SECONDS = 12


def ffmpeg_exe():
    found = shutil.which("ffmpeg")
    if found:
        return found
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def extract_media(video):
    """Return original audio in mono WAV and timestamped sampled images, with strict resource caps."""
    exe = ffmpeg_exe()
    prefix = [exe, "-hide_banner", "-nostdin", "-threads", "1",
              "-filter_threads", "1", "-protocol_whitelist", "file,pipe"]
    with TemporaryDirectory(prefix="reelfinder-") as directory:
        root = Path(directory)
        path = root / "reel.mp4"
        path.write_bytes(video[0])
        probe = subprocess.run(prefix + ["-i", str(path)], capture_output=True, timeout=15)
        match = re.search(rb"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", probe.stderr)
        duration = (int(match[1]) * 3600 + int(match[2]) * 60 + float(match[3])) if match else None
        limit = min(duration or MAX_SECONDS, MAX_SECONDS)
        interval = max(2, math.ceil(limit / MAX_FRAMES))
        audio = subprocess.run(prefix + ["-loglevel", "error", "-i", str(path),
            "-t", str(MAX_SECONDS), "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le",
            "-f", "wav", str(root / "audio.wav")], capture_output=True, timeout=40)
        wavefile = root / "audio.wav"
        audio_bytes = wavefile.read_bytes() if audio.returncode == 0 and wavefile.exists() else None
        images = subprocess.run(prefix + ["-loglevel", "error", "-i", str(path), "-t", str(MAX_SECONDS),
            "-an", "-vf", f"fps=1/{interval}:start_time=0,scale=720:720:force_original_aspect_ratio=decrease",
            "-q:v", "4", "-frames:v", str(MAX_FRAMES), str(root / "frame-%03d.jpg")],
            capture_output=True, timeout=50)
        frames = [(i * interval, f.read_bytes()) for i, f in enumerate(sorted(root.glob("frame-*.jpg"))[:MAX_FRAMES])]
        return {"audio": audio_bytes, "frames": frames, "duration": duration,
                "partial": duration is None or duration > MAX_SECONDS or interval > 2 or images.returncode != 0,
                "interval": interval}


def clip_windows(duration):
    if duration <= 0:
        return []
    end = max(0, duration - CLIP_SECONDS)
    if end == 0:
        return [0.]
    count = min(MAX_SHZ_WINDOWS, math.ceil(end / 10) + 1)
    return [round(end * i / (count - 1), 2) for i in range(count)]


def audio_clips(audio):
    with wave.open(io.BytesIO(audio), "rb") as src:
        rate = src.getframerate()
        duration = src.getnframes() / rate
        windows = clip_windows(duration)
        result = []
        for offset in windows:
            src.setpos(min(src.getnframes(), int(offset * rate)))
            chunk = src.readframes(int(CLIP_SECONDS * rate))
            buf = io.BytesIO()
            with wave.open(buf, "wb") as target:
                target.setnchannels(src.getnchannels())
                target.setsampwidth(src.getsampwidth())
                target.setframerate(rate)
                target.writeframes(chunk)
            result.append((offset, buf.getvalue()))
        gaps = any(b - a > CLIP_SECONDS for a, b in zip(windows, windows[1:]))
        return result, gaps


def field(obj, name):
    return obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)


def recognized_track(response):
    """Use only the actual catalogue match, never a service's recommendation list."""
    if not field(response, "matches"):
        return None
    track = field(response, "track")
    title, artist = field(track, "title"), field(track, "subtitle")
    if not isinstance(title, str) or not isinstance(artist, str) or not title.strip() or not artist.strip():
        return None
    return title.strip()[:180], artist.strip()[:180]


async def _recognize(clips):
    from shazamio import Shazam
    from shazamio.client import HTTPClient
    from aiohttp_retry import ExponentialRetry
    # Do not retry an upstream rate limit or block; use a single request per clip.
    client = HTTPClient(retry_options=ExponentialRetry(attempts=1))
    matches, attempted, failed = [], 0, False
    try:
        async with Shazam(http_client=client) as shazam:
            for offset, chunk in clips:
                attempted += 1
                try:
                    reply = await asyncio.wait_for(shazam.recognize(chunk), timeout=12)
                    match = recognized_track(reply)
                    if match:
                        matches.append((offset, *match))
                except Exception:
                    failed = True
                    break
                await asyncio.sleep(.8)
    finally:
        close = getattr(client, "close", None)
        if close:
            try:
                pending = close()
                if inspect.isawaitable(pending):
                    await pending
            except Exception:
                pass
    return matches, attempted, failed


def shazam_scan(audio):
    clips, gaps = audio_clips(audio)
    matches, attempted, failed = asyncio.run(_recognize(clips))
    return {"matches": matches, "attempted": attempted, "total": len(clips),
            "partial": gaps or failed, "failed": failed}
