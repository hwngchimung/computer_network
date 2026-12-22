"""Shared local fixture. No subprocesses or Internet access required by servers."""
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import mkdtemp
from threading import Thread

from origin_demo import Origin
from proxy import Proxy


def output_dir(path, prefix):
    if path:
        folder = Path(path)
        folder.mkdir(parents=True, exist_ok=False)
    else:
        Path('runs').mkdir(exist_ok=True)
        folder = Path(mkdtemp(prefix=prefix + '-', dir='runs'))
    return folder


@contextmanager
def servers(cache, delay=80, origin_port=0, proxy_port=0):
    with ExitStack() as stack:
        origin = stack.enter_context(Origin(origin_port, delay, quiet=True))
        proxy = stack.enter_context(Proxy(proxy_port, origin.server_port, cache, quiet=True))
        for server in (origin, proxy):
            worker = Thread(target=server.serve_forever, args=(0.05,), daemon=True)
            worker.start()
            stack.callback(worker.join)
            stack.callback(server.shutdown)
        yield origin, proxy
