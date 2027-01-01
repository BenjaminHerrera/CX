#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
# Keep fixture workflows out of the Sessions list of a surrounding CX session.
unset CX_WORKFLOW_PROJECTION_DIR CX_WORKFLOW_CONTEXT
# Set under systemd, also on GitHub. CX would start long work in a group of its own.
unset INVOCATION_ID

# CI runs these parts at the same time, each on a machine of its own. They take about equally long.
# A group that no part names runs in part 1, so that a new one cannot be forgotten.
parts=(
  "queue smoke ssh screens watch"
  "accounts github-write native-dispatch parent"
  "workflow-menu github-merge github parent-claude"
  "workflow discord sessions"
)

# Stop at the first failed command.
if (( $# != 1 )); then
  echo "Usage: bash scripts/offline-checks.sh all|GROUP|PART/${#parts[@]}" >&2
  exit 2
fi
selected=$1
lane=
if [[ $selected == */* ]]; then
  lane=${selected%%/*}
  if [[ ! $lane =~ ^[1-9][0-9]*$ || $selected != "$lane/${#parts[@]}" ]] || (( lane > ${#parts[@]} )); then
    echo "There are ${#parts[@]} parts, from 1/${#parts[@]} to ${#parts[@]}/${#parts[@]}." >&2
    exit 2
  fi
fi
matched=false
chosen() {
  if [[ -z $lane ]]; then
    [[ $selected == all || $selected == "$1" ]]
  elif [[ $1 == setup || " ${parts[lane-1]} " == *" $1 "* ]]; then
    return 0
  else
    (( lane == 1 )) && [[ " ${parts[*]} " != *" $1 "* ]]
  fi
}
group() {
  chosen "$1" || return 1
  matched=true
  echo "Offline checks ($1), $(date +%T)"
}

if group setup; then
  command -v tmux >/dev/null || {
    echo "Offline checks require tmux. Install it before running setup." >&2
    exit 1
  }
  lock=container/mcp/package-lock.json
  stamp=container/mcp/node_modules/.cx-lock
  if ! cmp -s "$lock" "$stamp" || ! npm ls --prefix container/mcp --all >/dev/null 2>&1; then
    npm ci --prefix container/mcp --ignore-scripts
    cp "$lock" "$stamp"
  fi
fi

if group smoke; then
  node tests/smoke.mjs
fi

if group accounts; then
  node tests/accounts.mjs
  node tests/codex-resume.mjs
  node tests/session-menu.mjs
  node tests/session-archive.mjs
  python3 -B tests/session-routing.py
  python3 -B tests/session_menu.py
  node tests/sessions.mjs
  node tests/import-sessions.mjs
fi

if group workflow; then
  node tests/workflow-preset.cjs
  node tests/workflow-board.cjs
  node tests/workflow-facts.cjs
  node tests/workflow-place.cjs
  node tests/workflow.cjs
fi

if group queue; then
  node tests/workflow-queue.mjs
  node tests/workflow-queue.mjs machines
  node tests/workflow-queue.mjs marathon
  node tests/workflow-queue.mjs saved
fi

if group native-dispatch; then
  node tests/workflow-native-spawn.cjs
  node tests/workflow-native-claude.cjs
  node tests/workflow-native-batch.cjs
  node tests/workflow-claude-membership.cjs
fi

if group native-fixtures; then
  node tests/workflow-native-spawn-native.cjs
  node tests/workflow-native-claude-native.cjs
  node tests/workflow-native-spawn-native.cjs --check-fixtures
  python3 -B tests/fixtures/workflow-native-dispatch-supervisor.py --check
fi

if group github; then
  node tests/workflow-github.cjs --group baseline
fi

if group github-write; then
  node tests/workflow-github.cjs --group write-crash
fi

if group github-merge; then
  node tests/workflow-github.cjs --group merge-crash
fi

if group ownership; then
  node tests/workflow-sessions.cjs
fi

if group sessions; then
  node tests/workflow-sessions-integration.cjs
fi

if group parent; then
  node tests/workflow-parent.cjs
fi

if group parent-native; then
  node tests/workflow-parent-native.cjs
fi

if group parent-current; then
  node tests/workflow-parent-current.cjs
fi

if group parent-claude; then
  node tests/workflow-parent-claude.cjs
fi

if group parent-claude-native; then
  node tests/workflow-parent-claude-managed-native.cjs
fi

if group parent-claude-fixtures; then
  node tests/workflow-parent-claude-managed-native.cjs --check-fixtures
fi

if group codex-config; then
  node tests/codex-config.mjs
fi

if group workflow-menu; then
  python3 -B tests/workflow_sessions.py
  python3 -B tests/supervisor.py
  python3 -B tests/calls.py
  python3 -B tests/updates.py
fi

if group discord; then
  # Independent parts of equal size, so that no class is forgotten. Each test
  # uses its own local Discord, and most of its time is waiting.
  pids=()
  for part in 1 2 3 4 5 6 7 8; do
    python3 -B tests/discord_bot.py --part "$part/8" &
    pids+=($!)
  done
  for pid in "${pids[@]}"; do wait "$pid"; done
fi

if group native; then
  node tests/workflow-native.cjs
fi

if group remote; then
  node tests/remote-client.mjs
fi

if group watch; then
  node --test tests/watch.cjs
fi

if group mcp; then
  node tests/mcp.mjs
  node tests/mcp-preflight.mjs
fi

if group ssh; then
  python3 -B tests/ssh_bridge.py
fi

if group slurm; then
  python3 -B tests/slurm_setup.py
fi

if group screens; then
  python3 -B tests/screens.py
fi

if group whitespace; then
  git diff --check
fi

if ! $matched; then
  echo "Unknown offline check group: $selected" >&2
  exit 2
fi
