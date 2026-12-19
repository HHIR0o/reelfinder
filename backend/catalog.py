"""Read-only public music catalogue and Spotify track-ID resolution.
No account, paid API, scraped Spotify pages or guessed Spotify identifiers.
"""
import json
import re
import threading
import time
import unicodedata
from urllib.parse import urlencode, urlsplit, parse_qs
from urllib.request import Request, urlopen
from urllib.error import HTTPError

MB = "https://musicbrainz.org/ws/2"
LB = "https://labs.api.listenbrainz.org/spotify-id-from-mbid/json"
LB_METADATA = "https://labs.api.listenbrainz.org/spotify-id-from-metadata/json"
AGENT = "ReelFinder/1.7 (personal noncommercial app; https://github.com/HHIR0o/reelfinder)"
LOCK = threading.Lock()
CACHE = {}
LAST = {}
BLOCKED = {}
MBID = re.compile(r"^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$", re.I)
SPOTIFY_ID = re.compile(r"^[A-Za-z0-9]{22}$")


def fold(value):
    value = unicodedata.normalize("NFKD", str(value or "")).casefold()
    return "".join(c for c in value if c.isalnum() and not unicodedata.combining(c))


def spotify_track_url(value):
    if not isinstance(value, str):
        return ""
    m = re.fullmatch(r"https://open\.spotify\.com/(?:intl-[a-z]{2}/)?track/([A-Za-z0-9]{22})(?:[?#].*)?", value)
    if m:
        return "https://open.spotify.com/track/" + m[1]
    if SPOTIFY_ID.fullmatch(value):
        return "https://open.spotify.com/track/" + value
    return ""


def apple_embed_url(track):
    """Use only the exact song's official Apple Music player, not audio files."""
    try:
        u = urlsplit(track.get("trackViewUrl", ""))
        track_id = str(track.get("trackId", ""))
        if u.scheme != "https" or u.netloc != "music.apple.com" or not track_id.isdecimal():
            return ""
        if not re.fullmatch(r"/[a-z]{2}/album/(?:[^/?#]+/)?[0-9]+", u.path):
            return ""
        if parse_qs(u.query).get("i") != [track_id]:
            return ""
        return "https://embed.music.apple.com" + u.path + "?i=" + track_id
    except (TypeError, ValueError):
        return ""


def get_json(url):
    host = urlsplit(url).hostname
    with LOCK:
        if time.monotonic() < BLOCKED.get(host, 0):
            raise RuntimeError("Catalogue temporairement limité.")
        wait = (3.2 if host=="itunes.apple.com" else 1.15) - (time.monotonic() - LAST.get(host, 0))
        if wait > 0:
            time.sleep(wait)
        LAST[host] = time.monotonic()
        try:
            with urlopen(Request(url, headers={"User-Agent": AGENT, "Accept": "application/json"}), timeout=7) as reply:
                body = reply.read(2_000_001)
                if len(body) > 2_000_000:
                    raise ValueError("Réponse trop volumineuse.")
                return json.loads(body)
        except HTTPError as exc:
            if exc.code in (429, 503):
                BLOCKED[host] = time.monotonic() + 300
            raise


def artist_matches(record, artist):
    credits = record.get("artist-credit") or []
    complete = "".join(str(x.get("name") or x.get("artist", {}).get("name") or "") + str(x.get("joinphrase") or "") for x in credits if isinstance(x,dict))
    names = [complete] + [str(x.get("name") or x.get("artist", {}).get("name") or "") for x in credits if isinstance(x,dict)]
    return fold(artist) in {fold(n) for n in names if n}


def musicbrainz_candidates(payload, title, artist):
    rows = payload.get("recordings", []) if isinstance(payload,dict) else []
    return [r for r in rows if isinstance(r,dict) and fold(r.get("title")) == fold(title)
            and artist_matches(r,artist) and MBID.fullmatch(str(r.get("id","")))]


def direct_relation(recording):
    for relation in recording.get("relations", []):
        if isinstance(relation,dict) and relation.get("type") in ("free streaming","streaming"):
            result = spotify_track_url(relation.get("url",{}).get("resource"))
            if result:
                return result
    return ""


def lb_mapping(payload, mbid="", *, title="", artist=""):
    # Dataset returns rows for the requested recording MBID. Ignore mismatched
    # recording identifiers and accept only a syntactically valid track ID.
    rows = payload if isinstance(payload,list) else [payload] if isinstance(payload,dict) else []
    for row in rows:
        if not isinstance(row,dict):
            continue
        if mbid and row.get("recording_mbid") and str(row["recording_mbid"]).lower()!=mbid.lower():
            continue
        if title and (fold(row.get("track_name"))!=fold(title) or fold(row.get("artist_name"))!=fold(artist)):
            continue
        values=row.get("spotify_track_ids")
        if not isinstance(values,list):
            values=[row.get("spotify_track_id") or row.get("spotify_id") or row.get("spotify_uri") or row.get("spotify_track_uri") or row.get("spotify_url")]
        for value in values:
            if isinstance(value,str):
                result=spotify_track_url(value.removeprefix("spotify:track:"))
                if result:
                    return result
    return ""


def genres_of(*records):
    names=[]
    for record in records:
        for item in record.get("genres",[]) if isinstance(record,dict) else []:
            if isinstance(item,dict) and isinstance(item.get("name"),str):
                n=item["name"].strip()[:60]
                if n and n not in names and item.get("count",1)>0:
                    names.append(n)
    return names[:5]


def catalog_lookup(title, artist, album_hint=""):
    if not artist:
        return {"catalog_status":"unknown_artist","genres":[],"spotify_url":""}
    key=(fold(title),fold(artist),fold(album_hint))
    cached=CACHE.get(key)
    if cached and time.time()-cached[0]<7*86400:
        return dict(cached[1])
    out={"catalog_status":"unmatched","genres":[],"spotify_url":""}
    try:
        esc=lambda s: s.replace("\\","\\\\").replace('"','\\"')
        query=f'recording:"{esc(title)}" AND artist:"{esc(artist)}"'
        try:
            data=get_json(MB+"/recording?"+urlencode({"query":query,"fmt":"json","limit":12}))
            rows=musicbrainz_candidates(data,title,artist)
        except Exception:
            rows=[]
            out["catalog_status"]="unavailable"
        if album_hint:
            matching=[r for r in rows if any(fold(x.get("title"))==fold(album_hint) for x in r.get("releases",[]) if isinstance(x,dict))]
            if matching:
                rows=matching
        if rows:
            # Prefer the original recording over explicitly named live/remix versions.
            rows.sort(key=lambda r:(bool(re.search(r"\b(live|remix|demo|karaoke|instrumental)\b",r.get("disambiguation",""),re.I)), -int(r.get("score") or 0)))
            r=rows[0]; mbid=r["id"]
            out.update(catalog_status="verified",mbid=mbid,genres=genres_of(r))
            detail={}
            try:
                detail=get_json(MB+"/recording/"+mbid+"?"+urlencode({"inc":"url-rels+genres","fmt":"json"}))
                out["genres"]=genres_of(detail,r)
                out["spotify_url"]=direct_relation(detail)
                if out["spotify_url"]:
                    out["spotify_source"]="MusicBrainz"
            except Exception:
                pass
            if not out["spotify_url"]:
                try:
                    out["spotify_url"]=lb_mapping(get_json(LB+"?"+urlencode({"recording_mbid":mbid})),mbid)
                    if out["spotify_url"]:
                        out["spotify_source"]="ListenBrainz"
                except Exception:
                    pass
        # iTunes genre enrichment only for the exact title/artist, never an artist guess.
        if not out["genres"] or out["catalog_status"]!="verified" or not out["spotify_url"]:
            try:
                data=get_json("https://itunes.apple.com/search?"+urlencode({"term":title+" "+artist,"country":"BE","media":"music","entity":"song","limit":12}))
                match=next((x for x in data.get("results",[]) if x.get("kind")=="song" and fold(x.get("trackName"))==fold(title) and fold(x.get("artistName"))==fold(artist)),None)
                if match:
                    out["catalog_status"]="verified"
                    player=apple_embed_url(match)
                    if player:
                        out["apple_embed_url"]=player
                    if not out["genres"] and isinstance(match.get("primaryGenreName"),str):
                        out["genres"]=[match["primaryGenreName"][:60]]
                    out["catalog_source"]="Apple Music" if not out.get("mbid") else "MusicBrainz"
                    if not out["spotify_url"] and match.get("collectionName"):
                        try:
                            out["spotify_url"]=lb_mapping(get_json(LB_METADATA+"?"+urlencode({"artist_name":artist,"track_name":title,"release_name":match["collectionName"]})),title=title,artist=artist)
                            if out["spotify_url"]:
                                out["spotify_source"]="ListenBrainz"
                        except Exception:
                            pass
            except Exception:
                pass
        if out.get("mbid"):
            out["catalog_source"]="MusicBrainz"
    except Exception:
        out["catalog_status"]="unavailable"
    if out["catalog_status"] in ("verified","unmatched"):
        if len(CACHE)>=256:
            CACHE.pop(next(iter(CACHE)))
        CACHE[key]=(time.time(),dict(out))
    return out


def enrich_tracks(tracks, limit=8):
    # Only actual observations, never search catalogue recommendations.
    for t in tracks[:limit]:
        direct=spotify_track_url(t.get("spotify_url"))
        provider=t.get("spotify_source")
        t.update(catalog_lookup(t["title"],t.get("artist",""),t.get("album_hint","")))
        t["catalog_checked"]=int(time.time()*1000)
        if direct and provider=="ShazamIO":
            t.update(spotify_url=direct,spotify_source=provider)
    for t in tracks[limit:]:
        t.setdefault("catalog_status","pending")
    return tracks
