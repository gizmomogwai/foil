#!/usr/bin/env python3
from __future__ import annotations
import argparse
import json
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description="Dump GPX recording as JSON using server.gpx")
    parser.add_argument("source", help="Source GPX(.gz) path")
    args = parser.parse_args()

    try:
        from server.gpx import load_recording
    except Exception:
        import logging

        logging.exception("Failed to import server.gpx")
        return 2

    recording = load_recording(Path(args.source))
    print(json.dumps(recording.to_json(), separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
