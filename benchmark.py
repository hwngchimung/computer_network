#!/usr/bin/env python3
"""Paired cold-start benchmark. Both modes use the same HTTP proxy."""
import argparse
import csv
import http.client
import json
import math
import platform
import statistics
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from chart import chart
from lab import output_dir, servers

SCHEDULE = ('a', 'b', 'a', 'b', 'a', 'a', 'b', 'b', 'a', 'b')
MODES = ('No Cache', 'Caching Proxy')


def get(proxy, origin, path, force=False):
    headers = {'Cache-Control': 'no-cache'} if force else {}
    conn = http.client.HTTPConnection('127.0.0.1', proxy.server_port, timeout=30)
    target = f'http://127.0.0.1:{origin.server_port}/{path}'
    count = len(origin.events)
    try:
        start = time.perf_counter_ns()
        conn.request('GET', target, headers=headers)
        response = conn.getresponse()
        body = response.read()
        ms = (time.perf_counter_ns() - start) / 1e6
    finally:
        conn.close()
    status = response.getheader('X-Origin-Status')
    events = origin.events[count:]
    if (response.status != 200 or len(body) != 65536 or
            not body.startswith(f'HTTP Cache Lab | /{path} | version 1\n'.encode()) or
            [str(e['status']) for e in events] != ([] if status == 'NONE' else [status])):
        raise RuntimeError('Unexpected response or origin activity')
    fields = dict(latency_ms=round(ms, 6), x_cache=response.getheader('X-Cache'),
                  client_status=response.status, origin_status=status,
                  origin_http_bytes=int(response.getheader('X-Origin-HTTP-Bytes')),
                  origin_body_bytes=int(response.getheader('X-Origin-Body-Bytes')),
                  client_body_bytes=len(body))
    if fields['origin_body_bytes'] != sum(e['body_bytes'] for e in events):
        raise RuntimeError('Origin byte counter mismatch')
    return fields


def summarize(rows, mode):
    rows = [r for r in rows if r['mode'] == mode]
    ms = sorted(r['latency_ms'] for r in rows)
    states = Counter(r['x_cache'] for r in rows)
    n = len(ms)
    result = dict(mode=mode, n=n, hits=states['HIT'], revalidated=states['REVALIDATED'],
                  misses=states['MISS'], bypass=states['BYPASS'],
                  hit_pct=100 * states['HIT'] / n,
                  revalidated_pct=100 * states['REVALIDATED'] / n,
                  origin_requests=sum(r['origin_status'] != 'NONE' for r in rows),
                  avg_ms=round(statistics.mean(ms), 4),
                  p50_ms=round(statistics.median(ms), 4),
                  p95_ms=round(ms[math.ceil(.95*n)-1], 4))
    for key in ('origin_http_bytes', 'origin_body_bytes', 'client_body_bytes'):
        result[key] = sum(r[key] for r in rows)
    return result


def write_csv(path, data):
    with path.open('w', newline='', encoding='utf-8') as file:
        writer = csv.DictWriter(file, fieldnames=data[0])
        writer.writeheader()
        writer.writerows(data)


def run(rounds, delay, folder):
    rows = []
    started = datetime.now(timezone.utc).isoformat()
    with TemporaryDirectory(prefix='cache-bench-') as temp:
        with servers(temp, delay) as (origin, proxy):
            for round_no in range(1, rounds + 1):
                for mode in (MODES if round_no % 2 else MODES[::-1]):
                    proxy.enabled = mode == MODES[1]
                    proxy.root = Path(temp) / str(round_no)
                    for step, path in enumerate(SCHEDULE, 1):
                        fields = get(proxy, origin, path, step == 6)
                        rows.append(dict(mode=mode, round=round_no, step=step,
                                         path='/' + path, no_cache=int(step == 6), **fields))
                    print(f'Round {round_no}/{rounds} · {mode}', flush=True)
    summary = [summarize(rows, mode) for mode in MODES]
    write_csv(folder / 'samples.csv', rows)
    write_csv(folder / 'summary.csv', summary)
    run_info = dict(started_utc=started, os=platform.platform(), python=platform.python_version(),
                    rounds=rounds, delay_ms=delay, schedule=SCHEDULE,
                    force_validation_step=6, summary=summary)
    (folder / 'summary.json').write_text(json.dumps(run_info, indent=2) + '\n', encoding='utf-8')
    (folder / 'benchmark.svg').write_text(chart(summary, rounds, delay), encoding='utf-8')
    for s in summary:
        print(f"{s['mode']:13} n={s['n']}  HIT={s['hit_pct']:.1f}%  "
              f"304={s['revalidated_pct']:.1f}%  avg/p50/p95={s['avg_ms']:.2f}/"
              f"{s['p50_ms']:.2f}/{s['p95_ms']:.2f} ms  "
              f"origin={s['origin_http_bytes']} B HTTP  body={s['origin_body_bytes']} B")
    print('Output:', folder)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rounds', type=int, default=4)
    parser.add_argument('--delay-ms', type=int, default=80)
    parser.add_argument('--out', help='a NEW directory, defaults to runs/bench-...')
    args = parser.parse_args()
    if args.rounds < 1 or args.delay_ms < 0:
        parser.error('rounds > 0, delay >= 0')
    run(args.rounds, args.delay_ms, output_dir(args.out, 'bench'))
