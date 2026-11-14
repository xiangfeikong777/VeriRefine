# --- VeriRefine configuration ---

import os
from pathlib import Path

_HERE = Path(__file__).parent
_REPO = _HERE.parent

# Benchmark dataset roots
RTLLM2_ROOT       = _REPO / "RTLLM2.0"
VERILOG_EVAL_ROOT = _REPO / "VerilogEval_2.0"

# --- Model used by every LLM stage ---
# The default calls Claude Sonnet 4.6 through the Anthropic API (ANTHROPIC_API_KEY).
MODEL = os.environ.get("VERIREFINE_MODEL", "claude-sonnet-4-6")

# Optional: set the key here instead of the environment (environment / .env is
# preferred; never commit real keys).
ANTHROPIC_API_KEY = ""  # empty → use ANTHROPIC_API_KEY from the environment

# --- Generation settings ---
MAX_TOKENS  = 16384  # complex designs (e.g. float_multi) exceed 8k output tokens
TEMPERATURE = 0.0  # all VeriRefine configurations and the Direct baseline

# --- Pipeline settings ---
MAX_IR_RETRIES  = 3  # schema/audit feedback retries inside one IR generation call
MAX_RTL_RETRIES = 3

# Floors for the ITB debug-loop limits of runners/verirefine.py.
MAX_AGENTIC_IR_RETRIES  = 2
MAX_AGENTIC_RTL_RETRIES = 2
