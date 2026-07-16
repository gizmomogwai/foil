#!/usr/bin/env python3
from __future__ import annotations
import argparse
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description="Convert GPX(.gz) to pumpfoil.org-compatible GPX")
    parser.add_argument("source", help="Source .gpx.gz path")
    args = parser.parse_args()

    try:
        from server.gpx import to_pumpfoil_bytes
    except Exception:
        import logging
        logging.exception("Failed to import server.gpx")
        return 2

    data = Path(args.source).read_bytes()
    sys.stdout.buffer.write(to_pumpfoil_bytes(data))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
