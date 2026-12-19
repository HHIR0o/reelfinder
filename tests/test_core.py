import sys
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from core import reel_url, normalize_results, comment_texts, analyze, video_from_cdn, apify_free_status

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
        self.assertEqual(res["sources"]["comments"],"1 récupéré(s)")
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

if __name__=="__main__": unittest.main()
