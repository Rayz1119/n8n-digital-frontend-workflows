#!/usr/bin/env python3
"""Minimal stand-in for an EDA stage, used by orchestrator tests.

It writes only the artifacts that flow.py's report/packaging logic needs,
so the test suite can exercise pass/fail gating without any real EDA tools.
"""
import json
import os
import sys
from pathlib import Path


def main():
    if len(sys.argv) < 2:
        sys.exit("usage: fake_stage.py <stage|fail>")
    stage = sys.argv[1]
    if stage == "fail":
        sys.exit(1)
    run_dir = Path(os.environ["RUN_DIR"])
    stage_dir = run_dir / stage
    stage_dir.mkdir(parents=True, exist_ok=True)
    if stage == "init":
        (stage_dir / "manifest.json").write_text(json.dumps({"fake": "manifest"}))
        (stage_dir / "versions.json").write_text(json.dumps({"flow": "test", "tools": {}}))
    elif stage == "synth":
        (stage_dir / "netlist.v").write_text("module demo; endmodule\n")
        (stage_dir / "area.rpt").write_text("area\n")
    elif stage == "sta":
        (stage_dir / "timing.rpt").write_text("timing\n")
    sys.exit(0)


if __name__ == "__main__":
    main()
