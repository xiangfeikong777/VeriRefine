"""Canonical filenames for one design's ITB folder (<out_dir>/itb/<id>/)."""

from __future__ import annotations

from pathlib import Path

PROMPTS_ROOT = Path(__file__).resolve().parent.parent / "prompts"

# llm/ — Stage 1 & 2 outputs
PLAN_JSON = "plan.json"
STIMULUS_SV = "stimulus.sv"

# sim/ — assembly + iverilog artifacts
DUT_FILENAME = "dut.sv"
HARNESS_SV = "harness.sv"
SIM_DIGEST = "sim_digest.json"
SIM_DIGEST_TXT = "sim_digest.txt"
SIM_VVP = "sim.vvp"

# SystemVerilog module name of the generated stimulus
STIMULUS_MODULE = "itb_stimulus"


def sim_dir(run_dir: Path) -> Path:
    return run_dir / "sim"
