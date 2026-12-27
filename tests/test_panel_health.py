"""Nested availability acceptance; no real local server or private payload."""
import copy
import io
import json
from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import panel_health as health


class PanelHealthTests(unittest.TestCase):
    def test_control_script_requires_javascript_mime_body_and_nosniff(self):
        name='/qq-backend.js'
        good={'Content-Type':'text/javascript; charset=utf-8','X-Content-Type-Options':'nosniff'}
        marker=health.ASSETS[name][1]
        for mime in ('text/javascript', 'application/javascript', 'TEXT/JAVASCRIPT; charset=UTF-8'):
            self.assertEqual(health._asset_state(name,{**good,'Content-Type':mime},marker),'healthy')
        for headers,content in [({**good,'Content-Type':'text/plain'},marker),
                                ({'Content-Type':'text/javascript'},marker),
                                (good,b''),(good,b'<html>not the script</html>')]:
            self.assertEqual(health._asset_state(name,headers,content),'unavailable')

    def test_static_error_fails_full_report_without_echoing_data(self):
        opener=mock.MagicMock()
        response=opener.open.return_value.__enter__.return_value
        response.status=200
        response.headers={'Content-Type':'text/plain','X-Content-Type-Options':'nosniff'}
        response.read.return_value=b'PRIVATE TEXT function loadQQBackendPage('
        with mock.patch.object(health.urllib.request,'build_opener',return_value=opener), \
                mock.patch.object(health,'ROUTES',()):
            report=health.check('http://127.0.0.1:19388')
            self.assertFalse(report['ok'])
            self.assertEqual(report['checks'],[])
            self.assertEqual({r['route'] for r in report['assets']},set(health.ASSETS))
            self.assertNotIn('PRIVATE',json.dumps(report))
            self.assertEqual(opener.open.call_count,len(health.ASSETS))
            for call in opener.open.call_args_list:
                self.assertIn(call.args[0],['http://127.0.0.1:19388'+r for r in health.ASSETS])
            with self.assertRaises(ValueError):
                health.check('http://127.0.0.1:19388',routes=['/unlisted.js'])

    def test_feature_routes_do_not_trust_http_success_alone(self):
        self.assertEqual(len(health.ROUTES),len(set(health.ROUTES)))
        for route in ('/autonomy', '/voice-status', '/android/status', '/memory/owners',
                      '/memory/search?limit=1', '/memory/graph', '/memory/corpus'):
            self.assertIn(route, health.ROUTES)
            with self.subTest(route=route), self.assertRaises(ValueError):
                health.validate(route, dict(ok=True, view='management'))
        result = dict(ok=True, view='management', stats=dict(db=4), dbAfterMerge=3, mergeable=1)
        self.assertEqual(health.validate('/memory/corpus', result), 'healthy')
        with self.assertRaises(ValueError):
            health.validate('/memory/corpus', dict(result, mergeable=2))
        self.assertEqual(health.validate('/autonomy', dict(ok=True, autonomy=dict(
            mode='unified', status='scheduled', scheduler_verified=True, consumer_verified=False))), 'degraded')

    def test_private_panel_readers_validate_device_setup_and_sample_count(self):
        devices = dict(browser=True, android=True, desktop=False)
        data = dict(schema='dsh-leisure/v1',revision=1,settings=dict(devices,paused=False),
                    installed=devices,permissions=[],requests=[],activity=[],workers={})
        timing = dict(ok=True, since_ms=1, until_ms=86400001, channels={}, partial=False)
        for route, payload in [('/leisure',dict(ok=True,leisure=data)),('/reply-times',timing)]:
            self.assertIn(route,health.ROUTES)
            with self.assertRaises(ValueError):
                health.validate(route,dict(ok=True))
            self.assertEqual(health.validate(route,payload),'healthy')
        data['installed']['android']=False
        self.assertEqual(health.validate('/leisure',dict(ok=True,leisure=data)),'degraded')
        sample=dict(samples=2,p50_ms=500,p95_ms=None)
        timing['channels']['friend']=dict(long_open=1,accepted=sample)
        self.assertEqual(health.validate('/reply-times',timing),'degraded')
        sample['p95_ms']=900
        with self.assertRaises(ValueError):
            health.validate('/reply-times',timing)

    def test_screenshot_freshness_and_voice_engine_are_separate_from_delivery(self):
        frame = dict(ok=True, status='observed', shot_id='frame', age_seconds=1, max_age=10, width=9, height=16)
        self.assertEqual(health.validate('/android/status', frame), 'healthy')
        with self.assertRaises(ValueError):
            health.validate('/android/status', dict(frame, age_seconds=11))
        with self.assertRaises(ValueError):
            health.validate('/android/status', dict(ok=False, status='offline', code='offline'))
        self.assertEqual(health.validate('/android/status',
                         dict(ok=False, status='error', code='stale_view')), 'degraded')
        voice = dict(schema='dsh-voice-status/v1', read_only=True, executor=dict(installed=True),
                     engine=dict(observation_state='fresh', process_count=1), daemon_required=False)
        self.assertEqual(health.validate('/voice-status', dict(ok=True, voice=voice)), 'healthy')
        voice['engine']['process_count'] = 0
        self.assertEqual(health.validate('/voice-status', dict(ok=True, voice=voice)), 'degraded')

    def budget(self):
        base=dict(schema='unified-budget/v2',availability='available',currency='CNY',numeric_scale=1,
                  basis='owner_confirmed_numeric_cny_estimate')
        daily=dict(base,schema='daily-spending/v2',timezone='Asia/Shanghai',today='2026-11-04',
                   coverage=dict(owner_verified=True,owner_verified_scopes=2,
                                 scope='current_mapped_main_agent_native_turns',reasons=[]),
                   days=[dict(date='2026-11-04',status='partial',total=0.9,known_total_cny=0.9)])
        return dict(ok=True,budget=dict(base,daily_spending=daily))

    def test_top_level_success_cannot_mask_unavailable_daily_statistics(self):
        value=self.budget();self.assertEqual(health.validate('/budget',value),'healthy')
        value['budget']['daily_spending']['availability']='unavailable'
        with self.assertRaises(ValueError):health.validate('/budget',value)
        self.assertEqual(health.validate('/budget/summary',value),'healthy')

    def test_state_accepts_the_producers_timezone_aware_iso_timestamp(self):
        value=dict(at='2026-11-04T11:27:43.8352322+08:00',components=[],plugins=[],memory={})
        self.assertEqual(health.validate('/state',value),'healthy')
        for stamp in ['2026-11-04T11:27:43.8+08:00', '2026-11-04T03:27:43.835232200Z']:
            self.assertEqual(health.validate('/state',dict(value,at=stamp)),'healthy')
        for stamp in [None,'invalid','2026-11-04T11:27:43']:
            with self.assertRaises(ValueError):health.validate('/state',dict(value,at=stamp))

    def test_unknown_amounts_are_degraded_and_unit_conversion_is_refused(self):
        value=self.budget();value['budget']['daily_spending']['days'][0]['total']=None
        self.assertEqual(health.validate('/budget',value),'degraded')
        for patch in [dict(currency='USD'),dict(numeric_scale=7.2),dict(numeric_scale=True),dict(basis='invoice')]:
            wrong=copy.deepcopy(value);wrong['budget']['daily_spending'].update(patch)
            with self.assertRaises(ValueError):health.validate('/budget',wrong)

    def test_verified_empty_browsing_is_valid_but_unavailable_owner_is_not(self):
        value=dict(ok=True,bili=dict(mainAgent=dict(status='ok',recent_videos=[],replies=[],coverage=dict(owner_verified_scopes=2))))
        self.assertEqual(health.validate('/bili',value),'healthy')
        value['bili']['mainAgent']['status']='unavailable'
        with self.assertRaises(ValueError):health.validate('/bili',value)

    def test_empty_diary_and_degraded_facts_are_not_false_failures(self):
        self.assertEqual(health.validate('/memory/diary',dict(ok=True,diary=dict(status='empty'))),'healthy')
        self.assertEqual(health.validate('/activity/journal',dict(status='ok',days=[],freshness=dict(status='degraded'))),'degraded')
        with self.assertRaises(ValueError):health.validate('/memory',dict(ok=True,memory=dict(entries=[],availability=dict(status='error'))))

    def test_backend_and_profile_contracts_do_not_accept_only_a_top_level_success(self):
        for route in ['/qq/backend', '/qq/backend/status', '/qq/backend/health', '/qq/profile', '/qq/friends', '/qq/groups']:
            with self.subTest(route=route), self.assertRaises(ValueError): health.validate(route, {'ok': True})
        status={'ok':True,'backend':{'provider':'snowluma','verified':False,'status':'unconfirmed'}}
        self.assertEqual(health.validate('/qq/backend/status',status),'degraded')
        status['backend'].update(verified=True,status='online')
        self.assertEqual(health.validate('/qq/backend/status',status),'healthy')
        profile={'ok':True,'profile':{'user_id':303,'nickname':'fixture'}}
        self.assertEqual(health.validate('/qq/profile',profile),'healthy')

    def test_origins_reject_external_redirect_targets_credentials_and_paths(self):
        for origin in ['http://127.0.0.1:19388','http://localhost:19389','http://[::1]:19388']:
            self.assertEqual(health.local_origin(origin),origin)
        for origin in ['https://localhost:19388','http://example.invalid:80','http://127.0.0.1:19388/api',
                       'http://user:password@localhost:19388','http://127.0.0.1:19388?token=fixture']:
            with self.assertRaises(ValueError):health.local_origin(origin)

    def test_diagnostics_never_echo_private_bodies_or_exception_text(self):
        opener=mock.Mock();opener.open.side_effect=ValueError('PRIVATE ACCOUNT SECRET')
        with mock.patch.object(health.urllib.request,'build_opener',return_value=opener):
            result=health.check('http://127.0.0.1:19388',routes=['/bili'])
        self.assertFalse(result['ok']);self.assertEqual(result['checks'][0]['state'],'unavailable')
        self.assertNotIn('PRIVATE',json.dumps(result));self.assertEqual(opener.open.call_count,1)

    def test_missing_asset_closes_error_body_without_following_redirects(self):
        origin='http://127.0.0.1:19388'
        route='/qq-backend.js'
        body=io.BytesIO(b'PRIVATE BODY')
        error=health.urllib.error.HTTPError(origin+route,302,'PRIVATE NOTE',{},body)
        opener=mock.Mock()
        opener.open.side_effect=error
        with mock.patch.object(health.urllib.request,'build_opener',return_value=opener):
            result=health.check(origin,routes=[route])
        self.assertTrue(body.closed)
        self.assertFalse(result['ok'])
        self.assertNotIn('PRIVATE',json.dumps(result))
        self.assertIsNone(health._NoRedirect().redirect_request(None,None,302,'',{},'https://example.invalid/'))


if __name__=='__main__':unittest.main()
