"""Index local repositories and optionally serve the workspace."""

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=Path(".cache/workspace"))
    parser.add_argument("--repo", action="append", metavar="[NAME=]PATH")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--index-only", action="store_true")
    args = parser.parse_args()
    workspace = args.workspace.resolve()
    workspace.mkdir(parents=True, exist_ok=True)
    os.environ["ENABLE_LOCAL_STORE"] = "true"
    os.environ["LOCAL_WORKSPACE_DIR"] = str(workspace)
    sys.path.insert(0, str(ROOT))
    from app.services.local_store import get_local_store

    store = get_local_store()
    defaults = [ROOT / ".cache" / name for name in ("requests", "flask", "click")]
    repos = args.repo or [str(path) for path in defaults if path.is_dir()] or [str(ROOT)]
    indexed = []
    for spec in repos:
        name, separator, location = spec.partition("=")
        if not separator or Path(spec).is_dir():
            name, location = "", spec
        path = Path(location).expanduser().resolve()
        if not location or not path.is_dir():
            parser.error(f"Invalid repository directory: {spec}")
        indexed.append(store.index_local_repo(path, name=name or path.name))
    print(json.dumps({"workspace": str(workspace), "repositories": indexed}, indent=2, default=str), flush=True)
    if not args.index_only:
        import uvicorn

        uvicorn.run("app.main:app", host=args.host, port=args.port)


if __name__ == "__main__":
    main()
