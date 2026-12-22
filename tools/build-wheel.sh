set -euo pipefail

pnpm --dir frontend install --frozen-lockfile
pnpm --dir frontend build
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
cp -R pyproject.toml src "$stage/"
assets=$stage/src/mcp_knowledge_hub/interfaces/static
mkdir "$assets"
cp -R frontend/dist/. "$assets/"
cp frontend/node_modules/@fontsource-variable/inter/LICENSE "$assets/Inter-LICENSE.txt"
uv build --wheel --out-dir "$PWD/dist" "$stage"
