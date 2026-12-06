"""Remove the install times `uv sync` records, so that two builds of one commit give the same
environment (docs/release.md).

    python -I reproducible_venv.py <venv>

`uv sync` writes `uv_cache.json` with the time of the install into the metadata of every package
it installs from a path: the vendored papaia-kit wheel and work-bff itself. The file only serves
the cache of uv; it is removed together with its line in RECORD. The build stage of
docker/work-bff.Dockerfile runs this after `uv sync`.
"""

from __future__ import annotations

import sys
from pathlib import Path

CACHE_FILE = "uv_cache.json"


def drop_install_records(venv: Path) -> list[str]:
    """Remove `uv_cache.json` from each dist-info of `venv` and its line from RECORD."""
    removed = []
    for cache in sorted(venv.glob(f"lib/python*/site-packages/*.dist-info/{CACHE_FILE}")):
        record = cache.parent / "RECORD"
        entry = f"{cache.parent.name}/{CACHE_FILE},"
        lines = record.read_text(encoding="utf-8").splitlines(keepends=True)
        kept = [line for line in lines if not line.startswith(entry)]
        if len(lines) - len(kept) != 1:
            raise ValueError(f"{record}: {len(lines) - len(kept)} lines for {CACHE_FILE}, not 1")
        record.write_text("".join(kept), encoding="utf-8")
        cache.unlink()
        removed.append(cache.parent.name)
    return removed


def main(argv: list[str]) -> int:
    if len(argv) != 1 or not Path(argv[0]).is_dir():
        print("usage: reproducible_venv.py <venv>", file=sys.stderr)
        return 2
    try:
        removed = drop_install_records(Path(argv[0]))
    except ValueError as exc:
        print(f"reproducible_venv: {exc}", file=sys.stderr)
        return 1
    print(f"reproducible_venv: {CACHE_FILE} removed from {', '.join(removed) or 'no package'}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
