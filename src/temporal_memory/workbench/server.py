"""Local read-only workbench, preserving the standalone review service."""
import argparse
from functools import cached_property
from http.server import ThreadingHTTPServer
from importlib.resources import files
import json
import mimetypes
from pathlib import Path
from urllib.parse import urlsplit, parse_qs, unquote
import webbrowser

from temporal_memory.review.data import ReviewRepository
from temporal_memory.review.server import handler_for as review_handler
from temporal_memory.workbench.data import WorkbenchArchive


class LazyReview:
    def __init__(self, root):
        self.root = root

    @cached_property
    def repository(self):
        return ReviewRepository(self.root)

    def __getattr__(self, name):
        return getattr(self.repository, name)


def make_server(root, port=8766):
    root = Path(root).resolve()
    archive = WorkbenchArchive(root)
    dist = (root / 'frontend/dist').resolve()
    if not (dist / 'index.html').is_file():
        raise FileNotFoundError('Build the frontend first: cd frontend; npm ci; npm run build')

    class Handler(review_handler(LazyReview(root))):
        def do_GET(self):
            port = self.server.server_address[1]
            hosts = {f'127.0.0.1:{port}', f'localhost:{port}'}
            if self.headers.get('Host') not in hosts or (self.headers.get('Origin') and self.headers['Origin'] not in {'http://' + h for h in hosts}):
                self.send(403, '{"error":"Local origin required"}')
                return
            url = urlsplit(self.path)
            try:
                if url.path.startswith('/api/workbench/'):
                    params = parse_qs(url.query)
                    if any(len(v) != 1 for v in params.values()):
                        raise ValueError('ambiguous parameter')
                    identity = params.get('id', [''])[0]
                    route = url.path.removeprefix('/api/workbench/')
                    actions = {'catalog': lambda: archive.catalog(), 'scene': lambda: archive.scene(identity),
                               'graph': lambda: archive.graph(identity), 'review': lambda: archive.review(identity)}
                    self.send(200, json.dumps(actions[route](), ensure_ascii=False, allow_nan=False))
                elif url.path == '/legacy':
                    self.send(200, files('temporal_memory.review').joinpath('assets', 'index.html').read_bytes(), 'text/html; charset=utf-8')
                elif url.path.startswith('/api/') or url.path in {'/review.js', '/review.css', '/approval.js'}:
                    super().do_GET()
                else:
                    target = (dist / ('index.html' if url.path == '/' else unquote(url.path).lstrip('/'))).resolve()
                    if not target.is_relative_to(dist) or not target.is_file():
                        self.send(404, '{"error":"Resource not found"}')
                        return
                    mime = 'text/javascript' if target.suffix == '.js' else mimetypes.guess_type(target.name)[0] or 'application/octet-stream'
                    self.send(200, target.read_bytes(), mime)
            except (ValueError, KeyError, StopIteration, FileNotFoundError):
                self.send(400, '{"error":"归档不存在、完整性校验失败或参数无效"}')

    return ThreadingHTTPServer(('127.0.0.1', port), Handler)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[3])
    parser.add_argument('--port', type=int, default=8766)
    parser.add_argument('--open', action='store_true')
    args = parser.parse_args()
    with make_server(args.root, args.port) as server:
        url = f'http://127.0.0.1:{server.server_port}/'
        print(f'TemporalMemory workbench: {url} (read-only; no model calls)', flush=True)
        if args.open:
            webbrowser.open_new_tab(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
