#!/usr/bin/env python3
"""What is actually using the CPU on a Linux machine that runs coding agents? Read-only, Linux (cgroup v2, /proc).

    python load_sample.py LABEL [--sample 580] [--step 2] [--out DIR]

Samples every --step seconds for --sample seconds:
  * cgroup cpu.stat usage_usec for every service / scope / slice (catches processes too short to see)
  * per-process CPU deltas, classified by KIND: whole-tree search, scoped search, tests, installs, git, headless
    browser, Chrome, renders, model CLIs, kernel reclaim, systemd ...
  * load, run queue, PSI cpu / io / memory, swap in / out
Writes OUT/LABEL.json and OUT/LABEL.md (OUT defaults to the current folder) and prints the headline.
Command lines are truncated to 140 characters in the output; check them before sharing a report.
"""
import argparse
import collections
import json
import os
import re
import time
from pathlib import Path

TICK = os.sysconf("SC_CLK_TCK")
CG = Path("/sys/fs/cgroup")
HOME = re.escape(os.path.expanduser("~"))

KINDS = [  # (kind, regex on 'argv0 args'), first match wins
    ("search_wholetree", re.compile(r"^(rg|grep|ugrep|find|bfs|fd|ag)\b.*\s(/|" + HOME + r"|~|\.)/?(\s|$)")),
    ("search_scoped", re.compile(r"^(rg|grep|ugrep|find|bfs|fd|ag)\b")),
    ("tests", re.compile(r"pytest|unittest|py\.test|jest|vitest|mocha|npm (run )?test")),
    ("install", re.compile(r"\b(pip3?|uv|npm|npx|yarn|pnpm)\b.*\b(install|ci|add|sync)\b")),
    ("git", re.compile(r"^git\b|\bgit (status|diff|log|add|commit|clone|gc|fetch|grep|ls-files)")),
    ("browser_headless", re.compile(r"headless|playwright|chrome-headless|HeadlessChrome")),
    ("browser_chrome", re.compile(r"^(chrome|chromium|Chrome_|chrome_crashpad)|/chrome\b")),
    ("render", re.compile(r"^(ffmpeg|blender|melt|inkscape|gimp|krita|magick|convert)\b")),
    ("codex_cli", re.compile(r"\bcodex\b")),
    ("claude_cli", re.compile(r"^claude\b|/claude\b|claude-code|@anthropic-ai")),
    ("node_other", re.compile(r"^(node|MainThread)\b")),
    ("python_other", re.compile(r"^python")),
    ("kernel", re.compile(r"^(kswapd|kcompactd|kworker|ksoftirqd|rcu_|migration|jbd2|kthreadd)")),
    ("systemd", re.compile(r"^(systemd|journal|dbus)")),
]


def kind_of(comm, cmd):
    s = f"{comm} {cmd}"
    a0 = os.path.basename(cmd.split(" ", 1)[0]) if cmd else comm
    s2 = f'{a0} {cmd.split(" ", 1)[1] if " " in cmd else ""}'
    for k, rx in KINDS:
        if rx.search(s2) or (k != "search_wholetree" and rx.search(s)):
            return k
    return "other"


def unit_of(cg):
    parts = [p for p in cg.split("/") if p]
    for p in reversed(parts):
        if p.endswith((".service", ".scope")):
            return p
    return parts[-1] if parts else "-"


def procs():
    out = {}
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            stat = open(f"/proc/{d}/stat").read()
            rp = stat.rindex(")")
            comm = stat[stat.index("(") + 1:rp]
            f = stat[rp + 2:].split()
            out[int(d)] = (comm, int(f[11]) + int(f[12]), int(f[19]))
        except Exception:  # noqa: BLE001  process gone mid-read
            continue
    return out


_meta = {}


def meta(pid, start):
    key = (pid, start)
    if key not in _meta:
        try:
            cg = open(f"/proc/{pid}/cgroup").read().strip().split("::")[-1]
            cmd = open(f"/proc/{pid}/cmdline", "rb").read().replace(b"\0", b" ").decode(errors="replace")[:300]
        except Exception:  # noqa: BLE001
            cg, cmd = "", ""
        _meta[key] = (cg, cmd)
    return _meta[key]


def cg_usage():
    res = {}
    for root, dirs, _files in os.walk(CG):
        name = os.path.basename(root)
        if name.endswith((".service", ".scope", ".slice")):
            try:
                for line in open(os.path.join(root, "cpu.stat")):
                    if line.startswith("usage_usec"):
                        res[root[len(str(CG)):]] = int(line.split()[1])
                        break
            except Exception:  # noqa: BLE001
                pass
        if name.endswith(".service"):
            dirs[:] = []
    return res


def vm():
    v = {"pswpin": 0, "pswpout": 0}
    for line in open("/proc/vmstat"):
        k, n = line.split()
        if k in v:
            v[k] = int(n)
    return v


def psi(r):
    try:
        t = open(f"/proc/pressure/{r}").read().split("\n")[0]
        return float(re.search(r"avg60=([\d.]+)", t).group(1))
    except Exception:  # noqa: BLE001
        return None


def total_cpu():
    f = list(map(int, open("/proc/stat").readline().split()[1:]))
    return sum(f), f[3] + f[4], f[4]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("label")
    ap.add_argument("--sample", type=int, default=580)
    ap.add_argument("--step", type=float, default=2)
    ap.add_argument("--out", default=".")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    cg0, vm0, tc0 = cg_usage(), vm(), total_cpu()
    prev = procs()
    by_kind, by_unit_kind, by_cmd = collections.Counter(), collections.Counter(), collections.Counter()
    loads, rq = [], []
    while time.time() - t0 < a.sample:
        time.sleep(a.step)
        cur = procs()
        for pid, (comm, cpu, start) in cur.items():
            p = prev.get(pid)
            base = p[1] if p and p[2] == start else 0
            d = cpu - base
            if d <= 0:
                continue
            cg, cmd = meta(pid, start)
            k = kind_of(comm, cmd)
            u = unit_of(cg)
            by_kind[k] += d
            by_unit_kind[(u, k)] += d
            by_cmd[(k, u, re.sub(r"\s+", " ", cmd)[:140] or comm)] += d
        if not loads:  # first pass counted whole lifetimes of pre-existing processes
            by_kind.clear()
            by_unit_kind.clear()
            by_cmd.clear()
        prev = cur
        la = open("/proc/loadavg").read().split()
        loads.append(float(la[0]))
        rq.append(int(la[3].split("/")[0]))
    el = time.time() - t0
    cg1, vm1, tc1 = cg_usage(), vm(), total_cpu()
    tot, idle, iow = ((tc1[i] - tc0[i]) / TICK for i in range(3))
    cg_d = {k: (cg1[k] - cg0.get(k, 0)) / 1e6 for k in cg1 if cg1[k] - cg0.get(k, 0) > 0}
    leaf = {k: v for k, v in cg_d.items() if not k.endswith(".slice")}
    slices = {k: v for k, v in cg_d.items() if k.endswith(".slice") and k.count("/") <= 3}
    n = os.cpu_count()
    res = dict(label=a.label, start=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t0)), seconds=round(el), ncpu=n,
               load_min=min(loads), load_max=max(loads), load_avg=round(sum(loads) / len(loads), 1),
               runq_avg=round(sum(rq) / len(rq), 1), cpu_busy_pct=round(100 * (tot - idle) / tot * n),
               cpu_capacity_pct=100 * n, iowait_pct=round(100 * iow / tot, 1),
               swap_in_kbs=round((vm1["pswpin"] - vm0["pswpin"]) * 4 / el, 1),
               swap_out_kbs=round((vm1["pswpout"] - vm0["pswpout"]) * 4 / el, 1),
               psi_cpu60=psi("cpu"), psi_io60=psi("io"), psi_mem60=psi("memory"),
               slices_core_s={k: round(v, 1) for k, v in sorted(slices.items(), key=lambda x: -x[1])},
               units_core_s=[(k, round(v, 1)) for k, v in sorted(leaf.items(), key=lambda x: -x[1])[:40]],
               kinds_core_s={k: round(v / TICK, 1) for k, v in by_kind.most_common()},
               unit_kind_core_s=[(u, k, round(v / TICK, 1)) for (u, k), v in by_unit_kind.most_common(40)],
               top_cmds_core_s=[(k, u, c, round(v / TICK, 1)) for (k, u, c), v in by_cmd.most_common(40)])
    (out / f"{a.label}.json").write_text(json.dumps(res, indent=1))
    L = [f'# {a.label} {res["start"]} ({res["seconds"]} s)', "",
         f'load avg {res["load_avg"]} (min {res["load_min"]} max {res["load_max"]}), runq {res["runq_avg"]}, '
         f'CPU {res["cpu_busy_pct"]}% of {res["cpu_capacity_pct"]}%, iowait {res["iowait_pct"]}%, '
         f'swap in/out {res["swap_in_kbs"]}/{res["swap_out_kbs"]} KB/s, '
         f'PSI cpu/io/mem {res["psi_cpu60"]}/{res["psi_io60"]}/{res["psi_mem60"]}',
         "", "## slices (core-s)"] + [f"- {k}: {v}" for k, v in res["slices_core_s"].items()] + \
        ["", "## kinds (core-s, per-process sampled)"] + [f"- {k}: {v}" for k, v in res["kinds_core_s"].items()] + \
        ["", "## units (core-s, cgroup)"] + [f"- {k}: {v}" for k, v in res["units_core_s"]] + \
        ["", "## top commands"] + [f"- {v} {k} {u} `{c}`" for k, u, c, v in res["top_cmds_core_s"]]
    (out / f"{a.label}.md").write_text("\n".join(L) + "\n")
    print("\n".join(L[:3]))


if __name__ == "__main__":
    main()
