import sys
import io
import wave
import tempfile
import unittest
import shutil
import subprocess
from pathlib import Path
from unittest.mock import patch, MagicMock
from types import SimpleNamespace, ModuleType
from urllib.error import HTTPError, URLError
from email.message import Message
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
from core import (reel_url, normalize_results, analyze, continue_analysis, video_from_cdn,
                  apify_free_status, instagram_audio, grounded_tracks, grounded_albums, actor_run, shazam_tracks,
                  credible_completion, merge_visual_passes, recover_video, CDNVideoError, MAX_VIDEO, MEMORY_VIDEO_LIMIT, gemini_analyze)
from media import DiskVideo, clip_windows, audio_clips, recognized_track, extract_media

URL = 'https://www.instagram.com/reel/abc/'
ENV = {'ENABLE_APIFY':'true','APIFY_TOKEN':'test'}
ROW = {'caption':'My favourite song', 'videoUrl':'https://a.cdninstagram.com/video.mp4',
       'musicInfo':{'song_name':'On My Knees','artist_name':'Jonthekid.'},
       'latestComments':[{'text':'Beachball - Nalin and Kane'}], 'firstComment':'Hexagram - Deftones'}
VIDEO = (b'video','video/mp4')
MEDIA = {'audio':b'audio','frames':[(0,b'jpeg'),(2,b'jpeg')],'duration':4,'partial':False,'interval':2}
SCAN = {'matches':[(0,'On My Knees','Jonthekid.')],'attempted':1,'total':1,'partial':False,'failed':False}
EMPTY = {'tracks':[],'coverage':'unknown'}
COMPLETE = {'tracks':[],'coverage':'complete'}

def match(title, artist, source, coverage='complete'):
    return {'coverage':coverage,'tracks':[{'title':title,'artist':artist,'sources':[source],
        'confidence':'forte','evidence':f'{title} - {artist}'}]}

class CoreTests(unittest.TestCase):
    def test_normalize_link(self):
        self.assertEqual(reel_url(URL+'?igsh=abc'), URL)
    def test_reject_external(self):
        for u in ['http://instagram.com/reel/abc/','https://instagram.com.evil.test/reel/abc/','https://instagram.com@evil.test/reel/abc/']:
            with self.assertRaises(ValueError): reel_url(u)
    def test_share_resolution(self):
        with patch('core.resolve_share',return_value=URL) as resolve:
            self.assertEqual(reel_url('https://www.instagram.com/share/JQsNJgr3-'),URL)
            resolve.assert_called_once()
    def test_cdn_rejects_non_instagram(self):
        with self.assertRaises(ValueError): video_from_cdn('https://127.0.0.1/video.mp4')
    def test_no_comment_collection(self):
        with patch('core.request_json') as request:
            with self.assertRaises(ValueError): actor_run(URL,'comments',5)
            request.assert_not_called()
    def test_apify_paid_plan_blocked(self):
        with patch.dict('os.environ',{'APIFY_TOKEN':'test'}),patch('core.request_json',return_value={'data':{'plan':{'tier':'STARTER'}}}):
            self.assertFalse(apify_free_status()['allowed'])
    def test_apify_free_credits_check(self):
        with patch.dict('os.environ',{'APIFY_TOKEN':'test'}),patch('core.request_json',side_effect=[{'data':{'plan':{'tier':'FREE'}}},{'data':{'limits':{'maxMonthlyUsageUsd':5},'current':{'monthlyUsageUsd':1}}}]):
            self.assertEqual(apify_free_status()['remaining'],4)
    def test_apify_exhausted(self):
        with patch.dict('os.environ',{'APIFY_TOKEN':'test'}),patch('core.request_json',side_effect=[{'data':{'plan':{'tier':'FREE'}}},{'data':{'limits':{'maxMonthlyUsageUsd':5},'current':{'monthlyUsageUsd':4.99}}}]):
            self.assertFalse(apify_free_status()['allowed'])
    def test_instagram_audio(self):
        self.assertEqual(instagram_audio(ROW)['artist'],'Jonthekid.')
        self.assertIsNone(instagram_audio({'musicInfo':{'song_name':'Original audio','artist_name':'uploader'}}))
        self.assertEqual(instagram_audio({'musicInfo':{'songName':'Nude','artistName':'Radiohead'}})['title'],'Nude')
    def test_model_audio_guess_rejected(self):
        for source in ['audio','shazam','metadata','commentaire']:
            self.assertEqual(grounded_tracks(match('Spirit of God','Reba McEntire',source),{},True),[])
    def test_text_source_must_be_present(self):
        raw=match('Nude','Radiohead','description')
        self.assertEqual(grounded_tracks(raw,{'description':'My favourite song'}),[])
        self.assertEqual(len(grounded_tracks(raw,{'description_fournie':'Nude - Radiohead'})),1)
    def test_title_only_retained(self):
        raw=match('Jigsaw Falling Into Place','','texte')
        tracks=grounded_tracks(raw,{},frames=True)
        self.assertEqual([(t['title'],t['artist']) for t in tracks],[('Jigsaw Falling Into Place','')])
        self.assertEqual(tracks[0]['confidence'],'probable')
    def test_unsupported_artist_removed(self):
        raw=match("Don't Speak",'Unverified artist','texte')
        raw['tracks'][0]['evidence']="00:05 title Don't Speak"
        tracks=grounded_tracks(raw,{},frames=True)
        self.assertEqual(tracks[0]['artist'],'')
    def test_cover_is_distinct_from_song(self):
        cover={'title':'In Rainbows','artist':'Radiohead','confidence':'probable',
               'evidence':'00:03 distinctive multicoloured In Rainbows - Radiohead artwork'}
        raw=match('In Rainbows','Radiohead','pochette')
        raw['albums']=[cover]
        self.assertEqual(grounded_tracks(raw,{},frames=True),[])
        self.assertEqual(len(grounded_albums(raw,True)),1)
        self.assertEqual(grounded_albums(raw,False),[])
    def test_inspection_records_exact_gemini_inputs_and_rejected_candidates(self):
        events={}
        bad=match('Unsupported song','Unknown artist','description')
        with patch.dict('os.environ',{'ENABLE_APIFY':'false'}),patch('core.extract_media',return_value=MEDIA),patch('core.shazam_scan',return_value={'matches':[],'attempted':1,'total':1,'partial':False,'failed':False}),patch('core.gemini_analyze',side_effect=[bad,EMPTY]) as ai:
            result=analyze('','',VIDEO,lambda *_:None,lambda k,v:events.update({k:v}))
        self.assertEqual(events['frames']['images'],ai.call_args_list[0].kwargs['frames'])
        self.assertEqual(events['frames']['origin'],'fichier importé')
        self.assertEqual(events['sample']['tracks'][0]['title'],'Unsupported song')
        self.assertEqual(events['sample']['accepted_tracks'],0)
        self.assertEqual(events['video']['status'],'response')
        self.assertEqual(result['tracks'],[])
        self.assertNotIn('inspection',result)
    def test_quick_mode_skips_media_and_continues_without_new_scrape(self):
        with patch.dict('os.environ',ENV),patch('core.actor_run',return_value=[ROW]) as scrape,patch('core.video_from_cdn',return_value=VIDEO) as download,patch('core.extract_media',return_value=MEDIA) as extract,patch('core.shazam_scan',return_value=SCAN),patch('core.gemini_analyze',return_value=COMPLETE):
            quick=analyze(URL,'',None,lambda *_:None,mode='quick')
            self.assertTrue(quick['can_continue'])
            self.assertEqual(quick['mode'],'quick')
            download.assert_not_called()
            extract.assert_not_called()
            final=continue_analysis(quick['_resume'],lambda *_:None)
            scrape.assert_called_once()
            extract.assert_called_once()
            self.assertTrue(final['tracks'])
    def test_deep_mode_runs_full_video_even_if_sample_is_complete(self):
        with patch.dict('os.environ',ENV),patch('core.actor_run',return_value=[ROW]),patch('core.video_from_cdn',return_value=VIDEO),patch('core.extract_media',return_value=MEDIA),patch('core.shazam_scan',return_value=SCAN),patch('core.gemini_analyze',return_value=COMPLETE) as ai:
            result=analyze(URL,'',None,lambda *_:None,mode='deep')
        self.assertEqual(ai.call_count,2)
        self.assertFalse(result['can_continue'])
    def test_explicit_timestamped_title_reference_not_discarded(self):
        raw=match('Jigsaw falling into place','Radiohead','texte')
        raw['tracks'][0]['evidence']="Le titre est écrit à l'écran à 00:08 et la pochette est affichée."
        tracks=grounded_tracks(raw,{},frames=True)
        self.assertEqual(len(tracks),1)
        self.assertEqual(tracks[0]['title'],'Jigsaw falling into place')
        self.assertEqual(tracks[0]['artist'],'')
        raw['tracks'][0]['evidence']="Ressemblance sonore vers 00:08"
        self.assertEqual(grounded_tracks(raw,{},frames=True),[])
    def test_structured_transcription_and_cover(self):
        raw=match('Jigsaw falling into place','Radiohead','texte')
        raw['tracks'][0].update(sources=['texte','pochette'],evidence="Le titre est affiché à 00:08.",
            visible_text='3. Jigsaw falling into place',cover_title='In Rainbows',cover_artist='Radiohead')
        raw['albums']=[{'title':'In Rainbows','artist':'Radiohead','confidence':'forte','evidence':'Pochette à 00:08',
                        'cover_text':'IN RAINBOWS RADIOHEAD','cover_detail':'Typographie multicolore superposée sur un fond très sombre'}]
        tracks=grounded_tracks(raw,{},frames=True)
        self.assertEqual(tracks[0]['artist'],'Radiohead')
        self.assertEqual(tracks[0]['confidence'],'probable')
        self.assertIn('pochette',tracks[0]['sources'])
        self.assertNotIn('_visible_text',tracks[0])
        raw['list_heading']='Top 3 Lifemaxxing songs'
        self.assertFalse(credible_completion(raw,tracks,{}))
    def test_conflicting_model_credits(self):
        a=grounded_tracks(match("Don't Speak",'Artist A','texte'),{},frames=True)
        b=grounded_tracks(match("Don't Speak",'Artist B','texte'),{},frames=True)
        result=merge_visual_passes(a,b)
        self.assertEqual(len(result),1)
        self.assertEqual(result[0]['artist'],'')
        self.assertIn('contradictoires',result[0]['evidence'])
    def test_cover_can_support_artist_of_named_song(self):
        raw=match('Jigsaw Falling Into Place','Radiohead','texte')
        raw['tracks'][0].update(sources=['texte','pochette'],evidence='00:03 Jigsaw Falling Into Place shown beside In Rainbows cover by Radiohead')
        raw['albums']=[{'title':'In Rainbows','artist':'Radiohead','confidence':'probable','evidence':'00:03 In Rainbows - Radiohead, multicoloured artwork'}]
        tracks=grounded_tracks(raw,{},frames=True)
        self.assertEqual(tracks[0]['artist'],'Radiohead')
        self.assertIn('pochette',tracks[0]['sources'])
        self.assertEqual(tracks[0]['confidence'],'probable')
    def test_multiple_title_only_results_survive(self):
        raw={'coverage':'complete','tracks':[match(t,'','texte')['tracks'][0] for t in ['Jigsaw Falling Into Place',"Don't Speak",'We Major']], 'albums':[]}
        row=dict(ROW,caption='',musicInfo={})
        with patch.dict('os.environ',ENV),patch('core.actor_run',return_value=[row]),patch('core.embedded_caption',return_value=''),patch('core.video_from_cdn',return_value=VIDEO),patch('core.extract_media',return_value=MEDIA),patch('core.shazam_scan',return_value={'matches':[],'attempted':1,'total':1,'partial':False,'failed':False}),patch('core.gemini_analyze',return_value=raw) as ai:
            result=analyze(URL,'',None,lambda *_:None)
        self.assertEqual({t['title'] for t in result['tracks']},{'Jigsaw Falling Into Place',"Don't Speak",'We Major'})
        self.assertFalse(result['can_continue'])
        self.assertEqual(ai.call_count,2)
    def test_only_real_recognition(self):
        self.assertIsNone(recognized_track({'matches':[],'track':{'title':'Wrong','subtitle':'Artist'}}))
        self.assertEqual(recognized_track({'matches':[{'id':'1'}],'track':{'title':'Nude','subtitle':'Radiohead'}}),('Nude','Radiohead'))
    def test_multi_match_dedup(self):
        scan={'matches':[(0,'Nude','Radiohead'),(10,'nude','radiohead'),(20,'Space Song','Beach House')]}
        self.assertEqual(len(shazam_tracks(scan)),2)
    def test_no_access_returns_empty(self):
        with patch.dict('os.environ',{'ENABLE_APIFY':'false'}),patch('core.embedded_caption',side_effect=Exception):
            result=analyze(URL,'',None,lambda *_:None)
        self.assertEqual(result['tracks'],[])
        self.assertFalse(result['can_continue'])
    def test_missing_media_reports_incomplete_without_gemini_or_second_collection(self):
        with patch.dict('os.environ',ENV),patch('core.actor_run',return_value=[{}]) as scrape,patch('core.embedded_caption',return_value=''),patch('core.gemini_analyze') as ai:
            result=analyze(URL,'',None,lambda *_:None)
        self.assertEqual(result['outcome'],'incomplete')
        self.assertEqual(result['media_status'],'no_item')
        self.assertEqual(result['sources']['video'],'non accessible')
        self.assertFalse(result['can_continue'])
        scrape.assert_called_once();ai.assert_not_called()

    def test_missing_video_distinct_from_missing_post(self):
        with patch.dict('os.environ',ENV),patch('core.actor_run',return_value=[{'caption':'Music'}]) as scrape,patch('core.gemini_analyze',return_value=EMPTY):
            result=analyze(URL,'',None,lambda *_:None)
        self.assertEqual(result['media_status'],'not_provided')
        self.assertEqual(result['outcome'],'incomplete')
        scrape.assert_called_once()

    def test_alternate_encoding_from_same_response_recovers_video(self):
        row=dict(ROW,videoVersions=[{'url':'https://a.cdninstagram.com/smaller.mp4'}])
        with patch.dict('os.environ',ENV),patch('core.actor_run',return_value=[row]) as scrape,patch('core.video_from_cdn',side_effect=[CDNVideoError('too_large'),VIDEO]) as download,patch('core.extract_media',return_value=MEDIA) as extract,patch('core.shazam_scan',return_value=SCAN),patch('core.gemini_analyze',return_value=COMPLETE):
            result=analyze(URL,'',None,lambda *_:None)
        self.assertEqual(result['media_status'],'downloaded')
        self.assertEqual(result['outcome'],'matched')
        scrape.assert_called_once();extract.assert_called_once_with(VIDEO)
        self.assertEqual(download.call_count,2)

    def test_refused_or_rate_limited_video_not_retried(self):
        row=dict(ROW,videoVersions=[{'url':'https://b.fbcdn.net/another.mp4'}])
        for status in (401,403,429):
            with patch('core.video_from_cdn',side_effect=HTTPError(ROW['videoUrl'],status,'private response',None,None)) as download:
                self.assertEqual(recover_video(row),(None,'access_denied'))
                download.assert_called_once()

    def test_recovery_rejects_unsafe_urls_and_ignores_unrelated_content(self):
        row={'videoUrl':'https://evil.example/secret.mp4','latestComments':[{'videoUrl':ROW['videoUrl']}],
             'audioUrl':ROW['videoUrl'],'childPosts':[{'videoUrl':ROW['videoUrl']}]}
        with patch('core.video_from_cdn') as download:
            self.assertEqual(recover_video(row),(None,'bad_url'))
            download.assert_not_called()

    def test_nested_video_variants_are_bounded(self):
        row={'video':{'video_versions':[{'url':f'https://a.cdninstagram.com/{i}.mp4'} for i in range(10)]}}
        with patch('core.video_from_cdn',side_effect=CDNVideoError('bad_format')) as download:
            self.assertEqual(recover_video(row),(None,'bad_format'))
            self.assertEqual(download.call_count,3)

    def test_video_too_large_detected_before_read(self):
        headers=Message()
        headers['Content-Type']='video/mp4'
        headers['Content-Length']=str(MAX_VIDEO+1)
        with patch('core.build_opener') as opener:
            r=opener.return_value.open.return_value.__enter__.return_value
            r.headers=headers
            r.status=200
            with self.assertRaises(CDNVideoError) as err: video_from_cdn(ROW['videoUrl'])
            self.assertEqual(err.exception.reason,'too_large')
            r.read.assert_not_called()

    def test_stream_download_without_content_length_is_bounded(self):
        headers=Message()
        headers['Content-Type']='video/mp4'
        original=b'0000ftyp0000'+b'x'*40
        with patch('core.MAX_VIDEO',32),patch('core.build_opener') as opener:
            r=opener.return_value.open.return_value.__enter__.return_value
            r.headers=headers
            r.status=200
            r.read.side_effect=io.BytesIO(original).read
            with self.assertRaises(CDNVideoError) as err: video_from_cdn(ROW['videoUrl'])
            self.assertEqual(err.exception.reason,'too_large')
            self.assertEqual(r.read.call_args.args[0],33)

    @unittest.skipUnless(shutil.which('ffmpeg'),'ffmpeg not installed locally')
    def test_real_large_video_download_and_analysis_original_media(self):
        # A real audio+video MP4 padded with a standard free box to exceed 20 MiB.
        # This exercises the actual large-file path without any provider calls.
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'source.mp4'
            subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-f','lavfi','-i','color=c=black:s=320x240:r=8',
                '-f','lavfi','-i','sine=frequency=440:sample_rate=16000','-t','5','-c:v','mpeg4','-c:a','aac',str(path)],check=True,timeout=20)
            padding_size=MEMORY_VIDEO_LIMIT
            with path.open('ab') as out:
                out.write(padding_size.to_bytes(4,'big')+b'free')
                out.write(b'\x00'*(padding_size-8))
            size=path.stat().st_size
            self.assertGreater(size,MEMORY_VIDEO_LIMIT)
            headers=Message()
            headers['Content-Type']='video/mp4'
            headers['Content-Length']=str(size)
            with path.open('rb') as original,patch('core.build_opener') as opener:
                r=opener.return_value.open.return_value.__enter__.return_value
                r.headers=headers
                r.status=200
                r.read.side_effect=original.read
                video,status=recover_video(ROW)
            self.assertEqual(status,'downloaded_large')
            self.assertIsInstance(video,DiskVideo)
            try:
                self.assertEqual(video.size,size)
                self.assertEqual(video.path.stat().st_size,size)
                self.assertGreater(r.read.call_count,10)
                sampled=extract_media(video)
                self.assertTrue(sampled['audio'])
                self.assertGreaterEqual(len(sampled['frames']),2)
                self.assertAlmostEqual(sampled['duration'],5,delta=0.1)
                with patch.dict('os.environ',ENV),patch('core.actor_run',return_value=[ROW]) as scrape,patch('core.video_from_cdn',return_value=video),patch('core.shazam_scan',return_value=SCAN),patch('core.gemini_analyze',return_value=EMPTY) as ai:
                    result=analyze(URL,'',None,lambda *_:None)
                self.assertEqual(result['media_status'],'downloaded_large')
                self.assertEqual(result['sources']['video'],'analysée')
                self.assertEqual(ai.call_count,2)
                self.assertIs(ai.call_args_list[1].args[1],video)
                scrape.assert_called_once()
            finally:
                temp_path=video.path
                video.close()
                self.assertFalse(temp_path.exists())

    def test_gemini_upload_uses_disk_file_without_recopying(self):
        # Gemini SDK is replaced with a fake; this test consumes no credits.
        directory=tempfile.TemporaryDirectory()
        path=Path(directory.name)/'original.mp4'
        path.write_bytes(b'0000ftyp0000')
        video=DiskVideo(directory,path,'video/mp4',path.stat().st_size)
        client=MagicMock()
        client.files.upload.return_value=SimpleNamespace(name='files/test',state=SimpleNamespace(name='ACTIVE'))
        client.models.generate_content.return_value=SimpleNamespace(text='{"tracks":[]}',usage_metadata=None)
        fake_genai=ModuleType('genai')
        fake_genai.Client=MagicMock(return_value=client)
        fake_genai.types=MagicMock()
        google=ModuleType('google')
        google.genai=fake_genai
        try:
            with patch.dict(sys.modules,{'google':google,'google.genai':fake_genai}):
                self.assertEqual(gemini_analyze({},video),{'tracks':[]})
            client.files.upload.assert_called_once_with(file=path,config={'mime_type':'video/mp4'})
            client.files.delete.assert_called_once_with(name='files/test')
            self.assertTrue(path.exists()) # resume may still need the original, not the SDK upload
        finally:
            video.close()
        self.assertFalse(path.exists())

    def cdn_response(self, payload, status=200, **extra):
        r=MagicMock()
        r.__enter__.return_value=r
        r.status=status
        h=Message()
        h['Content-Type']='video/mp4'
        h['Content-Length']=str(len(payload))
        for key,value in extra.items(): h[key.replace('_','-')]=str(value)
        r.headers=h
        r.read.side_effect=io.BytesIO(payload).read
        return r

    def test_cdn_timeout_retries_same_address(self):
        data=b'0000ftyp0000'+b'x'*200
        r=self.cdn_response(data)
        with patch('core.build_opener') as opener,patch('core.time.sleep'):
            opener.return_value.open.side_effect=[URLError(TimeoutError('private')),r]
            video=video_from_cdn(ROW['videoUrl'])
            self.assertEqual(video,(data,'video/mp4'))
            self.assertEqual(opener.return_value.open.call_count,2)
            self.assertEqual(opener.return_value.open.call_args_list[1].args[0].full_url,ROW['videoUrl'])

    def test_cdn_resumes_interrupted_transfer_using_if_range(self):
        data=b'0000ftyp0000'+b'x'*200
        offset=35
        first=self.cdn_response(data,ETag='"version1"')
        first.read.side_effect=[data[:offset],TimeoutError('private')]
        second=self.cdn_response(data[offset:],status=206,ETag='"version1"',Content_Range=f'bytes {offset}-{len(data)-1}/{len(data)}')
        with patch('core.build_opener') as opener,patch('core.time.sleep'):
            opener.return_value.open.side_effect=[first,second]
            video=video_from_cdn(ROW['videoUrl'])
            self.assertEqual(video,(data,'video/mp4'))
            request=opener.return_value.open.call_args_list[1].args[0]
            self.assertEqual(request.get_header('Range'),f'bytes={offset}-')
            self.assertEqual(request.get_header('If-range'),'"version1"')

    def test_cdn_no_validator_restarts_without_range(self):
        data=b'0000ftyp0000'+b'x'*200
        first=self.cdn_response(data)
        first.read.side_effect=[data[:35],b'']
        second=self.cdn_response(data)
        with patch('core.build_opener') as opener,patch('core.time.sleep'):
            opener.return_value.open.side_effect=[first,second]
            self.assertEqual(video_from_cdn(ROW['videoUrl']),(data,'video/mp4'))
            self.assertIsNone(opener.return_value.open.call_args_list[1].args[0].get_header('Range'))

    def test_cdn_range_ignored_restarts_without_appending(self):
        data=b'0000ftyp0000'+b'x'*200
        first=self.cdn_response(data,ETag='"version1"')
        first.read.side_effect=[data[:35],TimeoutError()]
        second=self.cdn_response(data,ETag='"version2"')
        with patch('core.build_opener') as opener,patch('core.time.sleep'):
            opener.return_value.open.side_effect=[first,second]
            self.assertEqual(video_from_cdn(ROW['videoUrl']),(data,'video/mp4'))

    def test_cdn_rejects_mismatched_range(self):
        data=b'0000ftyp0000'+b'x'*200
        first=self.cdn_response(data,ETag='"version1"')
        first.read.side_effect=[data[:35],TimeoutError()]
        second=self.cdn_response(data[40:],status=206,ETag='"version1"',Content_Range=f'bytes 40-{len(data)-1}/{len(data)}')
        with patch('core.build_opener') as opener,patch('core.time.sleep'):
            opener.return_value.open.side_effect=[first,second]
            with self.assertRaises(CDNVideoError) as err: video_from_cdn(ROW['videoUrl'])
            self.assertEqual(err.exception.reason,'bad_format')
            second.read.assert_not_called()

    def test_cdn_does_not_retry_forbidden_or_limited(self):
        for status in (401,403,429):
            with patch('core.build_opener') as opener,patch('core.time.sleep') as wait:
                opener.return_value.open.side_effect=HTTPError(ROW['videoUrl'],status,'private',None,None)
                with self.assertRaises(CDNVideoError) as err: video_from_cdn(ROW['videoUrl'])
                self.assertEqual(err.exception.reason,'access_denied')
                opener.return_value.open.assert_called_once()
                wait.assert_not_called()

    def test_cdn_safe_redirect_and_external_redirect_rejected(self):
        data=b'0000ftyp0000'+b'x'*200
        for location,allowed in (('https://b.fbcdn.net/video.mp4',True),('https://evil.example/video',False)):
            headers=Message();headers['Location']=location
            with patch('core.build_opener') as opener:
                opener.return_value.open.side_effect=[HTTPError(ROW['videoUrl'],302,'private',headers,None),self.cdn_response(data)]
                if allowed:
                    self.assertEqual(video_from_cdn(ROW['videoUrl']),(data,'video/mp4'))
                    self.assertEqual(opener.return_value.open.call_args_list[1].args[0].full_url,location)
                else:
                    with self.assertRaises(CDNVideoError) as err: video_from_cdn(ROW['videoUrl'])
                    self.assertEqual(err.exception.reason,'redirect_invalid')
                    opener.return_value.open.assert_called_once()

    def test_explicit_download_retry_reuses_apify_and_does_not_repeat_text_only_ai(self):
        with patch.dict('os.environ',ENV),patch('core.actor_run',return_value=[ROW]) as scrape,patch('core.video_from_cdn',side_effect=CDNVideoError('timeout')),patch('core.gemini_analyze',return_value=EMPTY) as ai:
            result=analyze(URL,'',None,lambda *_:None)
            self.assertTrue(result['can_continue'])
            self.assertTrue(result['retry_download'])
            self.assertEqual(result['media_status'],'timeout')
            self.assertNotIn('latestComments',str(result['_resume']['row']))
            result2=continue_analysis(result['_resume'],lambda *_:None)
            self.assertFalse(result2['can_continue'])
            self.assertEqual(result2['media_status'],'timeout')
            scrape.assert_called_once()
            ai.assert_called_once()

    def test_explicit_download_retry_recovers_and_analyzes_media(self):
        with patch.dict('os.environ',ENV),patch('core.actor_run',return_value=[ROW]) as scrape,patch('core.video_from_cdn',side_effect=[CDNVideoError('network'),VIDEO]),patch('core.extract_media',return_value=MEDIA),patch('core.shazam_scan',return_value=SCAN),patch('core.gemini_analyze',return_value=EMPTY):
            initial=analyze(URL,'',None,lambda *_:None)
            self.assertTrue(initial['retry_download'])
            final=continue_analysis(initial['_resume'],lambda *_:None)
            self.assertEqual(final['media_status'],'downloaded')
            self.assertEqual(final['sources']['video'],'analysée')
            scrape.assert_called_once()

    def test_cdn_error_does_not_expose_provider_text(self):
        with patch.dict('os.environ',ENV),patch('core.actor_run',return_value=[ROW]),patch('core.video_from_cdn',side_effect=RuntimeError('sensitive URL and token')),patch('core.gemini_analyze',return_value=EMPTY):
            result=analyze(URL,'',None,lambda *_:None)
        self.assertEqual(result['outcome'],'incomplete')
        self.assertEqual(result['media_status'],'unavailable')
        self.assertNotIn('sensitive',str(result))

    def test_quick_mode_blank_video_has_no_continuation(self):
        with patch.dict('os.environ',ENV),patch('core.actor_run',return_value=[dict(ROW,videoUrl='')]),patch('core.gemini_analyze',return_value=EMPTY):
            result=analyze(URL,'',None,lambda *_:None,mode='quick')
        self.assertFalse(result['can_continue'])
        self.assertEqual(result['media_status'],'not_provided')

    def test_metadata_does_not_skip_sample_comments_never_sent(self):
        with patch.dict('os.environ',ENV),patch('core.actor_run',return_value=[ROW]) as scrape,patch('core.video_from_cdn',return_value=VIDEO),patch('core.extract_media',return_value=MEDIA) as extract,patch('core.shazam_scan',return_value=SCAN),patch('core.gemini_analyze',return_value=COMPLETE) as ai:
            result=analyze(URL,'',None,lambda *_:None)
        self.assertEqual(len(result['tracks']),1)
        self.assertEqual(set(result['tracks'][0]['sources']),{'metadata','shazam'})
        scrape.assert_called_once_with(URL,'details',1)
        extract.assert_called_once_with(VIDEO)
        ai.assert_called_once()
        self.assertNotIn('Beachball',str(ai.call_args))
        self.assertNotIn('Hexagram',str(ai.call_args))
        self.assertNotIn('comments',result['sources'])
        self.assertTrue(result['can_continue'])
    def test_continue_reuses_data_and_preserves_previous_tracks(self):
        with patch.dict('os.environ',ENV),patch('core.actor_run',return_value=[ROW]) as scrape,patch('core.video_from_cdn',return_value=VIDEO) as download,patch('core.extract_media',return_value=MEDIA),patch('core.shazam_scan',return_value=SCAN) as shazam,patch('core.gemini_analyze',side_effect=[COMPLETE,match('Nude','Radiohead','texte')]) as ai:
            initial=analyze(URL,'',None,lambda *_:None)
            final=continue_analysis(initial['_resume'],lambda *_:None)
        self.assertTrue(initial['can_continue'])
        self.assertFalse(final['can_continue'])
        self.assertEqual({t['title'] for t in final['tracks']},{'On My Knees','Nude'})
        self.assertEqual(ai.call_count,2)
        scrape.assert_called_once();download.assert_called_once();shazam.assert_called_once()
    def test_multiple_songs_triggers_full_video(self):
        row=dict(ROW,caption='3 songs')
        with patch.dict('os.environ',ENV),patch('core.actor_run',return_value=[row]),patch('core.video_from_cdn',return_value=VIDEO),patch('core.extract_media',return_value=MEDIA),patch('core.shazam_scan',return_value=SCAN),patch('core.gemini_analyze',side_effect=[COMPLETE,match('Nude','Radiohead','texte')]) as ai:
            result=analyze(URL,'',None,lambda *_:None)
        self.assertEqual(ai.call_count,2)
        self.assertEqual(result['sources']['video'],'analysée')
        self.assertFalse(result['can_continue'])
    def test_no_result_falls_back_to_full_video(self):
        scan=dict(SCAN,matches=[])
        with patch.dict('os.environ',{'ENABLE_APIFY':'false'}),patch('core.extract_media',return_value=MEDIA),patch('core.shazam_scan',return_value=scan),patch('core.gemini_analyze',side_effect=[EMPTY,EMPTY]) as ai:
            result=analyze('','',VIDEO,lambda *_:None)
        self.assertEqual(ai.call_count,2)
        self.assertEqual(result['tracks'],[])
        self.assertEqual(result['outcome'],'no_match')
        self.assertFalse(result['can_continue'])
    def test_ai_failure_allows_explicit_retry(self):
        with patch.dict('os.environ',ENV),patch('core.actor_run',return_value=[ROW]),patch('core.video_from_cdn',return_value=VIDEO),patch('core.extract_media',return_value=MEDIA),patch('core.shazam_scan',return_value=SCAN),patch('core.gemini_analyze',side_effect=RuntimeError('quota')):
            result=analyze(URL,'',None,lambda *_:None)
        self.assertTrue(result['can_continue'])
        self.assertEqual(len(result['tracks']),1)
    def test_shazam_failure_falls_back(self):
        with patch.dict('os.environ',ENV),patch('core.actor_run',return_value=[ROW]),patch('core.video_from_cdn',return_value=VIDEO),patch('core.extract_media',return_value=MEDIA),patch('core.shazam_scan',side_effect=RuntimeError),patch('core.gemini_analyze',side_effect=[EMPTY,match('Nude','Radiohead','texte')]):
            result=analyze(URL,'',None,lambda *_:None)
        self.assertEqual(len(result['tracks']),2)
        self.assertEqual(result['sources']['fingerprint'],'ShazamIO indisponible')
    def test_audio_windows(self):
        self.assertEqual(clip_windows(5),[0.])
        self.assertEqual(clip_windows(12),[0.])
        self.assertLessEqual(len(clip_windows(180)),8)
        self.assertEqual(clip_windows(60)[-1],48)
        b=io.BytesIO()
        with wave.open(b,'wb') as audio:
            audio.setnchannels(1);audio.setsampwidth(2);audio.setframerate(16000);audio.writeframes(b'\x00\x00'*16000*25)
        clips,gaps=audio_clips(b.getvalue())
        self.assertFalse(gaps)
        for _,chunk in clips:
            with wave.open(io.BytesIO(chunk),'rb') as audio:
                self.assertLessEqual(audio.getnframes()/audio.getframerate(),12)
    @unittest.skipUnless(shutil.which('ffmpeg'),'ffmpeg not installed locally')
    def test_real_media_extraction(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/'sample.mp4'
            subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-f','lavfi','-i','color=c=black:s=320x240:r=8','-f','lavfi','-i','sine=frequency=440:sample_rate=16000','-t','5','-c:v','mpeg4','-c:a','aac',str(path)],check=True,timeout=20)
            result=extract_media((path.read_bytes(),'video/mp4'))
        self.assertTrue(result['audio']);self.assertGreaterEqual(len(result['frames']),2)
        self.assertLessEqual(len(result['frames']),30)
        self.assertFalse(result['partial'])

if __name__=='__main__': unittest.main()

class ArtistCreditTests(unittest.TestCase):
    def test_collaboration_grounded_across_different_separators(self):
        raw=match("We Major","Kanye West feat. Nas & Really Doe","texte")
        raw["tracks"][0]["visible_text"]="We Major — Kanye West, Nas, Really Doe"
        tracks=grounded_tracks(raw,{},frames=True)
        self.assertEqual(tracks[0]["artist"],"Kanye West feat. Nas & Really Doe")

    def test_collaboration_separators_not_conflicting(self):
        a={"title":"We Major","artist":"Kanye West feat. Nas & Really Doe","sources":["texte"],"confidence":"probable","evidence":"We Major — Kanye West"}
        b={**a,"artist":"Kanye West, Nas, Really Doe","sources":["parole"]}
        merged=merge_visual_passes([a],[b])
        self.assertEqual(len(merged),1)
        self.assertEqual(set(merged[0]["sources"]),{"texte","parole"})
