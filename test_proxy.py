import csv
import http.client
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from benchmark import MODES, run
from cache_store import Entry, fresh, metadata
from lab import servers


class LabTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        context = servers(self.root, delay=5)
        self.origin, self.proxy = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        self.base = f'http://127.0.0.1:{self.origin.server_port}'

    def request(self, path='/article', headers=None, method='GET', direct=False):
        conn = http.client.HTTPConnection('127.0.0.1',
            self.origin.server_port if direct else self.proxy.server_port, timeout=25)
        try:
            target = path if direct or '://' in path else self.base + path
            conn.request(method, target, headers=headers or {})
            res = conn.getresponse()
            data = res.read()
            return res.status, res.headers, data
        finally:
            conn.close()

    def test_get_disk_hit(self):
        _, head, body = self.request()
        self.assertEqual(head['X-Cache'], 'MISS')
        entry = Entry(self.root, self.base + '/article')
        self.assertEqual(entry.data.read_bytes(), body)
        self.assertEqual(json.loads(entry.info.read_text())['headers']['etag'], head['ETag'])
        status, second, data = self.request()
        self.assertEqual((status, second['X-Cache'], second['X-Origin-HTTP-Bytes'], data),
                         (200, 'HIT', '0', body))
        self.assertEqual(len(self.origin.events), 1)

    def test_across_restart(self):
        self.request()
        from proxy import Proxy
        from threading import Thread
        with Proxy(0, self.origin.server_port, self.root, quiet=True) as other:
            task = Thread(target=other.serve_forever, args=(.05,), daemon=True)
            task.start()
            original, self.proxy = self.proxy, other
            try:
                self.assertEqual(self.request()[1]['X-Cache'], 'HIT')
            finally:
                self.proxy = original
                other.shutdown()
                task.join()

    def test_conditional_both(self):
        _, h, body = self.request()
        status, h2, data = self.request(headers={'Cache-Control': 'no-cache'})
        self.assertEqual((status, h2['X-Cache'], h2['X-Origin-Status'], data),
                         (200, 'REVALIDATED', '304', body))
        event = self.origin.events[-1]
        self.assertEqual((event['if_none_match'], event['if_modified_since']),
                         (h['ETag'], h['Last-Modified']))
        self.assertEqual(h2['X-Origin-Body-Bytes'], '0')
        self.assertGreater(int(h2['X-Origin-HTTP-Bytes']), 0)
        self.assertEqual(self.request()[1]['X-Cache'], 'HIT')

    def test_client_validator_and_precedence(self):
        _, h, _ = self.request()
        status, reply, data = self.request(headers={'If-None-Match': 'W/' + h['ETag']})
        self.assertEqual((status, reply['X-Cache'], data), (304, 'BYPASS', b''))
        status, _, _ = self.request(headers={'If-None-Match': '"different"',
                                               'If-Modified-Since': h['Last-Modified']})
        self.assertEqual(status, 200)

    def test_stale_last_modified_only(self):
        self.request('/time')
        self.assertEqual(self.request('/time')[1]['X-Cache'], 'REVALIDATED')
        self.assertIsNone(self.origin.events[-1]['if_none_match'])
        self.assertIsNotNone(self.origin.events[-1]['if_modified_since'])

    def test_modified(self):
        _, h, old = self.request()
        self.request('/change', method='POST', direct=True)
        self.assertEqual(self.request()[2], old)  # fresh until checked
        status, h2, new = self.request(headers={'Cache-Control': 'max-age=0'})
        self.assertEqual((status, h2['X-Cache'], h2['X-Origin-Status']), (200, 'REFRESH', '200'))
        self.assertNotEqual(h['ETag'], h2['ETag'])
        self.assertIn(b'version 2', new)
        self.assertEqual(self.request()[2], new)

    def test_no_store_private_vary(self):
        for path in ('/secret', '/private', '/vary'):
            for _ in range(2):
                self.assertEqual(self.request(path)[1]['X-Cache'], 'BYPASS')
        self.assertFalse(list(self.root.iterdir()))

    def test_response_no_cache(self):
        self.assertEqual(self.request('/validate')[1]['X-Cache'], 'MISS')
        self.assertEqual(self.request('/validate')[1]['X-Cache'], 'REVALIDATED')

    def test_chunked(self):
        _, header, data = self.request('/chunked')
        self.assertNotIn('Transfer-Encoding', header)
        self.assertEqual(int(header['Content-Length']), len(data))
        self.assertEqual(data, b'HTTP Cache Lab | /chunked | version 1\n')
        self.assertEqual(self.request('/chunked')[2], data)
        self.assertEqual(len(self.origin.events), 1)

    def test_request_bypass(self):
        for name, value in [('Cache-Control', 'no-store'), ('Cookie', 'theme=blue'),
                            ('Authorization', 'lab'), ('Range', 'bytes=0-1')]:
            self.assertEqual(self.request(headers={name: value})[1]['X-Cache'], 'BYPASS')
        self.assertFalse(list(self.root.iterdir()))

    def test_query_key(self):
        a = self.request('/article?id=1')
        b = self.request('/article?id=2')
        self.assertNotEqual(a[2], b[2])
        self.assertEqual(len(list(self.root.iterdir())), 2)

    def test_corrupted_disk(self):
        data = self.request()[2]
        entry = Entry(self.root, self.base + '/article')
        entry.data.write_bytes(b'x' * len(data))
        self.assertEqual(self.request()[2], data)
        entry.info.write_text('{', encoding='utf-8')
        self.assertEqual(self.request()[1]['X-Cache'], 'MISS')
        self.assertEqual(len(self.origin.events), 3)

    def test_burst(self):
        with ThreadPoolExecutor(6) as pool:
            replies = list(pool.map(lambda _: self.request(), range(6)))
        self.assertEqual(len(self.origin.events), 1)
        self.assertEqual(sum(h['X-Cache'] == 'HIT' for _, h, _ in replies), 5)
        self.assertEqual(len(set(data for _, _, data in replies)), 1)

    def test_refuse_outside_lab(self):
        self.assertEqual(self.request('http://127.0.0.1:1/test')[0], 403)
        self.assertEqual(self.request('https://example.invalid/')[0], 400)
        self.assertEqual(self.request(method='CONNECT')[0], 501)
        self.assertEqual(self.request(method='POST')[0], 501)

    def test_not_found(self):
        self.assertEqual(self.request('/missing')[0], 404)
        self.assertFalse(list(self.root.iterdir()))

    def test_cache_disabled(self):
        self.proxy.enabled = False
        for _ in range(2):
            h = self.request()[1]
            self.assertEqual(h['X-Cache'], 'BYPASS')
            self.assertGreater(int(h['X-Origin-HTTP-Bytes']), int(h['X-Origin-Body-Bytes']))
        self.assertEqual(len(self.origin.events), 2)
        self.assertFalse(list(self.root.iterdir()))


class OtherTests(unittest.TestCase):
    def test_age_and_lifetime(self):
        headers = {'cache-control': 'max-age=120, s-maxage=20', 'age': '40'}
        self.assertFalse(fresh(metadata('url', headers, b'1', 0), {}))
        self.assertFalse(fresh(metadata('url', {}, b'1', 0), {}))

    def test_benchmark(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            run(1, 1, folder)
            with (folder / 'summary.csv').open() as output:
                a, b = list(csv.DictReader(output))
            self.assertEqual((a['mode'], b['mode']), MODES)
            self.assertEqual((a['bypass'], b['hits'], b['misses'], b['revalidated']),
                             ('10', '7', '2', '1'))
            self.assertEqual(int(a['origin_body_bytes']), 5 * int(b['origin_body_bytes']))
            self.assertEqual(a['client_body_bytes'], b['client_body_bytes'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
