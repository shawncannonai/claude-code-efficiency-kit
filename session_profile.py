#!/usr/bin/env python3
"""Where did your Claude Code sessions spend their time and tokens? Read-only over your own transcripts.

    python session_profile.py [--projects DIR] [--hours 48] [--n 20] [--min-calls 3] [--json OUT]

For each of the newest N transcripts (default: every project under $CLAUDE_CONFIG_DIR or ~/.claude):
  * tool wall time and call count by kind: explore (Read/Grep/Glob, ls/cat/grep in Bash), test, edit, run_script,
    wait (sleep/poll), agent, web, browser, other
  * model time (gaps before each assistant message)
  * tokens: uncached input, cache writes, cache reads, output
  * startup context: the cache read + cache write + input of the FIRST assistant message, i.e. what the session
    carried before it did anything
Message content is never printed; only tool names, Bash command shapes (for classification) and usage counters.
"""
import argparse
import collections
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path

EXPLORE = re.compile(r"^\s*(cd [^;&]+(&&|;)\s*)?(ls|cat|head|tail|sed -n|wc|grep|rg|find|fd|tree|stat|file|du|"
                     r"git (status|log|diff|show|ls-files|grep)|jq|python3? -c .{0,40}(json.load|print))\b")
TEST = re.compile(r"unittest|pytest|\btest_[a-z0-9_]+\.py|py_compile|\b(npm|yarn|pnpm) (run )?test\b|jest|vitest")
WAIT = re.compile(r"\bsleep\b|until .*; do|while .*sleep|--wait\b|\bpoll\b")
TOKENS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")


def ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def classify(name, inp):
    if name in ("Read", "Grep", "Glob", "LS"):
        return "explore"
    if name in ("Edit", "Write", "NotebookEdit", "MultiEdit"):
        return "edit"
    if name in ("Agent", "Task"):
        return "agent"
    if name in ("WebFetch", "WebSearch"):
        return "web"
    if "browser" in name.lower() or "chrome" in name.lower():
        return "browser"
    if name in ("Monitor", "ScheduleWakeup"):
        return "wait"
    if name == "Bash":
        c = (inp or {}).get("command", "")
        if TEST.search(c):
            return "test"
        if WAIT.search(c):
            return "wait"
        if EXPLORE.search(c):
            return "explore"
        return "run_script"
    return "other"


def analyse(lines):
    """lines: iterable of transcript JSONL strings."""
    uses, tok = {}, collections.Counter()
    tool_t, tool_n, model_t = collections.Counter(), collections.Counter(), 0.0
    prev = first = last = None
    seen_msg, startup = set(), None
    for line in lines:
        if not line.strip():
            continue
        try:
            r = json.loads(line)
        except ValueError:
            continue
        t = r.get("timestamp")
        if not t:
            continue
        t = ts(t)
        first, last = first or t, t
        m = r.get("message") or {}
        c = m.get("content") if isinstance(m.get("content"), list) else []
        if r.get("type") == "assistant":
            mid = m.get("id")
            u = m.get("usage") or {}
            if mid not in seen_msg:
                seen_msg.add(mid)
                for k in TOKENS:
                    tok[k] += u.get(k) or 0
                if startup is None and u:
                    startup = sum(u.get(k) or 0 for k in TOKENS[:3])
                if prev:
                    model_t += max(0.0, t - prev)
            for x in c:
                if isinstance(x, dict) and x.get("type") == "tool_use":
                    uses[x["id"]] = (t, classify(x.get("name", ""), x.get("input")))
        elif r.get("type") == "user":
            for x in c:
                if isinstance(x, dict) and x.get("type") == "tool_result" and x.get("tool_use_id") in uses:
                    t0, k = uses.pop(x["tool_use_id"])
                    tool_t[k] += max(0.0, t - t0)
                    tool_n[k] += 1
        prev = t
    return dict(span_s=round((last or 0) - (first or 0)), model_s=round(model_t), startup_tokens=startup or 0,
                tool_s={k: round(v) for k, v in tool_t.items()}, tool_n=dict(tool_n), tokens=dict(tok),
                turns=len(seen_msg))


def default_projects():
    base = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
    return Path(base) / "projects"


def newest(projects: Path, hours: float, n: int):
    since = time.time() - hours * 3600
    files = [f for f in projects.glob("*/*.jsonl") if f.stat().st_mtime >= since]
    return sorted(files, key=lambda f: -f.stat().st_mtime)[:n]


def summarise(rows):
    tot, tn, tk = collections.Counter(), collections.Counter(), collections.Counter()
    for r in rows:
        tot["span_s"] += r["span_s"]
        tot["model_s"] += r["model_s"]
        for k, v in r["tool_s"].items():
            tot["tool_" + k] += v
        tn.update(r["tool_n"])
        tk.update(r["tokens"])
    starts = sorted(r["startup_tokens"] for r in rows if r["startup_tokens"])
    med = starts[len(starts) // 2] if starts else 0
    tool_total = sum(v for k, v in tot.items() if k.startswith("tool_")) or 1
    reads = tk.get("cache_read_input_tokens", 0)
    top3 = sum(sorted((r["tokens"].get("cache_read_input_tokens", 0) for r in rows), reverse=True)[:3])
    return dict(sessions=len(rows), totals=dict(tot), tool_calls=dict(tn), tokens=dict(tk),
                tool_share={k[5:]: round(100 * v / tool_total) for k, v in tot.items() if k.startswith("tool_")},
                startup_tokens_median=med,
                cache_share_pct=round(100 * reads / max(1, reads + tk.get("input_tokens", 0)
                                                        + tk.get("cache_creation_input_tokens", 0))),
                top3_sessions_share_of_reads_pct=round(100 * top3 / max(1, reads)))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--projects", type=Path, default=default_projects())
    ap.add_argument("--hours", type=float, default=48)
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--min-calls", type=int, default=3, help="skip sessions with fewer tool calls")
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    rows = []
    for f in newest(a.projects, a.hours, a.n * 3):
        with open(f, encoding="utf-8", errors="replace") as fh:
            r = analyse(fh)
        if sum(r["tool_n"].values()) >= a.min_calls:
            r["session"] = f.stem[:8]
            rows.append(r)
        if len(rows) >= a.n:
            break
    s = summarise(rows)
    print(f"{s['sessions']} sessions from {a.projects} (last {a.hours:g} h)")
    print(f"tool time share %: {s['tool_share']}")
    print(f"tool calls: {s['tool_calls']}")
    print(f"tokens: {s['tokens']}  (cache share {s['cache_share_pct']}%)")
    print(f"startup context median: {s['startup_tokens_median']:,} tokens; "
          f"top 3 sessions hold {s['top3_sessions_share_of_reads_pct']}% of cache reads")
    for r in rows:
        t = r["tool_s"]
        print(f"  {r['session']} turns {r['turns']:4d} span {r['span_s']:6d}s model {r['model_s']:6d}s "
              f"start {r['startup_tokens']:7,} expl {t.get('explore', 0):5d} test {t.get('test', 0):5d} "
              f"run {t.get('run_script', 0):5d} wait {t.get('wait', 0):5d}")
    if a.json:
        a.json.write_text(json.dumps(dict(summary=s, sessions=rows), indent=1))


if __name__ == "__main__":
    main()
