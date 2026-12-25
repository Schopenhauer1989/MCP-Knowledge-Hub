set -euo pipefail

wheel=$(realpath "${1:?wheel path required}")
root=$PWD
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
unset VIRTUAL_ENV PYTHONPATH
export UV_PROJECT_ENVIRONMENT=$work/venv
uv sync --locked --no-dev --no-install-project --quiet
mkdir "$work/.cache"
ln -s "$HOME/.cache/mcp-knowledge-hub" "$work/.cache/"
cd "$work"
python=$work/venv/bin/python
uv pip install --python "$python" --no-deps "$wheel"
runtime=(env -i HOME="$work" PATH="$work/venv/bin" PLAYWRIGHT_BROWSERS_PATH="${PLAYWRIGHT_BROWSERS_PATH:-$HOME/.cache/ms-playwright}")
bash "$root/tools/check-package-data.sh" "${runtime[@]}" python
micro_demo=("${runtime[@]}" knowledge-hub demo --fixture micro)
"${micro_demo[@]}" >demo.json
"${runtime[@]}" python -I - "$(command -v node)" "$root/frontend/installed.mjs" < "$root/tools/release_smoke.py"
uv sync --project "$root" --locked --no-dev --no-install-project --no-editable --extra all --inexact
uv pip check --python "$python"
"${runtime[@]}" python -I -c 'import mcp_knowledge_hub_agent.service, jieba, sudachipy, sudachidict_core'
uv pip uninstall --python "$python" mcp-knowledge-hub-agent jieba sudachipy sudachidict-core
uv pip check --python "$python"
"${micro_demo[@]}" >demo.json
"${runtime[@]}" python -I - < "$root/tools/release_smoke.py"
