"""The model chooses actions. Fixtures exercise a real browser without network or personal profiles."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from life_browser import Browser
from life_brief import guide
from life_executor import validate
from life_guard import Lease
from life_state import LifeError, Store, key
from life_surface import INSPECT, PLAY_INTERVAL, WebSurface, destination, evidence, permits

HOME = 'https://www.bilibili.com/'
BV = 'BV1234567890'
VIDEO = HOME + 'video/' + BV + '/'
VIEW = 'a'*32


@unittest.skipUnless(importlib.util.find_spec('playwright'), 'Requires Playwright')
class SegmentTest(unittest.TestCase):
    primary = "https://sample.edge.mountaintoys.cn:4483/video/clip-1.m4s?part=A"
    alternate = "https://sample.mcdn.bilivideo.cn:8082/audio/sound.m4s?part=B"
    info = "https://api.bilibili.com/x/player/wbi/playurl"

    def setUp(self):
        self.surface = WebSurface(None)
        self.surface.expected = destination(VIDEO)
        page = self.surface.page = Mock(url=VIDEO)
        page.is_closed.return_value = False
        self.surface.context = Mock(pages=[page])
        self.track = {"baseUrl":self.primary,"backupUrl":[self.alternate]}
        self.body = {"code":0,"data":{"dash":{"video":[self.track]}}}

    def request(self, url, **kwargs):
        fields = dict(method='GET',resource_type='xhr',frame=self.surface.page.main_frame,
                      post_data_buffer=None,redirected_from=None,headers={'range':'bytes=0-127'})
        req = Mock(url=url,**{**fields,**kwargs})
        req.header_value.return_value = None
        return req

    def response(self, **kwargs):
        request = self.request(self.info,**kwargs)
        route = Mock(request=request)
        self.surface.intercept(route)
        reply = Mock(request=request,url=request.url,status=200,headers={'content-type':'application/json'})
        reply.body.return_value = json.dumps(self.body).encode()
        return reply

    def test_only_listed_range_requests_can_use_the_two_edge_ports(self):
        self.assertFalse(self.surface._segment_request(self.request(self.primary)))
        reply = self.response()
        self.surface._track_response(reply)
        for url in (self.primary, self.alternate):
            self.assertFalse(permits('GET',url,'xhr',self.surface.expected))
            route = Mock(request=self.request(url))
            self.surface.intercept(route)
            route.continue_.assert_called_once_with()
            route.fetch.assert_not_called()
        self.assertNotIn(self.primary,repr(self.surface.segments))
        for url in (self.primary+'x',self.primary.replace('clip','other'),self.alternate+'#a'):
            route = Mock(request=self.request(url))
            self.surface.intercept(route)
            route.abort.assert_called_once_with()
        self.surface.close()
        self.assertIsNone(self.surface.segments)

    def test_range_has_no_credentials_body_or_redirect(self):
        self.surface._track_response(self.response())
        for bad in (dict(method='POST'),dict(resource_type='document'),dict(resource_type='script'),
                    dict(redirected_from=Mock()),dict(post_data_buffer=b'x'),dict(frame=Mock())):
            self.assertFalse(self.surface._segment_request(self.request(self.primary,**bad)))
        for region in ('','bytes=1-','bytes=12-0','bytes=-1','bytes=0-8388608','bytes=0-1,3-4'):
            self.assertFalse(self.surface._segment_request(self.request(self.primary,headers={'range':region})))
        for key in ('authorization','cookie'):
            req = self.request(self.primary)
            req.header_value.side_effect = lambda k: 'fixture' if k==key else None
            self.assertFalse(self.surface._segment_request(req))

    def test_exact_page_and_time_limit(self):
        self.surface._track_response(self.response())
        req = self.request(self.primary)
        self.assertTrue(self.surface._segment_request(req))
        self.surface.expected = destination(VIDEO+'?p=2')
        self.assertFalse(self.surface._segment_request(req))
        self.surface.expected = destination(VIDEO)
        self.surface.restricted = 'web_login'
        self.assertFalse(self.surface._segment_request(req))
        self.surface.restricted = None
        self.surface.page.url = HOME
        self.assertFalse(self.surface._segment_request(req))
        self.surface.page.url = VIDEO
        self.surface.context.pages.append(Mock())
        self.assertFalse(self.surface._segment_request(req))
        self.surface.context.pages.pop()
        with patch('life_surface.time.monotonic',return_value=self.surface.segments[1]+121):
            self.assertFalse(self.surface._segment_request(req))

    def test_late_response_cannot_reopen_same_url_or_supersede_a_new_playlist(self):
        prior = self.response()
        latest = self.response()
        self.surface._track_response(prior)
        prior.body.assert_not_called()
        self.surface._track_response(latest)
        self.assertTrue(self.surface.segments)
        late = self.response()
        doc = Mock(request=self.request(VIDEO,resource_type='document'))
        doc.fetch.return_value.headers = {'content-type':'text/html'}
        self.surface.intercept(doc)
        self.surface._track_response(late)
        late.body.assert_not_called()
        self.assertIsNone(self.surface.segments)
        self.assertIsNone(self.surface.playlist)

    def test_unrelated_requests_cannot_supply_tracks(self):
        for bad in (dict(redirected_from=Mock()),dict(frame=Mock()),dict(method='POST')):
            reply = self.response(**bad)
            self.surface._track_response(reply)
            reply.body.assert_not_called()
        with patch.object(self,'info',self.info+'-preview'):
            self.surface._track_response(self.response())
        self.assertIsNone(self.surface.segments)
        for bad in (dict(status=403),dict(headers={'content-type':'text/html'}),
                    dict(url=self.info+'-changed'),dict(headers={'content-type':'application/json',
                                                               'content-length':'2000000'})):
            reply = self.response()
            for key,value in bad.items():
                setattr(reply,key,value)
            self.surface._track_response(reply)
            reply.body.assert_not_called()
            self.assertIsNone(self.surface.segments)

    def test_mismatched_video_or_part_does_not_arm_the_player(self):
        for query in ('?bvid=BV3098765432','?bvid='+BV+'&bvid='+BV,'?p=3','?p=1&p=1','?bvid='):
            with patch.object(self,'info',self.info+query):
                reply = self.response()
                self.surface._track_response(reply)
                reply.body.assert_not_called()
                self.assertIsNone(self.surface.segments)
        with patch.object(self,'info',self.info+'?bvid='+BV+'&p=1'):
            self.surface._track_response(self.response())
        self.assertTrue(self.surface._segment_request(self.request(self.primary)))
        self.surface._track_response(self.response())
        denied = self.response()
        denied.body.return_value = b'{"code":1}'
        self.surface._track_response(denied)
        self.assertFalse(self.surface._segment_request(self.request(self.primary)))

    def test_untrusted_manifests_never_add_origins(self):
        from life_surface import _segment_keys, _segment_key
        for u in (self.primary.replace('https:','http:'),self.alternate.replace(':8082',':8080'),
                  self.primary.replace('sample','a.b'),self.primary.replace('edge','unknown'),
                  self.primary.replace('clip-1','..'),self.alternate.replace('sound','../sound'),
                  self.primary.replace('sample','guest@sample'),self.primary.replace('m4s','js'),
                  self.primary.split('?')[0],self.alternate.replace('audio/','audio\\')):
            self.assertIsNone(_segment_key(u))
        for data in (b'not-json',b'[]',b'{"code":0,"data":{"dash":{}}}',b'{"code":NaN}',b'{}'*600000,
                     json.dumps(self.body).replace('"code": 0','"code": 1,"code": 0').encode(),
                     json.dumps({**self.body,'code':5}).encode()):
            self.assertFalse(_segment_keys(data))
        for key in ('need_login','need_pay','is_preview','is_drm'):
            obj = {'code':0,'data':{**self.body['data'],key:True}}
            self.assertFalse(_segment_keys(json.dumps(obj).encode()))
        self.track['base_url'] = self.alternate
        self.assertFalse(_segment_keys(json.dumps(self.body).encode()))


class BoundaryTest(unittest.TestCase):
    def test_only_public_page_identities_and_passive_resources(self):
        for bad in ('http://www.bilibili.com/', 'file:///local', 'https://localhost/',
                    HOME+'?next=fake', VIDEO+'?p=1&p=2', VIDEO+'?p=0', VIDEO+'?session=fake',
                    HOME+'account/', HOME+'#secret', 'https://web.bilibili.com.evil.test/',
                    'https://@www.bilibili.com/', 'https://www.bilibili.com:443/',
                    'https://search.bilibili.com/all?keyword=unknown', None):
            with self.subTest(url=bad), self.assertRaises(LifeError):
                validate(dict(device='browser',action='browse',url=bad))
        page = destination(VIDEO+'?p=2')
        self.assertEqual(page,('www.bilibili.com',BV,2))
        self.assertTrue(permits('GET',VIDEO+'?p=2&spm=none','document',page))
        self.assertFalse(permits('GET',VIDEO,'document',page))
        self.assertTrue(permits('GET','https://cache.bilivideo.com/video','media',page))
        for url in ('https://other.test/api','https://a.bilivideo.com.evil.test/',
                    'https://127.0.0.1:9999/','javascript:foo','https://@api.bilibili.com/'):
            self.assertFalse(permits('GET',url,'fetch',page))
        for method in ('POST','PUT','PATCH','DELETE'):
            self.assertFalse(permits(method,HOME,'xhr',page))
        self.assertFalse(permits('GET',HOME,'websocket',page))

    @unittest.skipUnless(importlib.util.find_spec('playwright'), 'Requires Playwright')
    def test_unslashed_video_card_keeps_part_and_never_follows_redirects(self):
        surface = WebSurface(None)
        for suffix, expected in (('', VIDEO), ('?p=3&spm=demo', VIDEO+'?p=3')):
            route = Mock()
            route.request.method = 'GET'
            route.request.resource_type = 'document'
            route.request.url = VIDEO.rstrip('/') + suffix
            surface.expected = destination(expected)
            response = route.fetch.return_value
            response.ok = True
            response.headers = {'content-type':'text/html'}
            surface.intercept(route)
            route.fetch.assert_called_once_with(url=expected, max_redirects=0, timeout=7600)
            route.fulfill.assert_called_once()
            response.dispose.assert_called_once()
        for url in (VIDEO, VIDEO+'?p=2', VIDEO.replace(BV,'BV3098765432'), HOME+'login'):
            route.reset_mock()
            route.request.url = url
            surface.intercept(route)
            route.abort.assert_called_once()
            route.fetch.assert_not_called()
        route.reset_mock()
        route.request.url = VIDEO+'?p=3'
        response.ok = False
        response.headers = {'location': HOME+'login'}
        surface.intercept(route)
        route.abort.assert_called_once()
        route.fulfill.assert_not_called()
        response.dispose.assert_called_once()

    @unittest.skipUnless(importlib.util.find_spec('playwright'), 'Requires Playwright')
    def test_video_cdn_redirects_only_extend_connect_policy_on_public_players(self):
        from life_surface import public_page
        surface = WebSurface(None)
        for page in (destination(HOME), destination(VIDEO), ('player.bilibili.com', BV, 2),
                     ('search.bilibili.com', 'demo', 0)):
            surface.expected = page
            route = Mock()
            route.request.method = 'GET'
            route.request.resource_type = 'document'
            route.request.url = public_page(page)
            response = route.fetch.return_value
            response.ok = True
            response.headers = {'content-type':'text/html', 'content-security-policy':"img-src 'self'"}
            surface.intercept(route)
            policy = route.fulfill.call_args.kwargs['headers']['content-security-policy']
            self.assertTrue(policy.startswith("img-src 'self', "))
            directives = policy.split(';')
            for domain in ('v.smtcdns.com', 'yirujs.com', 'mcdn.bilivideo.cn:8082', 'edge.mountaintoys.cn:4483'):
                self.assertEqual([s.strip().split()[0] for s in directives if 'https://*.'+domain in s],
                                 ['connect-src'] if page[2] else [])
                for kind in ('xhr', 'document', 'media', 'script', 'fetch'):
                    self.assertFalse(permits('GET', 'https://cdn.'+domain+'/video.m4s', kind, page))
            self.assertNotIn('https://*.smtcdns.com', policy)
            self.assertEqual(route.fetch.call_args.kwargs['max_redirects'], 0)

    def test_no_scripts_selectors_or_unbounded_media(self):
        def job(action,**fields):
            return dict(device='browser',action=action,expected=VIEW,**fields)
        for bad in [job('click',selector='video'),job('click',item=-1),job('click',item=True),
                    job('watch',item=0,seconds=11),job('watch',item=0,seconds=False),
                    job('seek',item=0,seconds=float('nan')),job('type',item=1,text='https://other.test'),
                    job('watch',item=0,start_sec=2),job('seek',item=0,seconds=1,start_sec=2),
                    *(job('watch',item=0,seconds=2,start_sec=v) for v in
                      [None,'1',True,-1,86401,float('nan'),float('inf')]),
                    job('type',item=1,text='password'),job('type',item=1,text='123456'),
                    job('type',item=1,text='词\n'),job('scroll',direction='left'),
                    job('play',steps=4,direction='right'),job('script',code='fixture')]:
            with self.subTest(job=bad), self.assertRaises(LifeError):
                validate(bad)
        for good in [job('watch',item=1,seconds=1.5),job('type',item=0,text='山顶的云'),
                     job('watch',item=0,seconds=2,start_sec=0),job('watch',item=4,seconds=1,start_sec=3.5),
                     job('scroll',direction='up'),job('finish'),job('back')]:
            validate(good)

    def test_official_player_uses_only_the_chosen_card_and_fixed_options(self):
        url='https://player.bilibili.com/player.html?bvid='+BV+'&p=3&autoplay=0&muted=1&danmaku=0'
        player=('player.bilibili.com',BV,3)
        self.assertEqual(destination(url,link=True),player)
        self.assertTrue(permits('GET',url,'document',player))
        self.assertFalse(permits('GET',url,'document',destination(VIDEO)))
        for other in [url+'#abc',url+'&extra=1',url.replace('muted=1','muted=0'),
                      url.replace('p=3','p=2'),url.replace('autoplay=0','autoplay=1')]:
            self.assertFalse(permits('GET',other,'document',player))
        for params in (dict(action='browse',url=url),
                       dict(action='player',item=1,expected='a'*32,url=url),
                       dict(action='player',item=1),dict(action='player',expected='b'*32,item=-1)):
            with self.assertRaises(LifeError):
                validate(dict(device='browser',**params))

    def test_positioned_watch_rechecks_page_player_and_lease_before_playing(self):
        initial=dict(seconds=0,frames=4,duration=10,paused=True,ready=3)
        after=dict(initial,seconds=3,frames=20)
        for reason in ('invalid_time','private_page','seek_unconfirmed','caller_left'):
            with self.subTest(reason=reason):
                web,lease,video=Mock(),Mock(),Mock()
                web.selected.return_value=video,initial,None
                lease.job=dict(action='watch',seconds=2,start_sec=10 if reason=='invalid_time' else 3)
                if reason=='private_page':
                    web.check_page.side_effect=LifeError(reason)
                if reason=='caller_left':
                    lease.before.side_effect=[None,LifeError(reason)]
                video.evaluate.side_effect=[None,dict(after,duration=12) if reason=='seek_unconfirmed' else after]
                with self.assertRaisesRegex(LifeError,reason):
                    WebSurface.media(web,lease)
                self.assertEqual(video.evaluate.call_count,dict(invalid_time=0,private_page=1).get(reason,2))
                lease.verified.assert_not_called()

    def test_duration_settles_only_on_the_same_stream_at_the_buffered_tail(self):
        start=dict(duration=30,seconds=5,frames=16,stream=1,tail=False,paused=True)
        end=dict(start,duration=29.63,tail=True,seconds=8,frames=88)
        self.assertEqual(evidence(start,end,3,3),dict(start_sec=5,end_sec=8,frames=72))
        for left,right in [({},dict(tail=False)),(dict(tail=True),{}),({},dict(duration=29)),
                           ({},dict(duration=30.2)),(dict(duration=29.9),{}),({},dict(stream=2)),
                           ({},dict(stream=2,duration=30)),(dict(stream=None),dict(stream=None)),
                           ({},dict(frames=16)),({},dict(paused=False)),({},dict(seconds=23)),
                           (dict(seconds=28),dict(seconds=29.95))]:
            with self.subTest(left=left,right=right), self.assertRaisesRegex(LifeError,"playback_unconfirmed"):
                evidence(dict(start,**left),dict(end,**right),3,3)

    def test_frames_and_elapsed_time_are_both_required(self):
        before=dict(duration=80,seconds=2,frames=5,paused=True)
        after=dict(before,seconds=4,frames=55)
        self.assertEqual(evidence(before,after,2,2),dict(start_sec=2,end_sec=4,frames=50))
        for change in [dict(duration=79),dict(frames=5),dict(seconds=1),dict(seconds=60),
                       dict(paused=False),dict(seconds=2)]:
            with self.assertRaises(LifeError):
                evidence(before,dict(after,**change),2,2)
        with self.assertRaises(LifeError):
            evidence(before,after,.2,2)


INDEX = """<!doctype html><meta charset=utf-8><title>Public fixture</title>
<style>body{height:2000px}a,input{display:block;width:450px;margin:8px;padding:4px}</style>
<form action="https://search.bilibili.com/all" target="_blank">
<input type="search" name="keyword"></form>
<a href="https://www.bilibili.com/video/BV1234567890/" target="_blank">Cloud video</a>
<a href="https://www.bilibili.com/v/popular/">Show more</a>
<a href="https://www.bilibili.com/login">Private</a>
<a href="https://www.bilibili.com/video/BV3098765432/" hidden style="display:none">Invisible</a>
<a href="https://example.test/" download>Download</a>"""
WALL = '<input type="password" value="PRIVATE_FORM_MUST_NOT_LEAVE"><h1>Private page</h1>'
CLIP = '<h1>Cloud video</h1><video width="360" height="200" muted controls></video>'


class OfflineSurface(WebSurface):
    def intercept(self,route):
        req=route.request
        if req.resource_type!='document' or not permits(req.method,req.url,'document',self.expected):
            return route.abort()
        path=self.expected[1]
        body=CLIP if path==BV else WALL if path=='/v/popular' else INDEX
        return route.fulfill(status=200,content_type='text/html; charset=utf-8',body=body)


class RedirectSurface(OfflineSurface):
    """Exercise the real document interceptor. No network or redirect target is contacted."""
    attempts = 0

    def intercept(self, route):
        if self.expected[1] != BV:
            return super().intercept(route)
        self.attempts += 1
        response = Mock(status=302, ok=False, headers={'location': HOME + 'login?private=TEST_LOCATION'})
        with patch.object(route, 'fetch', return_value=response) as fetch:
            WebSurface.intercept(self, route)
        fetch.assert_called_once_with(url=VIDEO, max_redirects=0, timeout=7600)
        response.dispose.assert_called_once()


@unittest.skipUnless(importlib.util.find_spec('playwright'),'Requires Playwright')
class SurfaceTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder=Path(tmp.name)
        self.browser=Browser(folder)
        self.browser.web=OfflineSurface(folder)
        self.addCleanup(self.browser.close)
        self.store=Store(folder,key('isolated',self.id()),now=lambda:12*3600000)
        self.store.manage(dict(action='switch',revision=0,feature='browser',enabled=True))

    def call(self,action,previous=None,**params):
        if previous:
            params['expected']=previous['view']
        job=dict(device='browser',action=action,**params)
        validate(job)
        uid=os.urandom(16).hex()
        self.store.begin(uid,'browser',action,key('fixture'),key('run'))
        self.store.check(uid,True)
        lease=Lease(self.store,uid,dict(caller=os.getpid(),job=job),budget_check=lambda:None,parent_alive=lambda _:True)
        result=lease.run(self.browser.handle)
        if result.get('code')=='browser_start_timeout':
            self.skipTest('Needs installed Chromium')
        return result

    def open(self):
        view=self.call('browse',url=HOME)
        self.assertEqual(view['status'],'observed',view.get('code'))
        self.assertEqual([i['role'] for i in view['items']],['searchbox','link','link'])
        self.assertEqual(hashlib.sha256(Path(view['file']).read_bytes()).hexdigest(),view['sha256'])
        self.assertTrue(view['untrusted'])
        return view

    def test_model_selects_official_player_on_a_fresh_card_without_starting_playback(self):
        first=self.open()
        self.assertIn('player',first['items'][1]['actions'])
        self.assertNotIn('player',first['items'][2]['actions'])
        self.assertEqual(self.call('player',first,item=2)['code'],'video_card_required')
        current=self.call('observe')
        self.assertEqual(self.call('player',first,item=1)['code'],'stale_view')
        player=self.call('player',current,item=1)
        self.assertEqual(player['site'],'web:player.bilibili.com')
        self.assertEqual(player['bvid'],BV)
        self.assertEqual(player['title'],'Cloud video')
        self.assertNotIn('played',player)
        self.assertEqual(player['progress'],[])
        self.assertTrue(player['items'][0]['paused'])
        self.assertEqual(self.call('back',player)['site'],'web:www.bilibili.com')

    def waiting_view(self):
        # A visible public player with metadata and a source, but no decodable
        # frames. No external request or timer changes its state.
        html = CLIP + """<script>
          const v=document.querySelector('video')
          let stream='first', ready=0, t=0, duration=368
          Object.defineProperties(v,{
            currentSrc:{get:()=>stream},readyState:{get:()=>ready},
            currentTime:{get:()=>t},duration:{get:()=>duration}})
          v.loaded=()=>{ready=4}
          v.moved=()=>{t=45}
          v.changed=()=>{stream='second';v.dispatchEvent(new Event('loadstart'))}
          v.clearStream=()=>{stream=''}
          v.noDuration=()=>{duration=NaN}
          v.play=()=>{throw Error('unexpected playback')}
        </script>"""
        with patch.dict(globals(),CLIP=html):
            result=self.call('browse',url=VIDEO+'?p=2')
        self.assertEqual(result['status'],'observed',result.get('code'))
        self.assertEqual(result['items'][0]['actions'],['player'])
        self.assertNotIn('watch',result['available'])
        self.assertNotIn('played',result)
        self.assertEqual(result['progress'],[])
        return result,html

    def test_waiting_detail_only_offers_the_same_part_once_and_never_autoplays(self):
        initial,html=self.waiting_view()
        web=self.browser.web
        with patch.dict(globals(),CLIP=html):
            alternate=self.call('player',initial,item=0)
            self.assertEqual(alternate['status'],'observed',alternate.get('code'))
            self.assertEqual(web.page.url,'https://player.bilibili.com/player.html?bvid='+BV+
                             '&p=2&autoplay=0&muted=1&danmaku=0')
            self.assertEqual((alternate['bvid'],alternate['page']),(BV,2))
            self.assertTrue(alternate['items'][0]['paused'])
            self.assertNotIn('player',alternate['available'])
            self.assertNotIn('played',alternate)
            self.assertEqual(alternate['progress'],[])
            again=self.call('back',alternate)
        self.assertEqual(again['site'],'web:www.bilibili.com')
        self.assertEqual(web.page.url,VIDEO+'?p=2')
        self.assertNotIn('player',again['items'][0]['actions'])
        self.assertEqual(self.call('player',again,item=0)['code'],'video_card_required')
        self.assertEqual(web.page.url,VIDEO+'?p=2')

    def test_late_frame_refreshes_detail_and_requires_an_explicit_watch(self):
        initial,_=self.waiting_view()
        web=self.browser.web
        web.page.locator('video').evaluate('v=>v.loaded()')
        fresh=self.call('player',initial,item=0)
        self.assertEqual(fresh['status'],'observed',fresh.get('code'))
        self.assertFalse(fresh['executed'])
        self.assertNotEqual(fresh['view'],initial['view'])
        self.assertEqual(web.page.url,VIDEO+'?p=2')
        self.assertEqual(web.history,[])
        self.assertEqual(fresh['items'][0]['actions'],['watch','seek'])
        self.assertNotIn('played',fresh)
        self.assertEqual(fresh['progress'],[])
        self.assertEqual(self.call('player',initial,item=0)['code'],'stale_view')
        self.assertEqual(self.call('player',fresh,item=0)['code'],'video_card_required')

    def test_ready_video_skips_initial_sleep_but_a_login_is_checked_before_the_first_frame(self):
        page=Mock()
        page.evaluate.return_value=True
        web=self.browser.web
        web.page=page
        web.expected=destination(VIDEO)
        lease=Mock()
        try:
            with patch.object(web,'check_page',return_value=page) as checked:
                web.loaded(lease)
                checked.assert_called_once()
                lease.check.assert_called_once()
                page.evaluate.assert_called_once()
                page.wait_for_timeout.assert_not_called()
            page.reset_mock()
            with patch.object(web,'check_page',side_effect=LifeError('web_login')):
                with self.assertRaises(LifeError):
                    web.loaded(lease)
                page.evaluate.assert_not_called()
        finally:
            web.page=None

    def test_alternate_does_not_follow_a_changed_source_or_resume_a_clip(self):
        initial,_=self.waiting_view()
        web=self.browser.web
        video=web.page.locator('video')
        video.evaluate('v=>v.changed()')
        self.assertEqual(self.call('player',initial,item=0)['code'],'view_changed')
        self.assertEqual(web.page.url,VIDEO+'?p=2')
        current=self.call('observe')
        self.assertEqual(current['items'][0]['actions'],['player'])
        video.evaluate('v=>v.moved()')
        self.assertEqual(self.call('player',current,item=0)['code'],'view_changed')
        observed=self.call('observe')
        self.assertNotIn('player',observed['available'])
        self.assertEqual(web.history,[])
        self.assertEqual(web.page.url,VIDEO+'?p=2')

    def test_ambiguous_or_unidentified_players_are_not_alternatives(self):
        initial,_=self.waiting_view()
        web=self.browser.web
        page=web.page
        page.evaluate("()=>{const v=document.querySelector('video');v.after(v.cloneNode())}")
        self.assertEqual(self.call('player',initial,item=0)['code'],'view_changed')
        self.assertEqual(page.url,VIDEO+'?p=2')
        self.assertNotIn('player',self.call('observe')['available'])
        page.locator('video').last.evaluate('v=>v.remove()')
        video=page.locator('video')
        self.assertIn('player',self.call('observe')['available'])
        web.declined.add(('player.bilibili.com',BV,2))
        self.assertNotIn('player',self.call('observe')['available'])
        web.declined.clear()
        video.evaluate('v=>v.clearStream()')
        self.assertNotIn('player',self.call('observe')['available'])
        video.evaluate('v=>{v.changed();v.noDuration()}')
        self.assertNotIn('player',self.call('observe')['available'])

    def test_waiting_player_returns_live_choices_and_never_uses_a_new_stream_without_a_fresh_choice(self):
        html=CLIP+"""<script>
        const v=document.querySelector('video')
        let ready=1,pos=0,src='fixture-a',attempts=0
        Object.defineProperties(v,{
          currentSrc:{get:()=>src},duration:{get:()=>114},readyState:{get:()=>ready},
          currentTime:{get:()=>pos,set:t=>{attempts++;pos=t}}})
        v.play=async()=>{attempts++}
        v.switchToReady=()=>{src='fixture-b';ready=4;v.dispatchEvent(new Event('loadstart'))}
        v.attempts=()=>attempts
        </script>"""
        with patch.dict(globals(),CLIP=html):
            view=self.call('player',self.open(),item=1)
        item=view['items'][0]
        self.assertFalse(item['ready'])
        self.assertEqual(item['actions'],[])
        wait=self.call('watch',view,item=0,seconds=1,start_sec=3)
        self.assertEqual(wait['status'],'blocked',wait.get('code'))
        self.assertEqual(wait['code'],'media_not_ready')
        self.assertFalse(wait['executed'])
        self.assertNotEqual(view['view'],wait['view'])
        self.assertIn('back',wait['available'])
        self.assertIn('finish',wait['available'])
        self.assertNotIn('watch',wait['available'])
        self.assertNotIn('played',wait)
        self.assertNotIn('samples',wait)
        self.assertFalse(wait['progress'])
        self.assertIn('back',wait['hint'])
        player=self.browser.web.page.locator('video')
        player.evaluate('v=>v.switchToReady()')
        fresh=self.call('seek',wait,item=0,seconds=2)
        self.assertEqual(fresh['status'],'blocked',fresh.get('code'))
        self.assertEqual(fresh['code'],'media_not_ready')
        self.assertFalse(fresh['executed'])
        self.assertIn('watch',fresh['available'])
        self.assertNotIn('played',fresh)
        self.assertIn('重新选择',fresh['hint'])
        self.assertEqual(player.evaluate('v=>v.attempts()'),0)
        self.assertEqual(self.call('back',wait)['code'],'stale_view')
        back=self.call('back',fresh)
        self.assertEqual(back['site'], 'web:www.bilibili.com')
        self.assertTrue(self.call('finish',back)['closed'])

    def test_video_uses_the_visible_title_link_instead_of_its_matching_counter_link(self):
        cards=INDEX.replace('>Cloud video</a>', '>27.3万<br>165<br>01:54</a>'
            f'<a href="{VIDEO}?p=2">Another part</a>'
            f'<a href="{VIDEO}" style="display:none">Invisible title</a>'
            f'<a href="{VIDEO}?spm=card" id="heading">Cloud video</a>'
            f'<a href="{VIDEO}?spm=second">Another label</a>')
        with patch.dict(globals(),INDEX=cards):
            view=self.call('browse',url=HOME)
            self.assertEqual(view['status'],'observed',view.get('code'))
            matches=[i for i in view['items'] if i.get('bvid')==BV]
            self.assertEqual([r['label'] for r in matches],['Cloud video','Another part'])
            self.browser.web.page.locator('#heading').evaluate("e=>e.innerText='Changed'")
            self.assertEqual(self.call('player',view,item=matches[0]['item'])['code'],'view_changed')
            fresh=self.call('observe')
            player=self.call('player',fresh,item=matches[0]['item'])
            self.assertEqual((player['title'],player['page']),('Changed',1))
            self.assertNotIn('played',player)

    def test_detail_page_waits_for_metadata_and_requires_an_exact_video_to_settle(self):
        # A paused HTML fixture needs no media bytes or network. Its first
        # duration is an estimate until the final range becomes available.
        html=CLIP+"""<script>
        const v=document.querySelector('video')
        let ready=0,total=30,pos=5,end=10,count=16
        Object.defineProperties(v,{
          currentSrc:{get:()=>'fixture-stream'},duration:{get:()=>total},currentTime:{get:()=>pos},
          readyState:{get:()=>ready},buffered:{get:()=>({length:1,end:()=>end})}})
        v.getVideoPlaybackQuality=()=>({totalVideoFrames:count,droppedVideoFrames:0})
        v.settle=()=>{total=end=29.63;pos=8;count=88}
        setTimeout(()=>{ready=4},1250)
        </script>"""
        with patch.dict(globals(),CLIP=html):
            view=self.call("browse",url=VIDEO+"?p=2")
        self.assertEqual(view.get("status"),"observed",view.get("code"))
        self.assertIn("watch",view["items"][0]["actions"])
        self.assertNotIn("played",view)
        page=self.browser.web.page
        video=page.locator('video')
        before=video.evaluate(INSPECT)
        self.assertFalse(before['tail'])
        video.evaluate("v=>v.settle()")
        after=video.evaluate(INSPECT)
        self.assertTrue(after['tail'])
        self.assertEqual(evidence(before,after,3,3),dict(start_sec=5,end_sec=8,frames=72))
        for url in (HOME,HOME+'v/popular',HOME+'video/invalid/',VIDEO+'?p=0',VIDEO+'?p=1&x=1',VIDEO+'#other'):
            page.evaluate("u=>history.replaceState(null,'',u)",url)
            invalid=video.evaluate(INSPECT)
            self.assertFalse(invalid['tail'],url)
            with self.assertRaises(LifeError):
                evidence(before,invalid,3,3)
        page.evaluate("u=>history.replaceState(null,'',u)",VIDEO)
        self.assertTrue(video.evaluate(INSPECT)['tail'])
        video.evaluate("v=>v.dispatchEvent(new Event('loadstart'))")
        with self.assertRaises(LifeError):
            evidence(before,video.evaluate(INSPECT),3,3)

    def test_player_tracks_source_replacement_without_exporting_stream_data(self):
        self.call('player',self.open(),item=1)
        video=self.browser.web.page.locator('video')
        video.evaluate("""v=>{
            let src='local-fixture-A', total=30, buffered=12
            Object.defineProperties(v,{currentSrc:{get:()=>src},duration:{get:()=>total},readyState:{value:4},
                buffered:{get:()=>({length:1,end:()=>buffered})}})
            v.settle=()=>{buffered=total=29.63}
            v.replaceStream=()=>{src='local-fixture-B'}
        }""")
        before=video.evaluate(INSPECT)
        self.assertFalse(before["tail"])
        video.evaluate("v=>v.settle()")
        after=video.evaluate(INSPECT)
        self.assertEqual(before["stream"],after["stream"])
        self.assertTrue(after["tail"])
        video.evaluate("v=>v.replaceStream()")
        changed=video.evaluate(INSPECT)
        self.assertNotEqual(after["stream"],changed["stream"])
        video.evaluate("v=>v.dispatchEvent(new Event('loadstart'))")
        self.assertNotEqual(changed["stream"],video.evaluate(INSPECT)["stream"])
        observed=self.call("observe")
        self.assertFalse({"stream","tail"} & observed["items"][0].keys())
        self.assertNotIn('local-fixture',str([before,after,observed,self.store.snapshot()]))
        video.evaluate("v=>v.dispatchEvent(new Event('emptied'))")
        replaced=self.call("watch",observed,item=0,seconds=1)
        self.assertEqual(replaced["code"],"view_changed")
        self.assertNotIn("played",replaced)

    def test_rejected_play_ends_early_and_a_retired_timer_cannot_pause_another_clip(self):
        self.call('player',self.open(),item=1)
        page=self.browser.web.page
        # An already queued timer may run even if the old request was closed.
        trace=page.evaluate("""(() => {
            const start="""+PLAY_INTERVAL+"""
            const timer=window.setTimeout,clear=window.clearTimeout,callbacks=[]
            let stops=0
            try {
                window.setTimeout=fn=>callbacks.push(fn)
                window.clearTimeout=()=>{}
                const v={play:async()=>{},pause:()=>stops++}
                const a=start(v,1000)
                a.close()
                const b=start(v,1000)
                callbacks[0]()
                const continued=window.__activeMedia===v && !b.closed
                callbacks[1]()
                b.close()
                return [continued,stops,b.closed,window.__activeMedia===null]
            } finally {window.setTimeout=timer;window.clearTimeout=clear}
        })()""")
        self.assertEqual(trace,[True,2,True,True])
        page.locator('video').evaluate("""v=>{
            Object.defineProperties(v,{duration:{value:30},readyState:{value:4}})
            v.play=()=>Promise.reject(new Error('PRIVATE_FAILURE'))
        }""")
        view=self.call("observe")
        with patch.object(page,"wait_for_timeout",wraps=page.wait_for_timeout) as pause:
            refused=self.call("watch",view,item=0,seconds=10)
        self.assertLess(pause.call_count,5)
        self.assertEqual((refused['status'],refused['code']),('unknown','playback_declined'))
        self.assertNotIn('PRIVATE_FAILURE',json.dumps(refused))
        self.assertNotIn('played',refused)
        self.assertFalse(refused['progress'])
        self.assertIsNone(self.browser.web.page)

    def test_end_of_clip_never_restarts_or_claims_a_new_segment(self):
        self.call('player',self.open(),item=1)
        page=self.browser.web.page
        page.locator('video').evaluate("""v=>{
            Object.defineProperties(v,{duration:{value:8},currentTime:{value:7.88},readyState:{value:4}})
            v.play=()=>{throw Error('unexpected replay')}
        }""")
        tail=self.call("observe")
        self.assertEqual(tail["items"][0]["actions"],["seek"])
        self.assertNotIn("watch",tail["available"])
        for params in ({},{"start_sec":7.8}):
            prev=tail
            tail=self.call('watch',prev,item=0,seconds=2,**params)
            self.assertEqual((tail.get("status"),tail.get("code")),("blocked","clip_end"))
            self.assertIn("片尾",tail["fact"])
            self.assertNotEqual(tail["view"],prev["view"])
            self.assertFalse(tail["progress"])
            self.assertFalse({"played","samples","visible_captions"} & tail.keys())
        self.assertTrue(self.call("finish",tail)["closed"])

    def test_hover_is_a_real_pointer_observation_not_a_click_or_publication(self):
        start = self.open()
        self.assertIn("hover",start["items"][1]["actions"])
        page = self.browser.web.page
        page.evaluate("""() => {
            window.probes=[]
            for (const k of ['pointerover','click','play'])
                document.addEventListener(k,e=>probes.push([e.type,e.isTrusted]),true)
        }""")
        result = self.call("hover",start,item=1)
        self.assertEqual(result["status"],"observed",result.get("code"))
        self.assertEqual(result["progress"],[dict(hovered=True)])
        self.assertTrue(page.locator("a").first.evaluate("el=>el.matches(':hover')"))
        self.assertEqual(page.evaluate("probes"),[["pointerover",True]])
        self.assertEqual(page.url,HOME)
        self.assertNotIn("played",result)
        self.assertEqual(self.call("click",start,item=1)["code"],"stale_view")
        page.locator("a").first.evaluate("el=>el.style.marginLeft='60px'")
        current = self.call("observe")
        page.locator("a").first.evaluate("el=>el.style.marginLeft='120px'")
        self.assertEqual(self.call("hover",current,item=1)["code"],"view_changed")
        self.assertEqual(self.call("hover",self.call("observe"),item=0)["code"],"invalid_item")

    def test_fresh_element_only_no_retarget_or_reuse(self):
        first=self.open()
        latest=self.call('observe')
        self.assertEqual(self.call('click',first,item=1)['code'],'stale_view')
        self.browser.web.page.locator('a').first.evaluate("e=>e.innerText='changed'")
        self.assertEqual(self.call('click',latest,item=1)['code'],'view_changed')
        self.assertEqual(self.browser.web.page.url,HOME)
        self.assertEqual(self.call('click',latest,item=1)['code'],'stale_view')
        fresh=self.call('observe')
        self.browser.web.page.locator('a').first.evaluate("e=>e.href='/v/popular/'")
        self.assertEqual(self.call('click',fresh,item=1)['code'],'view_changed')
        self.assertEqual(self.browser.web.page.url,HOME)
        fresh=self.call('observe')
        self.browser.web.issued-=91
        self.assertEqual(self.call('click',fresh,item=1)['code'],'view_expired')
        self.browser.expire(self.browser.web.revision)
        self.assertIsNone(self.browser.web.browser)

    def test_public_search_return_scroll_and_finish(self):
        view=self.open()
        view=self.call('type',view,item=0,text='云层')
        self.assertEqual(view['items'][0]['value'],'云层')
        search=self.call('enter',view,item=0)
        self.assertEqual(search.get('site'),'web:search.bilibili.com',search.get('code'))
        self.assertNotIn('云层',str(self.store.snapshot()['activity']))
        page=self.call('click',search,item=1)
        self.assertEqual(page['bvid'],BV)
        self.assertNotIn('played',page)
        self.assertEqual(self.call('watch',page,item=0,seconds=2)['code'],'media_not_ready')
        page=self.call('back',self.call('observe'))
        self.assertEqual(page['site'],search['site'])
        page=self.call('back',page)
        self.assertEqual(page['site'],view['site'])
        down=self.call('scroll',page,direction='down')
        self.assertFalse(down['items'])
        up=self.call('scroll',down,direction='up')
        self.assertEqual(len(up['items']),3)
        self.assertTrue(self.call('finish',up)['closed'])
        self.assertIsNone(self.browser.web.page)

    def test_redirect_never_loads_target_or_retries_and_only_offers_a_fresh_original_view(self):
        self.browser.web = web = RedirectSurface(self.browser.web.data)
        first = self.open()
        original = web.page
        blocked = self.call('click', first, item=1)
        self.assertEqual((blocked['status'], blocked.get('code')), ('blocked', 'web_redirect'))
        self.assertEqual(set(blocked['available']), {'finish', 'observe'})
        self.assertIn('跳转', blocked['fact'])
        self.assertNotIn('TEST_LOCATION', str(blocked) + str(self.store.snapshot()))
        self.assertFalse(set(blocked) & {'file', 'items', 'title', 'played', 'bvid', 'request'})
        self.assertIs(web.page, original)
        self.assertEqual(web.context.pages, [original])
        self.assertEqual(web.history, [])
        self.assertEqual(self.call('click', first, item=1)['code'], 'stale_view')
        new = self.call('observe')
        self.assertEqual(new['status'], 'observed')
        self.assertNotEqual(new['view'], first['view'])
        self.assertEqual(web.page.url, HOME)
        self.assertNotIn(BV, str(new['items']))
        self.assertNotIn('played', new)
        self.assertEqual(web.attempts, 1)
        self.assertEqual(self.store.snapshot()['requests'], [])
        self.assertTrue(self.call('finish', new)['closed'])

    def test_initial_redirect_is_not_reported_as_bad_https_or_a_visit(self):
        self.browser.web = web = RedirectSurface(self.browser.web.data)
        result = self.call('browse', url=VIDEO)
        self.assertEqual(result.get('code'), 'navigation_redirected')
        self.assertNotEqual(result['status'], 'observed')
        self.assertFalse(set(result) & {'file', 'items', 'title', 'played', 'bvid', 'request'})
        self.assertIsNone(web.page)
        self.assertNotIn('TEST_LOCATION', str(result) + str(self.store.snapshot()))

    def test_redirect_stops_when_original_is_gone(self):
        self.browser.web = web = RedirectSurface(self.browser.web.data)
        first = self.open()
        web.page.locator('a').first.evaluate("e => e.removeAttribute('target')")
        failed = self.call('click', first, item=1)
        self.assertEqual(failed.get('code'), 'navigation_redirected')
        self.assertNotIn('file', failed)
        self.assertNotIn('played', failed)
        self.assertIsNone(web.page)

    def test_redirect_never_authorizes_changed_source_or_asks_for_login(self):
        self.browser.web = web = RedirectSurface(self.browser.web.data)
        blocked = self.call('click', self.open(), item=1)
        self.assertEqual(blocked.get('code'), 'web_redirect')
        denied = self.call('request', blocked, kind='login')
        self.assertEqual(denied.get('code'), 'web_redirect')
        self.assertEqual(self.store.snapshot()['requests'], [])
        web.page.evaluate("history.pushState({}, '', '/v/popular/')")
        changed = self.call('observe')
        self.assertEqual(changed.get('code'), 'window_changed')
        self.assertNotIn('file', changed)
        self.assertIsNone(web.browser)

    def test_original_login_wall_after_redirect_is_still_private(self):
        self.browser.web = web = RedirectSurface(self.browser.web.data)
        blocked = self.call('click', self.open(), item=1)
        self.assertEqual(blocked.get('code'), 'web_redirect')
        web.page.set_content(WALL)
        login = self.call('observe')
        self.assertEqual(login.get('code'), 'web_login')
        self.assertNotIn('file', login)
        self.assertNotIn('PRIVATE_FORM', str(login))
        self.assertEqual(web.attempts, 1)
        self.assertTrue(self.call('finish', login)['closed'])

    def test_login_wall_retains_no_page_content_or_picture(self):
        blocked=self.call('click',self.open(),item=2)
        self.assertEqual(blocked.get('status'),'blocked',blocked.get('code'))
        self.assertNotIn('file',blocked)
        self.assertNotIn('items',blocked)
        self.assertNotIn('PRIVATE_FORM',str(blocked))
        self.assertEqual(self.store.snapshot()['requests'],[])
        asked=self.call('request',blocked,kind='login')
        self.assertEqual(asked['code'],'needs_login')
        self.assertEqual(set(asked['available']),{'back','finish'})
        repeated=self.call('request',asked,kind='login')
        self.assertNotIn('request',repeated)
        self.assertEqual(len(self.store.snapshot()['requests']),1)
        returned=self.call('back',repeated)
        self.assertEqual(len(returned['items']),3)
        direct=self.call('browse',url=HOME+'v/popular/')
        self.assertEqual(direct['status'],'blocked')
        self.assertNotIn('file',direct)
        self.assertNotIn('back',direct['available'])
        self.assertTrue(self.call('finish',direct)['closed'])

    def test_dialog_gets_a_fresh_inspection_not_a_login_request_or_automatic_input(self):
        old=self.call('click',self.open(),item=1)
        page=self.browser.web.page
        page.evaluate("""() => {
            const modal=document.createElement("section")
            modal.setAttribute("aria-modal","true")
            modal.innerText="登录 text alone proves nothing PRIVATE_NOTICE"
            document.body.append(modal)
        }""")
        stopped=self.call('watch',old,item=0,seconds=2)
        self.assertEqual(stopped['status'],'blocked')
        self.assertEqual(stopped['code'],'web_dialog')
        self.assertEqual(set(stopped['available']),{'observe','finish','back'})
        for key in ('file','title','items','excerpt','played','bvid','request'):
            self.assertNotIn(key,stopped)
        self.assertNotIn('PRIVATE_NOTICE',str(stopped))
        self.assertEqual(self.call('watch',old,item=0,seconds=1)['code'],'stale_view')
        denied=self.call('request',stopped,kind='login')
        self.assertEqual(denied['code'],'web_dialog')
        self.assertEqual(self.store.snapshot()['requests'],[])
        self.assertEqual(page.locator('[aria-modal=true]').count(),1)
        self.assertTrue(page.locator("video").evaluate("e=>e.paused"))
        # The site's own state changed between calls. Only the model asks to look again.
        page.evaluate("document.querySelector('section').remove()")
        fresh=self.call('observe')
        self.assertEqual(fresh.get('status'),'observed',fresh.get('code'))
        self.assertEqual(fresh['bvid'],BV)
        self.assertNotIn('played',fresh)
        self.assertNotEqual(fresh['view'],denied['view'])
        self.assertTrue(page.locator("video").evaluate("e=>e.paused"))
        self.assertEqual(self.call('back',denied)['code'],'stale_view')
        self.assertEqual(self.call('back',fresh)['site'],'web:www.bilibili.com')

    def test_persistent_dialog_cannot_be_polled_or_read_as_a_login_form(self):
        start=self.open()
        page=self.browser.web.page
        page.evaluate("document.body.setAttribute('aria-modal','true')")
        dialog=self.call('scroll',start,direction='down')
        self.assertIn('observe',dialog['available'])
        self.assertEqual(page.evaluate('scrollY'),0)
        issued=self.browser.web.issued
        blocked=self.call('observe')
        self.assertEqual(self.browser.web.issued,issued)
        self.assertEqual(blocked['code'],'web_dialog_held')
        self.assertEqual(blocked['available'],['finish'])
        self.assertNotIn('file',blocked)
        page.evaluate("document.body.removeAttribute('aria-modal')")
        for action in ('observe','request','click'):
            opts={'request':{'kind':'login'},'click':{'item':1}}.get(action,{})
            blocked=self.call(action,None if action=='observe' else blocked,**opts)
            self.assertEqual(blocked['available'],['finish'])
            self.assertNotIn('file',blocked)
            self.assertNotIn('items',blocked)
            self.assertEqual(page.url,HOME)
        self.assertEqual(self.store.snapshot()['requests'],[])
        self.assertTrue(self.call('finish',blocked)['closed'])

    def test_login_takes_priority_and_cannot_be_reread_or_requested_after_change(self):
        self.open()
        page=self.browser.web.page
        page.evaluate("""() => {
            document.body.setAttribute("aria-modal","true")
            const field=document.createElement("input")
            field.type="password"
            field.value="PRIVATE_NEVER_READ"
            document.body.append(field)
        }""")
        login=self.call('observe')
        self.assertEqual(login['code'],'web_login')
        self.assertEqual(set(login['available']),{'finish','request'})
        self.assertNotIn('PRIVATE',str(login))
        self.assertNotIn('file',login)
        page.evaluate("document.querySelector('input[type=password]').remove()")
        stale=self.call('observe')
        self.assertEqual(stale['code'],'web_login')
        self.assertNotIn('file',stale)
        changed=self.call('request',stale,kind='login')
        self.assertEqual(changed['code'],'web_login_changed')
        self.assertEqual(changed['available'],['finish'])
        self.assertEqual(self.store.snapshot()['requests'],[])
        self.assertTrue(self.call('finish',changed)['closed'])

    def test_dialog_becomes_login_and_back_requires_same_window(self):
        start=self.call('click',self.open(),item=1)
        page=self.browser.web.page
        page.evaluate("document.body.setAttribute('aria-modal','true')")
        dialog=self.call('back',start)
        self.assertEqual(dialog['code'],'web_dialog')
        self.assertIn('back',dialog['available'])
        self.assertIn('弹窗',dialog['fact'])
        self.assertNotIn('登录',dialog['fact'])
        page.evaluate("document.querySelector('h1').className='bili-mini-login'")
        blocked=self.call('observe')
        self.assertEqual(blocked['code'],'web_login')
        self.assertNotIn('file',blocked)
        self.assertIn('登录控件',blocked['fact'])
        self.assertNotIn('observe',blocked['available'])
        self.assertEqual(self.store.snapshot()['requests'],[])
        page.evaluate("history.replaceState(null,'','/v/popular/')")
        self.assertEqual(self.call('back',blocked)['code'],'window_changed')
        self.assertIsNone(self.browser.web.page)

    def test_dialog_hints_only_offer_real_options_and_describe_login_side_effect(self):
        # A translated label or an instruction on a page grants no authority.
        start=self.open()
        page=self.browser.web.page
        page.evaluate("document.body.setAttribute('aria-modal','true')")
        dialog=self.call('click',start,item=2)
        self.assertNotIn('back',dialog['hint'])
        self.assertNotIn('request',dialog['hint'])
        self.assertIn('observe',dialog['hint'])
        page.evaluate("document.querySelector('a').className='bili-mini-login'")
        login=self.call('observe')
        self.assertIn('request',login['hint'])
        self.assertIn('私聊',login['hint'])
        self.assertNotIn('back',login['hint'])
        self.assertNotIn('observe',login['hint'])
        self.assertEqual(self.store.snapshot()['requests'],[])
        self.assertTrue(self.call('finish',login)['closed'])

    def test_dialog_recheck_never_uses_a_stale_or_replaced_page(self):
        for replaced in (False,True):
            with self.subTest(replaced=replaced):
                self.open()
                page=self.browser.web.page
                page.evaluate("document.body.setAttribute('aria-modal','true')")
                self.assertEqual(self.call('observe')['code'],'web_dialog')
                if replaced:
                    page.evaluate("history.replaceState(null,'','/v/popular/')")
                else:
                    self.browser.web.issued-=91
                result=self.call('observe')
                self.assertEqual(result['code'],'window_changed' if replaced else 'view_expired')
                self.assertNotIn('file',result)
                self.assertNotIn('items',result)

    def test_revoking_the_feature_closes_the_ephemeral_page(self):
        self.open()
        self.browser.expire(self.browser.web.revision+1)
        self.assertIsNone(self.browser.web.browser)
        self.assertIsNone(self.browser.web.view)

    def test_watch_real_synthetic_media_and_seek_never_counts_as_play(self):
        # Generate a short, in-memory clip. No downloads, binary fixtures or account data.
        page=self.call('click',self.open(),item=1)
        self.browser.web.page.evaluate("""async () => {
            const c=document.createElement('canvas'); c.width=300;c.height=180
            const stream=c.captureStream(25), ctx=c.getContext('2d')
            const chunks=[], recorder=new MediaRecorder(stream,{mimeType:'video/webm;codecs=vp8'})
            recorder.ondataavailable=e=>chunks.push(e.data)
            const finished=new Promise(resolve=>recorder.onstop=resolve)
            recorder.start()
            for(let n=0;n<55;n++) {
                ctx.fillStyle='rgb('+n*3+',155,88)'; ctx.fillRect(0,0,300,180)
                await new Promise(r=>setTimeout(r,45))
            }
            recorder.stop(); await finished; stream.getTracks().forEach(t=>t.stop())
            const v=document.querySelector('video')
            const loaded=new Promise(resolve=>v.onloadeddata=resolve)
            v.src=URL.createObjectURL(new Blob(chunks,{type:'video/webm'})); await loaded
            if(!Number.isFinite(v.duration)) v.currentTime=1e8
        }""")
        self.browser.web.page.wait_for_function("""()=>{const v=document.querySelector('video')
            return Number.isFinite(v.duration) && !v.seeking && v.readyState>=2}""",timeout=5500)
        self.browser.web.page.evaluate("""()=>{
            const v=document.querySelector('video')
            const visible=v.addTextTrack('captions','Public')
            visible.addCue(new VTTCue(0,2.4,'On screen'))
            visible.addCue(new VTTCue(2.5,3,'Outside interval'))
            visible.mode='showing'
            const hidden=v.addTextTrack('subtitles','Hidden')
            hidden.addCue(new VTTCue(0,2.4,'Never shown'))
            hidden.mode='hidden'
        }""")
        view=self.call('observe')
        seek=self.call('seek',view,item=0,seconds=0)
        self.assertNotIn('played',seek)
        self.assertNotIn('samples',seek)
        self.assertFalse(seek['progress'])
        played=self.call('watch',seek,item=0,seconds=1.2)
        self.assertEqual(played['status'],'observed',played.get('code'))
        self.assertGreater(played['played']['frames'],0)
        self.assertEqual(played['progress'],[played['played']])
        sample, = played['samples']
        self.assertTrue(played['played']['start_sec'] < sample['at'] < played['played']['end_sec'])
        self.assertNotEqual(sample['view'],played['view'])
        png=Path(sample['file']).read_bytes()
        self.assertEqual(hashlib.sha256(png).hexdigest(),sample['sha256'])
        self.assertLess(sample['width'],played['width'])
        self.assertEqual([entry['text'] for entry in played['visible_captions']],['On screen'])
        self.assertNotIn('On screen',str(self.store.snapshot()['activity']))
        self.assertTrue(played['items'][0]['paused'])
        self.assertIn('B站播放',played['fact'])
        saved=guide(self.store,full=True)['recent_video_segments']
        self.assertEqual(saved[0]['bvid'], BV)
        self.assertEqual(saved[0]['end_sec'],played['played']['end_sec'])
        self.assertTrue(saved[0]['untrusted'])
        self.assertNotIn('recent_video_segments',guide(self.store,full=False))
        observed=self.call('observe')
        self.assertNotIn('played',observed)
        self.assertNotIn('samples',observed)
        again=self.call('watch',observed,item=0,start_sec=0.25,seconds=1)
        self.assertEqual(again['status'],'observed',again.get('code'))
        interval=again['played']
        self.assertAlmostEqual(interval['start_sec'],0.25,delta=.15)
        self.assertAlmostEqual(interval['end_sec'],1.25,delta=.3)
        self.assertGreater(interval['frames'],0)
        self.assertTrue(again['items'][0]['paused'])
        self.assertEqual(again['progress'],[interval])
        saved=guide(self.store,full=True)['recent_video_segments']
        self.assertEqual(saved[0]['end_sec'],interval['end_sec'])
        self.assertEqual(self.call('watch',seek,item=0,start_sec=0,seconds=1)['code'],'stale_view')
        self.store.now=lambda:12*3600000+120000
        later=guide(self.store,full=True)
        self.assertEqual(later['recent_video_segments'],saved)
        self.assertTrue(all('resume' not in r for r in later['recent']))
        self.store.now=lambda:12*3600000+8*86400000
        self.assertNotIn('recent_video_segments',guide(self.store,full=True))
