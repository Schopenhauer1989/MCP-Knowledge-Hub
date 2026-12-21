import argparse
from pathlib import Path

from . import OUTPUT, build, checked_content


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the offline project handbook")
    parser.add_argument(
        "--check", action="store_true", help="fail if the handbook is missing or stale"
    )
    args = parser.parse_args()
    try:
        if args.check:
            checked_content(Path.cwd())
        else:
            OUTPUT.write_bytes(build(Path.cwd()).encode("utf-8"))
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
