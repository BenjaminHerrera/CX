#!/usr/bin/env bash
# Exercise clean install and portable releases with a real local Docker daemon.
# Uses disposable data and does not authenticate or send a model request.
set -Eeuo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
case "${1:-}" in
    --build) build=true ;;
    '') build=false ;;
    -h|--help)
        printf 'Usage: scripts/verify-docker.sh [--build]\nTests both released editions using a local Docker daemon.\n--build builds the configured CX_IMAGE first; otherwise it must exist.\nDoes not sign in. Disposable fixtures are created beside the source.\n'; exit 0 ;;
    *) printf 'verify: unknown option\n' >&2; exit 2 ;;
esac
[[ $# -le 1 ]] || exit 2
command -v docker >/dev/null || { printf 'verify: Docker is not installed or is not in PATH. Run this on your Docker host.\n' >&2; exit 1; }
docker info >/dev/null 2>&1 || { printf 'verify: the local Docker daemon is not accessible.\n' >&2; exit 1; }
if [[ "$build" == true ]]; then "$root/bin/cx" --build; fi
image="${CX_IMAGE:-local/codex-isolated:latest}"
docker image inspect "$image" >/dev/null 2>&1 || {
    printf 'verify: image %s is missing; rerun with --build.\n' "$image" >&2; exit 1;
}
# The workflow native previews accept only the CLI versions pinned in the Dockerfile.
pinned_codex="$(sed -n 's/^ARG CODEX_VERSION=//p' "$root/container/Dockerfile")"
pinned_claude="$(sed -n 's/^ARG CLAUDE_VERSION=//p' "$root/container/Dockerfile")"
image_codex="$(docker run --rm --entrypoint codex "$image" --version)"
image_claude="$(docker run --rm --entrypoint claude "$image" --version)"
[[ "$image_codex" == "codex-cli $pinned_codex" && "$image_claude" == "$pinned_claude (Claude Code)" ]] || {
    printf 'verify: image CLIs are "%s" and "%s"; the pinned versions are Codex %s and Claude %s. Rebuild without CX_CODEX_VERSION or CX_CLAUDE_VERSION overrides.\n' \
        "$image_codex" "$image_claude" "$pinned_codex" "$pinned_claude" >&2; exit 1;
}
printf 'PASS: image CLIs match the pinned versions: %s, %s\n' "$image_codex" "$image_claude"
# The packaged workflow skill must be readable by the non-root runtime user, and
# cx-agent must install it into each native profile. -i passes the heredoc to bash.
docker run --rm -i --network none --user "$(id -u):$(id -g)" -e HOME=/tmp/cx-skill-home \
    --entrypoint /bin/bash "$image" -s <<'CHECK' || { printf 'verify: the packaged cx-workflow skill is not readable or installed for the runtime user.\n' >&2; exit 1; }
set -Eeuo pipefail
mkdir -p /tmp/tools/bin
ln -s /bin/true /tmp/tools/bin/probe31
CX_ENV_AVAILABLE=true CX_ENV_PREFIX=/tmp/tools bash -lc 'test "$(command -v probe31)" = /tmp/tools/bin/probe31'
skill=/opt/cx/skills/cx-workflow/SKILL.md
for directory in /opt/cx /opt/cx/skills /opt/cx/skills/cx-workflow; do test -x "$directory"; done
grep -q '^name: cx-workflow$' "$skill"
mkdir -p "$HOME"
for agent in codex claude; do
    profile="$HOME/$agent"
    CX_AGENT="$agent" CODEX_HOME="$profile" CLAUDE_CONFIG_DIR="$profile" \
        timeout 30 /usr/local/bin/cx-agent --cx-auth status >/dev/null 2>&1 || true
    cmp -s "$skill" "$profile/skills/cx-workflow/SKILL.md"
done
CHECK
printf 'PASS: the cx-workflow skill is readable by the runtime user and installed for Codex and Claude\n'
fixture="$(mktemp -d "$root/.cx-live.XXXXXX")"
cleanup() { rm -rf -- "$fixture"; }
trap cleanup EXIT
version="$(cat "$root/VERSION")"
"$root/scripts/package.sh" --output "$fixture/releases"
tar -xzf "$fixture/releases/cx-$version-portable.tar.gz" -C "$fixture"
tar -xzf "$fixture/releases/cx-$version-install.tar.gz" -C "$fixture"
prefix="$fixture/install prefix"
"$fixture/cx-$version-install/install.sh" --no-build --prefix "$prefix"
for edition in install portable; do
    project="$fixture/$edition project"
    shared="$fixture/$edition shared"
    standalone="$fixture/$edition standalone.txt"
    printf '%s\n' 'standalone file value' > "$standalone"
    mkdir -p -- "$project/hidden" "$shared"
    printf '%s\n' '.private' hidden > "$project/.codexignore"
    printf '%s\n' 'private fixture value' > "$project/.private"
    printf '%s\n' 'private fixture value' > "$project/hidden/original"
    printf '%s\n' 'shared fixture value' > "$shared/visible"
    if [[ "$edition" == install ]]; then
        command=(env -u CX_CODEX_HOME -u CX_ENV_NAME -u CX_CONFIG_DIR
            "CX_DATA_HOME=$fixture/install-data/accounts"
            "CX_ENV_HOME=$fixture/install-data/environments"
            "$prefix/bin/cx")
    else
        command=(env -u CX_CODEX_HOME -u CX_DATA_HOME -u CX_ENV_HOME -u CX_ENV_NAME -u CX_CONFIG_DIR
            "$fixture/cx-$version-portable/cx")
    fi
    "${command[@]}" accounts add --agent codex --account fixture --auth subscription
    "${command[@]}" accounts default --agent codex --account fixture
    # Normal launch exercises system config, all limits, and read-only mounts.
    "${command[@]}" "$project" --add-file "$standalone" --version
    # The shell accepts stdin, letting us test real mount contents without login.
    (
        cd -- "$project"
        "${command[@]}" --shell --add-dir "$shared" --add-file "$standalone" <<'CHECK'
set -Eeuo pipefail
test "$PWD" = /workspace
test -d /workspace/main
test -d /workspace/cx-external
test -d /workspace/remote
entries=(/workspace/*)
test "${#entries[@]}" = 3
test -z "$(ls -A /workspace/remote)"
test ! -s /workspace/main/.private
test ! -s /workspace/main/.codexignore
test ! -e /workspace/main/hidden/original
if touch /workspace/main/hidden/should-fail 2>/dev/null; then
    printf 'verify: ignored directory was writable\n' >&2; exit 1
fi
external=(/workspace/cx-external/*shared)
files=(/workspace/cx-external/*standalone.txt)
test "${#files[@]}" = 1
test -f "${files[0]}"
grep -q 'standalone file value' "${files[0]}"
printf '%s\n' 'updated standalone file' > "${files[0]}"
test "${#external[@]}" = 1
grep -q 'shared fixture value' "${external[0]}/visible"
printf '%s\n' written-in-container > /workspace/main/verified
printf '%s\n' written-in-container > "${external[0]}/verified"
printf '%s\n' persisted > /cx-env/verification-marker
cx-env active
micromamba --version
gh --version
CHECK
        "${command[@]}" --shell <<'CHECK'
set -Eeuo pipefail
grep -q persisted /cx-env/verification-marker
CHECK
    )
    grep -q written-in-container "$project/verified"
    grep -q written-in-container "$shared/verified"
    grep -q 'updated standalone file' "$standalone"
    grep -q 'private fixture value' "$project/.private"
    grep -q 'private fixture value' "$project/hidden/original"
    printf 'PASS: %s edition: container launch, mounts, masking, host writes, persistent storage\n' "$edition"
done
"$fixture/cx-$version-install/uninstall.sh" --prefix "$prefix"
printf 'Docker verification passed for both editions on this host. Live authentication and model requests were not tested.\n'
