"""Launch a local review workspace for existing Phase 5 artifacts."""

from pathlib import Path
import sys

from temporal_memory.review.server import main

if __name__ == "__main__":
    if "--root" not in sys.argv:
        sys.argv.extend(["--root", str(Path(__file__).resolve().parents[1])])
    main()
