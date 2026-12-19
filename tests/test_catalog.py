import sys
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from catalog import (CACHE,catalog_lookup,spotify_track_url,apple_embed_url,musicbrainz_candidates,lb_mapping,
                     enrich_tracks)
from media import adaptive_windows, clip_windows, recognized_spotify, audio_transitions
import io
import wave
import math
import struct

ID="0123456789abcdefghijkL"
MBID="11111111-2222-3333-4444-555555555555"
URL="https://open.spotify.com/track/"+ID
RECORD={"id":MBID,"title":"Exact song","score":100,"artist-credit":[{"name":"Real Artist"}]}


class CatalogTests(unittest.TestCase):
    def setUp(self):
        CACHE.clear()

    def test_strict_spotify_url(self):
        self.assertEqual(spotify_track_url(URL+"?si=abc"),URL)
        self.assertEqual(spotify_track_url(ID),URL)
        for invalid in ("https://open.spotify.com/search/Exact","https://evil.test/track/"+ID,
                        "https://open.spotify.com/album/"+ID,"spotify:track:"+ID):
            self.assertEqual(spotify_track_url(invalid),"")

    def test_catalogue_rejects_similar_titles_and_artists(self):
        candidate={"recordings":[RECORD,{**RECORD,"title":"Exact songs"},
                                  {**RECORD,"artist-credit":[{"name":"Wrong Artist"}]}]}
        self.assertEqual(musicbrainz_candidates(candidate,"Exact song","Real Artist"),[RECORD])

    def test_direct_catalogue_match_and_cache(self):
        detail={"genres":[{"name":"indie rock","count":1}],"relations":[{"type":"free streaming","url":{"resource":URL}}]}
        with patch("catalog.get_json",side_effect=[{"recordings":[RECORD]},detail]) as req:
            result=catalog_lookup("Exact song","Real Artist")
            self.assertEqual(result["spotify_url"],URL)
            self.assertEqual(result["catalog_status"],"verified")
            self.assertEqual(result["genres"],["indie rock"])
            self.assertEqual(catalog_lookup("Exact song","Real Artist"),result)
            self.assertEqual(req.call_count,2)

    def test_listenbrainz_mapping_array(self):
        self.assertEqual(lb_mapping([{"recording_mbid":MBID,"spotify_track_ids":[ID]}],MBID),URL)
        self.assertEqual(lb_mapping([{"recording_mbid":"wrong","spotify_track_ids":[ID]}],MBID),"")
        self.assertEqual(lb_mapping([{"track_name":"Other","artist_name":"Real Artist","spotify_track_ids":[ID]}],title="Exact song",artist="Real Artist"),"")

    def test_unknown_artist_not_guessed(self):
        with patch("catalog.get_json") as req:
            result=catalog_lookup("Ambiguous","")
            self.assertEqual(result["catalog_status"],"unknown_artist")
            req.assert_not_called()

    def test_exact_apple_music_player(self):
        track={"trackId":456,"trackViewUrl":"https://music.apple.com/be/album/song/123?i=456&uo=4"}
        self.assertEqual(apple_embed_url(track),"https://embed.music.apple.com/be/album/song/123?i=456")
        self.assertEqual(apple_embed_url({**track,"trackId":999}),"")
        self.assertEqual(apple_embed_url({**track,"trackViewUrl":"https://evil.test/be/album/song/123?i=456"}),"")
        match={**track,"kind":"song","trackName":"Exact song","artistName":"Real Artist","primaryGenreName":"Rock"}
        with patch("catalog.get_json",side_effect=[{"recordings":[]},{"results":[match]}]):
            result=catalog_lookup("Exact song","Real Artist")
            self.assertEqual(result["catalog_status"],"verified")
            self.assertEqual(result["apple_embed_url"],"https://embed.music.apple.com/be/album/song/123?i=456")
            self.assertEqual(result["spotify_url"],"")

    def test_shazam_provider_direct_link(self):
        response={"matches":[{"id":"fingerprint"}],"track":{"title":"Song","subtitle":"Artist","hub":{"providers":[{"type":"SPOTIFY","actions":[{"uri":"spotify:track:"+ID}]}]}}}
        self.assertEqual(recognized_spotify(response),URL)
        response["matches"]=[]
        self.assertEqual(recognized_spotify(response),"")

    def test_shazam_link_preserved_if_catalogue_unavailable(self):
        with patch("catalog.catalog_lookup",return_value={"catalog_status":"unavailable","genres":[],"spotify_url":""}):
            result=enrich_tracks([{"title":"Song","artist":"Artist","spotify_url":URL,"spotify_source":"ShazamIO"}])
        self.assertEqual(result[0]["spotify_url"],URL)

    def test_adaptive_windows_bounded(self):
        regular=clip_windows(60)
        offsets=adaptive_windows(60,[17,32,43])
        self.assertLessEqual(len(offsets),len(regular))
        self.assertEqual(offsets[0],0)
        self.assertEqual(offsets[-1],48)
        self.assertTrue(any(abs(x-17.5)<.2 for x in offsets))

    def test_transition_hints(self):
        data=io.BytesIO()
        with wave.open(data,"wb") as w:
            w.setnchannels(1);w.setsampwidth(2);w.setframerate(8000)
            for i in range(12*8000):
                amp=100 if i<48000 else 15000
                w.writeframesraw(struct.pack("<h",int(amp*math.sin(2*math.pi*400*i/8000))))
        self.assertTrue(any(abs(t-6)<=1 for t in audio_transitions(data.getvalue())))

