"""Local Mock diagnostic entrypoint; never reads model credentials or calls a paid API."""
import argparse
from pathlib import Path
import uvicorn
from temporal_memory_next.api import create_app

if __name__ == '__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=8010)
    parser.add_argument('--database', type=Path, default=Path('runs/observability/workbench/memory.sqlite3'))
    args=parser.parse_args()
    uvicorn.run(create_app(args.database, observe=True), host='127.0.0.1', port=args.port)
