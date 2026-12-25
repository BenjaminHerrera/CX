<a id="import-native-sessions"></a>

# 📥 Import Native Sessions

[Handbook home](README.md) · [Sessions](SESSIONS.md) · [Import Reference](ACCOUNTS.md#import-existing-native-sessions)

This guide copies conversations from your normal Codex or Claude installation
into CX. The originals stay where they are and do not change. Logins and settings
are not copied, so [add an account](GETTING-STARTED.md#choose-your-first-account)
as well.

<a id="preview-on-the-host"></a>

<a id="preview-the-import"></a>

## 🩺 Preview the Import

You need Node 24 on your computer. Docker is not needed, and nothing is sent to
a provider.

1. Exit Codex, Claude and CX.
2. Run the preview in your terminal, outside CX:

   ```bash
   node ~/.local/share/cx/program/bin/cx-import-sessions.mjs --dry-run
   ```

It prints how many conversations it would copy and writes nothing. With a custom
prefix, use `PREFIX/share/cx/program/bin/`. In a Git checkout or a portable
bundle, the same tool is `scripts/import-sessions.mjs`.

<a id="copy-the-conversations"></a>

## 📥 Copy the Conversations

Run the same command without `--dry-run`:

```bash
node ~/.local/share/cx/program/bin/cx-import-sessions.mjs
```

Then open [Sessions](SESSIONS.md). It lists the conversations with their original
projects. If one is missing, clear the search and set the CLI and Status filters
to **All**. You can repeat the import at any time. Conversations that are already
in CX are skipped.

For a portable bundle, always name its data directory:

```bash
node scripts/import-sessions.mjs --data-home /path/to/bundle/data --dry-run
```

### Options

| Option | Effect | Default |
|---|---|---|
| `--dry-run` | Preview only | Off |
| `--agent codex\|claude\|all` | Which conversations to import | `all` |
| `--codex-home DIR` | Codex source | `CODEX_HOME`, otherwise `~/.codex` |
| `--claude-home DIR` | Claude source | `CLAUDE_CONFIG_DIR`, otherwise `~/.claude` |
| `--data-home DIR` | CX data directory | `CX_DATA_HOME`, otherwise `~/.local/share/cx/data` |
| `--codex-sqlite-home DIR` | Codex databases, if you keep them elsewhere | The Codex source, or `CODEX_SQLITE_HOME` if you do not set `--codex-home` |
| `--on-conflict error\|skip` | What to do if CX has a different version of a conversation | `error` |
| `--skip-unavailable` | Leave out Codex conversations with missing files | Off |

The source and the CX data directory must be separate directories.

### What Is Copied

| Copied | Not copied |
|---|---|
| Codex conversations, active and archived, with their history entries | Logins, settings and plugins |
| Claude conversations with their session files and index entries | Claude project memory and private caches |
| Original IDs and project paths | Codex databases, and names or pins that exist only there |

The copies are readable only by you. Codex rebuilds its database when you resume
a conversation. If a name is missing, press **r** in Sessions to set one. CX does
not convert conversations between Codex and Claude, and your provider can still
refuse to resume a conversation from another account.

<a id="resolve-a-reported-problem"></a>

<a id="solve-a-problem"></a>

## 🆘 Solve a Problem

The importer checks everything before it copies. If it reports an error during
these checks, nothing was copied.

| Message | What to do |
|---|---|
| `Different content already exists` | CX has another version of this conversation. Add `--on-conflict skip` to keep it and import the rest. CX never overwrites a conversation |
| `Cannot reconstruct … Codex sessions`, `missing ancestor` or `truncated ancestor` | Restore the missing files from a backup. Or add `--skip-unavailable` to leave out these conversations and those that depend on them |
| `History changed`, `Codex SQLite changed` | Exit Codex, Claude and CX, then run the import again |
| `Invalid …` with a file name | This file is damaged. Restore it from a backup |
| `Refusing … symlinked` | Name the real directory with `--codex-home` or `--claude-home`. The importer does not follow symlinks inside the history |
| `Native homes and CX data must not overlap` | Choose separate directories for the source and `--data-home` |
| `Another session import is active` | Wait for the other import. If none is running, see below |

Preview what `--skip-unavailable` leaves out before you use it:

```bash
node ~/.local/share/cx/program/bin/cx-import-sessions.mjs --skip-unavailable --dry-run
```

### After an Interrupted Import

An interrupted import can leave some conversations copied and others not. Make
sure that no import is running. If the CX data directory still contains
`.import-sessions.lock` or an `.import-sessions-*` directory, delete them. Then
run the import again.
