"""Summarize local QQ phase metadata without models, messages or source text.

Transport acceptance is not QQ-client receipt. A quiet decision is not a lost
reply; missing phases and partial logs remain explicit. No automatic recovery.
"""
import argparse
import collections
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import time

LIMIT = 8 * 1024 * 1024 + 4096
PHASES = {'received', 'not_admitted', 'preparation_failed', 'admitted', 'admission_refused',
          'superseded_preparation', 'queued', 'claimed', 'step_ready', 'decision', 'turn_end', 'delivery', 'delivery_refused', 'blocked',
          'group_listening', 'group_buffer_wait', 'group_buffer_ready', 'reply_review_queued', 'friend_history_staged',
          'group_history_staged', 'account_publication', 'intake_compaction', 'reply_handoff',
          'budget_reserve_retry', 'reply_review_deferred', 'activity_start', 'activity_cancel', 'activity_end',
          'friend_history_check'}
TRANSPORT_FAILURES = ('backend_rejected', 'connection_unavailable', 'ack_timeout', 'unclassified')
INTAKE_PARTS = ('bridge_prepare', 'admission_wait', 'context_prepare', 'policy_record')
POLICY_PARTS = ('queue', 'owner', 'lock', 'prepare', 'save')
INTAKE_STAGES = ('backend_wait', 'inbound_prepare', *INTAKE_PARTS, 'compaction')


class FriendHistoryUnavailable(RuntimeError):
    pass


def latest_group_activity(log, scope, *, after, now):
    """Return only a timestamp from the bounded private bridge diagnostics."""
    if not re.fullmatch(r'group:[1-9][0-9]*', scope):
        return None
    key = hashlib.sha256(scope.encode()).hexdigest()[:16]
    latest = None
    for path in (Path(log), Path(str(log) + '.previous')):
        try:
            with open_log(path) as stream:
                offset = max(0, os.fstat(stream.fileno()).st_size - 512 * 1024)
                stream.seek(offset)
                if offset:
                    stream.readline(4096)
                raw = stream.read(512 * 1024)
        except (OSError, ValueError):
            continue
        for line in raw.splitlines():
            try:
                row = json.loads(line)
            except (ValueError, UnicodeError):
                continue
            if not isinstance(row, dict) or row.get('schema') != 'qq-interaction/v1' or row.get('scope') != key:
                continue
            stamp = row.get('at')
            if (type(stamp) is int and after < stamp <= now and row.get('phase') in ('group_listening', 'admitted')
                    and isinstance(row.get('input'), str) and re.fullmatch('[a-f0-9]{24}', row['input'])):
                latest = max(latest or stamp, stamp)
    return latest


def _latency_stats(values):
    values = sorted(values)
    size = len(values)
    return dict(samples=size, p50_ms=(values[(size-1)//2]+values[size//2])//2 if size else None,
                p95_ms=values[(95*size-1)//100] if size else None)


def _replaced_input(row, key):
    value = row.get('replaced_input')
    if (row['phase'] == 'queued' and row.get('coalesced') is True and isinstance(value, str)
            and value != key[1] and re.fullmatch('[a-f0-9]{24}', value)):
        return key[0], value
    return None


def _history_batch(row, key):
    value = row.get('batch_input')
    if not isinstance(value, str) or value == key[1] or not re.fullmatch('[a-f0-9]{24}', value):
        raise ValueError('invalid_friend_history_batch')
    return key[0], value


def _handoff_input(row, key):
    value = row.get('prior_input')
    if not isinstance(value, str) or value == key[1] or not re.fullmatch('[a-f0-9]{24}', value):
        raise ValueError('invalid_reply_handoff')
    return key[0], value


def _reply_sample(events, received, admitted, sent, device, intake):
    """Split one accepted reply in order. Missing phases have no invented duration."""
    start = received['at']
    sample = dict(received_at=start, elapsed_ms=sent-start, device=device, parts_ms=None)
    if intake is not None:
        sample['intake_ms'] = intake
        # Only expose a full breakdown within this admission. Prior versions
        # and interrupted clocks have no reliable storage-level measurements.
        policy = {key: admitted.get('policy_' + key + '_ms') for key in POLICY_PARTS}
        total = intake['policy_record']
        if (all(type(v) is int and 0 <= v <= 300_000 for v in policy.values())
                and sum(policy.values()) <= total):
            sample['policy_ms'] = dict(policy, other=total-sum(policy.values()))
    times = [start, admitted['at']]
    for phase in ('claimed','step_ready','decision'):
        stamp = next((event['at'] for event in events if event['phase'] == phase
                      and times[-1] <= event['at'] <= sent), None)
        if stamp is None:
            return sample
        times.append(stamp)
    times.append(sent)
    keys = ('admission','waiting','prepare','reasoning','delivery')
    sample['parts_ms'] = {name:end-begin for name,begin,end in zip(keys,times,times[1:])}
    return sample


def summarize(raw, now_ms, since_ms=None):
    if len(raw) > LIMIT:
        raise ValueError('diagnostic_log_too_large')
    inputs = {}; invalid = 0; pending = {}; claimed = set(); coalesced = set(); missing_parents = 0
    handoffs, tools, matrix, channels = {}, {}, {}, {}
    friend_check = None
    probes = {}

    def lane_stats(lane):
        return channels.setdefault(lane, dict(counts=collections.Counter(), samples=[], long_open=0, latest=None))

    def record_input(name, source, status, updated):
        channel = lane_stats(name)
        channel['counts'][status] += 1
        if status in ('pending', 'active', 'preparing', 'friend_history_staged', 'group_history_staged') and now_ms - updated > 30000:
            channel['long_open'] += 1
        # Never label an older successful send as the last incoming message.
        # Only the local receipt or recovery time is available, not handset time.
        stamp = source['at']
        latest = channel.get('last_input')
        if stamp <= now_ms and (not latest or stamp > latest['at'] or
                                stamp == latest['at'] and latest['status'] == 'coalesced'):
            channel['last_input'] = dict(at=stamp, status=status, recovered=source['phase'] != 'received')
        return channel

    for line in raw.splitlines():
        try:
            row = json.loads(line)
            if (row.get('schema') != 'qq-interaction/v1' or row.get('phase') not in PHASES
                    or not re.fullmatch('[a-f0-9]{16}', row.get('scope', ''))
                    or not re.fullmatch('[a-f0-9]{24}', row.get('input', ''))
                    or type(row.get('at')) is not int or row['at'] <= 0):
                raise ValueError('invalid_record')
            key = (row['scope'], row['input'])
            if row['phase'] == 'friend_history_check':
                checked, failed = row.get('checked'), row.get('failed')
                if (type(checked) is not int or type(failed) is not int or checked < 0 or failed < 0
                        or checked + failed > 5 or type(row.get('roster_ok')) is not bool):
                    raise ValueError('invalid_friend_check')
                if ((since_ms is None or row['at'] >= since_ms) and row['at'] <= now_ms and
                        (not friend_check or row['at'] > friend_check['at'])):
                    friend_check = dict(at=row['at'], checked=checked, failed=failed, roster_ok=row['roster_ok'])
                    probes = {lane: dict(at=row['at'], result=row[field]) for lane, field in
                              (('owner', 'owner_check'), ('direct_at', 'group_check'))
                              if row.get(field) in ('read', 'empty', 'skipped', 'unavailable')}
                    if row.get('friends_enabled') is False:
                        friend_check['disabled'] = True
                continue
            if row['phase'].startswith('activity_'):
                device = row.get('device')
                if device not in ('android', 'browser', 'desktop', 'notice'):
                    raise ValueError('invalid_device')
                if since_ms is None or row['at'] >= since_ms:
                    tracker = tools.setdefault(device, {'starts':0, 'cancels':0, 'ends':0, 'tool_wait': [], 'cancel_at': []})
                    tracker[row['phase'][9:]+'s'] += 1
                    elapsed = row.get('tool_wait_ms')
                    if type(elapsed) is int and 0 <= elapsed <= 300000:
                        tracker['cancel_at' if row['phase']=='activity_cancel' else 'tool_wait'].append(elapsed)
                continue
            if row['phase'] in ('friend_history_staged', 'group_history_staged') and 'batch_input' in row:
                _history_batch(row, key)
                coalesced.add(key)
            if row['phase'] == 'reply_handoff':
                prior = _handoff_input(row, key)
                handoffs[prior] = max(row['at'], handoffs.get(prior, 0))
            inputs.setdefault(key, []).append(row)
            if row['phase'] == 'claimed':
                claimed.add(key); pending.pop(key, None)
            if row['phase'] == 'queued':
                if row.get('coalesced') is True:
                    if 'replaced_input' in row:
                        parent = _replaced_input(row, key)
                    else:
                        # Entries written by adapters before exact references.
                        parent = next((candidate for candidate in reversed(pending)
                                       if candidate[0] == key[0] and candidate != key), None)
                    if parent in pending:
                        coalesced.add(parent); pending.pop(parent)
                    else:
                        missing_parents += 1
                if key not in claimed:
                    pending[key] = True
        except (ValueError, TypeError, AttributeError):
            invalid += 1
    groups = {}
    for key, events in inputs.items():
        scope, _ = key
        phases = {e['phase'] for e in events}; last = max(handoffs.get(key, 0), max(e['at'] for e in events))
        if since_ms is not None and last < since_ms:
            continue
        delivery = [e for e in events if e['phase'] == 'delivery']
        publication = [e for e in events if e['phase'] == 'account_publication']
        decisions = [e for e in events if e['phase'] == 'decision']
        quiet = any(e.get('verdict') in ('idle', 'defer', 'silence') and not e.get('reason')
                    or e.get('verdict') == 'reply' and e.get('reason') == 'silent' for e in decisions)
        refused = 'delivery_refused' in phases or any(e.get('status') != 'sent' for e in delivery)
        superseded = (any(e['phase'] == 'blocked' and e.get('reason') == 'superseded_live_input' for e in events)
                      or any(e.get('verdict') == 'reply' and e.get('reason') == 'stale_revision' for e in decisions))
        status = ('delivery_uncertain' if any(e.get('status') == 'unknown' for e in delivery) else
                  'partial_transport' if refused and any(e.get('status') == 'sent' for e in delivery) else
                  'transport_accepted' if any(e.get('status') == 'sent' for e in delivery) else
                  'delivery_suppressed' if delivery else
                  'account_publication_uncertain' if any(e.get('status') == 'unknown' for e in publication) else
                  'account_publication_accepted' if any(e.get('status') == 'sent' for e in publication) else
                  'account_publication_suppressed' if publication else
                  'decided_quiet' if quiet else
                  'coalesced' if key in coalesced else
                   'handed_off' if key in handoffs else
                  'superseded_turn' if superseded else
                  'blocked' if 'blocked' in phases else
                  'delivery_refused' if 'delivery_refused' in phases else
                  'preparation_failed' if 'preparation_failed' in phases else
                  'group_listening' if 'group_listening' in phases and not phases.intersection({'admitted', 'queued', 'claimed'}) else
                  'not_admitted' if 'not_admitted' in phases and not phases.intersection({'admitted', 'queued', 'claimed', 'friend_history_staged', 'group_history_staged'}) else
                  'superseded_preparation' if 'superseded_preparation' in phases else
                  'ended_without_confirmed_transport' if 'turn_end' in phases else
                  'active' if 'claimed' in phases else 'pending' if 'queued' in phases else
                  'friend_history_staged' if 'friend_history_staged' in phases else
                  'group_history_staged' if 'group_history_staged' in phases else 'preparing')
        if scope not in groups:
            groups[scope] = {'counts': collections.Counter(), 'accepted_latency_ms': [], 'long_open_inputs': 0,
                             'transport_failures': collections.Counter(), **{key + '_ms': [] for key in INTAKE_STAGES}}
        group = groups[scope]
        group['counts'][status] += 1
        for attempt in delivery:
            failure = attempt.get('transport_failure')
            if attempt.get('status') == 'unknown' and failure in TRANSPORT_FAILURES:
                group['transport_failures'][failure] += 1
        if status in ('active', 'pending', 'preparing') and now_ms - last > 30000:
            group['long_open_inputs'] += 1
        received = [e['at'] for e in events if e['phase'] == 'received']
        accepted = [e['at'] for e in delivery if e.get('status') == 'sent']
        if received and accepted and min(accepted) >= min(received):
            group['accepted_latency_ms'].append(min(accepted) - min(received))
        for event in events:
            duration = event.get('compaction_ms')
            if (event['phase'] == 'intake_compaction' and type(duration) is int and 0 <= duration <= 300_000
                    and (since_ms is None or event['at'] >= since_ms)):
                group['compaction_ms'].append(duration)
        admitted = next((e for e in events if e['phase'] == 'admitted'), None)
        # A missed event can be visible on the server without passing live
        # admission. Count it, without inventing a latency sample.
        recovered = next((e for e in events if e.get('reason') == 'online_gap' and (
            e['phase'] == 'friend_history_staged' and type(e.get('operator')) is bool or
            e['phase'] == 'group_history_staged' and e.get('direct_at') is True)), None)
        if recovered and (since_ms is None or recovered['at'] >= since_ms):
            lane = lane_stats('direct_at' if recovered['phase'] == 'group_history_staged'
                              else 'owner' if recovered['operator'] else 'friend')
            lane['recovered'] = lane.get('recovered', 0) + 1
        if any(e['phase'] == 'reply_review_deferred' and e.get('reason') == 'model_error_backoff'
               and (since_ms is None or e['at'] >= since_ms) for e in events):
            lane = lane_stats('friend')
            lane['error_deferrals'] = lane.get('error_deferrals', 0) + 1
        if not admitted:
            direct = next((e for e in events if e['phase'] == 'received' and (
                e.get('reason') == 'private_direct' and type(e.get('operator')) is bool or
                e.get('reason') == 'group' and e.get('direct_at') is True)), None)
            source = recovered or direct
            if source and (since_ms is None or source['at'] >= since_ms):
                name = ('direct_at' if source['phase'] == 'group_history_staged' or source.get('reason') == 'group'
                        else 'owner' if source['operator'] else 'friend')
                record_input(name, source, status, last)
            elif status == 'group_listening' and received and (since_ms is None or min(received) >= since_ms) and min(received) <= now_ms:
                lane = lane_stats('direct_at')
                lane['last_listened_at'] = max(lane.get('last_listened_at', 0), min(received))
        if admitted and received and (since_ms is None or min(received) >= since_ms):
            entry = next(e for e in events if e['phase'] == 'received')
            lane = ('direct_at' if admitted.get('direct_at') is True else
                    ('owner' if entry['operator'] else 'friend') if entry.get('reason') == 'private_direct'
                    and type(entry.get('operator')) is bool else None)
            device = entry.get('device')
            for stage in ('backend_wait_ms', 'inbound_prepare_ms'):
                elapsed = admitted.get(stage)
                if type(elapsed) is int and 0 <= elapsed <= admitted['at'] - min(received):
                    group[stage].append(elapsed)
            # Missing/partial fields from prior hosts and wall clock jumps must
            # not contribute fabricated zero timings or a broken decomposition.
            parts = {name + '_ms': admitted.get(name + '_ms') for name in INTAKE_PARTS}
            total = admitted.get('inbound_prepare_ms')
            intake = None
            if (type(total) is int and 0 <= total <= admitted['at'] - min(received)
                    and all(type(v) is int and v >= 0 for v in parts.values()) and sum(parts.values()) == total):
                for stage, duration in parts.items():
                    group[stage].append(duration)
                backend = admitted.get('backend_wait_ms')
                if type(backend) is int and backend >= 0 and backend + total == admitted['at'] - entry['at']:
                    intake = dict(backend_wait=backend, **{name:parts[name + '_ms'] for name in INTAKE_PARTS})
            if lane and device in ('idle','browser','android','desktop','notice'):
                bucket = matrix.setdefault(device, {}).setdefault(lane, dict(counts=collections.Counter(), samples=[]))
                channel = record_input(lane, entry, status, last)
                bucket['counts'][status] += 1
                if status == 'transport_accepted' and accepted and min(accepted) >= min(received):
                    delay = min(accepted) - min(received)
                    bucket['samples'].append(delay)
                    channel['samples'].append(delay)
                    if (entry['at'] <= admitted['at'] <= min(accepted) <= now_ms
                            and (not channel['latest'] or entry['at'] > channel['latest']['received_at'])):
                        channel['latest'] = _reply_sample(events, entry, admitted, min(accepted), device, intake)
    if friend_check and not friend_check.get('disabled'):
        lane_stats('friend')['check'] = friend_check
    for lane, probe in probes.items():
        lane_stats(lane)['probe'] = probe
    for channel in channels.values():
        stats = _latency_stats(channel.pop('samples'))
        if stats['samples'] < 20:
            stats['p95_ms'] = None
        channel['accepted'] = stats
    result = []
    for scope, group in sorted(groups.items()):
        accepted = _latency_stats(group.pop('accepted_latency_ms'))
        stages = {stage: _latency_stats(group.pop(stage + '_ms')) for stage in INTAKE_STAGES}
        result.append(dict(scope=scope, **group, accepted_samples=accepted['samples'],
                           accepted_p50_ms=accepted['p50_ms'], accepted_p95_ms=accepted['p95_ms'],
                           intake_latency=stages))
    for tracker in tools.values():
        for name in ('tool_wait', 'cancel_at'):
            tracker[name] = _latency_stats(tracker[name])
    for lanes in matrix.values():
        for bucket in lanes.values():
            samples = bucket.pop('samples')
            bucket.update(accepted=_latency_stats(samples), enough_for_p95=len(samples) >= 20)
            if len(samples) < 20:
                bucket['observed_ms'] = samples
    return dict(schema='qq-interaction-health/v1', read_only=True, activity=tools, by_device=matrix, channels=channels,
        status='partial' if invalid or missing_parents or len(raw) >= 8 * 1024 * 1024 else 'ok', invalid_records=invalid,
        missing_coalesced_parents=missing_parents, queue_correlation='ordered_phase_metadata_only',
        capacity_limited=len(raw) >= 8 * 1024 * 1024,
        input_count=sum(sum(group['counts'].values()) for group in result),
        since_ms=since_ms, scopes=result, receipt_boundary='transport_acceptance_only',
        history_replayed=False, models=0, messages=0)


def open_log(path):
    if not path.is_absolute(): raise ValueError('absolute_log_path_required')
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or path.is_symlink() or info.st_nlink != 1: raise ValueError('ordinary_log_required')
    f = path.open('rb')
    try:
        opened = os.fstat(f.fileno())
        if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
            raise ValueError('log_changed')
    except BaseException:
        f.close()
        raise
    return f


def read_log(path):
    with open_log(path) as f:
        return f.read(LIMIT+1)


def compare_friend_ingress(scopes, raw, *, account, since_ms, now_ms, history, friend_ids=None):
    """Compare bounded provider history with retained inbound diagnostics."""
    if not 0 <= now_ms - since_ms <= 24 * 60 * 60_000:
        raise ValueError('comparison_window_out_of_range')
    valid_peer = lambda peer: (isinstance(peer, str) and re.fullmatch(r'[1-9][0-9]{0,15}', peer)
                               and peer != account and int(peer) <= 2**53 - 1)
    mapped = {scope[8:] for scope in scopes if scope.startswith('private:') and valid_peer(scope[8:])}
    verified = {peer for peer in friend_ids if valid_peer(peer)} if friend_ids is not None else None
    # Check never-mapped friends first. Missing inbound delivery may be the
    # reason there is no mapping in the first place.
    peers = sorted(mapped) if verified is None else sorted(verified - mapped) + sorted(verified & mapped)
    received, staged, online, acknowledged = set(), set(), set(), set()
    acknowledged_outputs = collections.defaultdict(set)
    replacements = []
    partial_log = False
    for segment in raw:
        if len(segment) >= LIMIT:
            raise ValueError('diagnostic_log_too_large')
        for line in segment.splitlines():
            try:
                row = json.loads(line)
                if (not isinstance(row, dict) or row.get('schema') != 'qq-interaction/v1'
                        or row.get('phase') not in PHASES or type(row.get('at')) is not int
                        or not re.fullmatch(r'[a-f0-9]{16}', row.get('scope', ''))
                        or not re.fullmatch(r'[a-f0-9]{24}', row.get('input', ''))):
                    raise ValueError('invalid_record')
                # A handoff from weeks ago must not mark today's evidence
                # ambiguous. Invalid log rows still limit coverage.
                if row['at'] < since_ms or row['at'] > now_ms:
                    continue
                if row.get('phase') == 'received':
                    received.add((row['scope'], row['input']))
                elif row.get('phase') == 'friend_history_staged':
                    key = row['scope'], row['input']
                    (online if row.get('reason') == 'online_gap' else staged).add(key)
                    if 'batch_input' in row:
                        replacements.append((key, _history_batch(row, key)))
                elif row.get('phase') == 'delivery' and row.get('status') == 'sent':
                    key = row['scope'], row['input']
                    if 'output' in row:
                        output = row['output']
                        if not isinstance(output, str) or not re.fullmatch(r'[a-f0-9]{24}', output):
                            raise ValueError('invalid_output_reference')
                        acknowledged_outputs[key].add(output)
                    acknowledged.add(key)
                elif row['phase'] == 'reply_handoff':
                    child = (row['scope'], row['input'])
                    replacements.append((_handoff_input(row, child), child))
                elif 'replaced_input' in row:
                    child = (row['scope'], row['input'])
                    parent = _replaced_input(row, child)
                    if parent is None:
                        raise ValueError('invalid_replacement_reference')
                    replacements.append((parent, child))
            except (ValueError, TypeError, KeyError):
                partial_log = True

    # The journal may record a claim before the preceding queue write is
    # logged. Resolve the explicit links from their leaves, independent of
    # line order. A batch receipt proves no specific question was answered.
    replacements = list(dict.fromkeys(replacements))
    ambiguous = {key for key, count in collections.Counter(parent for parent, _ in replacements).items() if count > 1}
    parents = collections.defaultdict(list)
    successors = {}
    for parent, child in replacements:
        if parent not in ambiguous:
            successors[parent] = child
            parents[child].append(parent)
    batch_outputs = {}
    leaves = collections.deque(child for child in parents if child not in successors and child not in ambiguous)
    while leaves:
        child = leaves.popleft()
        outputs = acknowledged_outputs.get(child) or batch_outputs.get(child)
        for parent in parents.get(child, ()):
            successors.pop(parent)
            if outputs:
                batch_outputs[parent] = outputs
            leaves.append(parent)
    # Unresolved links either lead to an ambiguous parent or form a cycle.
    partial_log |= bool(ambiguous or successors)

    def inspect(peer):
        scope = 'private:' + peer
        try:
            rows = history(peer)
        except FriendHistoryUnavailable as error:
            reason = str(error)
            return {'history_unavailable': 1, **({'history_' + reason: 1}
                     if reason in ('peer_identity_unresolved', 'backend_rejected') else {})}
        except RuntimeError:
            return {'history_unavailable': 1}
        if not isinstance(rows, list) or len(rows) > 50:
            return {'history_unavailable': 1}
        summary = collections.Counter(history_checked=1)
        seen = set()
        incoming = set()
        own_outputs = set()
        scope_key = hashlib.sha256(scope.encode()).hexdigest()[:16]
        oldest = now_ms
        for row in rows:
            if not isinstance(row, dict) or type(row.get('time')) is not int or row['time'] <= 0:
                summary['invalid_history_rows'] += 1
                continue
            at = row['time'] * 1000
            oldest = min(oldest, at)
            if at < since_ms or at > now_ms:
                continue
            sender = row.get('sender')
            if not isinstance(sender, dict):
                continue
            author = str(sender.get('user_id'))
            if author not in (peer, account):
                continue
            if not row.get('sub_type'):
                summary['unclassified_history_rows'] += 1
                continue
            if row['sub_type'] != 'friend':
                continue
            message_id = str(row.get('message_id'))
            if not re.fullmatch(r'-?[0-9]{1,16}', message_id) or abs(int(message_id)) > 2**53 - 1:
                summary['invalid_history_rows'] += 1
                continue
            input_key = hashlib.sha256((scope + '\0' + message_id).encode()).hexdigest()[:24]
            if author == account:
                if (row.get('message_type') == 'private'
                        and str(row.get('target_id', peer)) == peer and str(row.get('peer_id', peer)) == peer):
                    own_outputs.add(input_key)
                continue
            if message_id in seen:
                continue
            seen.add(message_id)
            summary['friend_inputs'] += 1
            key = (scope_key, input_key)
            incoming.add(key)
            outcome = ('staged_while_online' if key in online else 'matched_ingress' if key in received
                       else 'staged_after_reconnect' if key in staged
                       else 'without_ingress_evidence')
            summary[outcome] += 1
        for key in incoming:
            outputs = acknowledged_outputs.get(key)
            if key in acknowledged:
                summary['friend_inputs_with_acknowledged_output'] += 1
            if outputs and outputs & own_outputs:
                summary['friend_inputs_with_reply_in_history'] += 1
            elif key in batch_outputs and batch_outputs[key] & own_outputs:
                summary['friend_inputs_in_batch_with_reply_in_history'] += 1
            elif key in acknowledged and not outputs:
                summary['friend_inputs_acknowledged_without_output_reference'] += 1
        if len(rows) == 50 and oldest >= since_ms:
            summary['history_window_limited'] += 1
        return summary

    totals = collections.Counter()
    with ThreadPoolExecutor(max_workers=3) as pool:
        for result in pool.map(inspect, peers[:32]):
            totals.update(result)
    partial = (partial_log or len(peers) > 32 or any(totals[k] for k in
               ('history_unavailable', 'invalid_history_rows', 'unclassified_history_rows', 'history_window_limited')))
    return {'schema': 'qq-friend-ingress-audit/v1', 'status': 'partial' if partial else 'ok',
            'since_ms': since_ms, 'scopes_eligible': len(peers), 'scopes_sampled': min(len(peers), 32),
            'coverage': {'friend_list_verified': verified is not None,
                         'without_session': len(verified - mapped) if verified is not None else None,
                         'without_session_sampled': min(len(verified - mapped), 32) if verified is not None else None},
            'partial_log': partial_log, 'counts': dict(totals), 'read_only': True,
            'reply_evidence': 'exact_outbound_id_in_friend_history'}


def _dataline_device(row):
    # SnowLuma appends file-transfer devices. Never exclude by nickname alone.
    for code, name in enumerate(('我的电脑', '我的手机', '我的Pad'), start=0x7e000001):
        if str(row.get('user_id')) == str(code):
            return set(row) == {'user_id', 'nickname', 'remark'} and row['nickname'] == row['remark'] == name
    return False


def audit_friend_ingress(path, mapping_path, since_ms, now_ms):
    from project_conf import data_dir, ConfigError
    from qq_backend import resolve, health, call, BackendError, BackendActionRejected

    def config_json(file):
        with open_log(file) as stream:
            raw = stream.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise ValueError('configuration_too_large')
        return json.loads(raw.decode('utf-8-sig'))

    mapping = config_json(mapping_path)
    if not isinstance(mapping, dict) or not all(isinstance(scope, str) for scope in mapping):
        raise ValueError('mapping_invalid')
    try:
        config = config_json(Path(data_dir()) / 'lanya-config.json')
    except ConfigError:
        raise ValueError('configuration_unavailable') from None
    account = str(config.get('botQQ', '')) if isinstance(config, dict) else ''
    if not re.fullmatch('[1-9][0-9]{0,19}', account):
        raise ValueError('bot_account_unconfigured')
    try:
        connection = resolve(expected_account=account)
        status = health(connection, expected_account=account, timeout=3)
    except (BackendError, ConfigError):
        raise ValueError('backend_unavailable') from None
    if not status.get('online') or status.get('account') != account:
        raise ValueError('backend_unverified')
    previous = path.with_name(path.name + '.previous')
    try:
        segments = [read_log(previous)]
    except FileNotFoundError:
        segments = []
    segments.append(read_log(path))

    friend_ids = None
    try:
        friends = call('get_friend_list', {}, connection=connection, timeout=4)['data']
        if isinstance(friends, list) and all(isinstance(row, dict) and
                re.fullmatch(r'[1-9][0-9]{0,15}', str(row.get('user_id'))) and
                int(row['user_id']) <= 2**53 - 1 for row in friends):
            friend_ids = {str(row['user_id']) for row in friends
                          if connection.provider != 'snowluma' or not _dataline_device(row)}
    except BackendError:
        pass

    def history(peer):
        try:
            value = call('get_friend_msg_history', {'user_id': int(peer), 'count': 50},
                         connection=connection, timeout=4)['data']
        except BackendActionRejected as error:
            raise FriendHistoryUnavailable(error.reason) from None
        return value.get('messages') if isinstance(value, dict) else None

    result = compare_friend_ingress(mapping, segments, account=account, since_ms=since_ms, now_ms=now_ms,
                                    history=history, friend_ids=friend_ids)
    if friend_ids is None:
        result['status'] = 'partial'
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--log', required=True)
    p.add_argument('--previous', action='store_true', help='Read the retained previous segment')
    p.add_argument('--since-ms', type=int, help='Include inputs with a phase at or after this Unix timestamp in milliseconds')
    p.add_argument('--friend-mapping', help='Compare verified friend history with both diagnostic segments, prioritizing friends without a session')
    a = p.parse_args()
    if a.since_ms is not None and a.since_ms < 0:
        p.error('--since-ms must be nonnegative')
    path = Path(a.log)
    now_ms = int(time.time() * 1000)
    if a.friend_mapping:
        if a.previous or a.since_ms is None or not 0 <= now_ms - a.since_ms <= 24 * 60 * 60_000:
            p.error('--friend-mapping requires --since-ms within the past 24 hours')
        try:
            value = audit_friend_ingress(path, Path(a.friend_mapping), a.since_ms, now_ms)
        except (OSError, ValueError, TypeError):
            print(json.dumps({'status': 'unavailable', 'read_only': True}))
            return 1
        print(json.dumps(value))
        return 0
    if a.previous:
        path = path.with_name(path.name + '.previous')
    print(json.dumps(summarize(read_log(path), now_ms, a.since_ms), ensure_ascii=True))
    return 0


if __name__ == '__main__': raise SystemExit(main())
