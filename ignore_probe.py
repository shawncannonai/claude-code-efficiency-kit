#!/usr/bin/env python3
"""Which ignore files does each search tool actually honour? Read-only outside a temp folder.

Builds a four-folder tree in a temp dir:  a/ (plain), b/ listed in .ignore, c/ in .gitignore, d/ in .rgignore,
each holding a file with the word "needle". Then searches it with:
  * ripgrep (rg), if installed
  * the ugrep that Claude Code ships inside its own binary, with the flags its Grep tool passes
  * the bfs (find) Claude Code ships, the way its file search calls it
A folder that shows up in a tool's output is one that tool did NOT ignore.

    python ignore_probe.py [--claude PATH]

Claude Code's binary is a multi-call executable: started with argv[0] = "ugrep" or "bfs" it behaves as that tool.
This runs your own installed binary the same way Claude Code does; nothing is downloaded or modified.
"""
import argparse
import os
import shutil
import subprocess
import tempfile
from pathlib import Path


def find_claude(explicit=None):
    for c in (explicit, shutil.which("claude"), os.path.expanduser("~/.local/bin/claude")):
        if c and os.path.exists(c):
            return os.path.realpath(c)
    return None


def build_tree(d: Path):
    for sub in "abcd":
        (d / sub).mkdir(parents=True)
        (d / sub / "x.txt").write_text("needle\n")
    (d / ".ignore").write_text("b/\n")
    (d / ".gitignore").write_text("c/\n")
    (d / ".rgignore").write_text("d/\n")


def folders(lines):
    return sorted({Path(l.strip()).parts[-2] if len(Path(l.strip()).parts) > 1 else l.strip()
                   for l in lines if l.strip()})


def multicall(claude, argv0, args, cwd):
    r = subprocess.run([argv0] + args, executable=claude, cwd=cwd, capture_output=True, text=True,
                       timeout=60, stdin=subprocess.DEVNULL)
    return folders(r.stdout.split())


def probe(claude=None):
    with tempfile.TemporaryDirectory(prefix="ignore_probe_") as tmp:
        d = Path(tmp)
        build_tree(d)
        out = {}
        if shutil.which("rg"):
            r = subprocess.run(["rg", "-l", "--hidden", "needle", "."], cwd=d, capture_output=True, text=True, stdin=subprocess.DEVNULL)
            out["rg"] = folders(r.stdout.split())
        if claude:
            out["claude_grep(ugrep)"] = multicall(claude, "ugrep",
                                                  ["-G", "--ignore-files", "--hidden", "-I", "-r", "-l", "needle", "."], d)
            out["claude_find(bfs)"] = multicall(claude, "bfs", [".", "-name", "x.txt"], d)
        return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--claude", help="path to the claude binary (default: on PATH)")
    a = ap.parse_args()
    claude = find_claude(a.claude)
    print("tree: a (plain), b in .ignore, c in .gitignore, d in .rgignore")
    print("a tool that lists a folder did NOT ignore it\n")
    res = probe(claude)
    for tool, seen in res.items():
        ignored = [f for f in "bcd" if f not in seen]
        names = {"b": ".ignore", "c": ".gitignore", "d": ".rgignore"}
        print(f"{tool:20s} saw {seen}   honours: {', '.join(names[f] for f in ignored) or 'nothing'}")
    if not claude:
        print("(claude binary not found: pass --claude PATH to probe Claude Code's own search tools)")


if __name__ == "__main__":
    main()
