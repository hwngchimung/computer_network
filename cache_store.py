"""One directory per absolute URL. Only one proxy process owns a cache root."""
import hashlib
import json
import os
import tempfile
import time
from email.utils import parsedate_to_datetime
from pathlib import Path


def digest(data):
    return hashlib.sha256(data).hexdigest()


def directives(value):
    # The lab uses token/number directives. Conflicting lifetimes are stale.
    result = {}
    for part in value.split(','):
        key, _, val = part.strip().partition('=')
        key = key.lower().strip()
        if key:
            result[key] = val.strip().strip('"') if key not in result else ''
    return result


def seconds(value, default=0):
    return int(value) if value.isascii() and value.isdecimal() and len(value) <= 10 else default


def can_store(headers):
    cc = directives(headers.get('cache-control', ''))
    return ('private' not in cc and 'no-store' not in cc and
            not {'set-cookie', 'vary', 'content-range'} & headers.keys())


def metadata(url, headers, body, elapsed):
    now = time.time()
    cc = directives(headers.get('cache-control', ''))
    ttl = seconds(cc.get('s-maxage', cc.get('max-age', '')))
    if 'no-cache' in cc:
        ttl = 0
    try:
        dt = parsedate_to_datetime(headers['date']).timestamp()
    except (KeyError, ValueError, TypeError, OverflowError, OSError):
        dt = now
    age = max(0, now - dt, seconds(headers.get('age', '0'), 2**31) + elapsed)
    fields = {k: v for k, v in headers.items() if k not in ('age', 'content-length')}
    return dict(url=url, headers=fields, stored_at=now, initial_age=age,
                ttl=ttl, bytes=len(body), sha256=digest(body))


def current_age(meta):
    return meta['initial_age'] + max(0, time.time() - meta['stored_at'])


def fresh(meta, request_cc):
    age = current_age(meta)
    if 'no-cache' in request_cc or age >= meta['ttl']:
        return False
    if 'max-age' in request_cc and age >= seconds(request_cc['max-age']):
        return False
    if 'min-fresh' in request_cc and age + seconds(request_cc['min-fresh']) >= meta['ttl']:
        return False
    return True


def replace_file(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        name = Path(temp.name)
        temp.write(data)
    try:
        os.replace(name, path)
    finally:
        name.unlink(missing_ok=True)


class Entry:
    def __init__(self, root, url):
        self.url = url
        self.path = Path(root) / digest(url.encode('ascii'))
        self.info = self.path / 'meta.json'
        self.data = self.path / 'body.bin'

    def read(self):
        try:
            meta = json.loads(self.info.read_text(encoding='utf-8'))
            body = self.data.read_bytes()
            if (meta['url'] == self.url and meta['bytes'] == len(body)
                    and meta['sha256'] == digest(body) and isinstance(meta['headers'], dict)
                    and all(isinstance(meta[k], (int, float)) for k in
                            ('stored_at', 'initial_age', 'ttl'))
                    and all(isinstance(v, str) for v in meta['headers'].values())):
                return meta, body
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return None

    def save(self, meta, body=None):
        self.path.mkdir(parents=True, exist_ok=True)
        # Commit metadata last. A crash between files becomes a checksum miss.
        if body is not None:
            replace_file(self.data, body)
        replace_file(self.info, (json.dumps(meta, indent=2) + '\n').encode())

    def discard(self):
        self.info.unlink(missing_ok=True)
        self.data.unlink(missing_ok=True)
