#!/usr/bin/env python3
"""Offline checks for the included lab capture and measurements (no dependencies)."""
import csv
import hashlib
import json
import struct
from pathlib import Path

from benchmark import MODES, summarize
from chart import chart

ROOT = Path(__file__).resolve().parent / 'evidence'


def verify_capture():
    folder = ROOT / 'trace'
    # This recording is classic PCAP, Ethernet, IPv4, TCP, loopback, no retransmissions.
    # For arbitrary captures use Wireshark (reassembly, several link types, etc.).
    with (folder / 'lab.pcap').open('rb') as source:
        magic, major, minor, _, _, _, kind = struct.unpack('<IHHIIII', source.read(24))
        assert (magic, major, minor, kind) == (0xa1b2c3d4, 2, 4, 1)
        segments = []
        while head := source.read(16):
            _, _, size, total = struct.unpack('<IIII', head)
            raw = source.read(size)
            assert len(raw) == size == total and raw[12:14] == b'\x08\x00'
            ip = raw[14:]
            assert ip[9] == 6 and ip[12:20] == b'\x7f\x00\x00\x01' * 2
            tcp = ip[(ip[0] & 15) * 4: int.from_bytes(ip[2:4], 'big')]
            src, dst = struct.unpack('!HH', tcp[:4])
            assert {src, dst} & {8000, 8080}
            segments.append((src, dst, tcp[(tcp[12] >> 4) * 4:]))
    assert len(segments) == 58
    assert all(8000 not in (s,d) for s,d,_ in segments[24:36])
    assert [n for n,(s,d,b) in enumerate(segments,1) if b.startswith(b'GET ')] == [4,9,28,40,45]
    packets = {n: b for n,(_,_,b) in enumerate(segments,1)}
    for i, expected in [(11,b'200 OK'), (18,b'X-Cache: MISS'), (30,b'X-Cache: HIT'),
                        (45,b'if-none-match:'), (45,b'if-modified-since:'),
                        (47,b'304 Not Modified'), (52,b'X-Cache: REVALIDATED')]:
        assert expected in packets[i], (i, expected)
    assert packets[47].endswith(b'\r\n\r\n')
    assert sum(len(b) for s,_,b in segments if s == 8000) == 306 + 217
    meta_path, = (folder/'cache').glob('*/meta.json')
    meta = json.loads(meta_path.read_text(encoding='utf-8'))
    body = meta_path.with_name('body.bin').read_bytes()
    assert hashlib.sha256(body).hexdigest() == meta['sha256']
    assert all(packets[i] == body for i in (13,20,32,54))
    assert meta['headers']['etag'].encode() in packets[45]
    assert meta['headers']['last-modified'].encode() in packets[45]
    print('OK  58 frames, 3 client GET, 2 origin GET, 304 in #47, cache matches 4 bodies')


def verify_benchmark():
    folder = ROOT / 'benchmark'
    info = json.loads((folder/'summary.json').read_text(encoding='utf-8'))
    with (folder/'samples.csv').open(encoding='utf-8') as file:
        rows = list(csv.DictReader(file))
    for row in rows:
        row['latency_ms'] = float(row['latency_ms'])
        for k in ('origin_http_bytes','origin_body_bytes','client_body_bytes'):
            row[k] = int(row[k])
        assert row['latency_ms'] > 0 and row['client_body_bytes'] == 65536
        assert row['path'] == '/' + info['schedule'][int(row['step'])-1]
        assert int(row['no_cache']) == (int(row['step']) == info['force_validation_step'])
    assert len(rows) == 80
    assert [summarize(rows, mode) for mode in MODES] == info['summary']
    with (folder/'summary.csv').open(encoding='utf-8') as file:
        assert list(csv.DictReader(file)) == [{k:str(v) for k,v in s.items()} for s in info['summary']]
    expected = chart(info['summary'], info['rounds'], info['delay_ms'])
    assert (folder/'benchmark.svg').read_text(encoding='utf-8') == expected
    print('OK  80 samples, CSV, JSON and SVG agree')


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('Run without -O')
    verify_capture()
    verify_benchmark()
