#!/usr/bin/env python3
"""Run curl against a clean proxy. --three limits the run to the PCAP exercise."""
import argparse
import json
import os
import shlex
import shutil
import signal
import subprocess
import time
from contextlib import contextmanager, nullcontext

from lab import output_dir, servers


@contextmanager
def capture(folder, port, origin):
    cmd = ['tcpdump', '-i', 'lo', '-nn', '-U', '-s', '0', '-w', '-',
           f'tcp port {port} or tcp port {origin}']
    with (folder / 'lab.pcap').open('wb') as out:
        proc = subprocess.Popen(cmd, stdout=out, stderr=subprocess.PIPE, text=True,
                                env={**os.environ, 'LC_ALL': 'C'})
        lines = [shlex.join(cmd) + ' > lab.pcap\n']
        try:
            for line in proc.stderr:
                lines.append(line)
                if 'listening on' in line:
                    break
            else:
                raise RuntimeError(''.join(lines) + 'See README for unprivileged capture.')
            yield
        finally:
            time.sleep(0.7)
            if proc.poll() is None:
                proc.send_signal(signal.SIGINT)
            _, rest = proc.communicate(timeout=12)
            lines.append(rest)
            (folder / 'tcpdump.txt').write_text(''.join(lines), encoding='utf-8')
        if proc.returncode:
            raise RuntimeError(''.join(lines))


def run(args):
    if not shutil.which('curl'):
        raise SystemExit('Install curl first.')
    folder = output_dir(args.out, 'demo')
    with servers(folder / 'cache', args.delay_ms, args.origin_port, args.proxy_port) as (origin, proxy):
        base = f'http://127.0.0.1:{origin.server_port}'
        endpoint = f'http://127.0.0.1:{proxy.server_port}'
        log = []
        print(f'Proxy {endpoint} | Origin {base} | {folder}', flush=True)

        def show(label, path, expected, upstream, extra=(), direct=False, status=200):
            if args.step:
                input(f'\nEnter → {label}  ')
            cmd = ['curl', '-q', '-sS', '-i', '--max-time', '25', '--noproxy',
                   '*' if direct else '']
            if not direct:
                cmd += ['-x', endpoint]
            cmd += [*extra, base + path]
            start = len(origin.events)
            proc = subprocess.run(cmd, capture_output=True, check=False)
            if proc.returncode:
                raise RuntimeError(proc.stderr.decode(errors='replace'))
            head, sep, data = proc.stdout.partition(b'\r\n\r\n')
            text = head.decode('latin1').replace('\r\n', '\n')
            fields = {key.lower(): value.strip() for key, value in
                      (line.split(':', 1) for line in text.splitlines()[1:])}
            events = origin.events[start:]
            if (not sep or int(text.split()[1]) != status or fields.get('x-cache') != expected
                    or [e['status'] for e in events] != upstream
                    or (status == 304 and data)):
                raise RuntimeError(f'{label}: unexpected HTTP exchange {text}\n{events}')
            detail = json.dumps(events, ensure_ascii=False)
            block = (f'--- {label} ---\n$ {shlex.join(cmd)}\n{text}\n\n'
                     f'{data.decode()}[origin GET] {detail}\n')
            print(block, flush=True)
            log.append(block)
            (folder / 'curl.txt').write_text('\n'.join(log), encoding='utf-8')
            return fields, data

        force = ('-H', 'Cache-Control: no-cache')
        with (capture(folder, proxy.server_port, origin.server_port)
              if args.capture else nullcontext()):
            headers, v1 = show('1. MISS', '/article', 'MISS', [200])
            _, hit = show('2. HIT', '/article', 'HIT', [])
            _, reused = show('3. REVALIDATED', '/article', 'REVALIDATED', [304], force)
            if v1 != hit or v1 != reused or not v1:
                raise RuntimeError('Cached bytes differ')
        if not args.three:
            show('4. Client 304', '/article', 'BYPASS', [304],
                 ('-H', 'If-None-Match: ' + headers['etag']), status=304)
            show('5a. Update origin', '/change', None, [], ('-X', 'POST'), direct=True)
            updated, v2 = show('5b. REFRESH', '/article', 'REFRESH', [200], force)
            if v1 == v2 or headers['etag'] == updated['etag']:
                raise RuntimeError('Content change not detected')
            show('6. HIT v2', '/article', 'HIT', [])
            show('7a. Last-Modified only', '/time', 'MISS', [200])
            show('7b. If-Modified-Since', '/time', 'REVALIDATED', [304])
            show('8. no-store', '/secret', 'BYPASS', [200])
        print(f'OK | {folder / "curl.txt"} | cache: {folder / "cache"}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--step', action='store_true', help='pause before each curl command')
    parser.add_argument('--three', action='store_true', help='only MISS, HIT and revalidation')
    parser.add_argument('--capture', action='store_true', help='capture first three with tcpdump on Linux')
    parser.add_argument('--origin-port', type=int, default=8000)
    parser.add_argument('--proxy-port', type=int, default=8080)
    parser.add_argument('--delay-ms', type=int, default=80)
    parser.add_argument('--out', help='a NEW directory, otherwise runs/demo-... is created')
    args = parser.parse_args()
    if args.delay_ms < 0:
        parser.error('delay must be nonnegative')
    try:
        run(args)
    except (OSError, RuntimeError) as exc:
        raise SystemExit(f'{exc}\nUse a new --out and free ports (--origin-port 0 --proxy-port 0).')
