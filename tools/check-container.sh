set -euo pipefail

port=${HUB_TEST_PORT:-18000}
build=(docker build --quiet --build-arg "HUB_UID=$(id -u)")
image=$("${build[@]}" .)
volume=$(docker volume create)
server=
cleanup() {
    if [[ -n $server ]]; then docker stop "$server" >/dev/null; fi
    docker volume rm "$volume" >/dev/null
}
trap cleanup EXIT
run=(docker run --rm -v "$volume:/data" -v "$HOME/.cache/mcp-knowledge-hub:/home/hub/.cache/mcp-knowledge-hub:ro")
offline=("${run[@]}" --network none)
"${offline[@]}" --entrypoint id "$image"
"${offline[@]}" --entrypoint sh "$image" -ec 'test "$(id -u)" != 0; knowledge-hub demo --fixture micro > demo.json'
workspace=$("${offline[@]}" --entrypoint python "$image" -c 'import json; print(json.load(open("demo.json"))["workspace"])')

serve() {
    server=$("${run[@]}" -d --workdir "$workspace" -p "127.0.0.1:$port:$port" "$image" start --port "$port" "$@")
    for attempt in {1..60}; do
        if docker logs "$server" | grep -Fxq "http://127.0.0.1:$port"; then return; fi
        sleep 0.5
    done
    exit 1
}
serve
if curl --noproxy '*' --max-time 5 -s "http://127.0.0.1:$port/"; then exit 1; fi
docker stop "$server"
server=
echo "Initial image $image"
image=$("${build[@]}" "$@" .)
echo "Rebuilt image $image"
"${offline[@]}" --entrypoint cat "$image" /opt/hub/wheel.sha256 | sha256sum --check
bash tools/check-package-data.sh "${offline[@]}" -i --entrypoint python "$image"
"${offline[@]}" -i --entrypoint python "$image" -I - < tools/release_smoke.py
serve --container
node frontend/installed.mjs "http://127.0.0.1:$port"
