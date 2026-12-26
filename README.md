# claude-code-efficiency-kit

Small, read-only tools for finding where Claude Code sessions (and the machine running them) actually spend CPU,
wall time and tokens, plus one hook that stops the most expensive search mistake.

It started with one finding.

## The finding: Claude Code's Grep only reads `.gitignore`

Claude Code's Grep tool runs a ugrep built into the `claude` binary with `--ignore-files`. In our measurements
(Claude Code 2.1.321, December 2026) that honours **`.gitignore` only**. It does not read `.ignore` or `.rgignore`,
the files you would write for ripgrep. Its file finder (an embedded bfs) honours nothing.

```
$ python ignore_probe.py
tree: a (plain), b in .ignore, c in .gitignore, d in .rgignore
a tool that lists a folder did NOT ignore it

rg                   saw ['a']   honours: .ignore, .gitignore, .rgignore
claude_grep(ugrep)   saw ['a', 'b', 'd']   honours: .gitignore
claude_find(bfs)     saw ['a', 'b', 'c', 'd']   honours: nothing
```

So if your workspace is **not a git repo** (a home folder, a folder of many projects, a server's working tree),
there is no `.gitignore`, and every unscoped Grep walks everything: virtualenvs, node_modules, browser profiles,
caches, backups. On one busy Linux server:

| | files walked per Grep | one Grep (niced) |
|---|---|---|
| no `.gitignore`, only a ripgrep `.ignore` | 1,026,370 | over 300 s, timed out |
| same tree, `.gitignore` added | about 290,000 | 162 s wall, 95 CPU-s |

In a 10-minute sample of that machine, whole-tree searches started by agent sessions were about 20% of all agent CPU.

**The fix is one file.** Put a `.gitignore` at the folder you start Claude Code from, even if it is not a git repo,
listing the heavy folders (`.venv/`, `node_modules/`, `.cache/`, browser profiles, `*.bak`, build output, media).
Git does not care, and an ignored folder is still searchable when you give it as the explicit path. Check your own
version with `ignore_probe.py`, since this is measured behaviour, not documented behaviour.

**Then stop the call that hurts most.** `grep_scope_guard.py` is a PreToolUse hook: a Grep rooted at `/`, your home
or a root you list, with no `glob` and no `type` filter, is denied with a reason that lists the top-level folders.
The model's next call names the folder it meant. Everything else, and any error in the hook, is allowed.

## The tools

| file | what it answers |
|---|---|
| `ignore_probe.py` | which ignore files does rg, Claude's Grep and Claude's find honour, on your machine |
| `grep_bench.py ROOT...` | what one Claude-style Grep costs from a root (wall + CPU seconds) |
| `grep_scope_guard.py` | the hook above |
| `session_profile.py` | where your last N sessions spent tool time (explore, test, run, wait, edit...), tokens, startup context |
| `load_sample.py LABEL` | Linux: what used the CPU for ten minutes, by cgroup unit and process kind (search, tests, git, browser, model CLIs, kernel reclaim) |

All are Python 3.9+, standard library only, and read-only (the probe writes only to a temp folder).

## Install

```bash
git clone https://github.com/shawncannonai/claude-code-efficiency-kit
cd claude-code-efficiency-kit
python ignore_probe.py
python session_profile.py --n 20
```

Wire the hook into `~/.claude/settings.json` (or a project's `.claude/settings.json`):

```json
{
  "hooks": {
    "PreToolUse": [
      {"matcher": "Grep",
       "hooks": [{"type": "command", "command": "python3 /path/to/claude-code-efficiency-kit/grep_scope_guard.py"}]}
    ]
  }
}
```

`GREP_GUARD_ROOTS` adds more giant roots (`os.pathsep`-separated); `GREP_GUARD_OFF=1` turns the hook off.

## What else the profiler showed us

`session_profile.py` over 20 finished agent jobs: 98% of input tokens came from cache, so caching was already
working; the cost driver was **context times turns**. Every session started at 43,000 to 60,000 tokens before doing
anything, and the three longest sessions held 82% of all cache reads. Startup context measured with one cheap
turn per flag set:

| launch flags | startup tokens |
|---|---|
| plain | 41.4 k |
| `--strict-mcp-config` | 34.8 k |
| `--disable-slash-commands` | 37.6 k |
| both | 31.0 k (-25%) |

If your headless jobs do not need every MCP server and slash command you have installed, those two flags are free
tokens on every turn of every job.

## Limits

- The ignore-file behaviour is measured on one Claude Code version; it may change. Re-run `ignore_probe.py`.
- `ignore_probe.py` and `grep_bench.py` run your installed `claude` binary as its embedded `ugrep` / `bfs`
  (the binary is multi-call, which is how Claude Code itself invokes them). They do nothing else with it.
- `load_sample.py` is Linux-only (cgroup v2 and `/proc`); its output includes truncated command lines, so read a
  report before you share it.
- `session_profile.py` reads only tool names, Bash command shapes and usage counters, never message text, but its
  JSON output names your transcript files; keep it local.

## Tests

```bash
python -m unittest discover -s tests -v
```

## License

MIT
