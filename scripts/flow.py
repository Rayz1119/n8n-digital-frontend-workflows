#!/usr/bin/env python3
"""n8n-digital-frontend-workflows runner: one subcommand per stage; n8n only orchestrates.
Exit code 0 = pass, non-zero = fail; results go to runs/<project>/<run_id>/<stage>/result.json"""
import argparse, datetime, glob, hashlib, json, os, re, shutil, subprocess, sys, tarfile, time, urllib.request
from pathlib import Path

ROOT = Path(os.environ.get("IC_ROOT", Path(__file__).resolve().parent.parent))
FLOW_VERSION = "1.0.0"
STAGES = ["init", "lint", "cdc", "sim", "formal", "synth", "lec", "gls", "dft", "sta"]
TITLES = {"init": "Spec and input check", "lint": "Lint syntax/style check", "cdc": "CDC clock-domain check",
          "sim": "Functional simulation regression and coverage", "formal": "Formal property verification",
          "synth": "Logic synthesis", "lec": "Formal equivalence check (RTL vs netlist)",
          "gls": "Gate-level simulation", "dft": "DFT rule check", "sta": "Static timing and power analysis"}

class Fail(Exception):
    pass

def need(cond, msg):
    if not cond:
        raise Fail(msg)

def sh(cmd, cwd, log, timeout=1800):
    """Run a command without a shell, append to the log, return (exit code, output)."""
    try:
        p = subprocess.run([str(c) for c in cmd], cwd=cwd, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, errors="replace", timeout=timeout)
        rc, out = p.returncode, p.stdout
    except FileNotFoundError:
        rc, out = 127, f"Tool not found: {cmd[0]}\n"
    except subprocess.TimeoutExpired:
        rc, out = 124, f"Timed out: {cmd[0]}\n"
    with open(log, "a", encoding="utf-8") as f:
        f.write("$ " + " ".join(map(str, cmd)) + "\n" + out + "\n")
    return rc, out

def yosys(script, d, log):
    f = d / "run.ys"
    f.write_text(script, encoding="utf-8")
    ylog = d / "yosys.log"
    rc, out = sh(["yosys", "-q", "-l", ylog, "-s", f], d, log)
    need(rc == 0, "Yosys failed: " + out.strip()[-600:])
    return ylog.read_text(encoding="utf-8", errors="replace")

def tool_versions():
    """Record tool versions for reproducibility (returns placeholders if a tool is missing)."""
    out = {}
    for name, cmd in (("verilator", ["verilator", "--version"]), ("yosys", ["yosys", "-V"]),
                      ("iverilog", ["iverilog", "-V"]), ("sta", ["sta", "-version"])):
        try:
            p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               text=True, errors="replace", timeout=30)
            lines = p.stdout.strip().splitlines()
            out[name] = lines[0] if lines else ""
        except Exception as e:
            out[name] = f"unavailable: {e}"
    return out

class Run:
    def __init__(self, project, run_id):
        self.dir = ROOT / "runs" / project / run_id
        self.proj = ROOT / "projects" / project
        self.project, self.run_id = project, run_id
        self.src = self.dir / "src"

    def cfg(self):
        f = self.src / "project.json"
        return json.loads((f if f.exists() else self.proj / "project.json").read_text(encoding="utf-8"))

    def files(self, key):
        out = []
        for pat in self.cfg()[key]:
            out += sorted(glob.glob(str(self.src / pat)))
        need(out, f"project.json: pattern '{key}' matched no files")
        return out

    def liberty(self):
        return ROOT / self.cfg()["liberty"]

    def netlist(self):
        return self.dir / "synth" / "netlist.v"

    def read_rtl(self, extra=""):
        return "".join(f'read_verilog -sv {extra} "{f}"\n' for f in self.files("rtl"))

# ---------------- Stages ----------------
def init(r, d, log):
    need(r.proj.is_dir(), f"Project does not exist: {r.proj}")
    need(not r.src.exists(), "This run_id has already been initialized")
    cfg = json.loads((r.proj / "project.json").read_text(encoding="utf-8"))
    spec = r.proj / cfg.get("spec", "spec.md")
    need(spec.is_file() and spec.stat().st_size > 0, "Missing design spec document")
    shutil.copytree(r.proj, r.src)   # Snapshot so the whole run uses the same inputs
    for k in ("rtl", "tb"):
        r.files(k)
    need((r.src / cfg["sdc"]).is_file(), "Missing SDC constraint file")
    need(r.liberty().is_file(), f"Missing liberty library: {r.liberty()}")
    tools = ["verilator", "iverilog", "vvp", "yosys", "sta"]
    missing = [t for t in tools if not shutil.which(t)]
    need(not missing, "Missing tools: " + ", ".join(missing))
    manifest = {str(p.relative_to(r.src)): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in sorted(r.src.rglob("*")) if p.is_file()}
    manifest["liberty"] = hashlib.sha256(r.liberty().read_bytes()).hexdigest()
    (d / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (d / "versions.json").write_text(json.dumps({"flow": FLOW_VERSION, "tools": tool_versions()}, indent=2), encoding="utf-8")
    return {"files": len(manifest), "top": cfg["top"]}

def lint(r, d, log):
    rc, out = sh(["verilator", "--lint-only", "-Wall", "--top-module", r.cfg()["top"], *r.files("rtl")], d, log)
    warns = len(re.findall(r"^%Warning", out, re.M))
    need(rc == 0, f"Lint failed ({warns} warnings): " + out.strip()[:800])
    return {"warnings": warns}

def cdc(r, d, log):
    """Structural CDC check: a crossing must be a single-bit direct connection into a two-flop synchronizer. Does not replace commercial CDC tools."""
    top = r.cfg()["top"]
    js = d / "netlist.json"
    yosys(r.read_rtl() + f"synth -flatten -top {top}\nwrite_json \"{js}\"\n", d, log)
    mod = json.loads(js.read_text(encoding="utf-8"))["modules"][top]
    name_of = {}
    for n, info in mod["netnames"].items():
        for i, b in enumerate(info["bits"]):
            if isinstance(b, int) and (b not in name_of or name_of[b].startswith("$")):
                name_of[b] = n if len(info["bits"]) == 1 else f"{n}[{i}]"
    async_in, pins = set(), set()
    for n, p in mod["ports"].items():
        if p["direction"] == "input":
            pins.update(p["bits"])
            if n in r.cfg().get("async_inputs", []):
                async_in.update(p["bits"])
    ffs, comb, loads = [], {}, {}
    for c in mod["cells"].values():
        t, con = c["type"], c["connections"]
        if re.match(r"\$_(S|A|AL)?DFF", t):
            ffs.append(con)
        else:
            ins = [b for p, bits in con.items() if c["port_directions"][p] == "input" for b in bits]
            for p, bits in con.items():
                if c["port_directions"][p] == "output":
                    for b in bits:
                        comb[b] = ins
        for p, bits in con.items():
            if c["port_directions"][p] == "input":
                for b in bits:
                    loads[b] = loads.get(b, 0) + 1
    q_of = {f["Q"][0]: f for f in ffs}

    def sources(bit):
        seen, stack, found = set(), [bit], []
        while stack:
            b = stack.pop()
            if b in seen:
                continue
            seen.add(b)
            if b in q_of or b in async_in:
                found.append(b)
            else:
                stack += comb.get(b, [])
        return found

    def synced(ff):
        q = ff["Q"][0]
        nxt = [g for g in ffs if g["D"][0] == q and g["C"] == ff["C"]]
        return len(nxt) == 1 and loads.get(q) == 1

    waivers = r.cfg().get("cdc_waivers", [])
    crossings, bad = 0, []
    for f in ffs:
        clk, dst = f["C"][0], name_of.get(f["Q"][0], "?")
        if clk not in pins:
            bad.append(f"{dst}: clock comes from internal logic (gated/derived clock), needs manual review")
        for pin in ("D", "E"):
            if pin not in f:
                continue
            start = f[pin][0]
            for s in sources(start):
                if s in q_of and q_of[s]["C"][0] == clk:
                    continue
                crossings += 1
                if not (pin == "D" and s == start and synced(f)):
                    bad.append(f"{name_of.get(s, '?')} -> {dst}: not through a two-flop synchronizer")
    bad = sorted({b for b in bad if not any(re.search(w, b) for w in waivers)})
    (d / "cdc.rpt").write_text("\n".join(bad) or "No violations\n", encoding="utf-8")
    need(not bad, f"CDC violations ({len(bad)}): " + "; ".join(bad[:5]))
    return {"flops": len(ffs), "crossings": crossings, "violations": 0}

def sim(r, d, log):
    cfg = r.cfg()
    dats, results = [], []
    for tb in r.files("tb"):
        name = Path(tb).stem
        obj = d / name
        rc, out = sh(["verilator", "--cc", "--exe", "--build", "-j", "0", "--timing", "--assert", "--coverage-line",
                      "-Wno-fatal", "--prefix", "Vtop", "--top-module", name, "--Mdir", obj, "-o", "simv",
                      *r.files("rtl"), tb, ROOT / "scripts" / "sim_main.cpp"], d, log)
        need(rc == 0, f"Failed to compile {name}: " + out.strip()[-800:])
        for seed in cfg.get("seeds", [1]):
            sd = d / f"{name}_seed{seed}"
            sd.mkdir(exist_ok=True)
            rc, out = sh([obj / "simv", f"+seed={seed}"], sd, log, timeout=600)
            ok = rc == 0 and "TEST PASSED" in out
            results.append({"test": name, "seed": seed, "pass": ok})
            if (sd / "coverage.dat").exists():
                dats.append(sd / "coverage.dat")
    failed = [f"{x['test']}(seed={x['seed']})" for x in results if not x["pass"]]
    need(not failed, "Simulation failed: " + ", ".join(failed))
    need(dats, "No coverage data was produced")
    info = d / "coverage.info"
    rc, out = sh(["verilator_coverage", "--write-info", info, *dats], d, log)
    need(rc == 0, "Coverage merge failed")
    dut = {os.path.realpath(f) for f in r.files("rtl")}
    hit = total = 0
    keep = False
    for line in info.read_text(encoding="utf-8").splitlines():
        if line.startswith("SF:"):
            keep = os.path.realpath(line[3:]) in dut
        elif keep and line.startswith("DA:"):
            total += 1
            hit += int(line.split(",")[1]) > 0
    need(total > 0, "DUT has no coverage points")
    cov = round(100 * hit / total, 1)
    need(cov >= cfg.get("coverage_min", 90), f"Line coverage {cov}% is below the threshold {cfg.get('coverage_min', 90)}%")
    return {"tests": len(results), "line_coverage": cov}

def formal(r, d, log):
    cfg = r.cfg()
    out = yosys(r.read_rtl("-formal") +
                f"prep -flatten -top {cfg['top']}\nmemory_map\nasync2sync\ndffunmap\nopt_clean\n"
                "select -assert-min 1 t:$assert\n"
                f"sat -verify -tempinduct -prove-asserts -set-init-zero -maxsteps {cfg.get('formal_depth', 20)}\n", d, log)
    need("Induction step proven: SUCCESS" in out, "Induction proof did not converge; add assertions or increase depth")
    return {"proof": "k-induction proof passed"}

def synth(r, d, log):
    top, lib, net = r.cfg()["top"], r.liberty(), r.netlist()
    out = yosys(f"read_liberty -lib \"{lib}\"\n" + r.read_rtl() +
                f"synth -flatten -top {top}\ndfflibmap -liberty \"{lib}\"\nabc -liberty \"{lib}\"\n"
                f"opt_clean -purge\ncheck -assert\ntee -o {d/'area.rpt'} stat -liberty \"{lib}\"\n"
                f"write_verilog -noattr \"{net}\"\n", d, log)
    need("Latch inferred" not in out, "Synthesis inferred a latch")
    rpt = (d / "area.rpt").read_text(encoding="utf-8")
    area = re.search(r"Chip area for .*?:\s*([\d.]+)", rpt)
    cells = re.search(r"Number of cells:\s*(\d+)", rpt)
    need(net.exists() and area and cells, "Incomplete synthesis result")
    return {"cells": int(cells[1]), "area": float(area[1])}

def lec(r, d, log):
    top, lib = r.cfg()["top"], r.liberty()
    yosys(r.read_rtl() +
          f"prep -flatten -top {top}\nmemory_map\nopt_clean\nrename {top} gold\ndesign -stash gold\n"
          f"read_liberty -ignore_miss_func \"{lib}\"\nread_verilog \"{r.netlist()}\"\n"
          f"prep -flatten -top {top}\nrename {top} gate\ndesign -stash gate\n"
          "design -copy-from gold -as gold gold\ndesign -copy-from gate -as gate gate\n"
          "equiv_make gold gate equiv\nhierarchy -top equiv\nasync2sync\n"
          "equiv_simple -seq 5\nequiv_induct -seq 5\nequiv_status -assert\n", d, log)
    return {"equivalence": "RTL and netlist are equivalent"}

def gls(r, d, log):
    cells = d / "cells.v"
    yosys(f"read_liberty -ignore_miss_func \"{r.liberty()}\"\nwrite_verilog -noattr \"{cells}\"\n", d, log)
    n = 0
    for tb in r.files("tb"):
        name = Path(tb).stem
        exe = d / f"{name}.vvp"
        rc, out = sh(["iverilog", "-g2012", "-s", name, "-o", exe, cells, r.netlist(), tb], d, log)
        need(rc == 0, "Gate-level compile failed: " + out[-600:])
        for seed in r.cfg().get("seeds", [1]):
            rc, out = sh(["vvp", "-n", exe, f"+seed={seed}"], d, log, timeout=600)
            need(rc == 0 and "TEST PASSED" in out, f"Gate-level simulation failed {name}(seed={seed})")
            n += 1
    return {"tests": n, "mode": "zero-delay (no SDF back-annotation)"}

def dft(r, d, log):
    """Pre-scan rule check: clocks and async resets must be driven directly by top-level ports; latches are not allowed."""
    top, js = r.cfg()["top"], d / "netlist.json"
    yosys(f"read_liberty -lib \"{r.liberty()}\"\nread_verilog \"{r.netlist()}\"\n"
          f"hierarchy -top {top}\nwrite_json \"{js}\"\n", d, log)
    mod = json.loads(js.read_text(encoding="utf-8"))["modules"][top]
    pins = {b for p in mod["ports"].values() if p["direction"] == "input" for b in p["bits"]}
    flops, bad = 0, []
    seq = r.cfg().get("seq_cells", {"DFF": ["CK"], "DFFR": ["CK", "RN"]})
    for name, c in mod["cells"].items():
        if re.search("latch", c["type"], re.I):
            bad.append(f"{name}: latch")
        if c["type"] in seq:
            flops += 1
            bad += [f"{name}.{p}: not directly controllable from a top-level port" for p in seq[c["type"]]
                    if c["connections"][p][0] not in pins]
    (d / "dft.rpt").write_text("\n".join(bad) or "No violations\n", encoding="utf-8")
    need(flops > 0, "No flip-flops recognized; check seq_cells in project.json")
    need(not bad, f"DFT violations ({len(bad)}): " + "; ".join(bad[:5]))
    return {"scan_candidate_flops": flops, "note": "rule check only; no scan insertion or ATPG"}

def sta(r, d, log):
    top, sdc = r.cfg()["top"], r.src / r.cfg()["sdc"]
    tcl = d / "sta.tcl"
    tcl.write_text(f"""read_liberty "{r.liberty()}"
read_verilog "{r.netlist()}"
link_design {top}
read_sdc "{sdc}"
check_setup -verbose
report_checks -path_delay max -digits 3
report_checks -path_delay min -digits 3
report_check_types -recovery -removal
report_worst_slack -max -digits 3
report_worst_slack -min -digits 3
report_tns -max -digits 3
report_power
""", encoding="utf-8")
    rc, out = sh(["sta", "-no_splash", "-exit", tcl], d, log)
    (d / "timing.rpt").write_text(out, encoding="utf-8")
    need(rc == 0 and not re.search(r"^Error", out, re.M), "OpenSTA failed: " + out[-600:])
    need(not re.search(r"^Warning.*(not found|no clock)|There (is|are) \d+ (unclocked|unconstrained|input ports? missing|output ports? missing)", out, re.M | re.I),
         "Incomplete constraints; see sta/timing.rpt")
    vals = {}
    for kind in ("max", "min"):
        m = re.search(rf"worst slack {kind}\s+(-?[\d.]+|INF)", out)
        need(m and m[1] != "INF", f"Could not parse a constrained {kind} path")
        vals["setup_wns" if kind == "max" else "hold_wns"] = float(m[1])
    lim = r.cfg().get("wns_min", 0.0)
    need(min(vals.values()) >= lim, f"Timing violation: {vals}")
    p = re.search(r"^Total\s+\S+\s+\S+\s+\S+\s+(\S+)", out, re.M)
    if p:
        vals["power_W_estimate"] = float(p[1])
    return vals

# ---------------- Report / Handoff / AI diagnosis ----------------
def results(r):
    out = {}
    for s in STAGES:
        f = r.dir / s / "result.json"
        data = None
        if f.exists():
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                data = None
        out[s] = data if isinstance(data, dict) and "status" in data else {"status": "NOT_RUN"}
    return out

def diagnose(r, res):
    """When ANTHROPIC_API_KEY is set, send the failing log to an LLM for fix suggestions (optional)."""
    key = os.environ.get("ANTHROPIC_API_KEY")
    bad = [s for s in STAGES if res[s]["status"] == "FAIL"]
    if not key or not bad:
        return ""
    s = bad[0]
    log = r.dir / s / "stage.log"
    rtl = "\n".join(Path(f).read_text(encoding="utf-8", errors="replace") for f in glob.glob(str(r.src / "rtl" / "*")))
    prompt = (f"n8n-digital-frontend-workflows failed at stage {s}. Error: {res[s].get('error')}\nLog tail:\n"
              f"{log.read_text(encoding='utf-8', errors='replace')[-6000:] if log.exists() else ''}\nRTL:\n{rtl[:20000]}\nPlease give the root cause and suggested fixes.")
    body = json.dumps({"model": os.environ.get("AI_MODEL", "claude-sonnet-4-5"), "max_tokens": 2000,
                       "messages": [{"role": "user", "content": prompt}]}).encode()
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", body, {
        "x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return "".join(c.get("text", "") for c in json.load(resp)["content"])
    except Exception as e:
        return f"AI diagnosis call failed: {e}"

def report(r):
    r.dir.mkdir(parents=True, exist_ok=True)
    res = results(r)
    ok = all(res[s]["status"] == "PASS" for s in STAGES)
    generated = datetime.datetime.now().isoformat(timespec="seconds")
    lines = [f"# Frontend signoff report: {r.project}", f"Run ID: {r.run_id}",
             f"Time: {generated}",
             f"Result: {'PASS' if ok else 'FAIL'}", "", "| Stage | Status | Metrics/Error |", "|---|---|---|"]
    for s in STAGES:
        info = {k: v for k, v in res[s].items() if k not in ("status", "stage")}
        txt = json.dumps(info, ensure_ascii=False) if info else ""
        lines.append(f"| {TITLES[s]} | {res[s]['status']} | {txt[:300].replace('|', '/').replace(chr(10), ' ')} |")
    advice = diagnose(r, res)
    if advice:
        lines += ["", "## AI diagnosis (for reference only, needs manual confirmation)", advice]
    (r.dir / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    summary = {"project": r.project, "run_id": r.run_id, "status": "PASS" if ok else "FAIL",
               "generated_at": generated, "stages": {s: res[s] for s in STAGES}}
    (r.dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    package = None
    if ok:   # only generate the backend handoff package when every stage passes
        package = r.dir / f"{r.project}_{r.run_id}_handoff.tar.gz"
        with tarfile.open(package, "w:gz") as t:
            for p, arc in [(r.netlist(), "netlist.v"), (r.src / r.cfg()["sdc"], "constraints.sdc"),
                           (r.src / "rtl", "rtl"), (r.src / r.cfg().get("spec", "spec.md"), "spec.md"),
                           (r.dir / "summary.md", "summary.md"), (r.dir / "summary.json", "summary.json"),
                           (r.dir / "init" / "manifest.json", "manifest.json"),
                           (r.dir / "sta" / "timing.rpt", "timing.rpt"), (r.dir / "synth" / "area.rpt", "area.rpt")]:
                t.add(p, arcname=arc)
            for p, arc in [(r.src / "project.json", "project.json"),
                           (r.dir / "init" / "versions.json", "versions.json")]:
                if p.exists():
                    t.add(p, arcname=arc)
    failed = [{"stage": s, "error": res[s].get("error", "")} for s in STAGES if res[s]["status"] == "FAIL"]
    out = {"status": "PASS" if ok else "FAIL", "summary": str(r.dir / "summary.md"),
           "summary_json": str(r.dir / "summary.json"), "package": str(package) if package else None,
           "failed": failed, "stages": {s: res[s]["status"] for s in STAGES}}
    print(json.dumps(out, ensure_ascii=False))
    return 0

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", choices=STAGES + ["report", "all"])
    ap.add_argument("--project", required=True)
    ap.add_argument("--run-id", required=True)
    a = ap.parse_args()
    for v in (a.project, a.run_id):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", v):
            sys.exit("project / run-id may only contain letters, digits, underscores and hyphens")
    r = Run(a.project, a.run_id)
    if a.stage == "report":
        return report(r)
    if a.stage == "all":   # CLI entry point without n8n
        for s in STAGES:
            if run_stage(r, s):
                break
        report(r)
        return 0 if all(x["status"] == "PASS" for x in results(r).values()) else 1
    return run_stage(r, a.stage)

def run_stage(r, stage):
    if stage != "init" and not r.src.exists():
        print(json.dumps({"stage": stage, "status": "FAIL", "error": "Run init first"}, ensure_ascii=False))
        return 1
    d = r.dir / stage
    d.mkdir(parents=True, exist_ok=True)
    log = d / "stage.log"
    started = datetime.datetime.now().isoformat(timespec="seconds")
    t0 = time.time()
    try:
        override = r.cfg().get("override", {}).get(stage)
        if override:   # replace with a commercial-tool script: judged by exit code
            p = subprocess.run(override, shell=True, cwd=d, capture_output=True, text=True,
                               env={**os.environ, "RUN_DIR": str(r.dir), "SRC_DIR": str(r.src)})
            log.write_text(p.stdout + p.stderr, encoding="utf-8")
            need(p.returncode == 0, "Custom command failed: " + (p.stdout + p.stderr)[-600:])
            data = {"tool": "override"}
        else:
            data = globals()[stage](r, d, log)
        res = {"stage": stage, "status": "PASS", **data}
    except Exception as e:
        res = {"stage": stage, "status": "FAIL", "error": str(e)}
    res["started_at"] = started
    res["duration_ms"] = int((time.time() - t0) * 1000)
    (d / "result.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False))
    return 0 if res["status"] == "PASS" else 1

if __name__ == "__main__":
    sys.exit(main())
