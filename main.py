import argparse
import os
import sys

from engine.pipeline import run_batch


def main() -> int:
    parser = argparse.ArgumentParser(description="Apex Archive 14-Platform Video Factory")
    parser.add_argument(
        "--format",
        choices=["short", "medium", "deep_dive"],
        default=os.getenv("VIDEO_FORMAT", "short"),
        help="Video format to generate",
    )
    parser.add_argument(
        "--slot",
        choices=["short_1", "short_2", "long"],
        default=os.getenv("SLOT_NAME", "short_1"),
        help="Native publish slot name",
    )
    parser.add_argument(
        "--languages",
        default=os.getenv("LANGUAGES", "en,es,de,fr,pt,ja,ko"),
        help="Comma-separated language codes",
    )
    parser.add_argument("--dry-run", action="store_true", help="Skip external uploads")
    parser.add_argument("--topic", default="", help="Optional forced topic title")
    args = parser.parse_args()

    langs = [x.strip() for x in args.languages.split(",") if x.strip()]
    summary = run_batch(
        video_format=args.format,
        slot_name=args.slot,
        languages=langs,
        dry_run=args.dry_run,
        forced_topic=args.topic.strip() or None,
    )
    return 0 if summary.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
