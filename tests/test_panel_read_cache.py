"""Bounded metadata cache and source access regressions; synthetic files only."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sys
import threading
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from panel_read_cache import ReadCache
import panel_activity as activity
import test_panel_activity as fixture


class ReadCacheTests(unittest.TestCase):
    def test_revalidation_requires_previous_revision_and_ignores_mutations(self):
        cache = ReadCache()
        with self.assertRaises(ValueError):
            cache.get('a', lambda _: ReadCache.UNCHANGED, revision=1)
        cache.get('a', lambda _: {'valid': True}, revision=2)

        def verify(previous):
            previous['valid'] = False
            return ReadCache.UNCHANGED

        self.assertTrue(cache.get('a', verify, revision=3)['valid'])
        self.assertTrue(cache.get('a', lambda _: self.fail(), revision=3)['valid'])

    def test_single_flight_results_are_isolated_and_expire(self):
        stamp = [1]; cache = ReadCache(clock=lambda:stamp[0]); entered=threading.Event(); release=threading.Event(); calls=[]
        def build():
            calls.append(1);entered.set();self.assertTrue(release.wait(3));return {'rows':[{'n':1}]}
        with ThreadPoolExecutor(max_workers=3) as pool:
            one=pool.submit(cache.get,'fixture',build);self.assertTrue(entered.wait(3))
            two=pool.submit(cache.get,'fixture',build);release.set();a,b=one.result(),two.result()
        a['rows'][0]['n']=99;self.assertEqual(b['rows'][0]['n'],1);self.assertEqual(len(calls),1)
        stamp[0]+=6;cache.get('fixture',build);self.assertEqual(len(calls),2)

    def test_errors_and_oversized_values_never_leave_cached_success(self):
        cache=ReadCache(max_bytes=20)
        with self.assertRaises(ValueError):cache.get('fixture',lambda:(_ for _ in ()).throw(ValueError('fixture')))
        self.assertEqual(cache.get('fixture',lambda:{'ok':True}),{'ok':True})
        calls=[]
        def large():calls.append(1);return {'large':'x'*100}
        cache.get('large',large);cache.get('large',large);self.assertEqual(len(calls),2)

    def test_keys_and_entry_count_bound_eviction(self):
        cache=ReadCache(entries=1);calls=[]
        for key in ['one','two','one']:cache.get(key,lambda:calls.append(key) or {'key':key})
        self.assertEqual(calls,['one','two','one'])

    def test_waiter_timeout_does_not_cancel_or_duplicate_the_current_builder(self):
        cache=ReadCache(max_wait=0);entered=threading.Event();release=threading.Event();calls=[]
        def build():calls.append(1);entered.set();self.assertTrue(release.wait(3));return {'ok':True}
        with ThreadPoolExecutor(max_workers=1) as pool:
            first=pool.submit(cache.get,'fixture',build);self.assertTrue(entered.wait(3))
            try:
                with self.assertRaises(TimeoutError):cache.get('fixture',build)
            finally:release.set()
            self.assertEqual(first.result(),{'ok':True})
        self.assertEqual(len(calls),1);self.assertEqual(cache.get('fixture',build),{'ok':True})


class NativeProjectionCacheTests(unittest.TestCase):
    def setUp(self):
        self.base=fixture.PanelActivityTests();self.base.setUp();self.addCleanup(self.base.doCleanups)
        self.base.call('bili_video_info',{'bvid':fixture.BV,'title':'Public fixture'},args={'bvid':fixture.BV})
        self.base.write();self.cache=mock.patch.object(activity,'_TOOL_CACHE',ReadCache());self.cache.start();self.addCleanup(self.cache.stop)

    def read(self,cutoff=0,**kwargs):
        return activity._native(self.base.path,'fixture-session',str(self.base.work),'Fixture','primary',cutoff,fixture.NOW,**kwargs)

    def test_shared_projection_reuses_scan_across_windows_and_revalidates_append(self):
        with mock.patch.object(activity,'_native_events',wraps=activity._native_events) as scan:
            first=self.read();second=self.read(cutoff=fixture.NOW-500)
            self.assertEqual(len(first),1);self.assertEqual(second,[]);self.assertEqual(scan.call_count,1)
            first[0]['video']['title']='changed caller'
            self.assertEqual(self.read()[0]['video']['title'],'Public fixture')
            with self.base.path.open('ab') as stream:stream.write(b'broken\n')
            with self.assertRaises(activity.ActivityUnavailable):self.read()
            self.assertEqual(scan.call_count,2)

    def test_tail_updates_open_calls_origin_and_rewrites_without_chat_bytes(self):
        b = self.base
        b.event('turn/start', {'turn': 2})
        b.event('user/message', {'source': {'kind': 'plugin:dsh-lanya-observation'}, 'content': fixture.SECRET})
        b.call('qq_decide', {'accepted': True}, args={'verdict': 'idle'}, turn=2)
        result = b.rows.pop()
        b.write()
        pending = self.read()
        self.assertEqual(pending[-1]['status'], 'pending')
        for cached in activity._TOOL_CACHE._values.values():
            self.assertNotIn(fixture.SECRET.encode(), cached[1])
            self.assertNotIn(b'call-4', cached[1])
        b.rows.append(result)
        b.event('turn/end', {'turn': 2})
        b.write()
        with mock.patch.object(activity, '_json', wraps=activity._json) as parse:
            records = self.read()
            # Only two new event rows (arguments/result bodies are separate JSON).
            self.assertEqual(sum(isinstance(row.args[0], bytes) and b'"seq":' in row.args[0]
                                 for row in parse.call_args_list), 2)
        self.assertEqual((records[-1]['trigger_origin'], records[-1]['status']), ('observation', 'accepted'))
        self.assertEqual(pending[-1]['status'], 'pending')
        rewritten = json.loads(json.dumps(result['data']))
        rewritten['message']['content'] = []
        seq = result['seq']
        b.event('tool/result', rewritten, surfaceOp={'op': 'replace', 'startSeq': seq, 'endSeq': seq},
                sourceEventSeqs=[seq])
        b.write()
        self.assertEqual(self.read(), records)
        b.event('tool/result', rewritten, surfaceOp={'op': 'replace', 'startSeq': seq, 'endSeq': seq},
                sourceEventSeqs=[seq])
        b.write()
        with self.assertRaises(activity.ActivityUnavailable):
            self.read()

    def test_rewritten_prefix_truncation_and_aggregate_limits_force_revalidation(self):
        b = self.base
        self.read()
        b.call('qq_decide', {'accepted': True})
        b.write()
        with mock.patch.object(activity, 'MAX_ROWS', len(b.rows) - 1):
            with self.assertRaisesRegex(activity.ActivityUnavailable, 'source_limit'):
                self.read()
        self.assertEqual(len(self.read()), 2)
        old = b.path.read_bytes()
        b.path.write_bytes(old.replace(b'Public fixture', b'Updated fixture'))
        self.assertEqual(self.read()[0]['video']['title'], 'Updated fixture')
        b.path.write_bytes(old.replace(b'"seq": 0', b'"seq": 7, "seq": 0'))
        with self.assertRaisesRegex(activity.ActivityUnavailable, 'malformed_source'):
            self.read()
        b.rows.clear()
        b.write()
        self.assertEqual(self.read(), [])
        b.header['id'] = 'someone-else'
        b.write()
        with self.assertRaisesRegex(activity.ActivityUnavailable, 'owner_mismatch'):
            self.read()

    def test_verified_compressed_prefix_is_not_inflated_again(self):
        try:
            import zstandard
        except ImportError:
            self.skipTest("requires zstandard")
        b = self.base
        initial = b.path.read_bytes()
        b.call('qq_decide', {'accepted': True})
        tail = b.write()[len(initial):]
        b.path = b.path.with_suffix('.zstd')
        frame = zstandard.ZstdCompressor(write_checksum=True).compress
        b.path.write_bytes(frame(initial))
        self.assertEqual(len(self.read()), 1)
        # Split even inside a JSON line, not just between records.
        extra = frame(tail[:15]) + frame(tail[15:])
        with b.path.open('ab') as out:
            out.write(extra)
        sizes = []
        decode = activity._frame_chunks

        def measured(stream):
            sizes.append(stream.seek(0, 2))
            stream.seek(0)
            yield from decode(stream)

        with mock.patch.object(activity, '_frame_chunks', measured):
            self.assertEqual(len(self.read()), 2)
        self.assertEqual(sizes, [len(extra)])
        # Growing size alone is not sufficient evidence of an append.
        b.path.write_bytes(frame(initial.replace(b'Public fixture', b'Switched fixture')) + extra + frame(b''))
        self.assertEqual(self.read()[0]['video']['title'], 'Switched fixture')

    def test_incomplete_compressed_tail_cannot_seed_an_append(self):
        try:
            import zstandard
        except ImportError:
            self.skipTest("requires zstandard")
        b = self.base
        initial = b.path.read_bytes()
        b.call('qq_decide', {'accepted': True})
        tail = b.write()[len(initial):]
        pack = zstandard.ZstdCompressor(write_checksum=True).compress
        path = b.path = b.path.with_suffix('.zstd')
        first, second = pack(initial), pack(tail)
        path.write_bytes(first[:-1])
        with self.assertRaisesRegex(activity.ActivityUnavailable, 'malformed_source'):
            self.read()
        self.assertFalse(activity._TOOL_CACHE._values)
        path.write_bytes(first)
        self.assertEqual(len(self.read()), 1)
        path.write_bytes(first + second[:-1])
        with self.assertRaisesRegex(activity.ActivityUnavailable, 'malformed_source'):
            self.read()
        path.write_bytes(first + second)
        self.assertEqual(len(self.read()), 2)

    def test_crlf_and_aggregate_bytes_are_counted_across_appends(self):
        b = self.base
        initial = b.path.read_bytes()
        b.call('qq_decide', {'accepted': True})
        tail = b.write()[len(initial):].replace(b'\n', b'\r\n')
        initial = initial.replace(b'\n', b'\r\n')
        b.path.write_bytes(initial)
        self.assertEqual(len(self.read()), 1)
        with b.path.open('ab') as out:
            out.write(tail)
        with mock.patch.object(activity, 'MAX_EXPANDED', len(initial) + len(tail) - 1):
            with self.assertRaisesRegex(activity.ActivityUnavailable, 'source_limit'):
                self.read()
        with mock.patch.object(activity, 'MAX_EXPANDED', len(initial) + len(tail)):
            self.assertEqual(len(self.read()), 2)

    def test_new_preset_after_verified_prefix_does_not_return_old_activity(self):
        b = self.base
        self.assertEqual(len(self.read()), 1)
        b.event('agent-preset/selected', {'agentPreset': 'different'})
        b.write()
        with self.assertRaisesRegex(activity.ActivityUnavailable, 'owner_mismatch'):
            self.read()

    def test_compressed_append_and_repacked_prefix_match_full_projection(self):
        try:
            import zstandard
        except ImportError:
            self.skipTest('requires zstandard')
        b = self.base
        raw = b.path.read_bytes()
        b.call('qq_decide', {'accepted': False})
        full = b.write()
        expected = self.read()
        compress = zstandard.ZstdCompressor().compress
        b.path = b.path.with_suffix('.zstd')
        b.path.write_bytes(compress(raw))
        self.assertEqual(len(self.read()), 1)
        with b.path.open('ab') as stream:
            stream.write(compress(full[len(raw):]))
        self.assertEqual(self.read(), expected)
        b.path.write_bytes(compress(full.replace(b'Public fixture', b'Repacked fixture')))
        self.assertEqual(self.read()[0]['video']['title'], 'Repacked fixture')
        with b.path.open('ab') as stream:
            stream.write(compress(b'{"seq":4'))
        with self.assertRaises(activity.ActivityUnavailable):
            self.read()

    def test_expiry_checks_source_bytes_and_reuses_only_a_verified_copy(self):
        first = self.read()
        activity._TOOL_CACHE.ttl = -1
        with mock.patch.object(activity, '_native_lines', side_effect=AssertionError('duplicate parse')), \
                mock.patch.object(activity, '_read_native', wraps=activity._read_native) as reads:
            copy = self.read()
            self.assertEqual(first, copy)
            copy[0]['video']['title'] = 'not shared'
            self.assertEqual(self.read(), first)
            self.assertEqual(reads.call_count, 2)
            self.assertTrue(all(not c.kwargs.get('snapshot') for c in reads.call_args_list))
        path = self.base.path
        before = path.stat()
        path.write_bytes(path.read_bytes().replace(b'Public fixture', b'Edited fixture'))
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.assertEqual(path.stat().st_size, before.st_size)
        self.assertEqual(self.read()[0]['video']['title'], 'Edited fixture')

    def test_unchanged_compressed_source_skips_decompression_and_detects_replacement(self):
        try:
            import zstandard
        except ImportError:
            self.skipTest('requires zstandard')
        raw = self.base.path.read_bytes()
        self.base.path = path = self.base.path.with_suffix('.zstd')
        path.write_bytes(zstandard.ZstdCompressor().compress(raw))
        first = self.read()
        activity._TOOL_CACHE.ttl = -1
        with mock.patch.object(activity, '_native_lines', side_effect=AssertionError('duplicate inflate')):
            self.assertEqual(self.read(), first)
        path.write_bytes(b'x' * path.stat().st_size)
        with self.assertRaises(activity.ActivityUnavailable):
            self.read()

    def test_source_changes_during_verification_never_refresh_previous_entry(self):
        self.read()
        activity._TOOL_CACHE.ttl = -1
        old = list(activity._TOOL_CACHE._values.values())[0]
        original = activity._read_native

        def change(*args, **kwargs):
            original(*args, **kwargs)
            with self.base.path.open('ab') as stream:
                stream.write(b'broken\n')

        with mock.patch.object(activity, '_read_native', change):
            with self.assertRaises(activity.ActivityUnavailable):
                self.read()
        self.assertIs(list(activity._TOOL_CACHE._values.values())[0], old)
        with self.assertRaises(activity.ActivityUnavailable):
            self.read()

    def test_changed_owner_and_lost_read_access_do_not_reuse_cache(self):
        self.read()
        with self.assertRaises(activity.ActivityUnavailable):
            activity._native(self.base.path,'foreign-session',str(self.base.work),'Fixture','primary',0,fixture.NOW)
        original=Path.open
        def deny(path,*args,**kwargs):
            if path==self.base.path:raise PermissionError('synthetic revoked access')
            return original(path,*args,**kwargs)
        with mock.patch.object(Path,'open',deny):
            with self.assertRaises(PermissionError):self.read()


if __name__=='__main__':unittest.main()
