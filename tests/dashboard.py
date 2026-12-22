import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from tests.test_local_api import listening
from tests.test_stdio import configure


def serve(root: Path):
    configure(root)
    with listening(root) as api:
        print(api.base_url, flush=True)
        for command in sys.stdin:
            raise ValueError(command)


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        serve(Path(directory))
