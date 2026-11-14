#!/usr/bin/env python3
"""VeriRefine-Direct and the LLM baseline: no ITB and no repair.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from verirefine import (  # noqa: E402
    _cfg, _IR_SCHEMA, AgentIteration, REPORT_TXT, _Stage, _build_iteration_summary,
    _report_from_rows, _run_suite, _say, _select_designs, _strip_extra_modules,
    add_common_args, audit, build_token_report, call_llm, check_model, compute_cost,
    generate_ir, generate_rtl, load_log, load_rows, make_out_dir, merge_hints, needs_run,
    ordered_names, require_api_key, run_simulation, save_log, save_rows, _validate_schema,
)


# --- LLM baseline (--llm-direct) ---

_DIRECT_MAX_TOKENS: dict[str, int] = {
    "gpt-4-turbo": 4096,
}

def _direct_max_tokens(model: str) -> int:
    return _DIRECT_MAX_TOKENS.get(model, _cfg.MAX_TOKENS)


def extract_verilog(text: str) -> str:
    """Extract pure Verilog from LLM response."""
    fence_match = re.search(r"```(?:verilog|systemverilog)?(.*?)```", text, re.DOTALL)
    if fence_match:
        return fence_match.group(1).strip()
    verilog_start = re.search(r"^(`timescale|module\s+\w)", text, re.MULTILINE)
    if verilog_start:
        return text[verilog_start.start():].strip()
    return text.strip()


_VERILOG_EVAL_PREFIX = (
    "Please act as a professional Verilog designer. "
    "Implement the following module exactly as specified. "
    "Return only the complete Verilog code with no explanation.\n\n"
)


def generate_verilog(spec_text: str, model: str, bench_type: str = "rtllm") -> str:
    """Call LLM with spec directly — no IR, no extra rules."""
    prompt = spec_text if bench_type == "rtllm" else _VERILOG_EVAL_PREFIX + spec_text
    messages = [
        {
            "role": "user",
            "content": [{"type": "text", "text": prompt}],
        }
    ]
    raw, usage = call_llm(messages, model, _direct_max_tokens(model), _cfg.TEMPERATURE)
    return extract_verilog(raw), usage


# --- Auto summary ---

def _llm_direct_summary(
    records: list[dict],
    model: str,
    bench_label: str,
    total_cost: float,
    total_tok_in: int,
    total_tok_out: int,
    duration: str,
) -> str:
    SEP  = "=" * 72
    SEP2 = "-" * 72
    total         = len(records)
    n_pass        = sum(1 for r in records if r["sim_pass"])
    n_compile     = sum(1 for r in records if r["failure_type"] == "compile_fail")
    n_sim_fail    = sum(1 for r in records if r["failure_type"] == "sim_fail")
    n_timeout     = sum(1 for r in records if r["failure_type"] == "timeout")
    n_rtl_fail    = sum(1 for r in records if r["failure_type"] == "rtl_gen_fail")
    n_fail        = total - n_pass

    def pct(n, d):
        return f"{n}/{d} ({100*n/d:.1f}%)" if d else "0/0"

    lines = [
        "",
        SEP,
        f"EXPERIMENT SUMMARY — {model} Direct Baseline on {bench_label}",
        SEP,
        "",
        "## Overall Result",
        f"  Functional Correctness : {pct(n_pass, total)}",
        f"  Total tokens           : {total_tok_in + total_tok_out:,}  "
        f"({(total_tok_in + total_tok_out) / 1e6:.2f}M; input + output)",
        f"  Model                  : {model}  (direct generation, no IR, no feedback loop)",
        "",
        "## Failure Breakdown",
    ]
    if n_rtl_fail:
        lines.append(f"  RTL gen error  : {n_rtl_fail:<4} ({100*n_rtl_fail/total:.1f}%)")
    lines += [
        f"  Compile error  : {n_compile:<4} ({100*n_compile/total:.1f}%)",
        f"  Sim failure    : {n_sim_fail:<4} ({100*n_sim_fail/total:.1f}%)",
    ]
    if n_timeout:
        lines.append(f"  Timeout        : {n_timeout:<4} ({100*n_timeout/total:.1f}%)")
    lines.append(f"  Total failures : {n_fail:<4} ({100*n_fail/total:.1f}%)")
    lines.append("")

    if n_compile:
        lines += ["## Compile Errors", SEP2]
        for r in records:
            if r["failure_type"] == "compile_fail":
                lines.append(f"  ✗  {r['name']}")
        lines.append("")

    if n_sim_fail:
        lines += ["## Simulation Failures", SEP2]
        for r in records:
            if r["failure_type"] == "sim_fail":
                lines.append(f"  ✗  {r['name']}")
        lines.append("")

    if n_timeout:
        lines += ["## Timeouts", SEP2]
        for r in records:
            if r["failure_type"] == "timeout":
                lines.append(f"  ✗  {r['name']}")
        lines.append("")

    lines += [
        "## Cost & Efficiency",
        f"  Total cost     : ${total_cost:.4f}",
        f"  Avg per design : ${total_cost/total:.4f}" if total else "",
        f"  Duration       : {duration}",
        f"  Tokens in      : {total_tok_in:,}",
        f"  Tokens out     : {total_tok_out:,}",
        "",
        SEP,
    ]
    return "\n".join(l for l in lines if l is not None)


# --- LLM baseline runner ---

def _run_llm_direct_one(design: dict, rtl_dir: Path, model: str) -> tuple[dict, list[str]]:
    """Generate and simulate one design; returns (record, log lines)."""
    import time
    file_stem   = design.get("file_name", design["module_name"])
    module_name = design["module_name"]
    bench_type  = design.get("bench_type", "rtllm")
    ref_path    = design.get("ref_path")
    extra_srcs  = [Path(ref_path)] if ref_path else None
    spec_text   = design["spec_path"].read_text(encoding="utf-8")
    rec = {"name": file_stem, "category": design["category"], "rtl_ok": False,
           "rtl_chars": 0, "tok_in": 0, "tok_out": 0, "cost": 0.0, "rtl_elapsed": 0.0,
           "compile_ok": False, "sim_pass": False, "sim_status": "—",
           "failure_type": "", "error": ""}
    log = [f"{file_stem}  ({design['category']})"]

    t0 = time.monotonic()
    try:
        verilog_code, usage = generate_verilog(spec_text, model, bench_type)
    except Exception as exc:
        rec.update(rtl_elapsed=round(time.monotonic() - t0, 1),
                   failure_type="rtl_gen_fail", error=str(exc))
        log += [f"  RTL gen  : FAILED — {exc}", ""]
        return rec, log
    rec.update(rtl_elapsed=round(time.monotonic() - t0, 1),
               tok_in=usage.get("input_tokens", 0), tok_out=usage.get("output_tokens", 0),
               cost=compute_cost(usage, model), rtl_chars=len(verilog_code), rtl_ok=True)
    rtl_path = rtl_dir / f"{file_stem}.v"
    rtl_path.write_text(verilog_code, encoding="utf-8")
    if bench_type == "verilog_eval":
        _strip_extra_modules(rtl_path, module_name)
    log.append(f"  RTL gen  : OK  chars={rec['rtl_chars']}  time={rec['rtl_elapsed']}s  "
               f"tok_in={rec['tok_in']}  tok_out={rec['tok_out']}  cost=${rec['cost']:.4f}")

    try:
        passed, snippet = run_simulation(rtl_path, design["testbench_path"], module_name,
                                         bench_type=bench_type, extra_srcs=extra_srcs)
    except subprocess.TimeoutExpired:
        passed, snippet = False, "TIMEOUT"
        rec.update(sim_status="TIMEOUT", failure_type="timeout")
    if rec["failure_type"] != "timeout":
        if snippet.startswith("[compile error]"):
            rec.update(sim_status="COMPILE_ERROR", failure_type="compile_fail")
        elif passed:
            rec.update(sim_pass=True, compile_ok=True, sim_status="PASS")
        else:
            rec.update(compile_ok=True, sim_status="FAIL", failure_type="sim_fail")
    log.append(f"  Sim      : {rec['sim_status']}")
    if not passed:
        log += [f"             {ln.strip()}" for ln in snippet.splitlines()[-5:] if ln.strip()]
    log.append("")
    return rec, log


def _llm_direct_report(out_dir: Path, rows: dict[str, dict], order: list[str], model: str) -> str:
    """Report over every design recorded in out_dir, in benchmark order."""
    SEP, SEP2 = "=" * 72, "-" * 72
    records = [rows[n] for n in ordered_names(rows, order)]
    total = len(records)
    n_rtl_ok = sum(r["rtl_ok"] for r in records)
    n_compile_ok = sum(r["compile_ok"] for r in records)
    n_pass = sum(r["sim_pass"] for r in records)
    tok_in = sum(r["tok_in"] for r in records)
    tok_out = sum(r["tok_out"] for r in records)
    cost = sum(r["cost"] for r in records)
    duration = str(timedelta(seconds=round(sum(r["rtl_elapsed"] for r in records))))
    bench_label = "VerilogEval 2.0" if all(r["category"] == "VerilogEval" for r in records) else "RTLLM 2.0"

    def pct(n, d):
        return f"{n}/{d}  ({100*n/d:.1f}%)" if d else "0/0"

    header = [SEP, "Direct Baseline Run Report", SEP, f"  Model     : {model}",
              f"  Benchmark : {bench_label}", f"  Designs   : {total}",
              f"  Updated   : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}", SEP, ""]
    auto = _llm_direct_summary(records, model, bench_label, cost, tok_in, tok_out,
                               duration + "  (LLM time, sum over designs)")
    details: list[str] = []
    for i, r in enumerate(records, 1):
        lines = load_log(out_dir, r["name"])
        details += [f"[{i:02d}/{total:02d}] " + (lines[0] if lines else r["name"])] + lines[1:]
    summary = [
        "", SEP, "SUMMARY", SEP,
        f"  Designs total      : {total}",
        f"  RTL gen success    : {pct(n_rtl_ok, total)}",
        f"  Compile success    : {pct(n_compile_ok, n_rtl_ok)}",
        f"  Simulation pass    : {pct(n_pass, total)}",
        f"  Total tokens in    : {tok_in:,}",
        f"  Total tokens out   : {tok_out:,}",
        f"  Total API cost     : ${cost:.4f}",
        SEP, "", "PER-DESIGN RESULTS", SEP2,
        f"  {'#':<5} {'Name':<35} {'RTL':>4} {'SIM':>14} {'tok_in':>7} {'tok_out':>7} {'cost':>8}",
        SEP2,
    ]
    for i, r in enumerate(records, 1):
        summary.append(f"  {i:<5} {r['name']:<35} {'OK' if r['rtl_ok'] else 'FAIL':>4}  "
                       f"{r['sim_status']:>13}  {r['tok_in']:>7,}  {r['tok_out']:>7,}  ${r['cost']:>7.4f}")
    failures = [r for r in records if not r["sim_pass"]]
    if failures:
        summary += [SEP2, "", "FAILURES", SEP2]
        summary += [f"  ✗  {r['name']:<35}  [{r['failure_type']}]" for r in failures]
    summary.append(SEP)
    return "\n".join(header) + auto + "\n\n" + "\n".join(details) + "\n".join(summary) + "\n"


def run_llm_direct(designs: list[dict], out_dir: Path, model: str = _cfg.MODEL,
            order: list[str] | None = None, force: bool = False) -> None:
    """Run designs into out_dir, skipping those already recorded there (unless force)."""
    require_api_key(model)
    rtl_dir = out_dir / "rtl"
    rtl_dir.mkdir(parents=True, exist_ok=True)
    order = order or [d.get("file_name", d["module_name"]) for d in designs]
    check_model(out_dir, model)
    rows = load_rows(out_dir, key="name")
    todo = [d for d in designs
            if needs_run(rows.get(d.get("file_name", d["module_name"])), force, ("error",))]
    print(f"\nDirect generation   Model: {model}   Designs: {len(designs)}")
    if len(todo) < len(designs):
        print(f"Resuming: {len(designs) - len(todo)} design(s) already done in {out_dir}, "
              f"{len(todo)} to run (--force re-runs them)")
    print("=" * 60)
    report_path = out_dir / REPORT_TXT

    for idx, design in enumerate(todo, 1):
        rec, log = _run_llm_direct_one(design, rtl_dir, model)
        print(f"[{idx:02d}/{len(todo):02d}] {rec['name']}: {rec['sim_status']}"
              + (f"  ({rec['failure_type']})" if rec["failure_type"] else ""), flush=True)
        rows[rec["name"]] = rec
        save_log(out_dir, rec["name"], log)
        save_rows(out_dir, rows, order, model=model)
        report_path.write_text(_llm_direct_report(out_dir, rows, order, model), encoding="utf-8")

    if rows:
        text = _llm_direct_report(out_dir, rows, order, model)
        report_path.write_text(text, encoding="utf-8")
        print(text[text.index("## Overall Result"):text.index("## Failure Breakdown")])
        print(f"Report ({len(rows)} designs) → {report_path}")


# --- VeriRefine-Direct ---

@dataclass
class VRDirectResult:
    module_name: str
    category:    str

    # Final stage outcomes
    ir_success:   bool = False
    audit_pass:   bool = False
    rtl_success:  bool = False
    sim_pass:     bool = False
    sim_run:      bool = False

    # Agentic loop counters
    total_ir_gens:   int = 0
    total_rtl_gens:  int = 0
    total_sim_runs:  int = 0
    iterations: list = field(default_factory=list)  # list[AgentIteration]

    # Token usage (cumulative across all LLM calls)
    tok_input:       int   = 0
    tok_cache_write: int   = 0
    tok_cache_read:  int   = 0
    tok_output:      int   = 0
    tok_cost_usd:    float = 0.0

    # Termination reason "sim_pass" | "ir_limit" | "rtl_limit" | "ir_fail" | "rtl_fail"
    # | "error"
    termination:  str = ""
    fatal_error:  str = ""
    elapsed_s:    float = 0.0

    # IR metadata (last successful IR gen)
    ir_design_type:   str = ""
    ir_signals_total: int = 0
    audit_errors:     int = 0
    audit_warnings:   int = 0


def run_design_vrdirect(
    design: dict,
    log: list[str],
    out_dir: Path,
    max_ir_retries: int  = 0,
    ir_gen_retries: int  = _cfg.MAX_IR_RETRIES,
) -> VRDirectResult:
    """VeriRefine-Direct for one design."""
    module_name = design["module_name"]
    file_stem   = design.get("file_name", module_name)
    category    = design["category"]
    bench_type  = design.get("bench_type", "rtllm")
    spec_path   = Path(design["spec_path"])
    testbench   = Path(design["testbench_path"])
    ref_path    = design.get("ref_path")
    extra_srcs  = [Path(ref_path)] if ref_path else None

    result    = VRDirectResult(module_name=file_stem, category=category)
    ir_out    = out_dir / "ir"  / f"{file_stem}.json"
    rtl_out   = out_dir / "rtl" / f"{file_stem}.v"

    log.append(f"\n  Category   : {category}")
    log.append(
        f"  IR retries : {max_ir_retries}  "
        f"IR schema retries: {ir_gen_retries}"
    )

    accumulated_hints: list[str] = []
    ir_dict: dict = {}
    regen_reason = ""  # "audit" | "" for the first attempt

    # --- Outer loop — IR generation ---
    for ir_gen_idx in range(max_ir_retries + 1):

        is_regen = ir_gen_idx > 0
        regen_label = (f" ← regen ({regen_reason} feedback)" if is_regen else "")
        log.append(
            f"\n  {'─'*50}"
            f"\n  [IR gen {ir_gen_idx + 1}/{max_ir_retries + 1}]"
            + regen_label
        )

        # Stage 1: IR generation Benchmark-level task convention (uniform across ALL
        # designs of the benchmark; declared once in the experimental setup
        task_conventions = (
            "The target Verilog module must be named exactly 'TopModule'."
            if bench_type == "verilog_eval" else ""
        )
        try:
            ir_dict, ir_meta = generate_ir(
                spec_path=str(spec_path),
                out_path=str(ir_out),
                max_retries=ir_gen_retries,
                fix_hints=accumulated_hints if accumulated_hints else None,
                task_conventions=task_conventions,
            )
            result.total_ir_gens   += 1
            result.ir_success       = True
            result.ir_design_type   = ir_meta["design_type"]
            result.ir_signals_total = (
                len(ir_dict.get("input_signals",    []))
                + len(ir_dict.get("output_signals", []))
                + len(ir_dict.get("internal_signals", []))
            )
            tok = ir_meta.get("tokens", {})
            result.tok_input       += tok.get("input_tokens",       0)
            result.tok_cache_write += tok.get("cache_write_tokens", 0)
            result.tok_cache_read  += tok.get("cache_read_tokens",  0)
            result.tok_output      += tok.get("output_tokens",      0)
            result.tok_cost_usd    += tok.get("cost_usd",           0.0)

            log.append(
                f"  Stage 1 — IR Gen      : SUCCESS "
                f"(type={result.ir_design_type}, {result.ir_signals_total} signals, "
                f"attempt {ir_meta['attempts_used']}/{ir_meta['max_attempts']})"
            )
        except Exception as exc:
            log.append(f"  Stage 1 — IR Gen      : FAILED — {exc}")
            result.termination = "ir_fail"
            result.fatal_error = str(exc)
            return result

        if not ir_dict:
            log.append("  Stage 1 — IR Gen      : FAILED (empty IR)")
            result.termination = "ir_fail"
            return result

        # Stage 2: Schema validation + Audit
        schema_errors: list[str] = []
        audit_report: dict = {"passed": True, "violations": [], "warnings": []}
        try:
            schema_errors = _validate_schema(ir_dict, _IR_SCHEMA)
            if schema_errors:
                log.append(
                    f"  Stage 2 — Schema      : FAIL ({len(schema_errors)} error(s))"
                )
                for e in schema_errors:
                    log.append(f"    schema: {e.strip()}")
            else:
                log.append("  Stage 2 — Schema      : PASS")

            audit_report = audit(
                str(ir_out), str(spec_path),
                expected_module_name=(
                    module_name if bench_type == "verilog_eval" else None
                ),
            )
            result.audit_pass     = audit_report["passed"] and not schema_errors
            result.audit_errors   = len(audit_report["violations"]) + len(schema_errors)
            result.audit_warnings = len(audit_report["warnings"])
            status = "PASS" if result.audit_pass else "FAIL"
            log.append(
                f"  Stage 2 — Audit       : {status} "
                f"({result.audit_errors} errors, {result.audit_warnings} warnings)"
            )
        except Exception as exc:
            # Fail closed: an audit crash must not silently count as a pass.
            log.append(f"  Stage 2 — Audit       : ERROR — {exc}")
            audit_report = {
                "passed": False,
                "violations": [{"check": "audit_crash",
                                "message": f"audit raised {type(exc).__name__}: {exc}"}],
                "warnings": [],
            }
            result.audit_pass = False

        # If schema or audit failed, feed all violations back as hints and regen IR
        stage2_passed = audit_report["passed"] and not schema_errors
        if not stage2_passed:
            audit_hints = [
                f"[schema] {e.strip()}" for e in schema_errors
            ] + [
                f"[{v['check']}] {v['message']}"
                for v in audit_report["violations"]
            ]
            for h in audit_hints:
                log.append(f"    audit hint: {h}")
            if ir_gen_idx < max_ir_retries:
                accumulated_hints = merge_hints(audit_hints)
                regen_reason = "audit"
                log.append(
                    f"  → Audit FAIL — regenerating IR "
                    f"(attempt {ir_gen_idx + 2}/{max_ir_retries + 1})"
                )
                continue  # skip RTL gen; go to next outer-loop iteration
            else:
                log.append(
                    f"  → Audit FAIL — IR regen limit reached ({max_ir_retries}); "
                    f"proceeding to RTL gen with flawed IR."
                )

        # Stage 3: RTL generation (Implementation Module, compile retries inside)
        log.append("\n  [RTL gen 1/1]")
        try:
            _, rtl_usage = generate_rtl(str(ir_out), str(rtl_out))
            result.total_rtl_gens  += 1
            result.rtl_success      = True
            result.tok_input       += rtl_usage.get("input_tokens",       0)
            result.tok_cache_write += rtl_usage.get("cache_write_tokens", 0)
            result.tok_cache_read  += rtl_usage.get("cache_read_tokens",  0)
            result.tok_output      += rtl_usage.get("output_tokens",      0)
            result.tok_cost_usd    += rtl_usage.get("cost_usd",           0.0)
            # Strip any extra module definitions the LLM may have added (e.g. RefModule
            # for verilog_eval) — only keep module_name.
            if bench_type == "verilog_eval":
                _strip_extra_modules(rtl_out, module_name)
            log.append(f"  Stage 3 — Verilog Gen : SUCCESS → {rtl_out.name}")
            _say(f"RTL saved → {rtl_out}")
        except Exception as exc:
            log.append(f"  Stage 3 — Verilog Gen : FAILED — {exc}")
            result.termination = "rtl_fail"
            result.fatal_error = str(exc)
            return result

        # Stage 4: benchmark simulation — the final verdict.
        result.sim_run = True
        result.total_sim_runs += 1
        try:
            passed, snippet = run_simulation(rtl_out, testbench, module_name,
                                             bench_type=bench_type,
                                             extra_srcs=extra_srcs)
            log.append(f"  Stage 4 — Simulation  : {'PASS' if passed else 'FAIL'}")
            if not passed:
                for line in snippet.splitlines()[-4:]:
                    if line.strip():
                        log.append(f"             ↳ {line.strip()}")
        except subprocess.TimeoutExpired:
            passed, snippet = False, "Simulation timed out"
            log.append("  Stage 4 — Simulation  : TIMEOUT")
        except Exception as exc:
            passed, snippet = False, str(exc)
            log.append(f"  Stage 4 — Simulation  : ERROR — {exc}")
        result.sim_pass = passed
        result.termination = "sim_pass" if passed else "bench_fail"
        result.iterations.append(AgentIteration(
            ir_gen_idx=ir_gen_idx, rtl_retry=0, sim_passed=passed,
            decision="sim_pass" if passed else "bench_fail",
            reason="" if passed else "benchmark verdict is final (no repair)",
            hints=[],
        ))
        log.append("  ✓ SIM PASS" if passed else "  ✗ Benchmark FAIL — verdict is final.")
        break

    if not result.termination:
        result.termination = "exhausted"
        log.append("  ✗ All retries exhausted without passing simulation.")

    return result


def build_vrdirect_report(
    results: list[VRDirectResult],
    categories: list[str],
    started_at: datetime,
    finished_at: datetime,
    per_design_logs: list[list[str]],
    max_ir_retries: int,
) -> str:
    SEP  = "=" * 72
    SEP2 = "-" * 72
    header_lines: list[str] = [
        SEP,
        "VeriRefine-Direct Run Report",
        SEP,
        f"  Updated     : {finished_at.strftime('%Y-%m-%d %H:%M:%S')}",
        f"  Duration    : {str(finished_at - started_at).split('.')[0]}  (sum over designs)",
        f"  Model       : {_cfg.MODEL}",
        f"  Designs     : {len(results)}",
        f"  IR retries  : {max_ir_retries}  (audit-driven regenerations)",
        SEP,
        "",
    ]
    detail_lines: list[str] = []

    for idx, (res, dlog) in enumerate(zip(results, per_design_logs), 1):
        detail_lines.append(f"[{idx:02d}/{len(results):02d}] {res.module_name}")
        detail_lines.extend(dlog)
        if res.iterations:
            detail_lines.append("  Agentic iterations:")
            detail_lines.extend(_build_iteration_summary(res))
        detail_lines.append(f"  Termination: {res.termination}")
        detail_lines.append("")
    lines: list[str] = []

    # Summary table
    total    = len(results)
    ir_ok    = sum(1 for r in results if r.ir_success)
    audit_ok = sum(1 for r in results if r.audit_pass)
    rtl_ok   = sum(1 for r in results if r.rtl_success)
    sim_run  = [r for r in results if r.sim_run]
    sim_ok   = sum(1 for r in sim_run if r.sim_pass)

    def pct(n, d):
        return f"{n}/{d}  ({100*n/d:.1f}%)" if d else "0/0"

    total_ir_gens  = sum(r.total_ir_gens  for r in results)
    total_rtl_gens = sum(r.total_rtl_gens for r in results)
    total_sim_runs = sum(r.total_sim_runs for r in results)

    lines += [
        SEP,
        "SUMMARY",
        SEP,
        f"  IR Generation    : {pct(ir_ok,    total)}",
        f"  Audit Pass       : {pct(audit_ok, total)}",
        f"  Verilog Gen      : {pct(rtl_ok,   total)}",
        f"  Simulation Pass  : {pct(sim_ok,   len(sim_run))}",
        "",
        f"  Total IR gen calls  : {total_ir_gens}",
        f"  Total RTL gen calls : {total_rtl_gens}",
        f"  Total sim runs      : {total_sim_runs}",
        "",
    ]

    # Termination breakdown
    term_counts: dict[str, int] = {}
    for r in results:
        term_counts[r.termination] = term_counts.get(r.termination, 0) + 1
    lines.append("  Termination reasons:")
    for k, v in sorted(term_counts.items()):
        lines.append(f"    {k:<14} : {v}")
    lines.append("")

    # Failures
    failures = [r for r in results if not r.sim_pass and r.sim_run]
    if failures:
        lines += [SEP2, "Simulation failures:", ""]
        for r in failures:
            lines.append(f"  ✗  {r.module_name} ({r.category})  [{r.termination}]")
        lines.append("")

    lines.append(SEP)

    # Token table (reuse run_all helper via duck-typed proxy)
    class _Proxy:
        def __init__(self, r: VRDirectResult):
            self.module_name   = r.module_name
            self.tok_input     = r.tok_input
            self.tok_cache_write = r.tok_cache_write
            self.tok_cache_read  = r.tok_cache_read
            self.tok_output    = r.tok_output
            self.tok_cost_usd  = r.tok_cost_usd

    lines += ["", build_token_report([_Proxy(r) for r in results], _cfg.MODEL).replace(
        "TOKEN USAGE & COST  (IR generation only",
        "TOKEN USAGE & COST  (IR gen + RTL gen",
    )]

    # --- Analytical auto-summary ---
    total_cost    = sum(r.tok_cost_usd for r in results)
    duration_str  = str(finished_at - started_at).split(".")[0]
    total_tok_in  = sum(r.tok_input + r.tok_cache_write + r.tok_cache_read for r in results)
    total_tok_out = sum(r.tok_output for r in results)
    bench_label   = "VerilogEval 2.0" if categories == ["VerilogEval"] else "RTLLM 2.0"

    def _pct(n, d):
        return f"{n}/{d} ({100*n/d:.1f}%)" if d else "0/0"

    # --- Pass-path breakdown: group passing designs by (ir_gens, rtl_gens) ---
    from collections import Counter
    pass_paths: Counter = Counter(
        (r.total_ir_gens, r.total_rtl_gens)
        for r in results if r.sim_pass
    )
    # designs that passed on their very first attempt (1 IR gen, 1 RTL gen, 1 sim)
    n_first_pass = pass_paths.get((1, 1), 0)
    # designs that passed only after at least one regen
    n_rescued    = sum(v for (ig, rg), v in pass_paths.items() if ig > 1 or rg > 1)

    auto = [
        "",
        SEP,
        f"EXPERIMENT SUMMARY — {_cfg.MODEL} VeriRefine-Direct on {bench_label}",
        SEP,
        "",
        "## Overall Result",
        f"  Functional Correctness : {_pct(sim_ok, total)}",
        f"  Total tokens           : {total_tok_in + total_tok_out:,}  "
        f"({(total_tok_in + total_tok_out) / 1e6:.2f}M; input incl. cache + output)",
        f"  Model                  : {_cfg.MODEL}  (VeriRefine-Direct: IR → audit → RTL, no repair)",
        "",
        "## Pass-Path Breakdown  (IR gens × RTL gens → # designs passed)",
        f"  {'IR gen':>6}  {'RTL gen':>7}  {'passed':>6}  {'% of total':>10}",
        SEP2,
    ]
    for (ig, rg), count in sorted(pass_paths.items()):
        tag = "  ← first try" if ig == 1 and rg == 1 else ""
        auto.append(
            f"  {ig:>6}  {rg:>7}  {count:>6}  {100*count/total:>9.1f}%{tag}"
        )
    auto += [
        SEP2,
        f"  First-try passes       : {_pct(n_first_pass, total)}",
        f"  Rescued by regen loop  : {_pct(n_rescued,    total)}",
        "",
        "## Agentic Loop Stats",
        f"  Total IR gen calls  : {total_ir_gens}  (avg {total_ir_gens/total:.1f}/design)" if total else "",
        f"  Total RTL gen calls : {total_rtl_gens}  (avg {total_rtl_gens/total:.1f}/design)" if total else "",
        f"  Total sim runs      : {sum(r.total_sim_runs for r in results)}",
        "",
        "## Termination Breakdown",
    ]
    for k, v in sorted(term_counts.items()):
        auto.append(f"  {k:<16} : {v:>3}  ({100*v/total:.1f}%)" if total else f"  {k}: {v}")
    auto.append("")

    if failures:
        auto += ["## Simulation Failures", SEP2]
        for r in failures:
            auto.append(f"  ✗  {r.module_name}  [{r.termination}]")
        auto.append("")

    auto += [
        "## Cost & Efficiency",
        f"  Total cost     : ${total_cost:.4f}",
        f"  Avg per design : ${total_cost/total:.4f}" if total else "",
        f"  Duration       : {duration_str}",
        f"  Tokens in      : {total_tok_in:,}",
        f"  Tokens out     : {total_tok_out:,}",
        "",
        SEP,
    ]
    auto_text = "\n".join(l for l in auto if l is not None)
    # Layout: title header → auto-summary → per-design logs → aggregate table + token
    # report
    return (
        "\n".join(header_lines)
        + auto_text + "\n\n"
        + "\n".join(detail_lines)
        + "\n".join(lines)
    )



# --- Suites ---

def _vrdirect_stage(out_dir: Path, order, key, args) -> _Stage:
    def run_one(design, log):
        return run_design_vrdirect(design, log, out_dir, max_ir_retries=0,
                                   ir_gen_retries=_cfg.MAX_IR_RETRIES)

    def status(r):
        return (f"IR:{'OK' if r.ir_success else 'FAIL'}  AUDIT:{'OK' if r.audit_pass else 'FAIL'}  "
                f"RTL:{'OK' if r.rtl_success else 'FAIL'}  "
                f"SIM:{'PASS' if r.sim_pass else ('FAIL' if r.sim_run else '--')}  "
                f"[{r.total_ir_gens}×IR {r.total_rtl_gens}×RTL]  term={r.termination}")

    return _Stage(out_dir, order, key, run_one, status,
                  lambda rows: _report_from_rows(out_dir, rows, order, VRDirectResult,
                                                 build_vrdirect_report, 0))


def _vrdirect_suite(designs, out_dir: Path, order, key, args) -> dict[str, dict]:
    print("\nVeriRefine-Direct")
    return _run_suite(_vrdirect_stage(out_dir, order, key, args), designs, args.force)


# --- Main ---

def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--llm-direct", action="store_true",
        help="Run the LLM baseline (spec -> Verilog -> benchmark, no IR).")
    add_common_args(parser)
    args = parser.parse_args()

    all_designs, designs, key = _select_designs(args)
    order = [d[key] for d in all_designs]
    out_dir = make_out_dir(args, "llm_direct" if args.llm_direct else "vrdirect")
    require_api_key(_cfg.MODEL)
    if args.llm_direct:
        run_llm_direct(designs, out_dir, model=_cfg.MODEL, order=order, force=args.force)
    else:
        _vrdirect_suite(designs, out_dir, order, key, args)


if __name__ == "__main__":
    main()
