<a id="slurm-setup"></a>

# 📅 Slurm Setup

[Handbook home](README.md) · [SSH and Remote Files](SSH.md) · [Slurm Reference](USAGE.md#interactive-cpu-and-gpu-sessions)

CX can start an interactive CPU or GPU allocation on your cluster and run
commands inside it. It uses the `cpu` and `gpu` Bash functions of your server.
CX does not provide these functions and does not choose resources for you.

<a id="check-your-server"></a>

## 🩺 Check Your Server

You need:

- An SSH alias that already works with [SSH mode](SSH.md).
- A Bash function named `cpu` or `gpu` that is loaded when you log in. It has to
  start an interactive Bash shell inside a Slurm allocation, for example through
  your site's `salloc` or `srun` command.
- A directory that **both the login nodes and the compute nodes** can use, and a
  `~/.bashrc` that both of them load.

<a id="configure-each-ssh-alias"></a>

<a id="set-up-an-alias"></a>

## 🚀 Set Up an Alias

Run this once per SSH alias, in a terminal on your computer. Use an absolute path
in the shared storage of the server:

```bash
cx --setup-slurm my-cluster --shared-dir /shared/myuser/cx
```

Log in when SSH asks. The setup does not start a job and does not need Docker.
It creates the directory and adds a small hook to your shell startup on the
server. The hook tells CX when an allocation is ready. It does nothing outside
Slurm.

| Location | Purpose |
|---|---|
| Your computer: `~/.config/cx/slurm-servers.json` | The shared directory of each alias |
| Server: `SHARED_DIR/interactive/` | Small files that CX uses to recognize an allocation |
| Server: `~/.bashrc.d/cx-interactive.sh` | The hook |
| Server: `~/.config/cx/slurm-roots` | The shared directories that the hook checks |
| Server: `~/.bashrc` | One added line that loads the hook. CX saves a backup first |

- The shared directory has to belong to you, and it cannot be a symlink.
- Run the command again to change the directory or to update the hook. CX stops
  if it finds a hook file that it does not recognize.
- `XDG_CONFIG_HOME` or `CX_SLURM_CONFIG` changes the location on your computer.

### If CX Does Not Recognize the Job ID

CX reads the job ID from the usual messages, such as
`Granted job allocation 123` or `salloc: job 123`. If your cluster prints
something else, add a pattern with exactly one group for the number:

```bash
cx --setup-slurm my-cluster --shared-dir /shared/myuser/cx \
  --job-id-pattern 'Allocation #([0-9]+)'
```

CX keeps the pattern when you run the setup again without this option. Use
`--job-id-pattern ''` to remove it.

<a id="start-an-allocation-from-cx"></a>

<a id="use-an-allocation"></a>

## 📅 Use an Allocation

1. Start CX in SSH mode, log in and open a conversation:

   ```bash
   cx /path/to/local/project --ssh my-cluster --remote-dir /remote/projects/app
   ```
2. Ask for the allocation, with the options that your function accepts. For
   example:

   > Run `gpu --time=01:00:00` on the server. When it is ready, tell me the job
   > ID, the hostname and the working directory. Then run the training test.
3. The assistant waits until the allocation is ready and runs its commands
   there. Directory changes and loaded modules stay until it closes the
   allocation.
4. Tell the assistant to close the allocation when you are done.

The assistant asks for resources only when you tell it to. It runs one command
at a time. Put long commands in a script, because one command has to stay below
about 2,500 characters.

<a id="check-readiness-and-location"></a>

<a id="check-where-commands-run"></a>

## 🩺 Check Where Commands Run

CX treats an allocation as ready when the job ID matches the signal of the hook.
A message from the queue or a shell prompt is not enough.

> **Ready does not mean that you are on a compute node.** With some `salloc`
> setups, the shell stays on the login node. Let the assistant check `hostname`
> first, and use `srun` or your site's method if needed.

Files mounted with `--ssh-mount` still come from the login node.

<a id="finish-or-recover"></a>

## 🧹 Finish or Recover

| Situation | What to do |
|---|---|
| The work is done | Ask the assistant to close the allocation. It has to be idle |
| The job is still waiting in the queue | Ask the assistant to cancel it |
| A command inside the allocation has to stop | Ask the assistant to cancel the command. The allocation stays open |
| You used the SSH terminal yourself | Press Enter at the prompt inside the allocation, then **Ctrl-] c**. CX needs a new signal from the hook |
| You want to change the conversation | Wait until no command runs. The allocation stays open |
| The connection was lost | Check the job on the server, for example with `squeue --me`. Do not start the work again before you know its state |

A lost connection does not always end the job. It can also leave small files in
`SHARED_DIR/interactive/`. Delete them only when no allocation uses them.

If an allocation never becomes ready, see
[Troubleshooting](TROUBLESHOOTING.md#a-slurm-allocation-never-becomes-ready).
