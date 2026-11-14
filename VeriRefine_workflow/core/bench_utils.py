#!/usr/bin/env python3
"""bench_utils.py — Shared utilities for the RTLLM agentic pipeline."""

from __future__ import annotations

import os
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from dotenv import load_dotenv
load_dotenv(Path(__file__).parent.parent.parent / ".env")

_HERE     = Path(__file__).parent
_PIPELINE = _HERE.parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_PIPELINE))

import config as _cfg                             # noqa: E402
from tb.ext_tb_compat import preprocess_testbench     # noqa: E402

# --- Constants ---

IVERILOG    = os.environ.get("IVERILOG_BIN", "iverilog")
SIM_TIMEOUT = 30  # seconds per simulation run

CATEGORIES: list[str] = ["Arithmetic", "Control", "Memory", "Miscellaneous"]

# Designs excluded from all runs (simulation-only models without synthesizable
# structure).
SKIP_DESIGNS: set[str] = set()

PASS_PATTERN       = "Your Design Passed"
FAIL_PATTERN       = "Error"
VEVAL_PASS_PATTERN = "Mismatches: 0 in"


# --- Design discovery ---

def discover_designs(categories: list[str], root: Path | None = None) -> list[dict]:
    """Scan an RTLLM-style benchmark root for design_description.txt files. root defaults
    to RTLLM2.0/ (set in config.py); pass a different Path to target an alternate
    dataset with the same category/design folder layout.
    """
    if root is None:
        root = _cfg.RTLLM2_ROOT
    designs = []
    for cat in CATEGORIES:
        if cat not in categories:
            continue
        cat_dir = root / cat
        if not cat_dir.exists():
            continue
        for spec in sorted(cat_dir.rglob("design_description.txt")):
            module_dir  = spec.parent
            module_name = module_dir.name
            if module_name in SKIP_DESIGNS:
                print(f"  [skip] {module_name} — excluded (simulation-only model)")
                continue
            testbench = module_dir / "testbench.v"
            designs.append({
                "module_name":    module_name,
                "file_name":      module_name,
                "category":       cat,
                "spec_path":      spec,
                "module_dir":     module_dir,
                "testbench_path": testbench,
                "bench_type":     "rtllm",
            })
    return designs


def discover_verilog_eval() -> list[dict]:
    """Discover all VerilogEval v2 problems from VerilogEval_2.0/."""
    root = _cfg.VERILOG_EVAL_ROOT
    designs = []
    for prompt_file in sorted(root.glob("*_prompt.txt")):
        stem    = prompt_file.stem[: -len("_prompt")]  # e.g. "Prob001_zero"
        test_sv = root / f"{stem}_test.sv"
        if not test_sv.exists():
            continue
        ref_sv = root / f"{stem}_ref.sv"
        designs.append({
            "module_name":    "TopModule",
            "file_name":      stem,
            "category":       "VerilogEval",
            "spec_path":      prompt_file,
            "module_dir":     root,
            "testbench_path": test_sv,
            "ref_path":       ref_sv if ref_sv.exists() else None,
            "bench_type":     "verilog_eval",
        })
    return designs


# --- Simulation ---

def run_simulation(
    verilog_path: Path,
    testbench_path: Path,
    module_name: str,
    bench_type: str = "rtllm",
    extra_srcs: list[Path] | None = None,
) -> tuple[bool, str]:
    """Compile with iverilog and simulate."""
    if not testbench_path.exists():
        return False, "testbench.v not found"

    artifacts_root = verilog_path.parent / 'benchmark_checks' / module_name
    artifacts_root.mkdir(parents=True, exist_ok=True)
    artifacts = Path(tempfile.mkdtemp(prefix='attempt_', dir=artifacts_root))
    compat_tb = preprocess_testbench(testbench_path, module_name, artifact_dir=artifacts)
    effective_tb = compat_tb if compat_tb is not None else testbench_path

    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            sim_bin = Path(tmpdir) / "sim"

            compile_cmd = [
                IVERILOG, "-g2012",
                "-o", str(sim_bin),
                str(verilog_path),
                str(effective_tb),
            ]
            for src in (extra_srcs or []):
                compile_cmd.append(str(src))
            cp = subprocess.run(
                compile_cmd,
                capture_output=True, text=True, timeout=SIM_TIMEOUT,
            )
            (artifacts/'compile.stdout.log').write_text(cp.stdout)
            (artifacts/'compile.stderr.log').write_text(cp.stderr)
            (artifacts/'compile_command.json').write_text(json.dumps(compile_cmd))
            if cp.returncode != 0:
                (artifacts/'result.json').write_text(json.dumps({'status':'COMPILE_FAIL'}))
                snippet = (cp.stderr or cp.stdout)[-500:].strip()
                return False, f"[compile error]\n{snippet}"

            vvp_bin = Path(IVERILOG).parent / "vvp"
            vvp_cmd = str(vvp_bin) if vvp_bin.exists() else "vvp"
            sp = subprocess.run(
                [vvp_cmd, str(sim_bin)],
                capture_output=True, text=True, timeout=SIM_TIMEOUT,
                cwd=str(testbench_path.parent),
            )
            (artifacts/'simulation.stdout.log').write_text(sp.stdout)
            (artifacts/'simulation.stderr.log').write_text(sp.stderr)
            output  = sp.stdout + sp.stderr
            snippet = output[-600:].strip()

            if bench_type == "verilog_eval":
                passed = VEVAL_PASS_PATTERN in output
            else:
                passed = PASS_PATTERN in output and FAIL_PATTERN not in output
            # A success banner cannot cancel an earlier failed assertion. VerilogEval's
            # official verdict is the total "Mismatches: N in M samples" line only; its
            # per-output "Hint: Output 'x' has N mismatches" lines are diagnostics.
            if bench_type == "verilog_eval":
                failed = re.search(r"Mismatches:\s*[1-9]\d*", output)
            else:
                failed = re.search(r"\b(?:fail(?:ed|ure|ures)?|error|fatal|mismatch)\b|Mismatches:\s*[1-9]\d*", output, re.I)
            passed = passed and sp.returncode == 0 and not failed
            (artifacts/'result.json').write_text(json.dumps({'status':'PASS' if passed else 'FAIL', 'returncode':sp.returncode,'failure_evidence':failed.group(0) if failed else None,'evaluation_adapted':(artifacts/'testbench.diff').stat().st_size>0},indent=2))
            return passed, snippet
    except subprocess.TimeoutExpired:
        (artifacts/'result.json').write_text(json.dumps({'status':'TIMEOUT','scope':'compile or simulation exceeded configured limit'}))
        raise
    finally:
        pass  # Preserve the effective TB and logs as evaluation evidence.


# --- Token usage reporting ---

def build_token_report(results: list, model: str) -> str:
    """Build a compact token-usage and cost table. results must be objects with attributes:
    module_name, tok_input, tok_cache_write, tok_cache_read, tok_output, tok_cost_usd
    """
    SEP  = "=" * 72
    SEP2 = "-" * 72
    lines = [
        SEP,
        f"TOKEN USAGE & COST  (IR generation only, model: {model})",
        SEP,
        f"  {'Design':<22} {'Input':>7} {'CacheW':>7} {'CacheR':>7} {'Output':>7}  {'Cost($)':>9}",
        SEP2,
    ]

    total_inp = total_cw = total_cr = total_out = 0
    total_cost = 0.0

    for r in results:
        total_inp  += r.tok_input
        total_cw   += r.tok_cache_write
        total_cr   += r.tok_cache_read
        total_out  += r.tok_output
        total_cost += r.tok_cost_usd
        lines.append(
            f"  {r.module_name:<22} {r.tok_input:>7,} {r.tok_cache_write:>7,}"
            f" {r.tok_cache_read:>7,} {r.tok_output:>7,}  ${r.tok_cost_usd:>8.4f}"
        )

    total_all = total_inp + total_cw + total_cr + total_out
    lines += [
        SEP2,
        f"  {'TOTAL':<22} {total_inp:>7,} {total_cw:>7,} {total_cr:>7,} {total_out:>7,}  ${total_cost:>8.4f}",
        f"  {'ALL TOKENS':<22} {total_all:>7,}",
        SEP,
    ]
    return "\n".join(lines)
