"""Start the local online API. No .env or real services are used by default."""
import argparse
from pathlib import Path

import uvicorn

from temporal_memory.api.app import create_app
from temporal_memory.providers.config import load_env_settings, load_settings


def main():
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8767)
    parser.add_argument("--data-dir", type=Path, default=root / "runs/online")
    parser.add_argument("--allow-live", action="store_true")
    parser.add_argument("--env-file", type=Path, default=root / ".env")
    parser.add_argument("--call-limit", type=int, default=12)
    args = parser.parse_args()
    config = load_settings(root / "configs/assertion.runtime.v3.json")
    if args.allow_live:
        config = load_env_settings(args.env_file, config)
    app = create_app(data_dir=args.data_dir, config=config, allow_live=args.allow_live, call_limit=args.call_limit,
                     presentation_root=root)
    uvicorn.run(app, host="127.0.0.1", port=args.port, workers=1)


if __name__ == "__main__":
    main()
