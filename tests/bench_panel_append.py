"""Time repeated activity and spending reads on one synthetic growing session.

Uses only temporary data. Includes source validation and cache serialization,
excludes HTTP transport and rendering. Add --daily for a 30-day report with
fixture pricing. Requires zstandard and, for --daily, Node.js.
"""
import base64
import json
from pathlib import Path
import random
import statistics
import sys
import tempfile
import time

import zstandard

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import budget_reports
import panel_activity


def measure(rows=18000, runs=10):
    rng = random.Random(1)
    pack = zstandard.ZstdCompressor(level=1, write_checksum=True).compress
    results = {'activity': [], 'spending': []}

    def record(seq, kind, data):
        return json.dumps(dict(seq=seq, time=1000 + seq, type=kind, data=data)).encode() + b'\n'

    with tempfile.TemporaryDirectory(prefix='panel-append-') as directory:
        source = Path(directory) / 'session.v4.jsonl.zstd'
        session, preset = 'bench', 'Fixture'
        header = dict(type='session', version=4, id=session, cwd=directory, agentPreset=preset, isSeeded=False)
        with source.open('wb') as out:
            out.write(pack(json.dumps(header).encode() + b'\n'))
            for i in range(rows):
                text = base64.b64encode(rng.randbytes(768)).decode('ascii')
                data = {'content': text * 2}
                kind = 'user/message' if i % 10 == 0 else 'fixture'
                out.write(pack(record(i, kind, data)))

        initial = source.stat().st_size
        for turn in range(runs + 1):
            if turn:
                seq = rows + 2 * (turn - 1)
                call = dict(name='qq_decide', callId=f'call-{seq}', turn=turn, step=1,
                            arguments=json.dumps({'verdict': 'idle'}))
                with source.open('ab') as out:
                    out.write(pack(record(seq, 'user/message', {})))
                    out.write(pack(record(seq + 1, 'tool/call', call)))
            start = time.perf_counter()
            tools = panel_activity._native(source, session, directory, preset, 'primary', 0, 10**9)
            split = time.perf_counter()
            _, origins, _, _ = budget_reports._native_rows(source, session, directory, preset)
            end = time.perf_counter()
            assert len(tools) == turn and len(origins) == (rows + 9) // 10 + turn
            results['activity'].append((split - start) * 1000)
            results['spending'].append((end - split) * 1000)

    return dict(rows=rows, runs=runs, source_bytes=initial, **{
        name: dict(cold_ms=round(samples[0], 2), append_median_ms=round(statistics.median(samples[1:]), 2),
                   append_max_ms=round(max(samples[1:]), 2)) for name, samples in results.items()})


def measure_daily(rows=52000, runs=8):
    """Exercise both projections through the fixture's Node pricing process."""
    import math
    from test_budget_native_reports import NativeDailyReportTests

    fixture = NativeDailyReportTests()
    rng = random.Random(37)
    pack = zstandard.ZstdCompressor(level=1, write_checksum=True).compress

    def frame(seq, text=''):
        data = dict(seq=seq, type='fixture', time=fixture.now - 18904 + seq // 4, data={'text': text})
        return pack((json.dumps(data) + '\n').encode())

    def timed():
        start = time.perf_counter()
        value = fixture.report(days=30)
        duration = (time.perf_counter() - start) * 1000
        assert value['availability'] == 'available' and math.isclose(value['days'][-1]['total'], 0.03)
        return value, round(duration, 2)

    try:
        fixture.setUp()
        paths = []
        for role in ('private', 'group'):
            path, original = fixture.rows[role]
            assert fixture.root in path.parents and len(original) == 5
            target = path.with_suffix(path.suffix + '.zstd')
            with target.open('wb') as out:
                out.write(pack(path.read_bytes()))
                for seq in range(len(original) - 1, rows):
                    text = base64.b64encode(rng.randbytes(960)).decode('ascii')
                    out.write(frame(seq, text * 3))
            path.rename(path.with_suffix('.fixture'))
            paths.append(target)

        initial = sum(path.stat().st_size for path in paths)
        baseline, first = timed()
        samples = []
        for index in range(runs):
            with paths[index % 2].open('ab') as out:
                out.write(frame(rows + index // 2))
            current, elapsed = timed()
            assert baseline == current
            samples.append(elapsed)
        return dict(rows=2 * rows, runs=runs, source_bytes=initial, cold_ms=first,
                    append_median_ms=round(statistics.median(samples), 2), samples_ms=samples)
    finally:
        fixture.doCleanups()


if __name__ == '__main__':
    print(json.dumps(measure_daily() if '--daily' in sys.argv else measure()))
