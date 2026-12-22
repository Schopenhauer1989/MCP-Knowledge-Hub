import argparse
from pathlib import Path

from . import OUTPUT, build, checked_content


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the offline project handbook")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check-sources",
        action="store_true",
        help="validate handbook sources without reading or writing the local output",
    )
    mode.add_argument(
        "--check", action="store_true", help="fail if the handbook is missing or stale"
    )
    args = parser.parse_args()
    try:
        if args.check_sources:
            build(Path.cwd())
        elif args.check:
            checked_content(Path.cwd())
        else:
            OUTPUT.write_bytes(build(Path.cwd()).encode("utf-8"))
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
