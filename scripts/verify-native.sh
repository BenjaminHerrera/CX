#!/usr/bin/env bash
# Run the native workflow suites with the real CLIs of the built image.
# Each suite uses synthetic profiles and a loopback provider: no login, no
# project, no GitHub. CI has no native CLIs, so run this before a release.
set -Eeuo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
case "${1:-}" in
    -h|--help) printf 'Usage: scripts/verify-native.sh\nTests CX_IMAGE (default local/codex-isolated:latest) without accounts.\n'; exit 0 ;;
    '') ;;
    *) printf 'verify-native: unknown option\n' >&2; exit 2 ;;
esac
[[ "$(id -u)" != 0 ]] || { printf 'verify-native: run as a non-root Docker user.\n' >&2; exit 1; }
image="${CX_IMAGE:-local/codex-isolated:latest}"
docker image inspect "$image" >/dev/null || { printf 'verify-native: build the image first with cx --build.\n' >&2; exit 1; }
suites=(
    CX_NATIVE_WORKFLOW:workflow-native
    CX_NATIVE_WORKFLOW:workflow-parent-native
    CX_NATIVE_WORKFLOW:workflow-parent-current-native
    CX_NATIVE_WORKFLOW_CLAUDE:workflow-parent-claude-native
    CX_NATIVE_WORKFLOW_CLAUDE_OWNER:workflow-parent-claude-managed-native
)
logs="$(mktemp -d)"
trap 'rm -rf -- "$logs"' EXIT
# The suites share nothing, so run them at the same time.
for entry in "${suites[@]}"; do
    suite="${entry#*:}"
    docker run --rm --user "$(id -u):$(id -g)" --tmpfs /tmp:exec,mode=1777 \
        --env HOME=/tmp --env "${entry%%:*}=1" --volume "$root:/src:ro" --workdir /src \
        --entrypoint node "$image" "tests/$suite.cjs" </dev/null >"$logs/$suite" 2>&1 && touch "$logs/$suite.ok" &
done
wait || :
failed=0
for entry in "${suites[@]}"; do
    suite="${entry#*:}"
    if [[ -e "$logs/$suite.ok" ]]; then printf 'PASS: %s\n' "$suite"
    else printf 'FAIL: %s\n' "$suite"; tail -n 20 -- "$logs/$suite"; failed=1
    fi
done
exit "$failed"
