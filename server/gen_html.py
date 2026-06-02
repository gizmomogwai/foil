#!/usr/bin/env python3
from __future__ import annotations
import argparse
import logging
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate recording HTML using server.plotting.write_recording_html")
    parser.add_argument("source", help="Source GPX(.gz) path")
    parser.add_argument("--output", "-o", default=None, help="Output HTML path")
    parser.add_argument("--title", default=None)
    parser.add_argument("--app-git-describe", default=None)
    args = parser.parse_args()

    try:
        # Import as a package when run with -m from repo root
        from server.plotting import write_recording_html, default_html_output_path
    except Exception:
        logging.exception("Failed to import server.plotting")
        return 2

    source = Path(args.source)
    output = Path(args.output) if args.output else default_html_output_path(source)

    try:
        out_path, summary = write_recording_html(
            source,
            output_path=output,
            title=args.title,
            app_git_describe=(args.app_git_describe or "unknown"),
        )
        print(str(out_path))
        return 0
    except Exception:
        logging.exception("gen_html failed")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
