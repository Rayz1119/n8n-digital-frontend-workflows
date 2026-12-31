#!/usr/bin/env python3
"""Offline tests for the IC frontend orchestrator (scripts/flow.py).

The real EDA stages are replaced by tests/fake_stage.py through the same
`override` mechanism that commercial-tool integration uses. This lets the
tests verify gating, report generation and handoff packaging on any machine
with Python, without Verilator/Yosys/OpenSTA installed.
"""
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FLOW = ROOT / "scripts" / "flow.py"
FAKE = ROOT / "tests" / "fake_stage.py"
STAGES = ["init", "lint", "cdc", "sim", "formal", "synth", "lec", "gls", "dft", "sta"]


def q(path):
    return '"%s"' % str(path).replace('"', '\\"')


class OrchestratorTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="icflow_test_"))
        self.run_dir = self.root / "runs" / "demo" / "t1"
        self.src = self.run_dir / "src"
        (self.src / "rtl").mkdir(parents=True)
        (self.src / "constraints").mkdir()
        (self.src / "rtl" / "demo.v").write_text("module demo; endmodule\n")
        (self.src / "constraints" / "demo.sdc").write_text("create_clock -period 10 clk\n")
        (self.src / "spec.md").write_text("# demo\n")
        self.write_project(None)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def write_project(self, fail_stage):
        overrides = {}
        for stage in STAGES:
            if stage == fail_stage:
                overrides[stage] = "%s %s fail" % (q(sys.executable), q(FAKE))
            else:
                overrides[stage] = "%s %s %s" % (q(sys.executable), q(FAKE), stage)
        cfg = {
            "top": "demo", "spec": "spec.md", "rtl": ["rtl/*.v"], "tb": ["tb/*.sv"],
            "sdc": "constraints/demo.sdc", "liberty": "lib/demo.lib", "seeds": [1],
            "coverage_min": 1, "override": overrides,
        }
        (self.src / "project.json").write_text(json.dumps(cfg, indent=2))

    def run_flow(self, *args):
        env = dict(os.environ)
        env["IC_ROOT"] = str(self.root)
        return subprocess.run([sys.executable, str(FLOW), *args], env=env,
                              capture_output=True, text=True)

    def test_pass_builds_handoff(self):
        res = self.run_flow("all", "--project", "demo", "--run-id", "t1")
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        summary = (self.run_dir / "summary.md").read_text(encoding="utf-8")
        self.assertIn("PASS", summary)
        for stage in STAGES:
            data = json.loads((self.run_dir / stage / "result.json").read_text(encoding="utf-8"))
            self.assertEqual(data["status"], "PASS", stage)
            self.assertIn("duration_ms", data)
        pkg = self.run_dir / "demo_t1_handoff.tar.gz"
        self.assertTrue(pkg.exists())
        with tarfile.open(pkg, "r:gz") as tar:
            names = tar.getnames()
        for expected in ("netlist.v", "constraints.sdc", "spec.md", "summary.md", "summary.json",
                         "manifest.json", "timing.rpt", "area.rpt", "project.json", "versions.json"):
            self.assertIn(expected, names)
        sj = json.loads((self.run_dir / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(sj["status"], "PASS")

    def test_fail_stops_and_no_handoff(self):
        self.write_project("sim")
        res = self.run_flow("all", "--project", "demo", "--run-id", "t1")
        self.assertNotEqual(res.returncode, 0)
        summary = (self.run_dir / "summary.md").read_text(encoding="utf-8")
        self.assertIn("FAIL", summary)
        sim = json.loads((self.run_dir / "sim" / "result.json").read_text(encoding="utf-8"))
        self.assertEqual(sim["status"], "FAIL")
        for stage in STAGES[STAGES.index("sim") + 1:]:
            p = self.run_dir / stage / "result.json"
            data = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"status": "NOT_RUN"}
            self.assertEqual(data["status"], "NOT_RUN", stage)
        self.assertFalse(list(self.run_dir.glob("*handoff.tar.gz")))
        last = json.loads(res.stdout.strip().splitlines()[-1])
        self.assertEqual(last["status"], "FAIL")
        self.assertTrue(last["failed"])

    def test_invalid_names_rejected(self):
        res = self.run_flow("all", "--project", "bad project!", "--run-id", "t1")
        self.assertNotEqual(res.returncode, 0)

    def test_report_command(self):
        res = self.run_flow("report", "--project", "demo", "--run-id", "t1")
        self.assertEqual(res.returncode, 0, res.stderr)
        last = json.loads(res.stdout.strip().splitlines()[-1])
        self.assertEqual(last["status"], "FAIL")
        self.assertTrue((self.run_dir / "summary.md").exists())


if __name__ == "__main__":
    unittest.main()
