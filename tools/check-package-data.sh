set -euo pipefail

(
    cd "$(dirname "$0")/../src/mcp_knowledge_hub"
    find samples showcase -type f ! -name '*.py' ! -name '*.pyc' -exec sha256sum {} +
) | "$@" -I -c '
import sys
from hashlib import sha256
from importlib.resources import files

package = files("mcp_knowledge_hub")
for line in sys.stdin:
    expected, path = line.rstrip("\n").split("  ", 1)
    resource = package / path
    if not resource.is_file() or sha256(resource.read_bytes()).hexdigest() != expected:
        sys.exit(f"Missing or mismatched installed resource: {path}")
'
