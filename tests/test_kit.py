#!/usr/bin/env python3
"""python -m unittest discover -s tests -v   (stdlib only; Linux-only parts skip elsewhere)"""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import grep_scope_guard as g  # noqa: E402
import ignore_probe  # noqa: E402
import load_sample  # noqa: E402
import session_profile as sp  # noqa: E402


def call(path=None, cwd="/srv/work", **kw):
    ti = {"pattern": "x", **({"path": path} if path else {}), **kw}
    return {"tool_name": "Grep", "tool_input": ti, "cwd": cwd}


class GrepScope(unittest.TestCase):
    ROOTS = {"/", "/srv/work"}

    def test_off_allows_everything(self):
        self.assertIsNone(g.decide(call(), enabled=False, roots=self.ROOTS))

    def test_root_without_filter_denied(self):
        for c in (call(), call(path="/"), call(path="/srv/work")):
            out = g.decide(c, enabled=True, roots=self.ROOTS)
            self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
            self.assertIn("Top-level folders", out["hookSpecificOutput"]["permissionDecisionReason"])

    def test_filters_or_subfolder_allowed(self):
        self.assertIsNone(g.decide(call(glob="*.py"), enabled=True, roots=self.ROOTS))
        self.assertIsNone(g.decide(call(type="py"), enabled=True, roots=self.ROOTS))
        self.assertIsNone(g.decide(call(path="/srv/work/app"), enabled=True, roots=self.ROOTS))
        self.assertIsNone(g.decide(call(cwd="/srv/work/app"), enabled=True, roots=self.ROOTS))

    def test_other_tools_untouched(self):
        self.assertIsNone(g.decide({"tool_name": "Glob", "tool_input": {}, "cwd": "/"}, enabled=True, roots=self.ROOTS))

    def test_env_roots_and_off_switch(self):
        os.environ["GREP_GUARD_ROOTS"] = os.pathsep.join(["/srv/work", "/data"])
        try:
            self.assertTrue({"/", "/srv/work", "/data"} <= g.giant_roots())
        finally:
            del os.environ["GREP_GUARD_ROOTS"]
        os.environ["GREP_GUARD_OFF"] = "1"
        try:
            self.assertIsNone(g.decide(call(path="/")))
        finally:
            del os.environ["GREP_GUARD_OFF"]


def transcript():
    def a(t, mid, usage, content):
        return {"type": "assistant", "timestamp": t, "message": {"id": mid, "usage": usage, "content": content}}

    def u(t, tid):
        return {"type": "user", "timestamp": t, "message": {"content": [{"type": "tool_result", "tool_use_id": tid}]}}
    rows = [
        {"type": "user", "timestamp": "2026-12-01T10:00:00Z", "message": {"content": "do the thing"}},
        a("2026-12-01T10:00:05Z", "m1", {"input_tokens": 3, "cache_creation_input_tokens": 1000,
                                          "cache_read_input_tokens": 40000, "output_tokens": 50},
          [{"type": "tool_use", "id": "t1", "name": "Grep", "input": {"pattern": "x"}}]),
        u("2026-12-01T10:00:09Z", "t1"),
        a("2026-12-01T10:00:12Z", "m2", {"input_tokens": 1, "cache_read_input_tokens": 41000, "output_tokens": 20},
          [{"type": "tool_use", "id": "t2", "name": "Bash", "input": {"command": "python3 -m unittest -q"}}]),
        u("2026-12-01T10:00:42Z", "t2"),
        a("2026-12-01T10:00:45Z", "m3", {"output_tokens": 10},
          [{"type": "tool_use", "id": "t3", "name": "Bash", "input": {"command": "python3 build.py"}}]),
        u("2026-12-01T10:01:45Z", "t3"),
    ]
    return [json.dumps(r) for r in rows] + ["", "not json"]


class SessionProfile(unittest.TestCase):
    def test_classify(self):
        self.assertEqual(sp.classify("Read", {}), "explore")
        self.assertEqual(sp.classify("Bash", {"command": "ls -la"}), "explore")
        self.assertEqual(sp.classify("Bash", {"command": "pytest -q"}), "test")
        self.assertEqual(sp.classify("Bash", {"command": "sleep 30"}), "wait")
        self.assertEqual(sp.classify("Bash", {"command": "python3 make_report.py"}), "run_script")
        self.assertEqual(sp.classify("Edit", {}), "edit")

    def test_analyse(self):
        r = sp.analyse(transcript())
        self.assertEqual(r["tool_n"], {"explore": 1, "test": 1, "run_script": 1})
        self.assertEqual(r["tool_s"], {"explore": 4, "test": 30, "run_script": 60})
        self.assertEqual(r["startup_tokens"], 41003)
        self.assertEqual(r["tokens"]["cache_read_input_tokens"], 81000)
        self.assertEqual(r["turns"], 3)
        self.assertEqual(r["span_s"], 105)

    def test_newest_and_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "proj"
            p.mkdir()
            (p / "s1.jsonl").write_text("\n".join(transcript()))
            files = sp.newest(Path(tmp), 1, 5)
            self.assertEqual(len(files), 1)
            s = sp.summarise([sp.analyse(open(files[0]))])
            self.assertEqual(s["sessions"], 1)
            self.assertEqual(s["startup_tokens_median"], 41003)
            self.assertGreater(s["cache_share_pct"], 90)


class LoadSample(unittest.TestCase):
    def test_kinds(self):
        home = os.path.expanduser("~")
        self.assertEqual(load_sample.kind_of("ugrep", f"/usr/bin/ugrep -r -l x {home}"), "search_wholetree")
        self.assertEqual(load_sample.kind_of("rg", "rg -l x src/app"), "search_scoped")
        self.assertEqual(load_sample.kind_of("python3", "python3 -m pytest -q"), "tests")
        self.assertEqual(load_sample.kind_of("git", "git status --porcelain"), "git")
        self.assertEqual(load_sample.kind_of("kswapd0", ""), "kernel")
        self.assertEqual(load_sample.kind_of("mystery", "mystery --x"), "other")

    def test_unit_of(self):
        self.assertEqual(load_sample.unit_of("/system.slice/cron.service"), "cron.service")
        self.assertEqual(load_sample.unit_of("/user.slice/user-1000.slice"), "user-1000.slice")

    @unittest.skipUnless(Path("/proc/stat").exists(), "Linux only")
    def test_short_sample_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            sys.argv = ["load_sample.py", "t", "--sample", "2", "--step", "1", "--out", tmp]
            load_sample.main()
            d = json.loads((Path(tmp) / "t.json").read_text())
            self.assertIn("kinds_core_s", d)
            self.assertTrue((Path(tmp) / "t.md").exists())


class IgnoreProbe(unittest.TestCase):
    def test_tree_and_folders(self):
        with tempfile.TemporaryDirectory() as tmp:
            ignore_probe.build_tree(Path(tmp))
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir() if p.is_dir()), list("abcd"))
        self.assertEqual(ignore_probe.folders(["a/x.txt", "./b/x.txt", ""]), ["a", "b"])

    @unittest.skipUnless(shutil.which("rg"), "ripgrep not installed")
    def test_rg_honours_all_three(self):
        self.assertEqual(ignore_probe.probe(None)["rg"], ["a"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
