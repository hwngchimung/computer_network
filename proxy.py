#!/usr/bin/env python3
"""Small HTTP/1.1 GET-only forward proxy. One process per cache directory."""
import argparse
import http.client
import socket
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from cache_store import Entry, can_store, current_age, directives, fresh, metadata

LIMIT = 8 * 1024 * 1024
HOP = {'connection', 'keep-alive', 'proxy-connection', 'te', 'trailer',
       'transfer-encoding', 'upgrade', 'proxy-authorization', 'proxy-authenticate'}
DIAG = {'x-cache', 'x-origin-status', 'x-origin-http-bytes', 'x-origin-body-bytes'}
PERSONAL = {'authorization', 'cookie', 'range', 'if-match', 'if-none-match',
            'if-modified-since', 'if-unmodified-since', 'if-range'}


def end_to_end(message):
    remove = HOP | DIAG | {'host', 'content-length'}
    for value in message.get_all('Connection', []):
        remove.update(s.strip().lower() for s in value.split(','))
    fields = {}
    for key, val in message.items():
        key = key.lower()
        if key not in remove:
            if '\n' in val or '\r' in val:
                raise ValueError('invalid header')
            fields[key] = (fields[key] + ', ' if key in fields else '') + val
    return fields


class Meter:
    """Count octets actually read by http.client, including the HTTP head."""
    def __init__(self, reader):
        self.reader = reader
        self.count = 0

    def read(self, *args):
        data = self.reader.read(*args)
        self.count += len(data)
        return data

    def readline(self, *args):
        data = self.reader.readline(*args)
        self.count += len(data)
        return data

    def close(self):
        self.reader.close()


class MeasuredResponse(http.client.HTTPResponse):
    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        self.fp = self.meter = Meter(self.fp)


@dataclass
class Response:
    status: int
    headers: dict
    body: bytes
    origin_status: int | None
    http_bytes: int
    body_bytes: int
    elapsed: float
    cookies: tuple = ()


def fetch(target, headers):
    host, port, path = target
    started = time.monotonic()
    conn = http.client.HTTPConnection(host, port, timeout=12)
    conn.response_class = MeasuredResponse
    try:
        conn.request('GET', path, headers={**headers, 'connection': 'close'})
        with conn.getresponse() as response:
            if response.getheader('Transfer-Encoding', '').lower() not in ('', 'chunked'):
                raise ValueError('unsupported transfer coding')
            expected = response.length
            if expected is not None and expected > LIMIT:
                raise ValueError('object too large')
            body = response.read(LIMIT + 1)
            if len(body) > LIMIT or (expected is not None and len(body) != expected):
                raise ValueError('oversized or incomplete body')
            return Response(response.status, end_to_end(response.headers), body, response.status,
                            response.meter.count, len(body), time.monotonic() - started,
                            tuple(response.headers.get_all('Set-Cookie', [])))
    finally:
        conn.close()


class Proxy(ThreadingHTTPServer):
    request_queue_size = 32

    def __init__(self, port=8080, origin_port=8000, cache='cache', enabled=True,
                 allow=(), quiet=False):
        self.allowed = {('127.0.0.1', origin_port), ('localhost', origin_port), *allow}
        self.root = Path(cache)
        self.enabled = enabled
        self.quiet = quiet
        # Striped locks limit memory while serializing refreshes of the same URL.
        self.locks = [threading.Lock() for _ in range(64)]
        super().__init__(('127.0.0.1', port), Handler)

    def resolve(self, target, url, headers):
        request_cc = directives(headers.get('cache-control', ''))
        if not self.enabled or 'no-store' in request_cc or PERSONAL & headers.keys():
            return 'BYPASS', fetch(target, headers)
        if 'no-cache' in headers.get('pragma', '').lower():
            request_cc['no-cache'] = ''
        entry = Entry(self.root, url)
        with self.locks[hash(url) % len(self.locks)]:
            cached = entry.read()
            conditional = {}
            if cached:
                meta, body = cached
                old = meta['headers']
                if fresh(meta, request_cc):
                    fields = {**old, 'age': str(int(current_age(meta)))}
                    return 'HIT', Response(200, fields, body, None, 0, 0, 0)
                if 'etag' in old:
                    conditional['if-none-match'] = old['etag']
                if 'last-modified' in old:
                    conditional['if-modified-since'] = old['last-modified']
            reply = fetch(target, {**headers, **conditional})
            if reply.status == 304:
                if not cached or not conditional:
                    raise ValueError('unsolicited 304')
                tag = reply.headers.get('etag')
                if tag and 'etag' in old and tag.removeprefix('W/') != old['etag'].removeprefix('W/'):
                    raise ValueError('unexpected validator')
                merged = {**old, **reply.headers}
                meta = metadata(url, merged, body, reply.elapsed)
                if can_store(merged):
                    entry.save(meta)
                else:
                    entry.discard()
                reply.headers = {**meta['headers'], 'age': str(int(current_age(meta)))}
                reply.status, reply.body = 200, body
                return 'REVALIDATED', reply
            if reply.status == 200 and can_store(reply.headers):
                meta = metadata(url, reply.headers, reply.body, reply.elapsed)
                entry.save(meta, reply.body)
                reply.headers['age'] = str(int(current_age(meta)))
                return 'REFRESH' if cached else 'MISS', reply
            if cached and reply.status in (200, 404, 410):
                entry.discard()
            return 'BYPASS', reply


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    timeout = 15

    def log_message(self, *_):
        pass

    def do_GET(self):
        self.close_connection = True
        try:
            uri = urlsplit(self.path)
            if (uri.scheme != 'http' or not uri.hostname or uri.username is not None or
                    uri.fragment or 'Transfer-Encoding' in self.headers or
                    self.headers.get('Content-Length', '0') != '0'):
                raise ValueError
            host, port = uri.hostname, uri.port if uri.port is not None else 80
            path = (uri.path or '/') + (('?' + uri.query) if uri.query else '')
            url = f'http://{host}:{port}{path}'
            headers = end_to_end(self.headers)
        except ValueError:
            return self.send_error(400, 'Expected absolute HTTP URL and empty GET body')
        if (host, port) not in self.server.allowed:
            return self.send_error(403, 'Origin outside lab allowlist')
        try:
            state, reply = self.server.resolve((host, port, path), url, headers)
        except (TimeoutError, socket.timeout):
            return self.send_error(504)
        except (http.client.HTTPException, OSError, ValueError) as exc:
            if not self.server.quiet:
                print('Upstream or disk error:', exc, flush=True)
            return self.send_error(502)
        if not self.server.quiet:
            print(f'{state:<12} GET {url}  origin={reply.origin_status or "-"}  '
                  f'client={reply.status}  origin_http={reply.http_bytes} B', flush=True)
        self.send_response_only(reply.status)
        for key, val in reply.headers.items():
            if key != 'set-cookie':
                self.send_header({'etag': 'ETag'}.get(key, key.title()), val)
        for val in reply.cookies:
            self.send_header('Set-Cookie', val)
        self.send_header('Via', '1.1 cache-lab')
        self.send_header('X-Cache', state)
        self.send_header('X-Origin-Status', str(reply.origin_status or 'NONE'))
        self.send_header('X-Origin-HTTP-Bytes', str(reply.http_bytes))
        self.send_header('X-Origin-Body-Bytes', str(reply.body_bytes))
        if reply.status not in (204, 304):
            self.send_header('Content-Length', str(len(reply.body)))
        self.send_header('Connection', 'close')
        self.end_headers()
        self.wfile.write(reply.body)

    def do_CONNECT(self):
        self.send_error(501, 'HTTP GET only, CONNECT is disabled')

    do_POST = do_HEAD = do_PUT = do_DELETE = do_CONNECT


def destination(value):
    try:
        host, port = value.rsplit(':', 1)
        if not host or not 0 < int(port) < 65536:
            raise ValueError
        return host.lower(), int(port)
    except ValueError:
        raise argparse.ArgumentTypeError('Specify host:port') from None


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8080)
    parser.add_argument('--origin-port', type=int, default=8000)
    parser.add_argument('--cache-dir', default='cache')
    parser.add_argument('--no-cache', action='store_true', help='disable storage and lookup')
    parser.add_argument('--allow', action='append', type=destination, default=[], metavar='HOST:PORT')
    args = parser.parse_args()
    with Proxy(args.port, args.origin_port, args.cache_dir, not args.no_cache, args.allow) as server:
        print(f'Proxy http://127.0.0.1:{server.server_port}  cache={server.enabled}  '
              f'allowed={sorted(server.allowed)}', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
