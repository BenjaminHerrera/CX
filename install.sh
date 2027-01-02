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
if [[ "$build" == true ]]; then CX_INSTALLING=1 "$package_root/bin/cx" --build; fi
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
# The text for Codex in it is part of the program, so an unchanged one follows the update. These are the sums of
# every file and of every text that CX ever shipped before 2.7.2. Later ones are noted in .shipped.
config="$install_root/config/config.toml"
new_config="$package_root/config/config.toml"
guide_text() {
    awk '/^developer_instructions = """/ { inside = 1 } inside { marks += gsub(/"""/, "\"\"\""); print; if (marks >= 2) exit }' "$1" 2>/dev/null
}
sum_of() { sha256sum | cut -c1-64; }
shipped="$(cat "$install_root/config/.shipped" 2>/dev/null || true)
2efb941104f0a3855963c62cb5072ac001881dc98315fd9b11356507ebd28cac
7848b3e86cb9fabffd2fa3b6e4b2c9f544c3ec179032606377ab03410b292883
ac620e841070caaeea540068e01bb5fdb957d1104c9812cf5d7a3cd64a7a8dd9
f54ee7008a0235177a5e04fba9cc6147a0e7f427e45cf0637a26f93c390f8076
4e07fb3fed696cd44393dd44e71b6069aadfff36b91c0e01af0b700a8509507a
4e9b01123118be50065f9bf467bfad4889828047718464bfcc1a47eb7c095426
d466356155fc7993da0dca920c0edf417be7a1900260b262ce09fdc10c985864
069a3f32cd18be162aa6efac40d7cf3d28e4dd570d99d29e85fdfbef8d5db12c
11a1de9267a9215bfb520d5148ebbf7cffd2f19945565fab1754f7d63613bc94
b2da51d9db31fe1c04127085d7eb3a55d084f9eab43378d1298d09328424da55
5abbef434a52097b6637df9cf21ae750cbbab49032b5ad3708942a135941ef0c
0ed3844fa52972ab5860b2aff3951cf93568d26b4447284faa688c6eca74cced
ca6d2a2d486c490fb5c3fa424ef3bae0d5279157402310a478867c4c1413c298
c0cc5fb9bac88be30c4eda09792fd411b7b173cadd803c52c6059d8247876d52
9ccf9aa53ea29d75d554bfaf17d5bebf57fbe6959379cd06171f04ab6091b475"
is_shipped() { grep -Fxq -- "$(sum_of)" <<<"$shipped"; }
guide_is_complete() {
    local part
    while IFS= read -r part; do
        [[ -z "$part" ]] || grep -Fq -- "$part" "$config" || return 1
    done <"$package_root/container/cx-guidance.txt"
}
if [[ ! -e "$config" && ! -L "$config" ]]; then
    install -m 0644 "$new_config" "$config"
elif [[ -f "$config" ]] && ! cmp -s -- "$config" "$new_config" && [[ "$(guide_text "$config")" != "$(guide_text "$new_config")" ]]; then
    if [[ ! -L "$config" ]] && is_shipped <"$config"; then
        cp -p -- "$config" "$config.previous"
        install -m 0644 "$new_config" "$config"
        printf 'Updated the unchanged Codex configuration. The previous one is in %s\n' "$config.previous"
    elif [[ ! -L "$config" ]] && guide_text "$config" | is_shipped; then
        # Only the text is from CX. The settings around it belong to the user.
        cp -p -- "$config" "$config.previous"
        guide_text "$new_config" >"$staging/guide"
        cp -p -- "$config" "$staging/config.toml"
        awk -v guide="$staging/guide" '
            !done && /^developer_instructions = """/ { inside = 1; while ((getline line < guide) > 0) print line }
            inside { marks += gsub(/"""/, "\"\"\""); if (marks >= 2) { inside = 0; done = 1 }; next }
            { print }' "$config" >"$staging/config.toml"
        mv -f -- "$staging/config.toml" "$config"
        rm -f -- "$staging/guide"
        printf 'Updated the text for Codex in %s and kept your settings. The previous file is in %s\n' "$config" "$config.previous"
    elif ! guide_is_complete; then
        printf '\nYour own text for Codex stays in %s\nCodex sessions without SSH do not learn what is new in this version, for example how to send files to Discord.\ncx --doctor names the paragraphs that are missing, and the line where they belong.\n\n' "$config"
    fi
fi
printf '%s\n%s\n%s\n' "$(cat "$install_root/config/.shipped" 2>/dev/null || true)" "$(sum_of <"$new_config")" "$(guide_text "$new_config" | sum_of)" |
    sed '/^$/d' | sort -u >"$staging/.shipped"
mv -f -- "$staging/.shipped" "$install_root/config/.shipped"
ln -s ../config "$staging/config"
printf '%s\n' "$(cat "$package_root/VERSION")" > "$staging/.cx-managed"
if [[ -d "$program" ]]; then
    backup="$(mktemp -d "$install_root/backup-$(date +%Y%m%d-%H%M%S).XXXXXX")"
    mv -- "$program" "$backup/program"
    printf 'Previous program saved to %s\n' "$backup/program"
fi
mv -- "$staging" "$program"
ln -sfn -- ../share/cx/program/bin/cx "$launcher"
printf '%s\n' "$prefix" >"$program/.cx-prefix"
# The new version is in place. An old backup that cannot be deleted is no reason to fail.
if [[ "$keep_backups" != all ]]; then prune_backups || printf 'install: an old backup could not be removed from %s\n' "$install_root" >&2; fi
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
# Now the program and its image belong together. Open sessions and the bot look at this note.
if [[ -d "$data_home" ]]; then
    python3 -B "$program/bin/cx_update.py" "$(realpath -m -- "$data_home")" "${CX_IMAGE:-local/codex-isolated:latest}" --installed </dev/null >/dev/null 2>&1 || true
fi
if [[ -f "$data_home/discord/service.lock" ]] && data_home="$(realpath -m -- "$data_home" 2>/dev/null)"; then
    python3 -B "$program/bin/cx-discord.py" install_check "$data_home" 2>/dev/null || true
fi
