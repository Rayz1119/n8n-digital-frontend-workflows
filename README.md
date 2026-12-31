# n8n-digital-frontend-workflows

> v1.0 · ten-stage digital IC frontend flow orchestrated by n8n · open-source toolchain by default

```
Trigger (Manual / Webhook) → Validate Parameters → 01 Spec and Input Check → 02 Lint → 03 CDC Check
→ 04 Simulation and Coverage → 05 Formal Verification → 06 Logic Synthesis → 07 Equivalence Check
→ 08 Gate-Level Simulation → 09 DFT Check → 10 STA and Power → 11 Signoff Report and Handoff → Pass / Fail
```

Any failing stage jumps straight to stage 11 to produce the report; later stages do not run and no handoff package is generated.

## Quick start

```bash
mkdir -p runs && sudo chown -R 1000:1000 runs
docker compose up -d --build        # the first build compiles OpenSTA and may take a while
```

Open http://localhost:5678 → create a workflow → Import from File → `n8n/n8n-digital-frontend-workflows.json` → run it.

Webhook: configure a Header Auth credential on the **Webhook Trigger** node, enable the workflow, then:

```bash
curl -X POST http://localhost:5678/webhook/n8n-digital-frontend-workflows \
  -H '<header-name>: <secret>' -H 'Content-Type: application/json' \
  -d '{"project":"sync_fifo"}'
```

You can also run it without n8n: `python3 scripts/flow.py all --project sync_fifo --run-id test1`, or `make run`.

> `docker-compose.yml` explicitly enables the Execute Command node that n8n 2.x disables by default via `NODES_EXCLUDE: "[]"`; port 5678 is bound to `127.0.0.1` only.

## Offline tests (no EDA tools needed)

```bash
python3 -m unittest discover -s tests -v
# or
make test
```

The tests replace the ten stages through the `override` hook in `project.json` using the stand-in `tests/fake_stage.py`, so they run on any machine with Python. They cover:

- the all-pass path generates `summary.md`, `summary.json` and the handoff package;
- a failing stage stops the flow, later stages are `NOT_RUN`, and no handoff package is produced;
- invalid project names are rejected;
- the n8n workflow JSON has valid connections, all ten failure branches point at the report node, and commands use the validated parameter.

For a real EDA end-to-end run, use the Ubuntu environment (or the Docker image from this repo) with Verilator, Yosys, Icarus Verilog and OpenSTA installed and run `make run`.

## Features

- **Fail-fast ten-stage flow**: a failing stage jumps straight to the report; later stages are skipped and no handoff package is produced.
- **Reproducible inputs**: each run snapshots the project and writes a SHA-256 manifest; `init` also records tool versions in `versions.json`.
- **Clear per-stage metrics**: every `result.json` carries `started_at` and `duration_ms`, and n8n's failure message names the first failing stage.
- **Machine-readable outputs**: `summary.md` plus `summary.json` (per-stage results and a `failed` list); CLI output includes `failed` and the package path.
- **Complete handoff package**: netlist, constraints, RTL, spec, reports, manifest, `project.json`, `summary.json` and `versions.json`.
- **Offline automated tests** (`tests/`, 9 cases): pass/fail gating, report generation, handoff packaging and workflow JSON structure.
- **Engineered for delivery**: Makefile, GitHub Actions CI, MIT license, Docker healthcheck and restart policy, UTF-8 text I/O throughout.

## Repository layout

```
n8n-digital-frontend-workflows/
├── n8n/n8n-digital-frontend-workflows.json     # n8n workflow (20 nodes)
├── scripts/flow.py               # orchestrator and ten-stage executor
├── scripts/sim_main.cpp          # Verilator coverage simulation entry
├── projects/sync_fifo/           # example design: synchronous FIFO
├── lib/demo.lib                  # demo liberty library (values are fictional)
├── tests/                        # offline automated tests
├── Makefile / Dockerfile / docker-compose.yml
├── README.md / LICENSE
└── runs/                         # run artifacts (gitignored)
```

## Using your own design

Copy `projects/sync_fifo`, edit `project.json`, and note:

- The testbench filename must match the top module name, read `+seed=N`, and print `TEST PASSED` on success; gate-level simulation reuses it, so it must not depend on internal signals or parameter overrides.
- The RTL must contain at least one `ifdef FORMAL` assertion; the Yosys 0.33 used for synthesis has limited SystemVerilog support.
- `lib/demo.lib` is a demo library with fictional values. To use a PDK library, change `liberty` and set `seq_cells`, e.g. `{"DFF cell name in the library": ["clock pin", "async reset pin"]}`.
- Put asynchronous input ports in `async_inputs`; put CDC waivers as regular expressions in `cdc_waivers`.

## Plugging in commercial tools

Override stages in `project.json`; exit code 0 means pass:

```json
"override": {"synth": "dc_shell -f $SRC_DIR/scripts/dc.tcl", "sta": "pt_shell -f $SRC_DIR/scripts/pt.tcl"}
```

Provide the tools and licenses in the image yourself. Your scripts must check violations and return non-zero; when overriding `synth`, write the netlist to `$RUN_DIR/synth/netlist.v`, and the handoff package also expects `$RUN_DIR/synth/area.rpt` and `$RUN_DIR/sta/timing.rpt`.

## Capability boundaries (read before tape-out)

| Area | What this flow covers | Not covered |
|---|---|---|
| Architecture/spec/RTL authoring | Checks that the spec document exists | Content review and coding remain manual |
| CDC | Structural check for single-bit two-flop synchronizers | Handshake/async-FIFO recognition, RDC (use SpyGlass or similar) |
| Verification | Self-checking testbench, multiple seeds, line coverage | UVM, toggle/functional coverage |
| Formal | k-induction (clock differences ignored; single-clock only) | Multi-clock properties |
| DFT | Clock/reset controllability, latches | Scan insertion, ATPG, MBIST |
| STA | Single corner, ideal clock | Multi-corner multi-mode, SDF back-annotation |
| Power | Leakage estimate with the demo library only | Switching-activity power analysis, UPF low power |

When AI diagnosis is enabled, the failing log and RTL source are sent to the Anthropic API; do not set the key for confidential designs.

## Security notes

- The Execute Command node can run arbitrary commands; keep the service on localhost or a trusted network and never expose port 5678 to the public internet.
- The Webhook requires Header Auth; create a dedicated credential and do not reuse other secrets.
- Commands in `override` come from `project.json`; only use trusted project configurations.

## License

MIT — see [LICENSE](LICENSE).
