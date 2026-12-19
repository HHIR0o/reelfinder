import sys
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from core import reel_url, normalize_results, comment_texts, analyze, video_from_cdn, apify_free_status, instagram_audio, grounded_tracks

URL = "https://www.instagram.com/reel/abc/"
ENV = {"ENABLE_APIFY":"true","APIFY_TOKEN":"test"}
EMPTY = {"tracks": [], "coverage": "unknown"}

def match(title, artist, source, coverage="complete"):
    return {"coverage": coverage, "tracks":[{"title":title,"artist":artist,"sources":[source],
        "confidence":"forte","evidence":f"{title} - {artist}"}]}

class CoreTests(unittest.TestCase):
    def test_normalize_link(self):
        self.assertEqual(reel_url("https://www.instagram.com/reel/Abc_123/?igsh=abc"), "https://www.instagram.com/reel/Abc_123/")
    def test_reject_external(self):
        for u in ["http://instagram.com/reel/abc/", "https://instagram.com.evil.test/reel/abc/", "https://instagram.com@evil.test/reel/abc/"]:
            with self.assertRaises(ValueError): reel_url(u)
    def test_dedup_uncertainty_and_link(self):
        raw={"tracks":[{"title":"Nude","artist":"Radiohead","confidence":"forte","sources":["audio"],"evidence":"audio"},
                       {"title":" nude ","artist":" RADIOHEAD ","confidence":"forte","sources":["audio"],"evidence":"audio"}]}
        result=normalize_results(raw,{"audio"})
        self.assertEqual(len(result),1)
        self.assertEqual(result[0]["confidence"],"incertaine")
        self.assertEqual(result[0]["spotify"],"https://open.spotify.com/search/Nude%20Radiohead")
    def test_no_fabricated_sources(self):
        raw={"tracks":[{"title":"A","artist":"B","confidence":"forte","sources":["commentaire"],"evidence":"test"}]}
        self.assertEqual(normalize_results(raw,{"audio"}),[])
    def test_comments_include_replies(self):
        self.assertEqual(comment_texts([{"text":"Song?", "replies":[{"text":"Nude - Radiohead"}]}]),["Song?","Nude - Radiohead"])
    def test_no_access_returns_empty(self):
        with patch.dict("os.environ",{"ENABLE_APIFY":"false"}), patch("core.embedded_caption",side_effect=Exception):
            res=analyze("https://www.instagram.com/reel/abc/","",None,lambda *_:None)
        self.assertEqual(res["tracks"],[])
        self.assertEqual(res["sources"]["comments"],"non accessible")
    def test_manual_comment_pipeline(self):
        with patch.dict("os.environ",{"ENABLE_APIFY":"false"}), patch("core.gemini_analyze",return_value={"tracks":[{"title":"Nude","artist":"Radiohead","confidence":"forte","sources":["commentaire"],"evidence":"nom dans le commentaire"}]}):
            res=analyze("","Nude - Radiohead",None,lambda *_:None)
        self.assertEqual(res["tracks"][0]["confidence"],"probable")
    def test_provider_pipeline_mock(self):
        with patch.dict("os.environ",{"ENABLE_APIFY":"true","APIFY_TOKEN":"test"}), patch("core.actor_run",side_effect=[[{"caption":"Découvertes","videoUrl":"https://a.cdninstagram.com/video.mp4"}],[{"text":"Nude - Radiohead"}]]), patch("core.video_from_cdn",return_value=(b"video","video/mp4")),patch("core.gemini_analyze",return_value={"tracks":[{"title":"Nude","artist":"Radiohead","confidence":"probable","sources":["commentaire"],"evidence":"commentaire"}]}):
            res=analyze("https://www.instagram.com/reel/abc/","",None,lambda *_:None)
            self.assertEqual(res["sources"]["comments"],"1 analysé(s) (récupérés)")
        self.assertEqual(res["sources"]["video"],"récupérée")
    def test_cdn_rejects_non_instagram(self):
        with self.assertRaises(ValueError): video_from_cdn("https://127.0.0.1/video.mp4")
    def test_share_resolution(self):
        with patch("core.resolve_share",return_value="https://www.instagram.com/reel/DesmpvOC8ka/") as resolve:
            self.assertEqual(reel_url("https://www.instagram.com/share/JQsNJgr3-"),"https://www.instagram.com/reel/DesmpvOC8ka/")
            resolve.assert_called_once_with("https://www.instagram.com/share/JQsNJgr3-")
    def test_apify_paid_plan_blocked(self):
        with patch.dict("os.environ",{"APIFY_TOKEN":"test"}),patch("core.request_json",return_value={"data":{"plan":{"tier":"STARTER"}}}):
            self.assertFalse(apify_free_status()["allowed"])
    def test_apify_free_credits_check(self):
        with patch.dict("os.environ",{"APIFY_TOKEN":"test"}),patch("core.request_json",side_effect=[{"data":{"plan":{"tier":"FREE"}}},{"data":{"limits":{"maxMonthlyUsageUsd":5},"current":{"monthlyUsageUsd":1}}}]):
            self.assertEqual(apify_free_status()["remaining"],4)
    def test_apify_exhausted(self):
        with patch.dict("os.environ",{"APIFY_TOKEN":"test"}),patch("core.request_json",side_effect=[{"data":{"plan":{"tier":"FREE"}}},{"data":{"limits":{"maxMonthlyUsageUsd":5},"current":{"monthlyUsageUsd":4.99}}}]):
            self.assertFalse(apify_free_status()["allowed"])

    def test_regression_instagram_audio_on_my_knees(self):
        # Regression fixture based on the user's reported label, not a live Instagram response.
        row = {"musicInfo":{"song_name":"on my knees","artist_name":"jhonthekid","uses_original_audio":True},
               "videoUrl":"https://a.cdninstagram.com/video.mp4"}
        with patch.dict("os.environ",ENV), patch("core.actor_run",return_value=[row]) as scrape, patch("core.embedded_caption",return_value=""), patch("core.video_from_cdn") as media, patch("core.gemini_analyze") as ai:
            res=analyze(URL,"",None,lambda *_:None)
        self.assertEqual([(t["title"],t["artist"]) for t in res["tracks"]],[("on my knees","jhonthekid")])
        self.assertEqual(res["tracks"][0]["sources"],["metadata"])
        self.assertEqual(res["tracks"][0]["spotify"],"https://open.spotify.com/search/on%20my%20knees%20jhonthekid")
        scrape.assert_called_once_with(URL,"details",1)
        media.assert_not_called()
        ai.assert_not_called()

    def test_generic_and_camelcase_metadata(self):
        self.assertIsNone(instagram_audio({"musicInfo":{"song_name":"Original audio","artist_name":"uploader"}}))
        self.assertIsNone(instagram_audio({"musicInfo":{"song_name":"Audio original","artist_name":"uploader"}}))
        self.assertEqual(instagram_audio({"musicInfo":{"songName":"Nude","artistName":"Radiohead"}})["title"],"Nude")
        self.assertEqual(instagram_audio({"musicInfo":{"song_name":"on my knees de jhonthekid","artist_name":"jhonthekid"}})["title"],"on my knees")

    def test_description_stops_without_media_or_comment_collection(self):
        row={"caption":"Nude - Radiohead","videoUrl":"https://a.cdninstagram.com/video.mp4"}
        with patch.dict("os.environ",ENV), patch("core.actor_run",return_value=[row]) as scrape, patch("core.video_from_cdn") as media, patch("core.gemini_analyze",return_value=match("Nude","Radiohead","description")):
            res=analyze(URL,"",None,lambda *_:None)
        self.assertEqual(len(res["tracks"]),1)
        scrape.assert_called_once_with(URL,"details",1)
        media.assert_not_called()

    def test_reject_unsupported_guess_even_if_model_confident(self):
        bad=match("Spirit of God","Reba McEntire","audio")
        self.assertEqual(grounded_tracks(bad,{},True),[])
        bad=match("Spirit of God","Reba McEntire","description")
        self.assertEqual(grounded_tracks(bad,{"description":"on my knees - jhonthekid"},False),[])
        bad=match("Spirit of God","Reba McEntire","metadata")
        self.assertEqual(grounded_tracks(bad,{},False),[])

    def test_instagram_audio_survives_wrong_gemini_guess(self):
        row={"caption":"my favourite song", "musicInfo":{"song_name":"on my knees","artist_name":"jhonthekid"},
             "videoUrl":"https://a.cdninstagram.com/video.mp4","commentsCount":0}
        with patch.dict("os.environ",ENV), patch("core.actor_run",return_value=[row]) as scrape, patch("core.video_from_cdn",return_value=(b"video","video/mp4")), patch("core.gemini_analyze",return_value=match("Spirit of God","Reba McEntire","audio")):
            res=analyze(URL,"",None,lambda *_:None)
        self.assertEqual([t["title"] for t in res["tracks"]],["on my knees"])
        scrape.assert_called_once_with(URL,"details",1)

    def test_five_comments_sufficient(self):
        comments=[{"text":f"comment {i}"} for i in range(4)]+[{"text":"Nude - Radiohead"}]
        with patch.dict("os.environ",ENV), patch("core.actor_run",side_effect=[[{"commentsCount":20}],comments]) as scrape, patch("core.embedded_caption",return_value=""), patch("core.gemini_analyze",return_value=match("Nude","Radiohead","commentaire")):
            res=analyze(URL,"",None,lambda *_:None)
        self.assertEqual([c.args[2] for c in scrape.call_args_list],[1,5])
        self.assertEqual(res["tracks"][0]["title"],"Nude")

    def test_expand_from_five_to_ten(self):
        comments=[{"text":f"comment {i}"} for i in range(9)]+[{"text":"Nude - Radiohead"}]
        with patch.dict("os.environ",ENV), patch("core.actor_run",side_effect=[[{"commentsCount":20}],comments[:5],comments]) as scrape, patch("core.embedded_caption",return_value=""), patch("core.gemini_analyze",side_effect=[EMPTY,match("Nude","Radiohead","commentaire")]) as ai:
            res=analyze(URL,"",None,lambda *_:None)
        self.assertEqual([c.args[2] for c in scrape.call_args_list],[1,5,10])
        self.assertEqual(len(ai.call_args.args[0]["commentaires"]),10)
        self.assertEqual(res["tracks"][0]["title"],"Nude")

    def test_embedded_comments_reused_without_extra_collection(self):
        comments=[{"text":f"blah {i}"} for i in range(9)]+[{"text":"Nude - Radiohead"}]
        row={"latestComments":comments,"commentsCount":10}
        with patch.dict("os.environ",ENV), patch("core.actor_run",return_value=[row]) as scrape, patch("core.embedded_caption",return_value=""), patch("core.gemini_analyze",side_effect=[EMPTY,match("Nude","Radiohead","commentaire")]):
            res=analyze(URL,"",None,lambda *_:None)
        scrape.assert_called_once_with(URL,"details",1)
        self.assertEqual(res["tracks"][0]["title"],"Nude")

    def test_multiple_title_clue_requires_media_even_after_one_match(self):
        row={"caption":"3 songs: Nude - Radiohead", "videoUrl":"https://a.cdninstagram.com/video.mp4","commentsCount":0}
        second=match("Space Song","Beach House","texte")
        with patch.dict("os.environ",ENV), patch("core.actor_run",return_value=[row]), patch("core.video_from_cdn",return_value=(b"video","video/mp4")) as media, patch("core.gemini_analyze",side_effect=[match("Nude","Radiohead","description"),second]):
            res=analyze(URL,"",None,lambda *_:None)
        media.assert_called_once()
        self.assertEqual([t["title"] for t in res["tracks"]],["Nude","Space Song"])

    def test_retains_metadata_on_ai_failure(self):
        row={"caption":"Listen to this", "musicInfo":{"song_name":"Nude","artist_name":"Radiohead"}}
        with patch.dict("os.environ",ENV), patch("core.actor_run",return_value=[row]), patch("core.gemini_analyze",side_effect=RuntimeError("quota")):
            res=analyze(URL,"",None,lambda *_:None)
        self.assertEqual(res["tracks"][0]["title"],"Nude")

if __name__=="__main__": unittest.main()
