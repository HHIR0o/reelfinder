import asyncio
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from core import (ProviderPause, analyze, actor_run, continue_analysis,
                  apify_free_status, quota_pause)
import main

URL="https://www.instagram.com/reel/abc/"
ENV={"ENABLE_APIFY":"true","APIFY_TOKEN":"test","GEMINI_API_KEY":"test",
     "GEMINI_FREE_CONFIRMED":"true","APP_ACCESS_KEY":"test-key-0123456789"}
ROW={"caption":"Exact song — Real Artist","videoUrl":"https://a.cdninstagram.com/video.mp4",
     "musicInfo":{"song_name":"Exact song","artist_name":"Real Artist"}}
VIDEO=(b"video","video/mp4")
MEDIA={"audio":b"audio","frames":[(0,b"jpeg")],"duration":4,"partial":False,"interval":2}
SCAN={"matches":[],"attempted":1,"total":1,"partial":False,"failed":False}

class Exhausted(Exception):
    code=429

class BudgetTests(unittest.TestCase):
    def test_sixth_start_is_not_blocked(self):
        now=time.time()
        with patch.dict("os.environ",ENV),patch.object(main,"starts",[("owner",now-10)]*5),patch.object(main,"jobs",{}),patch.object(main.executor,"submit") as submit:
            response=asyncio.run(main.start(url="",description="Exact song — Real Artist",
                                             mode="quick",video=None,authorization="Bearer "+ENV["APP_ACCESS_KEY"]))
            self.assertEqual(len(main.starts),6)
            self.assertEqual(main.jobs[response["id"]]["status"],"running")
            submit.assert_called_once()

    def test_apify_insufficient_not_rounded_up(self):
        responses=[{"data":{"plan":{"tier":"FREE"}}},{"data":{"limits":{"maxMonthlyUsageUsd":5},"current":{"monthlyUsageUsd":4.8501}}}]
        with patch.dict("os.environ",ENV),patch("core.request_json",side_effect=responses):
            self.assertFalse(apify_free_status()["allowed"])

    def test_no_actor_call_when_credits_unverified(self):
        credit={"allowed":False,"reason":"Crédits insuffisants.","remaining":.1}
        with patch("core.apify_free_status",return_value=credit),patch("core.request_json") as req:
            with self.assertRaises(ProviderPause) as ctx:
                actor_run(URL,"details",1)
            self.assertEqual(ctx.exception.info["credit"],credit)
            req.assert_not_called()

    def test_apify_pause_does_not_spend_gemini_or_fetch_again(self):
        blocked=ProviderPause("apify","Crédits insuffisants.")
        with patch.dict("os.environ",ENV),patch("core.actor_run",side_effect=blocked),patch("core.embedded_caption") as caption,patch("core.gemini_analyze") as gemini:
            with self.assertRaises(ProviderPause):analyze(URL,"",None,lambda *_:None)
            caption.assert_not_called();gemini.assert_not_called()

    def test_manual_description_still_works(self):
        blocked=ProviderPause("apify","Crédits insuffisants.")
        with patch.dict("os.environ",ENV),patch("core.actor_run",side_effect=blocked),patch("core.embedded_caption",return_value=""),patch("core.gemini_analyze",return_value={"tracks":[]}):
            result=analyze(URL,"Exact song — Real Artist",None,lambda *_:None,mode="quick")
            self.assertEqual(result["sources"]["metadata"],"collecte Apify bloquée")
            self.assertNotIn("quota_pause",result)

    def test_gemini_quota_preserves_partial_tracks_no_second_call(self):
        with patch.dict("os.environ",ENV),patch("core.actor_run",return_value=[ROW]),patch("core.video_from_cdn",return_value=VIDEO),patch("core.extract_media",return_value=MEDIA),patch("core.shazam_scan",return_value=SCAN),patch("core.gemini_analyze",side_effect=Exhausted()) as ai:
            result=analyze(URL,"",None,lambda *_:None)
            self.assertEqual(result["quota_pause"]["provider"],"gemini")
            self.assertTrue(result["can_continue"])
            self.assertEqual(result["tracks"][0]["title"],"Exact song")
            ai.assert_called_once()
            next_result=continue_analysis(result["_resume"],lambda *_:None)
            self.assertEqual(next_result["quota_pause"]["provider"],"gemini")
            self.assertTrue(next_result["can_continue"])
            self.assertEqual(next_result["tracks"][0]["title"],"Exact song")

    def test_quick_mode_429_visible(self):
        with patch.dict("os.environ",ENV),patch("core.actor_run",return_value=[ROW]),patch("core.gemini_analyze",side_effect=Exhausted()):
            result=analyze(URL,"",None,lambda *_:None,mode="quick")
            self.assertEqual(result["quota_pause"]["provider"],"gemini")
            self.assertTrue(result["can_continue"])

    def test_worker_reports_provider_block(self):
        with patch.object(main,"jobs",{"job":{"status":"running","created":time.time()}}),patch("main.analyze",side_effect=ProviderPause("apify","Crédits insuffisants.")):
            main.worker("job",URL)
            self.assertEqual(main.jobs["job"]["status"],"blocked")
            self.assertEqual(main.jobs["job"]["quota_pause"]["provider"],"apify")

    def test_other_errors_are_not_quota(self):
        self.assertIsNone(quota_pause(RuntimeError("service indisponible")))

