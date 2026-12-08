"""Serve the independent workbench with Mock or the configured chat model."""

import argparse
from pathlib import Path

import uvicorn

from temporal_memory_next.api import create_app
from temporal_memory_next.bootstrap import live_backend_options


ROOT = Path(__file__).resolve().parents[1]


def live_app(data_dir: Path, max_requests: int, *, no_embedding: bool = False):
    options = live_backend_options(data_dir, max_requests, env_file=ROOT / ".env", no_embedding=no_embedding)
    return create_app(data_dir / "memory.sqlite3", **options)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8010)
    parser.add_argument("--live", action="store_true", help="Use the chat service configured in the project .env")
    parser.add_argument("--no-embedding", action="store_true", help="Use lexical retrieval for this live launch")
    parser.add_argument("--data-dir", type=Path, help="Live data directory (default: runs/next-live)")
    parser.add_argument("--max-requests", type=int, help="Live chat request limit per launch (default: 100)")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    if not args.live and (args.data_dir is not None or args.max_requests is not None or args.no_embedding):
        parser.error("--data-dir, --max-requests and --no-embedding require --live")
    if args.live:
        data_dir = (ROOT / (args.data_dir or "runs/next-live")).resolve()
        try:
            app = live_app(data_dir, 100 if args.max_requests is None else args.max_requests,
                           no_embedding=args.no_embedding)
        except ValueError as exc:
            parser.error(str(exc))
    else:
        app = create_app()
    uvicorn.run(app, host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
