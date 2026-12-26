#!/usr/bin/env python3
"""Claude Code PreToolUse hook: a Grep rooted at a giant tree with no file filter is sent back to narrow itself.

One unfiltered Grep from the top of a large workspace can walk a million files. Measured on one 8-core server
(see README): ~95 CPU-seconds and 162 s wall per call even after ignore files, and a timeout at 300 s before them.
The same search with a path, a glob or a type filter costs a fraction of that, and returns fewer junk hits for the
model to read.

Rule: a Grep whose root (tool_input.path, else the session cwd) is one of the GIANT roots, with no `glob` and no
`type`, is denied with a reason that lists the top-level folders, so the very next call can pick one.
Anything else, and any error inside this hook, is allowed. The hook never blocks on its own bug.

GIANT roots: "/", your home directory, plus every path in GREP_GUARD_ROOTS (os.pathsep-separated).
Turn it off without editing settings: GREP_GUARD_OFF=1.
"""
import json
import os
import sys


def giant_roots() -> set:
    roots = {"/", os.path.realpath(os.path.expanduser("~"))}
    for p in (os.environ.get("GREP_GUARD_ROOTS") or "").split(os.pathsep):
        if p.strip():
            roots.add(os.path.realpath(os.path.expanduser(p.strip())))
    return roots


def decide(inp: dict, enabled: bool | None = None, roots: set | None = None) -> dict | None:
    if enabled is None:
        enabled = os.environ.get("GREP_GUARD_OFF", "") not in ("1", "true", "yes")
    if not enabled or inp.get("tool_name") != "Grep":
        return None
    ti = inp.get("tool_input") or {}
    if ti.get("glob") or ti.get("type"):
        return None
    root = ti.get("path") or inp.get("cwd") or os.getcwd()
    try:
        real = os.path.realpath(root)
    except Exception:  # noqa: BLE001
        return None
    if real not in (roots if roots is not None else giant_roots()) or os.path.isfile(real):
        return None
    try:
        tops = sorted(e.name for e in os.scandir(real) if e.is_dir() and not e.name.startswith("."))[:60]
    except OSError:
        tops = []
    reason = (f"grep_scope_guard: a Grep over all of {real} with no glob/type walks the whole tree. "
              f"Re-run with path set to the folder you mean, or add glob (e.g. '*.py') or type. "
              f"Top-level folders: {', '.join(tops)}")
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": reason}}


def main() -> int:
    try:
        out = decide(json.load(sys.stdin))
    except Exception:  # noqa: BLE001  never block on our own error
        return 0
    if out:
        print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
