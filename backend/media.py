"""Bounded local media extraction and optional ShazamIO catalogue matching."""
import asyncio
import io
import inspect
import math
import re
import shutil
import subprocess
import wave
import struct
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


# Large source files are streamed to ephemeral storage, never retained as a large
# Python byte string. The directory is owned by the object and is removed when
# the last job/continuation reference is released (including on exceptions).
class DiskVideo:
    def __init__(self, directory, path, mime, size):
        self.directory = directory
        self.path = Path(path)
        self.mime = mime
        self.size = size

    def close(self):
        self.directory.cleanup()


def extract_media(video):
    """Sample the original video, without re-encoding it or reading a large file into RAM."""
    if isinstance(video, DiskVideo):
        return extract_media_path(video.path)
    with TemporaryDirectory(prefix="reelfinder-input-") as directory:
        path = Path(directory) / "reel.mp4"
        path.write_bytes(video[0])
        return extract_media_path(path)


def extract_media_path(path):
    exe = ffmpeg_exe()
    prefix = [exe, "-hide_banner", "-nostdin", "-threads", "1",
              "-filter_threads", "1", "-protocol_whitelist", "file,pipe"]
    with TemporaryDirectory(prefix="reelfinder-sample-") as directory:
        root = Path(directory)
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


def audio_transitions(audio):
    """Cheap acoustic boundaries: changes in loudness and waveform shape.
    These are search hints, not proof that the song changed.
    """
    features=[]
    with wave.open(io.BytesIO(audio),"rb") as src:
        rate=src.getframerate()
        if src.getsampwidth()!=2 or rate<=0:
            return []
        block=rate
        while True:
            raw=src.readframes(block)
            if len(raw)<rate:
                break
            samples=struct.unpack("<"+"h"*(len(raw)//2),raw)[::8*src.getnchannels()]
            if len(samples)<2:
                break
            energy=math.sqrt(sum(v*v for v in samples)/len(samples))
            derivative=math.sqrt(sum((b-a)**2 for a,b in zip(samples,samples[1:]))/(len(samples)-1))
            zcr=sum((a>=0)!=(b>=0) for a,b in zip(samples,samples[1:]))/(len(samples)-1)
            features.append((math.log1p(energy),derivative/max(energy,1),zcr))
    candidates=[]
    for i in range(2,len(features)-2):
        a=[sum(features[j][k] for j in (i-2,i-1))/2 for k in range(3)]
        b=[sum(features[j][k] for j in (i,i+1))/2 for k in range(3)]
        score=abs(a[0]-b[0])+.8*abs(a[1]-b[1])+3*abs(a[2]-b[2])
        if score>0.85:
            candidates.append((score,float(i)))
    result=[]
    for _,offset in sorted(candidates,reverse=True):
        if all(abs(offset-old)>=7 for old in result):
            result.append(offset)
        if len(result)>=4:
            break
    return sorted(result)


def adaptive_windows(duration, transitions):
    regular=clip_windows(duration)
    if not transitions or len(regular)<=2:
        return regular
    end=max(0,duration-CLIP_SECONDS)
    anchors=[0.,end]
    target=len(regular)
    for t in transitions:
        if len(anchors)>=target:
            break
        start=round(max(0,min(end,t+0.5)),2)
        if all(abs(start-x)>=4 for x in anchors):
            anchors.append(start)
    remaining=list(regular)
    while len(anchors)<target and remaining:
        candidate=max(remaining,key=lambda p:min(abs(p-x) for x in anchors))
        remaining.remove(candidate)
        if all(abs(candidate-x)>=2 for x in anchors):
            anchors.append(candidate)
    return sorted(set(anchors))


def audio_clips(audio):
    with wave.open(io.BytesIO(audio), "rb") as src:
        rate = src.getframerate()
        duration = src.getnframes() / rate
        windows = adaptive_windows(duration,audio_transitions(audio))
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


def recognized_spotify(response):
    """Direct provider link only on a real fingerprint match."""
    if not recognized_track(response):
        return ""
    hub=field(field(response,"track"),"hub")
    for provider in field(hub,"providers") or []:
        if str(field(provider,"type")).upper()!="SPOTIFY":
            continue
        for action in field(provider,"actions") or []:
            uri=field(action,"uri")
            if not isinstance(uri,str):
                continue
            match=re.fullmatch(r"(?:spotify:track:|https://open\.spotify\.com/track/)([a-zA-Z0-9]{22})(?:[?].*)?",uri)
            if match:
                return "https://open.spotify.com/track/"+match[1]
    return ""


async def _recognize(clips):
    from shazamio import Shazam
    from shazamio.client import HTTPClient
    from aiohttp_retry import ExponentialRetry
    # Do not retry an upstream rate limit or block; use a single request per clip.
    client = HTTPClient(retry_options=ExponentialRetry(attempts=1))
    matches, attempted, failed, links = [], 0, False, {}
    try:
        async with Shazam(http_client=client) as shazam:
            for offset, chunk in clips:
                attempted += 1
                try:
                    reply = await asyncio.wait_for(shazam.recognize(chunk), timeout=12)
                    match = recognized_track(reply)
                    if match:
                        matches.append((offset, *match))
                        link=recognized_spotify(reply)
                        if link:
                            links[offset]=link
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
    return matches, attempted, failed, links


def shazam_scan(audio):
    clips, gaps = audio_clips(audio)
    matches, attempted, failed, links = asyncio.run(_recognize(clips))
    changes=[b[0] for a,b in zip(matches,matches[1:]) if (a[1].casefold(),a[2].casefold())!=(b[1].casefold(),b[2].casefold())]
    return {"matches": matches, "attempted": attempted, "total": len(clips),
            "partial": gaps or failed, "failed": failed, "changes":changes,
            "transitions":audio_transitions(audio),"spotify_links":links}
