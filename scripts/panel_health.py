"""Read-only local panel acceptance checks; output never contains source records.

HTTP 200 and top-level ok are insufficient: validate each page's actual nested
source. Empty diaries and verified empty lists are distinct from unavailable.
"""
import argparse
import datetime as dt
import ipaddress
import json
import math
import re
import time
import urllib.error
import urllib.parse
import urllib.request

ROUTES = ('/service-health', '/android/status', '/voice-status', '/state',
          '/budget/summary', '/budget', '/bili', '/live', '/autonomy',
          '/autonomy/settings', '/activity/journal', '/leisure', '/reply-times', '/memory', '/memory/diary',
          '/memory/search?limit=1', '/memory/owners', '/memory/graph', '/memory/corpus',
          '/memes', '/memes/config', '/works', '/files?dir=diary', '/tools',
          '/schedule', '/persona', '/config', '/qq/backend', '/qq/backend/status',
          '/qq/backend/health', '/qq/profile', '/qq/friends', '/qq/groups')

# The operator page can still render when the browser refuses a script.
# Read these fixed shipped resources only. Never follow links in user works.
ASSETS = {
    '/lanya-panel.html': ('text/html', b'qq-backend.js'),
    '/phone.html': ('text/html', b'id="shot"'),
    '/theme-light.css': ('text/css', b'data-theme'),
    '/qq-backend.js': ('text/javascript', b'function loadQQBackendPage('),
    '/2048/index.html': ('text/html', b'id="board"'),
    '/2048/game.js': ('text/javascript', b'root.Game2048'),
    '/2048/app.js': ('text/javascript', b'globalThis.Game2048'),
}


def _need(value):
    if not value:
        raise ValueError('invalid_page_contract')


def _amount(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def _timestamp(value):
    if _amount(value):
        return value > 0
    if not isinstance(value, str):
        return False
    try:
        normalized = value.replace('Z', '+00:00')
        normalized = re.sub(r'\.(\d+)(?=[+-]\d{2}:\d{2}$)',
                            lambda match: '.' + (match[1] + '000000')[:6], normalized)
        return dt.datetime.fromisoformat(normalized).utcoffset() is not None
    except ValueError:
        return False


def _budget(value):
    _need(isinstance(value, dict) and value.get('schema') == 'unified-budget/v2' and
          value.get('availability') == 'available' and value.get('currency') == 'CNY' and
          value.get('basis') == 'owner_confirmed_numeric_cny_estimate' and
          value.get('numeric_scale') == 1 and type(value.get('numeric_scale')) is int)


def _native(value, list_key):
    _need(isinstance(value, dict) and value.get('status') in ('ok', 'partial') and
          isinstance(value.get(list_key), list))
    coverage = value.get('coverage') or {}
    _need(type(coverage.get('owner_verified_scopes')) is int and coverage['owner_verified_scopes'] > 0)
    return value['status'] == 'partial'


def validate(route, value):
    """Return healthy/degraded or raise; partial estimates are not zero costs."""
    _need(isinstance(value, dict))
    bare = route.split('?')[0]
    if bare not in ('/state', '/activity/journal', '/android/status'):
        _need(value.get('ok') is True)
    degraded = False
    if bare == '/state':
        _need(_timestamp(value.get('at')) and isinstance(value.get('components'), list)
              and isinstance(value.get('plugins'), list) and isinstance(value.get('memory'), dict))
    elif bare == '/leisure':
        leisure = value.get('leisure') or {}
        settings, installed = leisure.get('settings') or {}, leisure.get('installed') or {}
        devices = ('android', 'browser', 'desktop')
        _need(leisure.get('schema') == 'dsh-leisure/v1' and type(leisure.get('revision')) is int
              and all(type(settings.get(k)) is bool for k in (*devices, 'paused'))
              and all(type(installed.get(k)) is bool for k in devices)
              and all(isinstance(leisure.get(k), list) for k in ('requests', 'permissions', 'activity'))
              and isinstance(leisure.get('workers'), dict))
        degraded = any(settings[k] and not installed[k] for k in devices)
    elif bare == '/reply-times':
        lanes = value.get('channels')
        _need(isinstance(lanes, dict) and not set(lanes) - {'owner','friend','direct_at'}
              and type(value.get('partial')) is bool and type(value.get('until_ms')) is int
              and type(value.get('since_ms')) is int and value['until_ms'] - value['since_ms'] == 86_400_000)
        degraded = value['partial']
        for lane in lanes.values():
            _need(isinstance(lane, dict) and type(lane.get('long_open')) is int and lane['long_open'] >= 0)
            stats = lane.get('accepted') or {}
            count = stats.get('samples')
            _need(type(count) is int and count >= 0 and
                  (_amount(stats.get('p50_ms')) if count else stats.get('p50_ms') is None) and
                  (_amount(stats.get('p95_ms')) if count >= 20 else stats.get('p95_ms') is None))
            degraded = degraded or bool(lane['long_open'])
    elif bare == '/android/status':
        if value.get('ok') is True:
            _need(value.get('status') == 'observed' and value.get('shot_id')
                  and all(type(value.get(k)) is int and value[k] > 0 for k in ('width', 'height'))
                  and _amount(value.get('age_seconds')) and _amount(value.get('max_age'))
                  and value['age_seconds'] <= value['max_age'])
        else:
            _need(value.get('ok') is False and (value.get('status'), value.get('code')) in
                  (('pending', 'pending'), ('error', 'capture_required'), ('error', 'stale_view')))
            degraded = True
    elif bare == '/voice-status':
        voice = value.get('voice') or {}
        _need(voice.get('schema') == 'dsh-voice-status/v1' and voice.get('read_only') is True
              and (voice.get('executor') or {}).get('installed') is True)
        engine = voice.get('engine') or {}
        degraded = (engine.get('observation_state') != 'fresh' or not engine.get('process_count')
                    or (voice.get('daemon_required') and not voice.get('daemon_process_count')))
    elif bare in ('/budget', '/budget/summary'):
        budget = value.get('budget'); _budget(budget)
        if bare == '/budget':
            daily = budget.get('daily_spending') or {}
            _need(daily.get('schema') == 'daily-spending/v2' and daily.get('availability') == 'available' and
                  daily.get('currency') == 'CNY' and daily.get('basis') == 'owner_confirmed_numeric_cny_estimate' and
                  type(daily.get('numeric_scale')) is int and daily['numeric_scale'] == 1 and
                  daily.get('timezone') == 'Asia/Shanghai' and isinstance(daily.get('days'), list))
            coverage = daily.get('coverage') or {}
            _need(coverage.get('owner_verified') is True and type(coverage.get('owner_verified_scopes')) is int and
                  coverage['owner_verified_scopes'] > 0 and coverage.get('scope') == 'current_mapped_main_agent_native_turns')
            dates = [row.get('date') for row in daily['days']]
            _need(all(isinstance(day, str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}', day) for day in dates) and
                  len(dates) == len(set(dates)) and dates == sorted(dates) and daily.get('today') in dates)
            today = next(row for row in daily['days'] if row['date'] == daily['today'])
            _need(today.get('status') in ('partial', 'complete', 'unknown') and
                  (today.get('total') is None or _amount(today['total'])) and
                  (today.get('known_total_cny') is None or _amount(today['known_total_cny'])))
            degraded = bool(coverage.get('reasons')) or today.get('total') is None
    elif bare == '/bili':
        main = (value.get('bili') or {}).get('mainAgent')
        degraded = _native(main, 'recent_videos'); _need(isinstance(main.get('replies'), list))
    elif bare == '/live':
        live = value.get('live') or {}
        _need((live.get('autonomy') or {}).get('mode') == 'unified')
        degraded = _native(live.get('recentActivity'), 'episodes'); _budget(live.get('budget'))
    elif bare == '/activity/journal':
        _need(value.get('status') in ('ok', 'empty', 'not_started') and isinstance(value.get('days'), list))
        degraded = (value.get('freshness') or {}).get('status') == 'degraded'
    elif bare == '/memory':
        memory = value.get('memory') or {}
        _need((memory.get('availability') or {}).get('status') == 'available' and isinstance(memory.get('entries'), list))
    elif bare in ('/memory/search', '/memory/owners', '/memory/graph', '/memory/corpus'):
        _need(value.get('view') == 'management')
        if bare == '/memory/search':
            _need(value.get('read_only') is True and type(value.get('has_more')) is bool
                  and isinstance(value.get('hits'), list) and len(value['hits']) <= 1
                  and type(value.get('total')) is int and value['total'] >= len(value['hits']))
            degraded = value.get('truncated') is True
        elif bare == '/memory/owners':
            _need(isinstance(value.get('owners'), list))
        elif bare == '/memory/graph':
            _need(isinstance(value.get('nodes'), list) and isinstance(value.get('edges'), list))
        else:
            count = (value.get('stats') or {}).get('db')
            _need(type(count) is int and type(value.get('dbAfterMerge')) is int
                  and 0 <= value['dbAfterMerge'] <= count and type(value.get('mergeable')) is int
                  and 0 <= value['mergeable'] <= count - value['dbAfterMerge'])
    elif bare == '/memory/diary':
        diary = value.get('diary') or {}
        _need(diary.get('status') in ('ok', 'empty', 'partial', 'not_started'))
        degraded = diary['status'] == 'partial'
    elif bare == '/autonomy':
        autonomy = value.get('autonomy') or {}
        _need(autonomy.get('mode') == 'unified' and autonomy.get('status'))
        degraded = not all(autonomy.get(k) is True for k in ('scheduler_verified', 'consumer_verified'))
    elif bare == '/autonomy/settings':
        _need((value.get('settings') or {}).get('availability') == 'available')
    elif bare in ('/memes', '/tools', '/works', '/files'):
        _need(isinstance(value.get({'/memes':'groups', '/tools':'tools', '/works':'files', '/files':'files'}[bare]), list))
    elif bare == '/schedule':
        _need(value.get('mode') in ('unified', 'legacy') and isinstance(value.get('tasks'), list) and
              isinstance(value.get('reminders'), list))
    elif bare in ('/config', '/memes/config'):
        _need(isinstance(value.get('config'), dict))
    elif bare == '/persona':
        _need(isinstance(value.get('text'), str))
    elif bare == '/qq/backend':
        backend = value.get('backend') or {}
        _need(backend.get('schema') == 'qq-backend-selection/v1' and backend.get('selected') in ('napcat', 'snowluma') and
              isinstance(backend.get('revision'), str) and re.fullmatch(r'[a-f0-9]{64}', backend['revision']) and
              isinstance(backend.get('providers'), list) and
              type((backend.get('runtime_guard') or {}).get('ready')) is bool)
        _need(sum(row.get('provider') == backend['selected'] for row in backend['providers'] if isinstance(row, dict)) == 1)
        degraded = backend['runtime_guard']['ready'] is not True
    elif bare == '/qq/backend/status':
        backend = value.get('backend') or {}
        _need(backend.get('provider') in ('napcat', 'snowluma') and type(backend.get('verified')) is bool)
        degraded = backend['verified'] is not True or backend.get('status') != 'online'
    elif bare == '/qq/backend/health':
        backend = value.get('health') or {}
        _need(backend.get('provider') in ('napcat', 'snowluma') and
              all(backend.get(key) is True for key in ('online', 'good', 'logged_in', 'provider_matches', 'account_matches')))
    elif bare in ('/qq/profile', '/napcat/profile'):
        profile = value.get('profile') or {}
        _need(re.fullmatch(r'[1-9][0-9]{0,19}', str(profile.get('user_id', ''))) and isinstance(profile.get('nickname'), str))
    elif bare in ('/qq/friends', '/qq/groups'):
        _need(isinstance(value.get('friends' if bare.endswith('friends') else 'groups'), list))
    return 'degraded' if degraded else 'healthy'


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # urllib raises an HTTPError with the original response.


def local_origin(value):
    url = urllib.parse.urlsplit(value)
    _need(url.scheme == 'http' and url.hostname and not url.username and not url.password and
          not url.query and not url.fragment and url.path in ('', '/') and url.port and 1 <= url.port <= 65535)
    _need(url.hostname == 'localhost' or ipaddress.ip_address(url.hostname).is_loopback)
    return value.rstrip('/')


def _asset_state(route, headers, body):
    expected, marker = ASSETS[route]
    mime = headers.get('Content-Type', '').partition(';')[0].strip().lower()
    if mime != expected and not (expected == 'text/javascript' and mime == 'application/javascript'):
        return 'unavailable'
    if expected != 'text/html' and headers.get('X-Content-Type-Options', '').lower() != 'nosniff':
        return 'unavailable'
    return 'healthy' if marker in body else 'unavailable'


def check(base, routes=None, timeout=20):
    """Check all APIs and assets by default. Explicit subsets stay scoped."""
    base = local_origin(base)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    results, assets = [], []
    for route in (ROUTES + tuple(ASSETS) if routes is None else routes):
        static = route in ASSETS
        _need(static or route in ROUTES)
        start = time.monotonic()
        try:
            url = base + route if static else base + '/api' + route
            if route in ('/leisure', '/reply-times'):
                url = urllib.request.Request(url, headers={'Referer':base + '/lanya-panel.html',
                    'X-Lanya-Panel':'operator','Sec-Fetch-Site':'same-origin','Sec-Fetch-Dest':'empty'})
            with opener.open(url, timeout=timeout) as response:
                raw = response.read(8 * 1024 * 1024 + 1)
                _need(response.status == 200 and len(raw) <= 8 * 1024 * 1024)
                state = _asset_state(route, response.headers, raw) if static else validate(route, json.loads(raw))
        except urllib.error.HTTPError as error:
            error.close()
            state = 'unavailable'
        except Exception:
            # No raw exception, URL, account, file path, text or HTTP body escapes.
            state = 'unavailable'
        target = assets if static else results
        target.append(dict(route=route, state=state, seconds=round(time.monotonic() - start, 4)))
    return dict(schema='panel-health/v1', read_only=True,
                ok=all(row['state'] != 'unavailable' for row in results + assets), checks=results, assets=assets)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base-url', default='http://127.0.0.1:19388')
    args = parser.parse_args()
    try:
        report = check(args.base_url)
    except (ValueError, TypeError):
        report = dict(schema='panel-health/v1', ok=False, error='invalid_local_origin', read_only=True, checks=[], assets=[])
    print(json.dumps(report, ensure_ascii=True))
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
