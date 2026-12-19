"""Read-only public music catalogue and Spotify track-ID resolution.
No account, paid API, scraped Spotify pages or guessed Spotify identifiers.
"""
import json
import re
import threading
import time
from urllib.parse import urlencode, urlsplit, parse_qs
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from credits import fold, artist_parts, split_title, record_score, plain_score, groups_for_record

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
    return bool(record_score(record, record.get("title"), artist))


def musicbrainz_candidates(payload, title, artist):
    rows = payload.get("recordings", []) if isinstance(payload,dict) else []
    return [r for r in rows if isinstance(r,dict) and record_score(r,title,artist)
            and MBID.fullmatch(str(r.get("id","")))]


def recording_query(title, artist):
    esc = lambda s: str(s).replace("\\", "\\\\").replace('"', '\\"')
    base, guests = split_title(title)
    names = list(dict.fromkeys([artist] + artist_parts(artist) + guests))[:10]
    fields = [f'artist:"{esc(artist)}"']
    for name in names:
        fields.extend(f'{field}:"{esc(name)}"' for field in ("artistname", "creditname"))
    return f'recording:"{esc(base)}" AND (' + " OR ".join(fields) + ")"


def special_version(record):
    return bool(re.search(r"\b(live|remix|demo|karaoke|instrumental|acoustic|edit|alternate|remaster(?:ed)?)\b", record.get("disambiguation",""),re.I))


def release_names(record, hint=""):
    releases = [x for x in record.get("releases",[]) if isinstance(x,dict) and x.get("title") and x.get("status","Official")=="Official"]
    releases.sort(key=lambda x:(fold(x["title"])!=fold(hint) if hint else False, x.get("date") or "9999", x.get("release-group",{}).get("primary-type")!="Album"))
    return list(dict.fromkeys(x["title"] for x in releases))


def metadata_mapping(title, artist, album, confirmed=None):
    if not album:
        return ""
    data = get_json(LB_METADATA+"?"+urlencode({"artist_name":artist,"track_name":title,"release_name":album}))
    return lb_mapping(data,title=title,artist=artist,album=album,confirmed=confirmed)

def direct_relation(recording):
    for relation in recording.get("relations", []):
        if isinstance(relation,dict) and relation.get("type") in ("free streaming","streaming"):
            result = spotify_track_url(relation.get("url",{}).get("resource"))
            if result:
                return result
    return ""


def lb_mapping(payload, mbid="", *, title="", artist="", album="", confirmed=None):
    # Dataset returns rows for the requested recording MBID. Ignore mismatched
    # recording identifiers and accept only a syntactically valid track ID.
    rows = payload if isinstance(payload,list) else [payload] if isinstance(payload,dict) else []
    for row in rows:
        if not isinstance(row,dict):
            continue
        if mbid and row.get("recording_mbid") and str(row["recording_mbid"]).lower()!=mbid.lower():
            continue
        if title and not plain_score(title,artist,row.get("track_name"),row.get("artist_name"),confirmed):
            continue
        if album and row.get("release_name") and fold(row["release_name"])!=fold(album):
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
    if cached and time.time()-cached[0]<(7*86400 if cached[1].get("spotify_url") else 3600):
        return dict(cached[1])
    out={"catalog_status":"unmatched","genres":[],"spotify_url":""}
    try:
        try:
            data=get_json(MB+"/recording?"+urlencode({"query":recording_query(title,artist),"fmt":"json","limit":25}))
            rows=musicbrainz_candidates(data,title,artist)
        except Exception:
            rows=[]
            out["catalog_status"]="unavailable"
        if album_hint:
            matching=[r for r in rows if any(fold(x.get("title"))==fold(album_hint) for x in r.get("releases",[]) if isinstance(x,dict))]
            if matching:
                rows=matching
        if rows:
            rows.sort(key=lambda r:(special_version(r), -record_score(r,title,artist), -int(r.get("score") or 0), r.get("first-release-date") or "9999"))
            # Never switch to a different edition simply to obtain a Spotify link.
            standard=[r for r in rows if not special_version(r)]
            edition_requested=bool(re.search(r"\b(live|remix|demo|karaoke|instrumental|acoustic|edit|alternate|remaster(?:ed)?)\b", title+" "+album_hint,re.I))
            rows=standard or (rows if edition_requested else [])
        confirmed=rows[0] if rows else None
        if confirmed:
            r=confirmed; mbid=r["id"]
            _,names=groups_for_record(r)
            out.update(catalog_status="verified",mbid=mbid,genres=genres_of(r),catalog_artists=names)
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
        # Query the base title and lead credit. Verify returned names rather than
        # assuming that a search hit is the correct recording.
        if not out["genres"] or out["catalog_status"]!="verified" or not out["spotify_url"]:
            try:
                query_artist=(out.get("catalog_artists") or [artist])[0]
                data=get_json("https://itunes.apple.com/search?"+urlencode({"term":split_title(title)[0]+" "+query_artist,"country":"BE","media":"music","entity":"song","limit":25}))
                matches=[x for x in data.get("results",[]) if x.get("kind")=="song" and plain_score(title,artist,x.get("trackName"),x.get("artistName"),confirmed)]
                matches.sort(key=lambda x:(fold(x.get("collectionName"))!=fold(album_hint) if album_hint else False,
                                           -plain_score(title,artist,x.get("trackName"),x.get("artistName"),confirmed),
                                           x.get("releaseDate") or "9999"))
                match=matches[0] if matches else None
                if match:
                    out["catalog_status"]="verified"
                    player=apple_embed_url(match)
                    if player:
                        out["apple_embed_url"]=player
                    if not out["genres"] and isinstance(match.get("primaryGenreName"),str):
                        out["genres"]=[match["primaryGenreName"][:60]]
                    out["catalog_source"]="Apple Music" if not confirmed else "MusicBrainz"
                    if not out.get("catalog_artists"):
                        out["catalog_artists"]=[match["artistName"]]+split_title(match["trackName"])[1]
                    if not out["spotify_url"] and match.get("collectionName"):
                        try:
                            out["spotify_url"]=metadata_mapping(match["trackName"],match["artistName"],match["collectionName"],confirmed)
                            if out["spotify_url"]:
                                out["spotify_source"]="ListenBrainz"
                        except Exception:
                            pass
            except Exception:
                pass
        # ListenBrainz's text index can miss featured artists when keyed by MBID.
        # Retry once with the official lead credit and an actual release title.
        if confirmed and not out["spotify_url"]:
            releases=release_names(confirmed,album_hint)
            if releases:
                try:
                    lead=(out.get("catalog_artists") or [artist])[0]
                    out["spotify_url"]=metadata_mapping(confirmed["title"],lead,releases[0],confirmed)
                    if out["spotify_url"]:
                        out["spotify_source"]="ListenBrainz"
                except Exception:
                    pass
        if confirmed:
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
