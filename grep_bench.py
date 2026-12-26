#!/usr/bin/env python3
"""What does ONE Claude-Code-style Grep cost from a given root? Wall seconds and CPU seconds of the search.

Runs the ugrep embedded in your Claude Code binary with the same flags its Grep tool uses, for a token that is not
there (so it walks everything it is allowed to), niced. Run it before and after adding a .gitignore to see the gain.

    python grep_bench.py ROOT [ROOT ...] [--claude PATH] [--timeout 300]
"""
import argparse
import os
import resource
import subprocess
import time

from ignore_probe import find_claude

NEEDLE = "zq_grep_bench_no_such_token_77"


def bench(claude, root, timeout=300):
    r0 = resource.getrusage(resource.RUSAGE_CHILDREN)
    t = time.time()
    try:
        p = subprocess.run(["ugrep", "-G", "--ignore-files", "--hidden", "-I", "-r", "-l", "--exclude-dir=.git",
                            NEEDLE, root], executable=claude, capture_output=True, text=True, timeout=timeout,
                           preexec_fn=lambda: os.nice(19), stdin=subprocess.DEVNULL)
        rc = p.returncode
    except subprocess.TimeoutExpired:
        rc = "timeout"
    r1 = resource.getrusage(resource.RUSAGE_CHILDREN)
    cpu = (r1.ru_utime - r0.ru_utime) + (r1.ru_stime - r0.ru_stime)
    return {"root": root, "wall_s": round(time.time() - t, 1), "cpu_s": round(cpu, 1), "rc": rc}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("roots", nargs="+")
    ap.add_argument("--claude")
    ap.add_argument("--timeout", type=int, default=300)
    a = ap.parse_args()
    claude = find_claude(a.claude)
    if not claude:
        raise SystemExit("claude binary not found: pass --claude PATH")
    for root in a.roots:
        r = bench(claude, root, a.timeout)
        print(f"{r['root']}: wall {r['wall_s']} s, cpu {r['cpu_s']} s, rc {r['rc']}")


if __name__ == "__main__":
    main()
