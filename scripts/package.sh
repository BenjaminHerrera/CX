#!/usr/bin/env bash
# Build clean source distributions. Never include runtime data.
set -Eeuo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
output="$root/dist"
case "${1:-}" in
    --output) [[ $# == 2 ]] || exit 2; output="$2" ;;
    -h|--help) printf 'Usage: scripts/package.sh [--output DIRECTORY]\nCreates install and portable tar.gz archives plus SHA256SUMS.\n'; exit 0 ;;
    '') ;;
    *) printf 'package: unknown option\n' >&2; exit 2 ;;
esac
version="$(cat "$root/VERSION")"
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { printf 'package: invalid VERSION\n' >&2; exit 1; }
mkdir -p -- "$output"
output="$(cd -- "$output" && pwd -P)"
stage="$(mktemp -d)"
trap 'rm -rf -- "$stage"' EXIT
# Explicit file list: adding a file to the repository does not distribute it.
files=(
    VERSION LICENSE README.md CHANGELOG.md .gitignore cx install.sh uninstall.sh
    CONTRIBUTING.md SUPPORT.md SECURITY.md CODE_OF_CONDUCT.md AGENTS.md
    docs/assets/banner.svg docs/assets/sessions.svg docs/assets/workflows.svg docs/assets/discord.svg docs/assets/discord-avatar.svg docs/assets/discord-avatar.png docs/assets/discord-banner.svg docs/assets/discord-banner.png docs/README.md docs/DEVELOPMENT.md docs/GITHUB.md docs/V2.md
    docs/GETTING-STARTED.md docs/SESSIONS.md docs/WORKSPACES.md docs/SSH.md
    docs/SLURM.md docs/IMPORTING.md docs/UPGRADING.md docs/TROUBLESHOOTING.md
    docs/WATCH.md docs/WORKFLOWS.md docs/WORKFLOWS-REFERENCE.md docs/VALIDATION.md docs/CX25-VALIDATION.md
    scripts/docs.mjs scripts/offline-checks.sh scripts/verify-github-reads.sh scripts/verify-native.sh tests/preset-gh.cjs
    .github/ISSUE_TEMPLATE/bug_report.yml .github/ISSUE_TEMPLATE/feature_request.yml
    .github/ISSUE_TEMPLATE/question.yml .github/ISSUE_TEMPLATE/config.yml
    .github/PULL_REQUEST_TEMPLATE.md .github/workflows/ci.yml
    bin/cx bin/cx_help.py bin/cx_sessions.py bin/cx-session-supervisor.py bin/cx_agent.py bin/cx-accounts.sh bin/cx-ssh-bridge.py bin/cx-slurm-setup.py bin/cx_screen.py config/config.toml
    container/cx-mcp-check.mjs container/cx-connection container/cx-agent container/cx_codex_open.py container/cx-gh container/cx-claude-config.mjs container/cx-claude-trust.mjs container/cx-codex-resume.mjs container/cx-codex-config.mjs container/cx-guidance.txt container/Dockerfile container/cx-entrypoint container/cx-env-profile.sh container/cx-env container/cx-remote container/.dockerignore
    container/mcp/package.json container/mcp/package-lock.json container/mcp/server.mjs
    container/cx-sessions.mjs container/cx-session-menu.mjs tests/sessions.mjs tests/session-menu.mjs tests/session_menu.py tests/session-archive.mjs tests/session-routing.py
    container/cx-workflow container/cx-workflow-github.cjs tests/workflow-github.cjs container/skills/cx-workflow/SKILL.md tests/workflow.cjs tests/workflow-native.cjs
    container/cx-workflow-preset.cjs container/cx-limits.json container/cx-workflow-issue.cjs container/cx-workflow-board.cjs container/cx-workflow-facts.cjs tests/workflow-preset.cjs tests/workflow-board.cjs tests/workflow-facts.cjs tests/workflow-place.cjs
    tests/workflow-queue.mjs tests/fixtures/queue/preload.cjs tests/fixtures/queue/github.mjs tests/fixtures/queue/gh tests/fixtures/queue/git tests/fixtures/queue/codex
    container/cx-workflow-native-spawn.cjs tests/workflow-native-spawn.cjs
    container/cx-workflow-native-batch.cjs tests/workflow-native-batch.cjs
    container/cx-workflow-native-claude.cjs tests/workflow-native-claude.cjs tests/workflow-native-claude-native.cjs
    tests/workflow-native-spawn-native.cjs tests/fixtures/workflow-native-dispatch-supervisor.py
    tests/fixtures/workflow-native-dispatch-events.cjs tests/fixtures/config-1.0.toml
    bin/cx_delete.py bin/cx_workflows.py bin/cx-workflow-host.py container/cx-workflow-sessions.cjs container/cx-workflow-service.cjs tests/workflow-sessions.cjs tests/workflow_sessions.py tests/workflow-sessions-integration.cjs
    tests/workflow-claude-membership.cjs
    tests/workflow-joint-restart.cjs tests/fixtures/workflow-joint-hook.cjs tests/fixtures/workflow-joint-native.cjs tests/fixtures/workflow-joint-subreaper.py
    container/cx-workflow-parent.cjs container/cx-workflow-parent-rpc.cjs tests/workflow-parent.cjs tests/workflow-parent-native.cjs
    container/cx-workflow-parent-current.cjs container/cx-workflow-parent-peer.py tests/workflow-parent-current.cjs tests/workflow-parent-current-native.cjs
    container/cx-workflow-claude-owner.cjs container/cx-workflow-claude-peer.py container/cx-workflow-parent-claude.cjs tests/workflow-parent-claude.cjs tests/workflow-parent-claude-managed-native.cjs
    tests/fixtures/workflow-claude-managed-hook.cjs tests/fixtures/workflow_claude_managed_tui.py
    tests/workflow-parent-claude-native.cjs tests/fixtures/workflow-claude-hook.cjs tests/fixtures/workflow_claude_tui.py tests/fixtures/workflow_claude_startup.py
    bin/cx-discord.py bin/cx_discord_questions.py bin/cx_discord_terminal.py bin/cx_discord_bot.py bin/cx_discord_net.py bin/cx_discord_text.py bin/cx_discord_timer.py bin/cx_discord_files.py bin/cx_supervisor.py tests/supervisor.py bin/cx_calls.py container/cx-call tests/calls.py bin/cx_conversation.py bin/cx_open_session.py bin/cx_handoff.py bin/cx_scratch.py bin/cx_update.py bin/cx_renew.py bin/cx_tasks.py tests/updates.py tests/discord_bot.py tests/fixtures/discord_server.py tests/fixtures/discord-cx.py
    bin/cx-ssh-watch.py bin/cx-watch-launch.py container/cx-watch container/cx-watch-github.cjs tests/watch.cjs
    scripts/import-sessions.mjs tests/import-sessions.mjs
    tests/accounts.mjs tests/codex-config.mjs tests/codex-resume.mjs tests/native-history.mjs tests/codex-account-history.mjs tests/mcp.mjs tests/mcp-preflight.mjs tests/slurm_setup.py
    docs/DISCORD.md docs/CX2-VALIDATION.md docs/CX7-VALIDATION.md docs/ACCOUNTS.md docs/INSTALL.md docs/USAGE.md docs/ARCHITECTURE.md docs/MAINTAINING.md
    scripts/package.sh scripts/verify-docker.sh scripts/verify-mcp-image.sh scripts/cx-interactive-hook.sh tests/smoke.mjs tests/ssh_bridge.py tests/screens.py tests/remote-client.mjs
    # Bundled pure Python sources and notices; no installed binaries or caches.
    bin/vendor/README.md
    bin/vendor/pyte/AUTHORS
    bin/vendor/pyte/COPYING
    bin/vendor/pyte/LICENSE
    bin/vendor/pyte/__init__.py
    bin/vendor/pyte/__main__.py
    bin/vendor/pyte/charsets.py
    bin/vendor/pyte/control.py
    bin/vendor/pyte/escape.py
    bin/vendor/pyte/graphics.py
    bin/vendor/pyte/modes.py
    bin/vendor/pyte/screens.py
    bin/vendor/pyte/streams.py
    bin/vendor/wcwidth/LICENSE
    bin/vendor/wcwidth/__init__.py
    bin/vendor/wcwidth/_clip.py
    bin/vendor/wcwidth/_constants.py
    bin/vendor/wcwidth/_wcswidth.py
    bin/vendor/wcwidth/_wcwidth.py
    bin/vendor/wcwidth/_width.py
    bin/vendor/wcwidth/align.py
    bin/vendor/wcwidth/bisearch.py
    bin/vendor/wcwidth/control_codes.py
    bin/vendor/wcwidth/escape_sequences.py
    bin/vendor/wcwidth/grapheme.py
    bin/vendor/wcwidth/hyperlink.py
    bin/vendor/wcwidth/sgr_state.py
    bin/vendor/wcwidth/table_ambiguous.py
    bin/vendor/wcwidth/table_grapheme.py
    bin/vendor/wcwidth/table_grapheme_overrides/__init__.py
    bin/vendor/wcwidth/table_grapheme_overrides/_known_058c7585.py
    bin/vendor/wcwidth/table_grapheme_overrides/_known_2148ff29.py
    bin/vendor/wcwidth/table_grapheme_overrides/_known_244dc88b.py
    bin/vendor/wcwidth/table_grapheme_overrides/_known_336a71a1.py
    bin/vendor/wcwidth/table_grapheme_overrides/_known_33ac73f2.py
    bin/vendor/wcwidth/table_grapheme_overrides/_known_3a1895d5.py
    bin/vendor/wcwidth/table_grapheme_overrides/_known_59180a0d.py
    bin/vendor/wcwidth/table_grapheme_overrides/_known_65c6beb5.py
    bin/vendor/wcwidth/table_grapheme_overrides/_known_78f828e8.py
    bin/vendor/wcwidth/table_grapheme_overrides/_known_8c2ae14d.py
    bin/vendor/wcwidth/table_grapheme_overrides/_known_900356bf.py
    bin/vendor/wcwidth/table_grapheme_overrides/_known_97904ece.py
    bin/vendor/wcwidth/table_grapheme_overrides/_known_a5880eeb.py
    bin/vendor/wcwidth/table_grapheme_overrides/_known_b6d33cf4.py
    bin/vendor/wcwidth/table_grapheme_overrides/_known_c57c295b.py
    bin/vendor/wcwidth/table_grapheme_overrides/_known_cf02297d.py
    bin/vendor/wcwidth/table_grapheme_overrides/_known_e18ac6a7.py
    bin/vendor/wcwidth/table_grapheme_overrides/_known_e2b75ee3.py
    bin/vendor/wcwidth/table_grapheme_overrides/_known_fb5fd79b.py
    bin/vendor/wcwidth/table_grapheme_overrides/_known_fdc99132.py
    bin/vendor/wcwidth/table_grapheme_overrides/_registry.py
    bin/vendor/wcwidth/table_mc.py
    bin/vendor/wcwidth/table_overrides.py
    bin/vendor/wcwidth/table_term_programs.py
    bin/vendor/wcwidth/table_vs15.py
    bin/vendor/wcwidth/table_vs16.py
    bin/vendor/wcwidth/table_wide.py
    bin/vendor/wcwidth/table_zero.py
    bin/vendor/wcwidth/text_sizing.py
    bin/vendor/wcwidth/textwrap.py
    bin/vendor/wcwidth/unicode_versions.py
    bin/vendor/wcwidth/wcwidth.py
)
for edition in install portable; do
    name="cx-$version-$edition"
    bundle="$stage/$name"
    mkdir -p -- "$bundle"
    for file in "${files[@]}"; do
        mkdir -p -- "$bundle/$(dirname -- "$file")"
        cp -p -- "$root/$file" "$bundle/$file"
    done
    if [[ "$edition" == install ]]; then
        printf 'cx %s — install edition\nStart with: ./install.sh\nThen: cx accounts add --agent codex --account personal --auth subscription\nSign in: cx --agent codex --account personal --login\nRead README.md and docs/INSTALL.md first.\n' "$version" > "$bundle/START-HERE.txt"
    else
        printf 'cx %s — portable edition\nStart with: ./cx --build\nThen: ./cx accounts add --agent codex --account personal --auth subscription\nSign in: ./cx --agent codex --account personal --login\nRun: ./cx /path/to/project (outside this bundle)\nRead README.md and docs/INSTALL.md first.\n' "$version" > "$bundle/START-HERE.txt"
    fi
    (cd -- "$bundle"; sha256sum -- "${files[@]}" START-HERE.txt > MANIFEST.sha256)
    tar -czf "$output/$name.tar.gz" -C "$stage" "$name"
done
(cd -- "$output"; sha256sum "cx-$version-install.tar.gz" "cx-$version-portable.tar.gz" > SHA256SUMS)
printf 'Created install and portable packages in %s\n' "$output"
