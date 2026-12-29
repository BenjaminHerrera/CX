#!/usr/bin/env bash
# User installation: no sudo, shell edits, or dependency installation.
set -Eeuo pipefail
package_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
prefix="${HOME}/.local"
build=true
keep_backups=3
usage() {
    cat <<'HELP'
Usage: ./install.sh [--prefix DIRECTORY] [--no-build] [--keep-backups N|all]

Installs cx into PREFIX/bin and PREFIX/share/cx (default: ~/.local).
Builds the Docker image by default. --no-build copies the program only.
Existing managed installations are backed up; configuration is preserved.
Keep the newest 3 managed backups by default. Specify a positive count or use all to disable pruning.
An unrelated existing PREFIX/bin/cx is never overwritten.
HELP
}
while (($#)); do
    case "$1" in
        --prefix) (($# >= 2)) || { usage >&2; exit 2; }; prefix="$2"; shift 2 ;;
        --keep-backups)
            [[ ${2:-} == all || ${2:-} =~ ^[1-9][0-9]*$ ]] || {
                printf 'install: --keep-backups requires a positive integer or all\n' >&2
                exit 2
            }
            keep_backups="$2"
            shift 2 ;;
        --no-build) build=false; shift ;;
        -h|--help) usage; exit 0 ;;
        *) printf 'install: unknown option: %s\n' "$1" >&2; exit 2 ;;
    esac
done
for tool in realpath install cp ln mktemp stat sort; do
    command -v "$tool" >/dev/null || { printf 'install: missing %s\n' "$tool" >&2; exit 1; }
done
prefix="$(realpath -m -- "$prefix")"
[[ "$prefix" != / && "$prefix" != *,* ]] || { printf 'install: invalid prefix\n' >&2; exit 1; }
install_root="$prefix/share/cx"
program="$install_root/program"
launcher="$prefix/bin/cx"
expected="$(realpath -m -- "$program")/bin/cx"
if [[ -e "$launcher" || -L "$launcher" ]]; then
    if [[ ! -L "$launcher" || "$(realpath -m -- "$launcher")" != "$expected" || ! -f "$program/.cx-managed" ]]; then
        printf 'install: %s already exists and is not managed by this installer.\nMove it aside first; see docs/INSTALL.md for migration.\n' "$launcher" >&2
        exit 1
    fi
fi
if [[ -e "$program" || -L "$program" ]]; then
    [[ -d "$program" && ! -L "$program" && -f "$program/.cx-managed" ]] || {
        printf 'install: refusing to replace unmanaged %s\n' "$program" >&2; exit 1;
    }
fi
managed_backup() {
    [[ ${1##*/} =~ ^backup-[0-9]{8}-[0-9]{6}\.[a-zA-Z0-9]{6}$ &&
       -d "$1" && ! -L "$1" && -d "$1/program" && ! -L "$1/program" &&
       -f "$1/program/.cx-managed" && ! -L "$1/program/.cx-managed" ]]
}

prune_backups() {
    local candidate name count=0
    local -x LC_ALL=C
    # Rank by timestamp, using directory modification time for same-second upgrades.
    for candidate in "$install_root"/backup-*; do
        managed_backup "$candidate" || continue
        name="${candidate##*/}"
        stat -c "${name:7:15} %y $name" -- "$candidate"
    done | sort -r | while read -r _ _ _ _ name; do
        count=$((count+1))
        [[ ${#keep_backups} -le ${#count} && count -gt keep_backups ]] || continue
        candidate="$install_root/$name"
        if managed_backup "$candidate"; then rm -rf -- "$candidate"; fi
    done
}

# Build before changing the installed program, so failed builds leave it usable.
if [[ "$build" == true ]]; then "$package_root/bin/cx" --build; fi
mkdir -p -- "$prefix/bin" "$install_root/config"
staging="$(mktemp -d "$install_root/.install.XXXXXX")"
cleanup() { [[ ! -d "$staging" ]] || rm -rf -- "$staging"; }
trap cleanup EXIT
for item in bin container docs VERSION LICENSE README.md CHANGELOG.md CONTRIBUTING.md SUPPORT.md SECURITY.md CODE_OF_CONDUCT.md AGENTS.md uninstall.sh; do
    cp -R -- "$package_root/$item" "$staging/"
done
install -m 0644 "$package_root/scripts/cx-interactive-hook.sh" "$staging/bin/cx-interactive-hook.sh"
install -m 0644 "$package_root/scripts/import-sessions.mjs" "$staging/bin/cx-import-sessions.mjs"
# Keep the user's configuration separate from replaceable program files.
# One that CX shipped and nobody changed follows the update. The sums are those of 2.3.0 to 2.6.3.
config="$install_root/config/config.toml"
config_sum() { sha256sum -- "$1" 2>/dev/null | cut -c1-64; }
shipped="$(cat "$install_root/config/.shipped" 2>/dev/null || true)
ac620e841070caaeea540068e01bb5fdb957d1104c9812cf5d7a3cd64a7a8dd9
4e07fb3fed696cd44393dd44e71b6069aadfff36b91c0e01af0b700a8509507a
4e9b01123118be50065f9bf467bfad4889828047718464bfcc1a47eb7c095426
069a3f32cd18be162aa6efac40d7cf3d28e4dd570d99d29e85fdfbef8d5db12c"
new_config="$(config_sum "$package_root/config/config.toml")"
if [[ ! -e "$config" ]]; then
    install -m 0644 "$package_root/config/config.toml" "$config"
elif [[ -f "$config" && ! -L "$config" && "$(config_sum "$config")" != "$new_config" ]]; then
    if [[ -n "$new_config" ]] && grep -Fxq -- "$(config_sum "$config")" <<<"$shipped"; then
        cp -p -- "$config" "$config.previous"
        install -m 0644 "$package_root/config/config.toml" "$config"
        printf 'Updated the unchanged Codex configuration. The previous one is in %s\n' "$config.previous"
    else
        printf 'Kept your own %s. This version has new instructions for Codex: compare it with %s\n' "$config" "$package_root/config/config.toml"
    fi
fi
[[ -z "$new_config" ]] || printf '%s\n' "$new_config" >"$install_root/config/.shipped"
ln -s ../config "$staging/config"
printf '%s\n' "$(cat "$package_root/VERSION")" > "$staging/.cx-managed"
if [[ -d "$program" ]]; then
    backup="$(mktemp -d "$install_root/backup-$(date +%Y%m%d-%H%M%S).XXXXXX")"
    mv -- "$program" "$backup/program"
    printf 'Previous program saved to %s\n' "$backup/program"
fi
mv -- "$staging" "$program"
ln -sfn -- ../share/cx/program/bin/cx "$launcher"
if [[ "$keep_backups" != all ]]; then prune_backups; fi
printf 'Installed cx %s at %s\n' "$(cat "$program/VERSION")" "$launcher"
case ":$PATH:" in
    *":$prefix/bin:"*) ;;
    *) printf 'Add this to your shell profile, then open a new terminal:\n  export PATH=%q:"$PATH"\n' "$prefix/bin" ;;
esac
if [[ "$build" == false ]]; then printf 'Build next: %q --build\n' "$launcher"; fi
printf 'Create an account: %q accounts add --agent codex --account personal --auth subscription\nThen sign in: %q --agent codex --account personal --login\nRun a project: %q /path/to/project\n' "$launcher" "$launcher" "$launcher"
# Optional and local only. A missing interpreter, old service or unreadable
# lock must never turn a successful installation into a failure.
data_home="${CX_DATA_HOME:-$HOME/.local/share/cx/data}"
if [[ -f "$data_home/discord/service.lock" ]] && data_home="$(realpath -m -- "$data_home" 2>/dev/null)"; then
    python3 -B "$program/bin/cx-discord.py" install_check "$data_home" 2>/dev/null || true
fi
