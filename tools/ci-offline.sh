set -euo pipefail

runner=(env -i HOME="$HOME" PATH="$PATH" UV_OFFLINE=1 PYRIGHT_PYTHON_IGNORE_WARNINGS=1 HUB_TEST_ISOLATED=1 bash -eo pipefail "$1")
if [[ ${GITHUB_ACTIONS:-} == true ]]; then
    exec sudo -n unshare --net -- bash -euc 'ip link set lo up; exec "$@"' bash runuser -u "$(id -un)" -- "${runner[@]}"
fi
exec unshare -Urn -- bash -euc 'ip link set lo up; exec "$@"' bash "${runner[@]}"
