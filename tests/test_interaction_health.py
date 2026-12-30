import importlib.util
import hashlib
import json
from pathlib import Path
import unittest

REPO=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('interaction_health',REPO/'scripts/interaction_health.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)


class InteractionHealthTests(unittest.TestCase):
    def test_online_history_recovery_counts_the_tail_without_inventing_live_latency(self):
        def row(key, phase, at, **more):
            return dict(schema='qq-interaction/v1', scope='a'*16, input=key*24, phase=phase, at=at, **more)
        rows = [
            row('1', 'friend_history_check', 8000, checked=3, failed=1, roster_ok=True, private='discard-me'),
            row('2', 'friend_history_staged', 6100, reason='online_gap', operator=False, batch_input='3'*24),
            row('3', 'friend_history_staged', 6100, reason='online_gap', operator=False),
            row('3', 'queued', 6200), row('3', 'reply_review_deferred', 6400, reason='model_error_backoff'),
            row('3', 'decision', 7100, verdict='reply'),
            row('3', 'delivery', 7300, status='sent'),
            row('3', 'received', 7500, reason='private_direct', operator=False), row('3', 'not_admitted', 7501),
            row('4', 'received', 7300, reason='private_direct', operator=False),
            row('4', 'preparation_failed', 7400), row('4', 'not_admitted', 7500),
            row('5', 'friend_history_check', 8500, checked=6, failed=1, roster_ok=True),
        ]
        result = module.summarize(b'\n'.join(json.dumps(r).encode() for r in rows), 9000)
        self.assertEqual(result['invalid_records'], 1)
        self.assertEqual(result['input_count'], 3)
        lane = result['channels']['friend']
        self.assertEqual(lane['check'], dict(at=8000, checked=3, failed=1, roster_ok=True))
        self.assertEqual(lane['counts'], dict(coalesced=1, transport_accepted=1, preparation_failed=1))
        self.assertEqual(lane['recovered'], 2)
        self.assertEqual(lane['error_deferrals'], 1)
        self.assertEqual(lane['accepted']['samples'], 0)
        self.assertIsNone(lane['latest'])
        self.assertNotIn('discard-me', json.dumps(result))

    def test_recent_direct_input_is_distinct_from_old_success_and_ordinary_group_traffic(self):
        def row(key, phase, at, **more):
            return dict(schema='qq-interaction/v1', scope='a'*16, input=key*24, phase=phase, at=at, **more)
        rows = [
            row('1', 'friend_history_check', 8100, checked=0, failed=0, roster_ok=True, friends_enabled=False,
                owner_check='empty', group_check='read', private='discard-me'),
            row('2', 'received', 5000, reason='group', direct_at=True, device='idle'),
            row('2', 'admitted', 5100, direct_at=True), row('2', 'delivery', 6100, status='sent'),
            row('3', 'received', 6500, reason='group', direct_at=True), row('3', 'not_admitted', 6501),
            row('4', 'received', 6900, reason='group', direct_at=False), row('4', 'group_listening', 6901),
            row('5', 'friend_history_staged', 7000, reason='online_gap', operator=True),
            row('5', 'delivery', 8000, status='sent'),
        ]
        def report():
            return module.summarize(b'\n'.join(json.dumps(r).encode() for r in rows), 9000)['channels']
        channels = report()
        self.assertEqual(set(channels), {'owner', 'direct_at'})
        group = channels['direct_at']
        self.assertEqual(group['probe'], dict(at=8100, result='read'))
        self.assertEqual(group['latest']['received_at'], 5000)
        self.assertEqual(group['last_input'], dict(at=6500, status='not_admitted', recovered=False))
        self.assertEqual(group['last_listened_at'], 6900)
        self.assertNotIn('group_listening', group['counts'])
        self.assertEqual(channels['owner']['probe']['result'], 'empty')
        self.assertEqual(channels['owner']['recovered'], 1)
        self.assertEqual(channels['owner']['accepted']['samples'], 0)
        self.assertEqual(channels['owner']['last_input'], dict(at=7000, status='transport_accepted', recovered=True))
        rows.extend([row('6', 'group_history_staged', 8101, reason='online_gap', direct_at=True, batch_input='7'*24),
                     row('7', 'group_history_staged', 8101, reason='online_gap', direct_at=True),
                     row('7', 'decision', 8150, verdict='idle'),
                     row('8', 'friend_history_check', 8200, checked=4, failed=0, roster_ok=True, owner_check='discard-me')])
        channels = report()
        self.assertNotIn('discard-me', json.dumps(channels))
        self.assertNotIn('probe', channels['owner'])
        self.assertEqual(channels['direct_at']['recovered'], 2)
        self.assertEqual(channels['direct_at']['counts']['coalesced'], 1)
        self.assertEqual(channels['direct_at']['last_input'], dict(at=8101, status='decided_quiet', recovered=True))
        self.assertEqual(channels['direct_at']['accepted']['samples'], 1)

    def test_online_history_links_reply_to_the_missing_batch_not_old_handoffs(self):
        scope = 'private:101'
        digest = lambda s: hashlib.sha256(s.encode()).hexdigest()
        key = lambda n: digest(scope + '\0' + str(n))[:24]
        def event(n, phase, at, **extra):
            return dict(schema='qq-interaction/v1', phase=phase, scope=digest(scope)[:16],
                        input=key(n), at=at, **extra)
        log = [event(2, 'reply_handoff', 1000, prior_input=key(1)),
               event(3, 'reply_handoff', 2000, prior_input=key(1)),
               event(4, 'friend_history_staged', 6300, reason='online_gap', batch_input=key(5)),
               event(5, 'friend_history_staged', 6300, reason='online_gap'),
               event(5, 'delivery', 7000, status='sent', output=key(6))]
        rows = [dict(time=6, message_type='private', sub_type='friend', sender={'user_id':101}, message_id=n)
                for n in (4, 5)] + [dict(time=7, message_type='private', sub_type='friend', sender={'user_id':999},
                                        target_id=101, message_id=6)]
        result = module.compare_friend_ingress([scope], [b'\n'.join(json.dumps(r).encode() for r in log)],
                        account='999', since_ms=5000, now_ms=9000, history=lambda _: rows)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['counts']['staged_while_online'], 2)
        self.assertEqual(result['counts']['friend_inputs_with_reply_in_history'], 1)
        self.assertEqual(result['counts']['friend_inputs_in_batch_with_reply_in_history'], 1)

    def test_transfer_devices_require_both_their_reserved_code_and_exact_descriptor(self):
        for i, name in enumerate(('我的电脑', '我的手机', '我的Pad'), start=0x7e000001):
            row = dict(user_id=i, nickname=name, remark=name)
            self.assertTrue(module._dataline_device(row))
            self.assertFalse(module._dataline_device(dict(row, user_id=103)))
            self.assertFalse(module._dataline_device(dict(row, remark='different')))
            self.assertFalse(module._dataline_device(dict(row, category_id=1)))

    def test_friend_ingress_comparison_counts_missing_events_and_keeps_bodies_private(self):
        scope = 'private:101'
        digest = lambda text: hashlib.sha256(text.encode()).hexdigest()
        received = dict(schema='qq-interaction/v1', phase='received', at=6000,
                        scope=digest(scope)[:16], input=digest(scope+'\0-12')[:24])
        staged = dict(received, phase='friend_history_staged', input=digest(scope+'\0'+'17')[:24])
        rows = [dict(time=6, sub_type='friend', sender={'user_id': 101}, message_id=-12),
                dict(time=7, sub_type='friend', sender={'user_id': 101}, message_id=13,
                     message='synthetic private body'),
                dict(time=7, sub_type='friend', sender={'user_id': 999}, message_id=14),
                dict(time=8, sub_type='group', sender={'user_id': 101}, message_id=15),
                dict(time=4, sub_type='friend', sender={'user_id': 101}, message_id=16),
                dict(time=8, sub_type='friend', sender={'user_id': 101}, message_id=17)]

        def history(peer):
            if peer == '102':
                raise RuntimeError('synthetic unavailable')
            self.assertEqual(peer, '101')
            return [*rows, rows[1]]

        result = module.compare_friend_ingress([scope, 'private:102', 'private:999', 'group:101'],
            [json.dumps(received).encode(), json.dumps(staged).encode(), b'{'],
            account='999', since_ms=5000, now_ms=9000, history=history)
        self.assertEqual(result['status'], 'partial')
        self.assertTrue(result['partial_log'])
        self.assertEqual(result['counts'], {'history_checked': 1, 'history_unavailable': 1,
            'friend_inputs': 3, 'matched_ingress': 1, 'without_ingress_evidence': 1, 'staged_after_reconnect': 1})
        self.assertNotIn('synthetic private body', json.dumps(result))

    def test_friend_audit_distinguishes_only_allowed_history_rejection_reasons(self):
        def history(peer):
            if peer == '101':
                raise module.FriendHistoryUnavailable('peer_identity_unresolved')
            raise module.FriendHistoryUnavailable('private upstream details')
        result = module.compare_friend_ingress(['private:101', 'private:102'], [],
            account='999', since_ms=5000, now_ms=9000, history=history)
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['counts'], {'history_unavailable': 2, 'history_peer_identity_unresolved': 1})
        self.assertNotIn('private upstream details', json.dumps(result))

    def test_listening_is_terminal_and_buffer_metadata_does_not_hide_real_pending_work(self):
        def row(i,phase):
            return dict(schema='qq-interaction/v1',scope='c'*16,input=f'{i:024x}',phase=phase,at=1000)
        rows=[row(1,'received'),row(1,'group_listening'),row(2,'queued'),row(2,'group_buffer_wait'),
              row(3,'queued'),row(3,'group_buffer_ready'),row(3,'claimed')]
        value=module.summarize('\n'.join(json.dumps(x) for x in rows).encode(),40000)
        self.assertEqual(value['status'],'ok');self.assertEqual(value['invalid_records'],0)
        self.assertEqual(value['scopes'][0]['counts'],{'group_listening':1,'pending':1,'active':1})
        self.assertEqual(value['scopes'][0]['long_open_inputs'],2)

    def test_friend_reply_audit_matches_exact_outbound_ids_in_the_same_conversation(self):
        scope = 'private:101'
        digest = lambda text: hashlib.sha256(text.encode()).hexdigest()
        def key(message_id):
            return digest(scope + '\0' + str(message_id))[:24]
        def diagnostic(input_id, output_id, phase='delivery'):
            return dict(schema='qq-interaction/v1', phase=phase, at=6200, status='sent',
                        scope=digest(scope)[:16], input=key(input_id), output=key(output_id))
        def history_row(message_id, sender, target):
            return dict(time=6, message_type='private', sub_type='friend', sender={'user_id':sender},
                        target_id=target, message_id=message_id, message='synthetic body')
        rows = [history_row(i, 101, 999) for i in (1, 2, 3, 4, 5)] + [history_row(-1, 999, 101),
            history_row(-2, 999, 303), history_row(-3, 999, 101)]
        evidence = [diagnostic(1, -1), diagnostic(2, -2), diagnostic(3, -3, 'account_publication')]
        unreferenced = diagnostic(4, -3)
        del unreferenced['output']
        evidence.extend([unreferenced, dict(diagnostic(5, -3), output='invalid-reference')])
        report = module.compare_friend_ingress([scope], ['\n'.join(map(json.dumps, evidence)).encode()],
            account='999', since_ms=5000, now_ms=9000, history=lambda peer:rows)
        self.assertEqual(report['status'], 'partial')
        self.assertEqual(report['counts']['friend_inputs_with_acknowledged_output'], 3)
        self.assertEqual(report['counts']['friend_inputs_acknowledged_without_output_reference'], 1)
        self.assertEqual(report['counts']['friend_inputs_with_reply_in_history'], 1)
        self.assertNotIn(key(-1), json.dumps(report))
        self.assertNotIn('synthetic body', json.dumps(report))

    def test_stage_summary_recognizes_prior_input_carried_into_a_later_turn(self):
        def row(i, phase, at, **extra):
            return dict(schema='qq-interaction/v1', scope='c' * 16, input=f'{i:024x}', phase=phase, at=at, **extra)
        rows = [row(1, 'received', 1000), row(1, 'not_admitted', 1001), row(2, 'claimed', 3000),
                row(2, 'reply_handoff', 3001, prior_input=f'{1:024x}'), row(2, 'turn_end', 4000),
                row(3, 'received', 1000), row(4, 'claimed', 3000),
                row(4, 'reply_handoff', 3001, prior_input=f'{4:024x}')]
        report = module.summarize('\n'.join(map(json.dumps, rows)).encode(), 40_000)
        self.assertEqual(report['invalid_records'], 1)
        self.assertEqual(report['scopes'][0]['counts'], {'handed_off': 1,
            'ended_without_confirmed_transport': 1, 'preparing': 1, 'active': 1})
        self.assertEqual(report['scopes'][0]['accepted_samples'], 0)
        report = module.summarize('\n'.join(map(json.dumps, rows)).encode(), 40_000, since_ms=2000)
        self.assertEqual(report['scopes'][0]['counts']['handed_off'], 1)

    def test_friend_audit_can_link_an_interrupted_question_to_a_confirmed_batch(self):
        scope = 'private:101'
        def key(message_id):
            return hashlib.sha256((scope + '\0' + str(message_id)).encode()).hexdigest()[:24]
        def diagnostic(phase, message_id, **extra):
            return dict(schema='qq-interaction/v1', phase=phase, at=6200,
                        scope=hashlib.sha256(scope.encode()).hexdigest()[:16], input=key(message_id), **extra)
        rows = [dict(time=6, message_type='private', sub_type='friend', sender={'user_id':sender},
                     message_id=message_id, target_id=target)
                for message_id, sender, target in [(1, 101, 999), (2, 101, 999), (-1, 999, 101)]]
        events = [diagnostic('received', 1), diagnostic('received', 2), diagnostic('budget_reserve_retry', 2),
                  diagnostic('reply_review_deferred', 2), diagnostic('reply_handoff', 2, prior_input=key(1))]
        def audit():
            return module.compare_friend_ingress([scope], ['\n'.join(map(json.dumps, events)).encode()],
                account='999', since_ms=5000, now_ms=9000, history=lambda _: rows)
        self.assertNotIn('friend_inputs_in_batch_with_reply_in_history', audit()['counts'])
        events.append(diagnostic('delivery', 2, status='sent', output=key(-1)))
        report = audit()
        self.assertEqual(report['status'], 'ok')
        self.assertEqual(report['counts']['friend_inputs_with_reply_in_history'], 1)
        self.assertEqual(report['counts']['friend_inputs_in_batch_with_reply_in_history'], 1)

    def test_friend_audit_checks_first_contacts_before_mapped_friends(self):
        mapped = {str(i) for i in range(101, 133)}
        checked = set()

        def history(peer):
            checked.add(peer)
            return [dict(time=6, sub_type='friend', sender={'user_id': 201}, message_id=42)] if peer == '201' else []

        result = module.compare_friend_ingress(['private:' + peer for peer in mapped] + ['private:777'], [],
            account='999', since_ms=5000, now_ms=9000, history=history, friend_ids=mapped | {'201', '999'})
        self.assertIn('201', checked)
        self.assertNotIn('777', checked)
        self.assertNotIn('999', checked)
        self.assertEqual(len(checked), 32)
        self.assertEqual(result['coverage'], {'friend_list_verified': True, 'without_session': 1, 'without_session_sampled': 1})
        self.assertEqual(result['counts']['without_ingress_evidence'], 1)
        self.assertEqual(result['status'], 'partial')

    def test_friend_audit_follows_explicit_replacements_across_log_segments(self):
        scope = 'private:101'
        def key(message_id):
            return hashlib.sha256((scope + '\0' + str(message_id)).encode()).hexdigest()[:24]
        def log(message_id, phase, **fields):
            return dict(schema='qq-interaction/v1', scope=hashlib.sha256(scope.encode()).hexdigest()[:16],
                        input=key(message_id), phase=phase, at=6100, **fields)
        def encode(rows):
            return '\n'.join(map(json.dumps, rows)).encode()
        def history(message_id, sender, target):
            return dict(time=6, message_type='private', sub_type='friend', sender={'user_id':sender},
                        target_id=target, message_id=message_id)

        rows = [history(i, 101, 999) for i in (1, 2, 3, 4)] + [history(-1, 999, 101)]
        first = [log(i, 'received') for i in (1, 2, 3, 4)]
        first.extend([log(1, 'queued'), log(4, 'queued'), log(2, 'queued', coalesced=True, replaced_input=key(1))])
        second = [log(3, 'queued', coalesced=True, replaced_input=key(2)), log(3, 'claimed'),
                  log(3, 'delivery', status='sent', output=key(-1))]
        state = module.summarize(encode(first + second), 7000)
        self.assertEqual(state['scopes'][0]['counts'], {'coalesced':2, 'transport_accepted':1, 'pending':1})
        report = module.compare_friend_ingress([scope], [encode(first), encode(second)], account='999',
                                              since_ms=5000, now_ms=9000, history=lambda _:rows)
        self.assertEqual(report['status'], 'ok')
        self.assertEqual(report['counts']['friend_inputs_with_reply_in_history'], 1)
        self.assertEqual(report['counts']['friend_inputs_in_batch_with_reply_in_history'], 2)
        self.assertNotIn(key(1), json.dumps(report))
        reversed_report = module.compare_friend_ingress([scope], [encode(second[::-1]), encode(first[::-1])],
            account='999', since_ms=5000, now_ms=9000, history=lambda _: rows)
        self.assertEqual(reversed_report, report)
        cyclic = module.compare_friend_ingress([scope], [encode(first + second + [log(1, 'reply_handoff', prior_input=key(3))])],
            account='999', since_ms=5000, now_ms=9000, history=lambda _: rows)
        self.assertEqual(cyclic['status'], 'partial')
        self.assertEqual(cyclic['counts']['friend_inputs_with_reply_in_history'], 1)
        self.assertNotIn('friend_inputs_in_batch_with_reply_in_history', cyclic['counts'])
        second.insert(1, log(4, 'queued', coalesced=True, replaced_input=key(2)))
        ambiguous = module.compare_friend_ingress([scope], [encode(first), encode(second)], account='999',
                                                 since_ms=5000, now_ms=9000, history=lambda _:rows)
        self.assertEqual(ambiguous['status'], 'partial')
        self.assertNotIn('friend_inputs_in_batch_with_reply_in_history', ambiguous['counts'])

    def test_activity_separate_from_inputs_and_true_mention_only(self):
        rows = []
        def put(i, phase, at, **values):
            rows.append(dict(schema='qq-interaction/v1', scope='a'*16, input=f'{i:024x}', phase=phase, at=at, **values))
        put(0, 'activity_start', 50, device='android')
        put(0, 'activity_cancel', 100, device='android', tool_wait_ms=50)
        put(0, 'activity_end', 120, device='android', tool_wait_ms=70)
        for i in range(1,22):
            put(i, 'received', 80, device='android', reason='group')
            put(i, 'admitted', 81, direct_at=i<=20)
            put(i, 'delivery', 80+i*10, status='sent')
        put(22, 'received', 130, device='idle', reason='private_direct', operator=False)
        put(22, 'admitted', 150)
        put(22, 'delivery', 700, status='sent')
        value = module.summarize('\n'.join(map(json.dumps, rows)).encode(), 40000)
        self.assertEqual(value['input_count'],22)
        self.assertEqual(value['activity']['android']['cancel_at']['p50_ms'],50)
        self.assertEqual(value['activity']['android']['cancels'],1)
        self.assertEqual(value['by_device']['android']['direct_at']['accepted'], dict(samples=20,p50_ms=105,p95_ms=190))
        self.assertEqual(value['by_device']['idle']['friend']['observed_ms'],[570])
        self.assertFalse(value['by_device']['idle']['friend']['enough_for_p95'])

    def test_transport_acceptance_quiet_pending_and_unknown_remain_distinct(self):
        def row(i,phase,at,**fields):
            return dict(schema='qq-interaction/v1',scope='a'*16,input=f'{i:024x}',phase=phase,at=at,**fields)
        rows=[row(1,'received',1000),row(1,'delivery',1300,status='sent'),
              row(2,'received',1100),row(2,'decision',1400,verdict='idle'),row(2,'turn_end',1500),
              row(3,'received',1200),row(3,'delivery',1600,status='unknown',transport_failure='ack_timeout'),row(4,'queued',2000)]
        value=module.summarize('\n'.join(json.dumps(x) for x in rows).encode(),40000)
        group=value['scopes'][0]
        self.assertEqual(group['counts'],{'transport_accepted':1,'decided_quiet':1,'delivery_uncertain':1,'pending':1})
        self.assertEqual(group['accepted_p50_ms'],300)
        self.assertEqual(group['transport_failures'], {'ack_timeout': 1})
        self.assertEqual(group['long_open_inputs'],1)
        self.assertEqual(value['receipt_boundary'],'transport_acceptance_only')
        self.assertFalse(value['history_replayed'])

    def test_partial_or_invalid_source_is_not_reported_as_a_healthy_empty_history(self):
        value=module.summarize(b'{"unfinished":\n',40000)
        self.assertEqual(value['status'],'partial');self.assertEqual(value['invalid_records'],1)
        with self.assertRaises(ValueError):module.summarize(b' '*(module.LIMIT+1),40000)

    def test_account_publication_does_not_count_as_a_chat_reply(self):
        def row(i, phase, at, **details):
            return dict(schema='qq-interaction/v1', scope='e'*16, input=f'{i:024x}', phase=phase, at=at, **details)

        records = [row(1, 'received', 1000), row(1, 'account_publication', 1100, status='sent'), row(1, 'turn_end', 1200),
                   row(2, 'account_publication', 1300, status='unknown'), row(3, 'account_publication', 1400, status='suppressed'),
                   row(4, 'received', 1500), row(4, 'delivery', 1650, status='sent')]
        value = module.summarize('\n'.join(json.dumps(record) for record in records).encode(), 2000)
        self.assertEqual(value['invalid_records'], 0)
        group = value['scopes'][0]
        self.assertEqual(group['counts'], {'account_publication_accepted': 1, 'account_publication_uncertain': 1,
                                          'account_publication_suppressed': 1, 'transport_accepted': 1})
        self.assertEqual(group['accepted_samples'], 1)
        self.assertEqual(group['accepted_p50_ms'], 150)

    def test_stale_reply_decision_is_superseded_and_preserves_transport_outcome(self):
        def row(i, phase, **fields):
            return dict(schema='qq-interaction/v1', scope='a'*16, input=f'{i:024x}', phase=phase, at=1000, **fields)
        rows = [row(1, 'decision', verdict='reply', reason='stale_revision'), row(1, 'turn_end'),
                row(2, 'decision', verdict='reply', reason='stale_revision'), row(2, 'delivery', status='unknown'),
                row(3, 'decision', verdict='reply', reason='already_decided'), row(3, 'turn_end')]
        result = module.summarize('\n'.join(json.dumps(item) for item in rows).encode(), 2000)
        self.assertEqual(result['scopes'][0]['counts'], {'superseded_turn': 1, 'delivery_uncertain': 1,
                                                       'ended_without_confirmed_transport': 1})

    def test_policy_timings_require_a_complete_valid_parent_and_numeric_components(self):
        def latest(components, record=720):
            fields = dict(schema='qq-interaction/v1', scope='a'*16, input='e'*24)
            events = [dict(fields, at=100, phase='received', device='idle', reason='private_direct', operator=False),
                      dict(fields, at=900, phase='admitted', backend_wait_ms=30, inbound_prepare_ms=770,
                           bridge_prepare_ms=30, admission_wait_ms=10, context_prepare_ms=10,
                           policy_record_ms=record, **components),
                      dict(fields, at=1300, phase='delivery', status='sent')]
            raw = '\n'.join(json.dumps(row) for row in events).encode()
            return module.summarize(raw, 1400)['channels']['friend']['latest']
        values = dict(policy_queue_ms=5, policy_owner_ms=200, policy_lock_ms=10, policy_prepare_ms=4, policy_save_ms=500)
        sample = latest(dict(values, policy_note='private'))
        self.assertEqual(sample['policy_ms'], dict(queue=5, owner=200, lock=10, prepare=4, save=500, other=1))
        self.assertNotIn('private', json.dumps(sample))
        for bad in ({}, dict(values, policy_queue_ms=False), dict(values, policy_owner_ms=202),
                    dict(values, policy_lock_ms=None), dict(values, policy_save_ms=-1),
                    dict(values, policy_prepare_ms='4')):
            entry = latest(bad)
            self.assertNotIn('policy_ms', entry)
            self.assertEqual(entry['intake_ms']['policy_record'], 720)
        self.assertNotIn('policy_ms', latest(values, 721))

    def test_reply_timeline_counts_confirmed_inputs_once_and_excludes_unconfirmed_slices(self):
        def row(i, phase, at, **fields):
            return dict(schema='qq-interaction/v1',scope='d'*16,input=f'{i:024x}',phase=phase,at=at,**fields)
        def received(i, at=1000, **fields):
            return row(i,'received',at,reason='private_direct',operator=False,device='browser',**fields)
        rows = [received(1),row(1,'admitted',1200,backend_wait_ms=10,inbound_prepare_ms=190,
                        bridge_prepare_ms=5,admission_wait_ms=30,context_prepare_ms=15,policy_record_ms=140),
                row(1,'queued',1300), row(1,'claimed',1400), row(1,'step_ready',1500),
                row(1,'decision',2040,verdict='reply'),row(1,'delivery',2230,status='sent'),
                row(1,'delivery',2500,status='sent'),received(2),row(2,'admitted',1100),
                row(2,'decision',1320,verdict='idle'),received(3),row(3,'admitted',1200),row(3,'queued',1500),
                received(4),row(4,'admitted',1100),row(4,'delivery',1500,status='unknown'),
                row(5,'received',2000,reason='group',device='android'),row(5,'admitted',2050,direct_at=True),
                row(5,'delivery',3600,status='sent'),row(6,'received',2001,reason='group',device='idle'),
                row(6,'admitted',2040,direct_at=False),row(6,'delivery',4800,status='sent'),
                received(7,at=90),row(7,'admitted',100),row(7,'delivery',1970,status='sent')]
        report=module.summarize('\n'.join(json.dumps(x) for x in rows).encode(),60000,since_ms=500)['channels']
        friend=report['friend']
        self.assertEqual((friend['accepted']['samples'],friend['accepted']['p50_ms']),(1,1230))
        self.assertIsNone(friend['accepted']['p95_ms'])
        self.assertEqual((friend['long_open'],friend['counts']['decided_quiet'],friend['counts']['delivery_uncertain']),(1,1,1))
        self.assertEqual(friend['latest']['parts_ms'],dict(admission=200,waiting=200,prepare=100,reasoning=540,delivery=190))
        self.assertEqual(friend['latest']['intake_ms']['policy_record'],140)
        self.assertEqual(report['direct_at']['accepted']['p50_ms'],1600)
        self.assertIsNone(report['direct_at']['latest']['parts_ms'])
        self.assertNotIn('owner', report)
        self.assertNotIn('d'*16, json.dumps(report))
        self.assertNotIn('000000000000000000000001',json.dumps(report))

    def test_timing_panel_combines_devices_before_calculating_percentiles(self):
        rows=[]
        for i in range(20):
            fields=dict(schema='qq-interaction/v1',scope='f'*16,input=f'{i:024x}')
            rows.extend([dict(fields,phase='received',at=1000,reason='private_direct',operator=True,
                              device='idle' if i < 1 else 'android'),
                         dict(fields,phase='admitted',at=1010),
                         dict(fields,phase='delivery',at=1100+i*10,status='sent')])
        report=module.summarize('\n'.join(json.dumps(x) for x in rows).encode(),3000)['channels']['owner']
        self.assertEqual(report['accepted'],dict(samples=20,p50_ms=195,p95_ms=280))

    def test_intake_split_accepts_only_complete_consistent_substages(self):
        valid = dict(bridge_prepare_ms=7, admission_wait_ms=8, context_prepare_ms=9, policy_record_ms=20)
        variants = [valid, {}, {**valid, 'policy_record_ms':21}, {**valid, 'bridge_prepare_ms':False},
                    {**valid, 'admission_wait_ms':-1, 'context_prepare_ms':18}]
        rows = []
        for i, parts in enumerate(variants):
            info = dict(schema='qq-interaction/v1', scope='d'*16, input=f'{i:024x}')
            rows.extend([dict(info, phase='received', at=1000),
                         dict(info, phase='admitted', at=1049, backend_wait_ms=5, inbound_prepare_ms=44, **parts)])
        stats = module.summarize('\n'.join(json.dumps(x) for x in rows).encode(), 2000)['scopes'][0]['intake_latency']
        self.assertEqual(stats['inbound_prepare']['samples'], 5)
        for name, value in valid.items():
            self.assertEqual(stats[name[:-3]], dict(samples=1,p50_ms=value,p95_ms=value))

    def test_recent_window_preserves_pending_parent_and_exposes_real_stage_samples(self):
        def row(i,phase,at,**fields):
            return dict(schema='qq-interaction/v1',scope='d'*16,input=f'{i:024x}',phase=phase,at=at,**fields)
        rows = [row(1,'received',900),row(1,'queued',950),row(2,'received',1200),
                row(2,'admitted',1300,backend_wait_ms=27,inbound_prepare_ms=73),
                row(2,'queued',1400,coalesced=True),row(2,'claimed',1500),row(2,'delivery',1600,status='sent'),
                row(3,'received',1700),row(3,'admitted',1730,backend_wait_ms=-1,inbound_prepare_ms=80),
                row(2,'intake_compaction',1520,compaction_ms=60),row(3,'intake_compaction',1750,compaction_ms=True)]
        result = module.summarize('\n'.join(json.dumps(x) for x in rows).encode(),2000,since_ms=1100)
        self.assertEqual(result['input_count'],2)
        self.assertEqual(result['missing_coalesced_parents'],0)
        group = result['scopes'][0]
        self.assertEqual(group['intake_latency']['backend_wait'],dict(samples=1,p50_ms=27,p95_ms=27))
        self.assertEqual(group['intake_latency']['inbound_prepare'],dict(samples=1,p50_ms=73,p95_ms=73))
        self.assertEqual(group['intake_latency']['compaction'],dict(samples=1,p50_ms=60,p95_ms=60))
        self.assertEqual(group['accepted_p50_ms'],400)

    def test_merged_input_is_not_a_stuck_queue_and_rejected_silence_is_not_a_quiet_decision(self):
        def row(i,phase,**fields):
            return dict(schema='qq-interaction/v1',scope='b'*16,input=f'{i:024x}',phase=phase,at=1000,**fields)
        rows=[row(1,'queued',coalesced=False),row(2,'queued',coalesced=True),row(2,'claimed'),
              row(2,'decision',verdict='idle'),row(2,'turn_end'),
              row(3,'decision',verdict='silence',reason='unauthorized_control'),row(3,'turn_end'),
              row(4,'delivery',status='sent'),row(4,'delivery_refused',reason='stale_revision')]
        value=module.summarize('\n'.join(json.dumps(x) for x in rows).encode(),40000)
        self.assertEqual(value['scopes'][0]['counts'],{'coalesced':1,'decided_quiet':1,
            'ended_without_confirmed_transport':1,'partial_transport':1})
        self.assertEqual(value['scopes'][0]['long_open_inputs'],0)
        missing=module.summarize(json.dumps(row(5,'queued',coalesced=True)).encode(),40000)
        self.assertEqual(missing['status'],'partial');self.assertEqual(missing['missing_coalesced_parents'],1)
        duplicate=[row(6,'admitted'),row(6,'claimed'),row(6,'queued'),row(6,'not_admitted')]
        value=module.summarize('\n'.join(json.dumps(x) for x in duplicate).encode(),40000)
        self.assertEqual(value['scopes'][0]['counts'],{'active':1})


if __name__=='__main__':unittest.main()
