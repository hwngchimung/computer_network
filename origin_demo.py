#!/usr/bin/env python3
"""HTTP/1.1 origin for the caching lab. Only listens on loopback."""
import argparse
import hashlib
import threading
import time
from email.utils import formatdate, parsedate_to_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit


def http_time(value):
    try:
        dt = parsedate_to_datetime(value)
        if dt.tzinfo is not None:
            return dt.timestamp()
    except (TypeError, ValueError, OverflowError, OSError):
        pass
    return None


def matches(headers, etag, modified):
    # RFC 9110 §13.2.2: If-None-Match takes priority even if the tag differs.
    if 'If-None-Match' in headers:
        tags = [s.strip().removeprefix('W/') for s in headers['If-None-Match'].split(',')]
        return '*' in tags or (etag is not None and etag in tags)
    stamp = http_time(headers.get('If-Modified-Since'))
    return stamp is not None and modified <= stamp


class Origin(ThreadingHTTPServer):
    def __init__(self, port=8000, delay_ms=80, quiet=False):
        self.lock = threading.Lock()
        self.version = 1
        self.modified = int(time.time()) - 2
        self.delay = delay_ms / 1000
        self.quiet = quiet
        self.events = []
        super().__init__(('127.0.0.1', port), OriginHandler)


class OriginHandler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    server_version = 'LabOrigin/1.0'
    sys_version = ''

    def log_message(self, *_):
        pass

    def do_POST(self):
        if self.path != '/change' or self.headers.get('Content-Length', '0') != '0':
            return self.send_error(400, 'Use POST /change with an empty body')
        with self.server.lock:
            # HTTP-date has one-second precision. Keep dates increasing, never in the future.
            time.sleep(max(0, self.server.modified + 1 - time.time()))
            self.server.version += 1
            self.server.modified = int(time.time())
            body = f'Origin switched to v{self.server.version}\n'.encode()
        self.send_response(200)
        self.send_header('Content-Type', 'text/plain')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Connection', 'close')
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlsplit(self.path).path
        if path not in ('/article', '/time', '/secret', '/private', '/chunked',
                        '/a', '/b', '/validate', '/vary'):
            return self.send_error(404)
        time.sleep(self.server.delay)
        with self.server.lock:
            version, modified = self.server.version, self.server.modified
        control = {'/time': 'public, max-age=0', '/secret': 'no-store',
                   '/private': 'private, max-age=60', '/validate': 'no-cache'
                   }.get(path, 'public, max-age=120')
        body = f'HTTP Cache Lab | {self.path} | version {version}\n'.encode()
        if path in ('/a', '/b'):
            body = body.ljust(64 * 1024, path[-1:].encode())
        etag = None if path == '/time' else '"' + hashlib.sha256(body).hexdigest()[:16] + '"'
        status = 304 if matches(self.headers, etag, modified) else 200
        event = {'target': self.path, 'if_none_match': self.headers.get('If-None-Match'),
                 'if_modified_since': self.headers.get('If-Modified-Since'),
                 'status': status, 'body_bytes': 0 if status == 304 else len(body)}
        with self.server.lock:
            self.server.events.append(event)
        if not self.server.quiet:
            print('ORIGIN', event, flush=True)
        self.send_response(status)
        if etag:
            self.send_header('ETag', etag)
        self.send_header('Last-Modified', formatdate(modified, usegmt=True))
        self.send_header('Cache-Control', control)
        if path == '/vary':
            self.send_header('Vary', 'Accept-Language')
        self.send_header('Connection', 'close')
        if status == 304:
            self.end_headers()
            return
        self.send_header('Content-Type', 'text/plain; charset=utf-8')
        if path == '/chunked':
            self.send_header('Transfer-Encoding', 'chunked')
            self.end_headers()
            for chunk in (body[:10], body[10:]):
                self.wfile.write(f'{len(chunk):x}\r\n'.encode() + chunk + b'\r\n')
            self.wfile.write(b'0\r\n\r\n')
        else:
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8000)
    parser.add_argument('--delay-ms', type=int, default=80)
    args = parser.parse_args()
    if args.delay_ms < 0:
        parser.error('delay must be nonnegative')
    with Origin(args.port, args.delay_ms) as server:
        print(f'Origin http://127.0.0.1:{server.server_port}/article  delay={args.delay_ms}ms', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
