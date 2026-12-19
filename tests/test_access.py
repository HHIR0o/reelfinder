import os
import sys
import time
import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
import main
import access
from core import gemini_usage, GEMINI_USAGE
from media import DiskVideo

OWNER="test-owner-secret-very-long"
ENV={"APP_ACCESS_KEY":OWNER,"GEMINI_API_KEY":"owner-gemini-secret","APIFY_TOKEN":"owner-apify-secret",
     "ENABLE_APIFY":"true","GEMINI_FREE_CONFIRMED":"true"}

def bearer(token):
    return {"Authorization":"Bearer "+token}

class AccessTests(unittest.TestCase):
    def setUp(self):
        self.env=patch.dict(os.environ,ENV)
        self.env.start()
        self.client=TestClient(main.app)
        self.jobs=patch.object(main,"jobs",{})
        self.jobs.start()
        self.starts=patch.object(main,"starts",[])
        self.starts.start()
        GEMINI_USAGE.clear()

    def tearDown(self):
        self.client.close()
        self.starts.stop()
        self.jobs.stop()
        self.env.stop()
        GEMINI_USAGE.clear()

    def invite(self):
        r=self.client.post("/api/invitations",headers=bearer(OWNER))
        self.assertEqual(r.status_code,200)
        return r.json()["code"]

    def guest(self,code=None):
        r=self.client.post("/api/access",json={"code":code or self.invite()})
        self.assertEqual(r.status_code,200)
        self.assertEqual(r.json()["role"],"guest")
        return r.json()["token"]

    def test_owner_and_guest_roles_and_no_invite_rights(self):
        owner=self.client.post("/api/access",json={"code":OWNER})
        self.assertEqual(owner.json()["role"],"owner")
        invite=self.invite()
        guest=self.guest(invite)
        self.assertEqual(self.client.get("/api/access/me",headers=bearer(guest)).json()["role"],"guest")
        self.assertEqual(self.client.post("/api/invitations",headers=bearer(guest)).status_code,403)
        self.assertEqual(self.client.get("/api/access/me",headers=bearer(invite)).status_code,401)
        self.assertEqual(self.client.post("/api/access",json={"code":guest}).status_code,401)

    def test_invite_expiry_and_tamper(self):
        code=self.invite()
        with patch("access.time.time",return_value=time.time()+access.INVITE_TTL+1):
            self.assertEqual(self.client.post("/api/access",json={"code":code}).status_code,401)
        prefix,payload,mac=code.split(".")
        forged=prefix+"."+("A" if payload[0]!="A" else "B")+payload[1:]+"."+mac
        self.assertEqual(self.client.post("/api/access",json={"code":forged}).status_code,401)

    def test_distinct_guest_identifiers(self):
        code=self.invite()
        one,two=self.guest(code),self.guest(code)
        self.assertNotEqual(access.authorize("Bearer "+one),access.authorize("Bearer "+two))

    def test_guest_no_default_provider_keys_or_quota(self):
        guest=self.guest()
        with patch("main.apify_free_status") as checker:
            r=self.client.get("/api/config",headers=bearer(guest))
            self.assertFalse(r.json()["gemini"])
            self.assertFalse(r.json()["instagram"])
            checker.assert_not_called()
        r=self.client.post("/api/jobs",data={"description":"Song"},headers=bearer(guest))
        self.assertEqual(r.status_code,503)
        self.assertNotIn("owner-gemini-secret",r.text)

    def test_guest_free_confirmation_required(self):
        guest=self.guest()
        r=self.client.post("/api/jobs",data={"description":"Song"},headers={**bearer(guest),"X-RF-Gemini-Key":"guest-key"})
        self.assertEqual(r.status_code,503)
        self.assertIn("Free",r.json()["detail"])

    def test_guest_own_keys_and_cross_user_job_isolation(self):
        guest1,guest2=self.guest(),self.guest()
        headers={**bearer(guest1),"X-RF-Gemini-Key":"guest-gemini","X-RF-Apify-Token":"guest-apify","X-RF-Gemini-Free":"true"}
        with patch.object(main.executor,"submit") as submit:
            r=self.client.post("/api/jobs",data={"description":"Song"},headers=headers)
            self.assertEqual(r.status_code,202)
            jid=r.json()["id"]
            creds=submit.call_args.kwargs["creds"]
            self.assertEqual(creds.gemini,"guest-gemini")
            self.assertEqual(creds.apify,"guest-apify")
            self.assertNotIn("guest-gemini",repr(main.jobs))
            self.assertEqual(self.client.get("/api/jobs/"+jid,headers=bearer(guest1)).status_code,200)
            for outsider in (guest2,OWNER):
                self.assertEqual(self.client.get("/api/jobs/"+jid,headers=bearer(outsider)).status_code,404)
                self.assertEqual(self.client.get("/api/jobs/"+jid+"/inspection",headers=bearer(outsider)).status_code,404)
                self.assertEqual(self.client.post("/api/jobs/"+jid+"/continue",headers={**bearer(outsider),"X-RF-Gemini-Key":"other","X-RF-Gemini-Free":"true"}).status_code,404)

    def test_large_manual_upload_spools_to_disk(self):
        media_bytes=b'0000ftyp0000'+b'x'*100
        with patch.object(main.executor,"submit") as submit,patch.object(main,"MEMORY_VIDEO_LIMIT",32):
            response=self.client.post("/api/jobs",files={"video":("original.mp4",media_bytes,"video/mp4")},headers=bearer(OWNER))
            self.assertEqual(response.status_code,202)
            video=submit.call_args.args[4]
            self.assertIsInstance(video,DiskVideo)
            try:
                self.assertEqual(video.path.read_bytes(),media_bytes)
                self.assertNotIn(str(video.path),self.client.get("/api/jobs/"+response.json()["id"],headers=bearer(OWNER)).text)
            finally:
                video.close()
            self.assertFalse(video.path.exists())

    def test_expired_disk_resume_is_deleted(self):
        directory=TemporaryDirectory()
        path=Path(directory.name)/"video.mp4"
        path.write_bytes(b'private')
        video=DiskVideo(directory,path,'video/mp4',7)
        now=time.time()
        main.jobs["example"]={"status":"done","created":now,"expires":now-1,"resume":{"video":video},"result":{"can_continue":True,"remaining":["Vidéo"]}}
        main.prune_jobs(now)
        self.assertFalse(path.exists())
        self.assertFalse(main.jobs["example"]["result"]["can_continue"])

    def test_unauthenticated_upload_rejected_before_job(self):
        with patch.object(main.executor,"submit") as submit:
            response=self.client.post("/api/jobs",files={"video":("video.mp4",b'0000ftyp0000',"video/mp4")})
        self.assertIn(response.status_code,(401,403))
        submit.assert_not_called()

    def test_context_isolated_and_usage_scoped(self):
        own=access.credentials(access.OWNER)
        guest=access.credentials("guest","guest-key","guest-apify","true")
        with access.provider_scope(own):
            GEMINI_USAGE.append({"time":time.time(),"scope":access.usage_key(),"tokens":50,"success":True})
            with access.provider_scope(guest):
                self.assertEqual(access.current().gemini,"guest-key")
                self.assertEqual(gemini_usage()["tokens"],0)
            self.assertEqual(gemini_usage()["tokens"],50)
        self.assertEqual(access.current().gemini,"owner-gemini-secret")
        self.assertEqual(access.credentials("guest").gemini,"")
        self.assertEqual(access.credentials(access.OWNER,"new-key","", "true").gemini,"new-key")

    def test_private_responses_not_cached(self):
        r=self.client.get("/api/access/me",headers=bearer(OWNER))
        self.assertEqual(r.headers.get("cache-control"),"no-store, private")

    def test_server_user_facing_credit_checks_use_guest_credentials(self):
        guest=self.guest()
        expected={"allowed":True,"remaining":4.9}
        def verify():
            self.assertEqual(access.current().apify,"guest-only")
            self.assertEqual(access.current().gemini,"new-gemini")
            return expected
        with patch("main.apify_free_status",side_effect=verify):
            r=self.client.get("/api/config",headers={**bearer(guest),"X-RF-Apify-Token":"guest-only","X-RF-Gemini-Key":"new-gemini","X-RF-Gemini-Free":"true"})
            self.assertEqual(r.json()["apify_free"],expected)
            self.assertNotIn("guest-only",r.text)
            self.assertNotIn("owner-apify-secret",r.text)
