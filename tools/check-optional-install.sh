set -euo pipefail

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
export UV_PROJECT_ENVIRONMENT="$work/venv"
export PATH="$UV_PROJECT_ENVIRONMENT/bin:$PATH"
export PYTHONNOUSERSITE=1
unset PYTHONPATH VIRTUAL_ENV VIRTUAL_ENV_PROMPT

uv sync --locked --no-dev --no-editable --extra agent
python -I -c 'import mcp_knowledge_hub_agent.service'
uv sync --locked --no-dev --no-editable --group install-test
python -I -c 'from importlib.util import find_spec; assert find_spec("mcp_knowledge_hub_agent") is None'

python -m pytest -q "$@" tests/test_bounded_ask.py::test_basic_without_agent
