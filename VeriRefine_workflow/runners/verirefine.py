#!/usr/bin/env python3
"""VeriRefine: the full workflow, one design at a time.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from dotenv import load_dotenv

_HERE     = Path(__file__).parent
_PIPELINE = _HERE.parent
_ITB_LIB  = _PIPELINE / "internal_tb" / "lib"
_REPO     = _PIPELINE.parent
load_dotenv(_REPO / ".env")

# Main pipeline paths first; the ITB lib is appended last so it cannot shadow them.
sys.path.insert(0, str(_PIPELINE))
sys.path.append(str(_ITB_LIB))

import config as _cfg
from core.audit            import audit
from core.gen_ir           import generate_ir, _load_schema, _validate_schema
from core.gen_rtl          import generate_rtl
from core.failure_analyzer import classify_failure
from core.hints            import merge_hints
from core.bench_utils      import (
    discover_designs, discover_verilog_eval, run_simulation,
    build_token_report, CATEGORIES,
)
from llm_client import call_llm, empty_usage, add_usage, compute_cost, require_api_key

from harness_gen    import generate_self_check_harness
from log_parser     import (
    parse_simulation_log, build_sim_digest, write_sim_digest, format_sim_digest_text,
)
from simulator      import run_iverilog_sim
from prompt_builder import build_plan_prompt, build_stimulus_prompt
from response_extract import extract_json_plan, extract_stimulus_sv, ResponseExtractError
from stimulus_lint  import require_clean_stimulus, StimulusLintError
from itb_acceptance import accept_itb, AcceptanceError
from period_properties import property_mode, attach_monitor
from paths import (
    PLAN_JSON, STIMULUS_SV, HARNESS_SV, DUT_FILENAME,
    SIM_DIGEST, SIM_DIGEST_TXT, STIMULUS_MODULE,
)

_IR_SCHEMA = _load_schema()

# iverilog reports an instantiated-but-undefined module at the instantiation site.
_MISSING_TOPMODULE_RE = re.compile(
    r"Unknown\s+module\s+type:\s*TopModule|TopModule\s+referenced",
    re.IGNORECASE,
)


# --- Result dataclasses ---

@dataclass
class AgentIteration:
    ir_gen_idx: int
    rtl_retry:  int
    sim_passed: bool
    decision:   str
    reason:     str
    hints:      list[str]
    # Index of the simulated candidate: 0 is the initial RTL, k the RTL after k repairs.
    candidate:  int = 0
    itb_score:  float | None = None


@dataclass
class AgentResultITB:
    module_name: str
    category:    str

    ir_success:   bool = False
    audit_pass:   bool = False
    rtl_success:  bool = False

    # Phase 1
    itb_run:      bool = False
    itb_pass:     bool = False
    itb_scope:    str = "unverified"

    # Phase 2
    bench_run:    bool = False
    bench_pass:   bool = False

    itb_false_positive: bool = False  # ITB passed but benchmark failed
    itb_false_negative: bool = False  # ITB failed but benchmark passed


    total_ir_gens:   int = 0
    total_rtl_gens:  int = 0
    total_sim_runs:  int = 0
    iterations: list = field(default_factory=list)

    tok_input:       int   = 0
    tok_cache_write: int   = 0
    tok_cache_read:  int   = 0
    tok_output:      int   = 0
    tok_cost_usd:    float = 0.0

    termination:  str = ""
    fatal_error:  str = ""

    ir_design_type:   str = ""
    ir_signals_total: int = 0
    audit_errors:     int = 0
    audit_warnings:   int = 0

    repairs_used: int = 0
    # Verdicts of ITB1, ITB2 and ITB3 on the first failing candidate.
    itb_confirm_verdicts: list = field(default_factory=list)
    # Benchmark verdict of the candidate in effect after k repairs, k = 0..max_repairs
    # (paper Fig.
    iter_bench_pass: list = field(default_factory=list)
    # Benchmark verdict of the first RTL candidate.
    first_pass: bool | None = None
    # Index of the candidate accepted by the benchmark (None if none passed).
    bench_gate_candidate: int | None = None
    elapsed_s: float = 0.0


# --- Run folder storage ---

RESULTS_JSON = "results.json"
REPORT_TXT = "report.txt"
LOG_DIR = "logs"

# Failures caused by the API / transport, not by the method: retried on resume.
_API_ERROR_RE = re.compile(
    r"rate.?limit|overloaded|connection|timed? ?out|internal server|"
    r"\b(429|500|502|503|504|529)\b|authentication|api.?key|insufficient.?(credit|quota)",
    re.IGNORECASE,
)


def is_api_error(text: str | None) -> bool:
    return bool(text) and bool(_API_ERROR_RE.search(text))


def load_rows(out_dir: Path, key: str = "module_name") -> dict[str, dict]:
    path = out_dir / RESULTS_JSON
    if not path.is_file():
        return {}
    try:
        return {r[key]: r for r in json.loads(path.read_text(encoding="utf-8"))["results"]}
    except (json.JSONDecodeError, KeyError):
        return {}


def check_model(out_dir: Path, model: str) -> None:
    """Refuse to mix models in one run folder."""
    path = out_dir / RESULTS_JSON
    if not path.is_file():
        return
    try:
        recorded = json.loads(path.read_text(encoding="utf-8")).get("model")
    except json.JSONDecodeError:
        return
    if recorded and recorded != model:
        raise SystemExit(f"ERROR: {out_dir} holds results of model '{recorded}', not '{model}'. "
                         "Use a different --out-dir for this model.")


def save_rows(out_dir: Path, rows: dict[str, dict], order: list[str], **meta) -> None:
    ordered = [rows[k] for k in order if k in rows] + [rows[k] for k in sorted(rows) if k not in order]
    (out_dir / RESULTS_JSON).write_text(json.dumps({**meta, "results": ordered}, indent=2),
                                        encoding="utf-8")


def needs_run(row: dict | None, force: bool, error_fields: tuple[str, ...]) -> bool:
    """True when a design has no usable result yet (or --force)."""
    if force or row is None:
        return True
    return any(is_api_error(row.get(f)) for f in error_fields)


def save_log(out_dir: Path, name: str, lines: list[str]) -> None:
    d = out_dir / LOG_DIR
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{name}.log").write_text("\n".join(lines) + "\n", encoding="utf-8")


def load_log(out_dir: Path, name: str) -> list[str]:
    p = out_dir / LOG_DIR / f"{name}.log"
    return p.read_text(encoding="utf-8").splitlines() if p.is_file() else []


def ordered_names(rows: dict[str, dict], order: list[str]) -> list[str]:
    return [k for k in order if k in rows] + [k for k in sorted(rows) if k not in order]

def to_dataclass(cls, row: dict, nested: dict | None = None):
    """Rebuild a result dataclass from its results.json row (unknown keys ignored)."""
    names = {f.name for f in dataclasses.fields(cls)}
    kwargs = {k: v for k, v in row.items() if k in names}
    for field_name, item_cls in (nested or {}).items():
        kwargs[field_name] = [to_dataclass(item_cls, x) for x in kwargs.get(field_name, [])]
    return cls(**kwargs)


def _say(message: str) -> None:
    """Console progress line (the per-design log keeps the full detail)."""
    print(f"    {message}", flush=True)


# --- Module rename helpers (in-memory only, never touch original files) ---

def _rename_to_topmodule(verilog_text: str) -> str:
    """Rename the DUT's top-level module to TopModule for the ITB harness."""
    clean = re.sub(r'/\*.*?\*/|//[^\n]*', '', verilog_text, flags=re.S)
    names = re.findall(r'\bmodule\s+(\w+)', clean)
    roots = [name for name in names if not re.search(
        r'\b' + re.escape(name) + r'\s+(?:#\s*\([^;]*?\)\s*)?\w+\s*\(',
        re.sub(r'\bmodule\s+' + re.escape(name) + r'\b', '', clean))]
    if len(roots) != 1:
        raise ValueError("Cannot uniquely identify DUT top module")
    return re.sub(r'(\bmodule\s+)' + re.escape(roots[0]) + r'\b',
                  r'\1TopModule', verilog_text, count=1)


# --- ITB LLM generation (plan + stimulus) — cached inside out_dir/itb/<id>/llm/ ---

_ITB_MAX_TOKENS = getattr(_cfg, "ITB_MAX_TOKENS", _cfg.MAX_TOKENS)
# A truncated ITB response is retried once with this multiple of the budget
# (reasoning models can spend the whole budget before writing any code).
_ITB_TOKEN_ESCALATION = 2
_ITB_STIM_RETRIES = 2
# Independent confirmation ITBs are sampled at a nonzero temperature so that a
# near-deterministic model does not reproduce ITB1; duplicates are regenerated hotter.
_ITB_CONFIRM_TEMPERATURE = 0.7
_ITB_DUPLICATE_RETRIES = 2
# After every stimulus attempt of an ITB is rejected, a fresh ITB (new plan and
# stimulus, at _ITB_CONFIRM_TEMPERATURE) is generated this many times.
_ITB_FRESH_RETRIES = 1
_ITB_DUPLICATE_TEMPERATURE_STEP = 0.3
_ITB_INFRA_ERRORS = ("[itb_stimulus_error]", "[itb harness error]", "[itb sim error]")
# Repair hint when an analyzer blames a corroborated ITB (or gives up); it carries no
# benchmark information, only the internal-TB evidence.
_CONFIRMED_FAILURE_HINT = (
    "Independent internal testbenches, generated separately from the specification, "
    "agree that the current design violates the specification ({rate:.1%} of checked "
    "samples mismatch). Re-derive every output and state update directly from the "
    "specification text; check bit indexing, carry/ordering, reset values and the "
    "cycle at which each output changes, instead of reusing the previous logic.")
# Extra stimulus-repair attempts granted only for syntax/compile-class rejections,
# on top of the canonical ITB acceptance-retry budget.
_ITB_SYNTAX_EXTRA_RETRIES = 2


def _is_syntax_rejection(exc: Exception) -> bool:
    """A rejection of the stimulus text itself (extraction, lint, syntax or compile),
    as opposed to a semantic acceptance failure of a well-formed ITB."""
    return (isinstance(exc, (ResponseExtractError, StimulusLintError))
            or str(exc).startswith(("Acceptance compile failed",
                                    "Property checker compile failed")))


def _check_not_truncated(usage: dict, stage: str, design_id: str,
                         budget: int = _ITB_MAX_TOKENS) -> None:
    """Reject incomplete output; archive it before calling this check."""
    if usage.get("stop_reason") != "max_tokens":
        return
    raise RuntimeError(
        f"ITB {stage} generation for {design_id} hit the output token budget "
        f"({budget} tokens) and was cut off mid-file. "
        "Inspect the archived response; compact repeated code into tasks/loops "
        "while preserving scenario coverage before rerunning."
    )


class ITBGenerationError(RuntimeError):
    def __init__(self, message: str, usage: dict):
        super().__init__(message)
        self.usage = dict(usage)


def _charge_itb_usage(result, usage: dict, model: str) -> None:
    result.tok_input += usage.get("input_tokens", 0)
    result.tok_cache_write += usage.get("cache_write_tokens", 0)
    result.tok_cache_read += usage.get("cache_read_tokens", 0)
    result.tok_output += usage.get("output_tokens", 0)
    result.tok_cost_usd += compute_cost(usage, model)


def _prepare_itb_llm(*args, **kwargs) -> dict:
    """Generate and accept an ITB. When every attempt is rejected, a fresh ITB is
    generated (`_ITB_FRESH_RETRIES`); a stimulus repair (repair_feedback) is not."""
    usage = empty_usage()
    directory = kwargs.get("llm_dir", args[2] if len(args) > 2 else None)
    fresh = 0 if kwargs.get("repair_feedback") else _ITB_FRESH_RETRIES
    try:
        for attempt in range(fresh + 1):
            try:
                result = _prepare_itb_llm_impl(*args, **kwargs, usage_total=usage)
                if attempt:
                    result["itb_regenerations"] = attempt
                return result
            except Exception as exc:
                if attempt == fresh or is_api_error(str(exc)):
                    raise
                rejected = Path(directory) / "stimulus.rejected.sv"
                if rejected.is_file():
                    rejected.rename(rejected.with_name(f"stimulus.rejected.{attempt + 1}.sv"))
                temperature = max(kwargs.get("temperature") or _cfg.TEMPERATURE,
                                  _ITB_CONFIRM_TEMPERATURE)
                kwargs = dict(kwargs, force=True, temperature=temperature)
    except Exception as exc:
        raise ITBGenerationError(str(exc), usage) from exc
    finally:
        if directory is not None:
            directory = Path(directory)
            directory.mkdir(parents=True, exist_ok=True)
            # Append per invocation, including failed and cached invocations.
            with (directory / "generation_usage.jsonl").open("a") as stream:
                stream.write(json.dumps(usage) + "\n")


def _save_itb_response(llm_dir: Path, stage: str, raw: str, usage: dict,
                       messages: list, design_id: str, budget: int = _ITB_MAX_TOKENS,
                       check: bool = True) -> Path:
    root = llm_dir / "generation_calls"
    root.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix=stage + "_", dir=root))
    (folder / "response.txt").write_text(raw, encoding="utf-8")
    (folder / "usage.json").write_text(json.dumps(usage, indent=2))
    (folder / "request.json").write_text(json.dumps(messages, indent=2))
    truncated = usage.get("stop_reason") == "max_tokens"
    (folder / "status.json").write_text(json.dumps({
        "stage": stage, "truncated": truncated,
        "response_chars": len(raw), "response_lines": len(raw.splitlines()),
        "max_tokens": budget}, indent=2))
    if not check:
        return folder
    try:
        _check_not_truncated(usage, stage, design_id, budget)
    except RuntimeError as exc:
        raise RuntimeError(f"{exc}\nRaw response and usage saved to {folder}") from exc
    return folder


def _itb_call(msgs: list, model: str, temperature: float, llm_dir: Path, stage: str,
              design_id: str, usage_total: dict) -> str:
    """One ITB LLM call; a truncated response is retried once with a larger budget."""
    budget = _ITB_MAX_TOKENS
    for final in (False, True):
        raw, u = call_llm(msgs, model, budget, temperature)
        usage_total.update(add_usage(usage_total, u))
        truncated = u.get("stop_reason") == "max_tokens"
        _save_itb_response(llm_dir, stage, raw, u, msgs, design_id, budget,
                           check=final or not truncated)
        if not truncated:
            return raw
        budget *= _ITB_TOKEN_ESCALATION
    return raw


def _prepare_itb_llm_impl(
    design_id: str,
    spec_text: str,
    llm_dir: Path,
    model: str,
    force: bool = False,
    acceptance_retries: int = 2,
    usage_total: dict | None = None,
    repair_feedback: str = "",
    temperature: float | None = None,
) -> dict:
    """Generate plan.json and stimulus.sv via LLM using main pipeline's call_llm. Cached
    plan + stimulus are reused unless force is set. Returns token usage dict.
    """
    temperature = _cfg.TEMPERATURE if temperature is None else temperature
    plan_path = llm_dir / PLAN_JSON
    stim_path = llm_dir / STIMULUS_SV

    if not force and plan_path.is_file() and stim_path.is_file():
        # Cache reuse is allowed only when this exact generation has evidence
        # from the current two-tier acceptance protocol.  Older generic ITBs do
        # not expose the runner-facing oracle shadows and must be regenerated.
        reports = list((llm_dir / "acceptance").glob("*/report.json"))
        if reports:
            try:
                latest_report = max(reports, key=lambda p: p.stat().st_mtime_ns)
                cached_report = json.loads(latest_report.read_text())
            except (OSError, json.JSONDecodeError):
                cached_report = {}
            if cached_report.get("version") == 4 and cached_report.get("status") == "accepted":
                return {}

    llm_dir.mkdir(parents=True, exist_ok=True)
    if usage_total is None:
        usage_total = empty_usage()

    if repair_feedback and plan_path.is_file():
        plan_json = plan_path.read_text()
        json.loads(plan_json)
    else:
        # Stage 1: verification plan
        plan_prompt = build_plan_prompt(
            design_id=design_id,
            spec_text=spec_text,
        )
        msgs = [{"role": "user", "content": [{"type": "text", "text": plan_prompt}]}]
        plan_raw = _itb_call(msgs, model, temperature, llm_dir, "plan", design_id, usage_total)
        try:
            plan_json = extract_json_plan(plan_raw)
        except ResponseExtractError:
            # One more plan when the response holds no valid JSON plan.
            plan_raw = _itb_call(msgs, model, max(temperature, _ITB_CONFIRM_TEMPERATURE),
                                 llm_dir, "plan", design_id, usage_total)
            try:
                plan_json = extract_json_plan(plan_raw)
            except ResponseExtractError as exc:
                raise RuntimeError(f"ITB plan extraction failed for {design_id}: {exc}") from exc
        plan_path.write_text(plan_json, encoding="utf-8")
    
    # Stage 2: stimulus
    stim_prompt = build_stimulus_prompt(
        design_id=design_id,
        spec_text=spec_text,
        verification_plan_text=plan_json,
    )
    # Fixed-period property mode: the stimulus only drives the DUT and the runner
    # attaches the period monitor that owns the verdict.
    property_stim = property_mode(json.loads(plan_json))
    if repair_feedback:
        previous = stim_path.read_text() if stim_path.is_file() else ""
        stim_prompt += ("\nRepair only the ITB error below. Preserve the plan, ports, "
                        "coverage and expected behavior. Return the complete stimulus.\n"
                        + repair_feedback + "\nPREVIOUS STIMULUS:\n" + previous)
    msgs = [{"role": "user", "content": [{"type": "text", "text": stim_prompt}]}]
    stim_raw = _itb_call(msgs, model, temperature, llm_dir, "stimulus", design_id, usage_total)

    _MAX_LINT_RETRY = acceptance_retries
    feedback_history: list[str] = []
    _lint_feedback  = ""
    _stim_sv        = ""
    # Syntax/compile-class rejections (each repair of a long module can surface a new
    # syntax slip) earn up to _ITB_SYNTAX_EXTRA_RETRIES attempts beyond the budget.
    _syntax_rejections = 0
    for _lint_attempt in range(_MAX_LINT_RETRY + _ITB_SYNTAX_EXTRA_RETRIES + 1):
        if _lint_attempt > 0:
            retry_prompt = (
                stim_prompt
                + f"\n\nPREVIOUS ATTEMPT REJECTED (ITB validation error — attempt {_lint_attempt}):\n"
                + "\n".join(feedback_history)
                + ("\nPROPERTY MODE TARGETED REPAIR: preserve module ports, ready/reset interface, "
                   "scenario IDs, stimulus schedule and seeds. Fix stimulus duration/reset scheduling "
                   "only when diagnostics require it. Do not create a reference model or verdict logic. "
                   "The runner injects the shared checker. Return one complete compact module.\n"
                   if property_stim else
                   "\nTARGETED REPAIR: preserve the module ports, itb_expected_* signals, "
                   "ready/reset interface, scenario IDs, stimulus schedule, seeds and coverage. "
                   "For a period failure, repair only reference-state updates and expected-value "
                   "logic; do not change the required ratio or hide samples. Modify other code "
                   "only when the diagnostic identifies an interface, syntax or coverage defect. "
                   "Reuse existing tasks/loops. Do not expand scenarios or add reasoning comments. "
                   "Preserve earlier fixes and return one complete compact module.")
                + "\nPREVIOUS CANDIDATE:\n" + stim_raw
            )
            msgs = [{"role": "user", "content": [{"type": "text", "text": retry_prompt}]}]
            stim_raw = _itb_call(msgs, model, temperature, llm_dir, "stimulus", design_id,
                                 usage_total)
        attempt_root = llm_dir / "acceptance"
        attempt_root.mkdir(exist_ok=True)
        attempt_dir = Path(tempfile.mkdtemp(prefix="attempt_", dir=attempt_root))
        (attempt_dir / "response.txt").write_text(stim_raw)
        (attempt_dir / "plan.json").write_text(plan_json)
        try:
            _stim_sv = extract_stimulus_sv(stim_raw, module_name=STIMULUS_MODULE)
            if property_stim:
                _stim_sv = attach_monitor(_stim_sv, json.loads(plan_json))
            _stim_sv = require_clean_stimulus(_stim_sv, module_name=STIMULUS_MODULE)
            (attempt_dir / "candidate.sv").write_text(_stim_sv)
            # Every generated ITB is accepted before it can judge a DUT.  The
            # acceptance module routes property plans to semantic period mutants
            # and all other plans to the generic oracle-independence fixtures.
            accept_itb(_stim_sv, json.loads(plan_json), spec_text, attempt_dir)
            break  # success
        except (ResponseExtractError, StimulusLintError, AcceptanceError) as exc:
            _lint_feedback = str(exc)
            feedback_history.append(f"Attempt {_lint_attempt + 1}: {_lint_feedback}")
            if not (attempt_dir / "report.json").exists():
                (attempt_dir / "report.json").write_text(json.dumps({
                    "status": "rejected", "reason": str(exc)}, indent=2))
            if _is_syntax_rejection(exc):
                _syntax_rejections += 1
            allowed = _MAX_LINT_RETRY + min(_syntax_rejections, _ITB_SYNTAX_EXTRA_RETRIES)
            if _lint_attempt >= allowed:
                # Keep the rejected output.
                try:
                    (llm_dir / "stimulus.rejected.sv").write_text(
                        stim_raw, encoding="utf-8"
                    )
                except OSError:
                    pass
                raise RuntimeError(
                    f"ITB validation failed for {design_id} after "
                    f"{_lint_attempt + 1} attempts: {exc}\n"
                    f"Rejected output saved to {llm_dir / 'stimulus.rejected.sv'}"
                ) from exc
    stim_path.write_text(_stim_sv, encoding="utf-8")

    return usage_total


# --- ITB simulation — one RTL attempt ---

def _run_itb_sim(
    rtl_path: Path,
    itb_run_dir: Path,
) -> tuple[bool, str]:
    """Assemble sim/ and run iverilog for one RTL candidate against the specification-only
    (self-checking) ITB.
    """
    sim_d = itb_run_dir / "sim"
    sim_d.mkdir(parents=True, exist_ok=True)
    llm_d = itb_run_dir / "llm"
    plan_path = llm_d / PLAN_JSON

    # 1.
    if not (llm_d / STIMULUS_SV).is_file():
        return False, f"[itb_stimulus_error] cached {STIMULUS_SV} is missing"
    shutil.copy2(llm_d / STIMULUS_SV, sim_d / STIMULUS_SV)

    # 2.
    dut_text = rtl_path.read_text(encoding="utf-8")
    try:
        dut_text = _rename_to_topmodule(dut_text)
    except ValueError as exc:
        return False, f"[itb_dut_error] {exc}"
    (sim_d / DUT_FILENAME).write_text(dut_text, encoding="utf-8")

    # 3.
    try:
        harness = generate_self_check_harness(plan_path=plan_path)
    except Exception as exc:
        return False, f"[itb harness error] {exc}"
    (sim_d / HARNESS_SV).write_text(harness, encoding="utf-8")

    # 4.
    try:
        sim_result = run_iverilog_sim(
            itb_run_dir,
            iverilog_flags="-g2012",
            top_module="tb",
            timeout_seconds=60,
        )
    except (FileNotFoundError, RuntimeError) as exc:
        return False, f"[itb sim error] {exc}"

    # A non-zero vvp exit code means the run aborted at runtime (illegal system-task
    # argument, fatal).
    exit_code = sim_result.get("exit_code")
    if sim_result["compile_success"] and exit_code not in (0, None):
        sim_log = sim_d / "simulation.log"
        tail = sim_log.read_text(encoding="utf-8")[-600:] if sim_log.is_file() else ""
        if re.search(r"stimulus\.sv:\d+:.*\$random.*seed must be", tail):
            return False, f"[itb_stimulus_error] {tail}"
        return False, (
            f"[itb_sim_error] vvp aborted with exit code {exit_code}\n{tail}"
        )

    if not sim_result["compile_success"]:
        compile_log = sim_d / "compile.log"
        snippet = ""
        if compile_log.exists():
            log_text = compile_log.read_text(encoding="utf-8")
            snippet  = log_text[-600:]
            # Attribute by diagnostic lines (file.sv:<line>).
            if _MISSING_TOPMODULE_RE.search(log_text):
                return False, f"[itb_dut_error]\n{snippet}"
            diag_files = set(re.findall(r"([A-Za-z0-9_.]+\.sv):\d+", log_text))
            if diag_files and DUT_FILENAME not in diag_files:
                return False, f"[itb_stimulus_error]\n{snippet}"
        return False, f"[itb compile error]\n{snippet}"

    # 5.
    sim_log = sim_d / "simulation.log"
    sim_text = sim_log.read_text(errors="replace")
    if "ITB_INCONCLUSIVE" in sim_text:
        return False, "ORACLE_INCONCLUSIVE: " + sim_text[-2000:]
    parsed  = parse_simulation_log(sim_log)
    digest  = build_sim_digest(parsed)
    write_sim_digest(digest, json_path=sim_d / SIM_DIGEST, text_path=sim_d / SIM_DIGEST_TXT)

    itb_passed  = bool(parsed.get("internal_tb_pass"))
    digest_text = format_sim_digest_text(digest)
    return itb_passed, digest_text


def _itb_score(itb_run_dir: Path) -> float:
    """How badly the last ITB run failed, as a mismatch rate in [0, 1]."""
    try:
        digest = json.loads(
            (itb_run_dir / "sim" / SIM_DIGEST).read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        return 1.0
    mismatches = digest.get("mismatches")
    samples    = digest.get("samples")
    if not isinstance(mismatches, int):
        return 1.0
    if not isinstance(samples, int) or samples <= 0:
        return 1.0  # no sample count means nothing ran, not a clean run
    return min(1.0, mismatches / samples)


# --- Strip extra modules ---

def _strip_extra_modules(rtl_path: Path, keep_module: str) -> None:
    src     = rtl_path.read_text(encoding="utf-8")
    mod_re  = re.compile(r'\bmodule\s+(\w+)\b')
    end_re  = re.compile(r'\bendmodule\b')
    output  = []
    matches = list(mod_re.finditer(src))
    ends    = list(end_re.finditer(src))
    end_idx = 0
    for m in matches:
        mod_name = m.group(1)
        while end_idx < len(ends) and ends[end_idx].start() < m.start():
            end_idx += 1
        if end_idx >= len(ends):
            break
        block_end = ends[end_idx].end()
        if mod_name == keep_module:
            output.append(src[m.start(): block_end])
        end_idx += 1
    if output:
        rtl_path.write_text("\n".join(output) + "\n", encoding="utf-8")


# --- Independent confirmation ITBs ---

def _independent_itb_verdict(rtl_path: Path, run_dir: Path, gen: dict, result,
                             log: list[str]) -> str:
    """Run one independent ITB on `rtl_path`: 'pass', 'fail' or 'unavailable'.
    Infrastructure errors are repaired like the primary ITB's."""
    name = run_dir.name.upper()
    for attempt in range(_ITB_STIM_RETRIES + 1):
        result.total_sim_runs += 1
        try:
            passed, digest = _run_itb_sim(rtl_path=rtl_path, itb_run_dir=run_dir)
        except Exception as exc:
            passed, digest = False, f"[itb sim error] {exc}"
        if passed or not digest.startswith(_ITB_INFRA_ERRORS):
            if digest.startswith("ORACLE_INCONCLUSIVE:"):
                log.append(f"  {name} Sim      : INCONCLUSIVE")
                return "unavailable"
            log.append(f"  {name} Sim      : " + ("PASS" if passed else "FAIL"))
            return "pass" if passed else "fail"
        if attempt == _ITB_STIM_RETRIES:
            break
        try:
            u = _prepare_itb_llm(llm_dir=run_dir / "llm", force=True,
                                 repair_feedback=digest, **gen)
            _charge_itb_usage(result, u, gen["model"])
        except Exception as exc:
            _charge_itb_usage(result, getattr(exc, "usage", {}), gen["model"])
            break
    log.append(f"  {name} Sim      : ITB infrastructure error — unavailable")
    return "unavailable"


def _stimulus_signature(llm_dir: Path) -> str:
    """Stimulus text without comments and whitespace, to detect duplicate ITBs."""
    path = llm_dir / STIMULUS_SV
    text = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
    return re.sub(r"\s+", "", re.sub(r"/\*.*?\*/|//[^\n]*", "", text, flags=re.S))


def _new_independent_itb(k: int, rtl_path: Path, root: Path, gen: dict, force: bool,
                         result, log: list[str]) -> tuple[str, Path]:
    """Generate ITB<k> from the specification alone and run it on `rtl_path`.
    A duplicate of an earlier ITB is regenerated at a higher temperature; one that
    stays a duplicate is not independent evidence ('unavailable')."""
    run_dir = root / f"itb{k}"
    earlier = {_stimulus_signature(root.parent / "llm")}
    earlier |= {_stimulus_signature(root / f"itb{j}" / "llm") for j in range(2, k)}
    temperature = gen["temperature"]
    for attempt in range(_ITB_DUPLICATE_RETRIES + 1):
        try:
            u = _prepare_itb_llm(llm_dir=run_dir / "llm", force=force or attempt > 0,
                                 **dict(gen, temperature=temperature))
            _charge_itb_usage(result, u, gen["model"])
        except Exception as exc:
            _charge_itb_usage(result, getattr(exc, "usage", {}), gen["model"])
            log.append(f"  ITB{k} Gen      : FAILED — {str(exc).splitlines()[0]}")
            return "unavailable", run_dir
        if _stimulus_signature(run_dir / "llm") not in earlier:
            log.append(f"  ITB{k} Gen      : generated at temperature {temperature:g}")
            return _independent_itb_verdict(rtl_path, run_dir, gen, result, log), run_dir
        temperature = min(1.0, temperature + _ITB_DUPLICATE_TEMPERATURE_STEP)
        log.append(f"  ITB{k} Gen      : duplicate of an earlier ITB; regenerating at "
                   f"temperature {temperature:g}")
    log.append(f"  ITB{k} Gen      : still a duplicate — not independent evidence")
    return "unavailable", run_dir


def _confirm_itb_failure(rtl_path: Path, root: Path, gen: dict, force: bool,
                         max_itbs: int, result, log: list[str]) -> tuple[bool, list[Path]]:
    """ITB1 failed the first candidate. Confirm with independent ITBs (majority of up to
    `max_itbs`). Returns (confirmed, held-out ITB run dirs). An unavailable ITB2 hands
    the decision to ITB3; the failure is confirmed only by an available failing ITB."""
    log.append("  → ITB-confirm: checking the failure with an independent ITB")
    verdict, run_dir = _new_independent_itb(2, rtl_path, root, gen, force, result, log)
    result.itb_confirm_verdicts = ["fail", verdict]
    held_out = [] if verdict == "unavailable" else [run_dir]
    if verdict == "fail":
        return True, held_out
    if max_itbs < 3:
        return False, held_out
    # ITB2 passed (a tie) or could not be generated: ITB3 decides. An unavailable
    # ITB2 is no evidence either way, so it must not end the confirmation by itself.
    log.append("  → ITB-confirm: " + ("ITB2 unavailable" if verdict == "unavailable"
                                       else "ITB1 and ITB2 disagree") + "; asking ITB3")
    verdict, run_dir = _new_independent_itb(3, rtl_path, root, gen, force, result, log)
    result.itb_confirm_verdicts.append(verdict)
    if verdict == "unavailable":
        return False, held_out
    return verdict == "fail", held_out + [run_dir]


# --- Agentic runner — one design ---

def run_design_agentic_itb(
    design: dict,
    log: list[str],
    out_dir: Path,
    max_ir_retries: int  = _cfg.MAX_AGENTIC_IR_RETRIES,
    max_rtl_retries: int = _cfg.MAX_AGENTIC_RTL_RETRIES,
    ir_gen_retries: int  = _cfg.MAX_IR_RETRIES,
    itb_model: str       = _cfg.MODEL,
    itb_force: bool      = False,
    itb_acceptance_retries: int = 2,
    max_repairs: int = 2,
    itb_confirm: bool = True,
    itb_confirm_max: int = 3,
    itb_confirm_temperature: float | None = None,
) -> AgentResultITB:
    """Generate, debug and finally evaluate one design.

    itb_confirm: (1) a failure of the first candidate is repaired only when independent
    ITBs confirm it (majority of up to itb_confirm_max); (2) a repaired candidate must also
    pass every independent ITB, which never supplies repair feedback; (3) otherwise the
    first candidate is submitted.

    The benchmark testbench judges every RTL candidate and stops the workflow at the
    first pass. Only its verdict is used; benchmark output never reaches an LLM.
    """
    if max_repairs < 0:
        raise ValueError("max_repairs must be nonnegative")
    max_rtl_retries = max(max_rtl_retries, max_repairs)
    max_ir_retries  = max(max_ir_retries, max_repairs * 4)

    module_name = design["module_name"]
    file_stem   = design.get("file_name", module_name)
    category    = design["category"]
    bench_type  = design.get("bench_type", "rtllm")
    spec_path   = Path(design["spec_path"])
    testbench   = Path(design["testbench_path"])
    # The benchmark's reference RTL (VerilogEval *_ref.sv) is passed ONLY to the final
    # benchmark run, whose testbench instantiates RefModule itself.
    ref_path    = Path(design["ref_path"]) if design.get("ref_path") else None
    bench_extra_srcs = [ref_path] if ref_path else None

    result   = AgentResultITB(module_name=file_stem, category=category)
    ir_out   = out_dir / "ir"  / f"{file_stem}.json"
    rtl_out  = out_dir / "rtl" / f"{file_stem}.v"
    itb_root = out_dir / "itb" / file_stem
    rounds_dir = out_dir / "rounds" / file_stem
    spec_text = spec_path.read_text(encoding="utf-8")

    def _snapshot(candidate: int) -> None:
        rounds_dir.mkdir(parents=True, exist_ok=True)
        for src, suffix in ((rtl_out, ".v"), (ir_out, ".json")):
            if src.is_file():
                shutil.copyfile(src, rounds_dir / f"cand{candidate}{suffix}")
    confirm_gen = dict(design_id=file_stem, spec_text=spec_text, model=itb_model,
                       acceptance_retries=itb_acceptance_retries,
                       temperature=(_ITB_CONFIRM_TEMPERATURE if itb_confirm_temperature
                                    is None else itb_confirm_temperature))
    confirm_done = False
    # Set when independent ITBs agreed that the first candidate fails: ITB1 is then
    # corroborated, and an analyzer verdict that blames it or gives up is not final.
    failure_confirmed = False
    held_out: list[Path] = []

    def _generate_itb() -> Path | None:
        """Generate and accept the ITB (cached in itb/<id>/llm/); None when unavailable."""
        llm_dir = itb_root / "llm"
        _say("ITB generation (plan + self-checking stimulus) …")
        try:
            itb_usage = _prepare_itb_llm(
                design_id=file_stem, spec_text=spec_text, llm_dir=llm_dir, model=itb_model,
                force=itb_force, acceptance_retries=itb_acceptance_retries,
            )
            if itb_usage:
                _charge_itb_usage(result, itb_usage, itb_model)
                log.append("  ITB Gen       : plan + stimulus generated"
                           + (" (fresh ITB after the first was rejected)"
                              if itb_usage.get("itb_regenerations") else ""))
            else:
                log.append("  ITB Gen       : cached (reusing llm/)")
            _say(f"ITB saved → {llm_dir / STIMULUS_SV}")
            accepted_plan = json.loads((llm_dir / PLAN_JSON).read_text())
            if property_mode(accepted_plan):
                result.itb_scope = "period_properties_only"
                (itb_root / "execution_scope.json").write_text(json.dumps({
                    "scope": result.itb_scope,
                    "executed": accepted_plan["acceptance"]["periods"],
                    "unverified": "Phase, duty cycle, reset values and all non-period properties",
                }, indent=2))
                log.append("  ITB coverage  : fixed-period checks only. Phase, duty cycle, "
                           "reset values and other functionality are unverified.")
            (itb_root / "check_authority.json").write_text(
                json.dumps(accepted_plan.get("check_authority", []), indent=2))
            return itb_root
        except Exception as exc:
            _charge_itb_usage(result, getattr(exc, "usage", {}), itb_model)
            log.append(f"  ITB Gen       : FAILED — {exc}")
            _say("ITB generation FAILED — no ITB; the current RTL is submitted")
            if is_api_error(str(exc)):
                result.fatal_error = f"ITB generation API error: {exc}"
            return None

    itb_dir = None

    accumulated_hints: list[str] = []
    ir_dict: dict = {}
    # Keep-best across the debug loop.
    best_score:  float | None = None
    best_ir:     str | None   = None
    best_rtl:    str | None   = None
    best_round:  tuple[int, int] | None = None
    # What earlier rounds diagnosed, and what their fix did to the mismatch rate.
    prior_rounds: list[dict] = []   # {"text": diagnosis record, "rtl": RTL of that round}
    prev_score:   float | None = None
    # Hints whose application measurably lowered the mismatch rate.
    proven_hints: list[str] = []
    last_hints:   list[str] = []
    done = False
    gate_done = False
    last_sim_log = ""
    regen_reason = ""
    ir_bonus = 0  # kept for the loop arithmetic

    # --- Outer loop — IR generation ---
    ir_gen_idx = -1
    while True:
        ir_gen_idx += 1
        if ir_gen_idx > max_ir_retries + ir_bonus:
            break

        is_regen   = ir_gen_idx > 0
        regen_label = (f" ← regen ({regen_reason} feedback)" if is_regen else "")
        log.append(
            f"\n  {'─'*50}"
            f"\n  [IR gen {ir_gen_idx + 1}/{max_ir_retries + ir_bonus + 1}]"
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

        # Stage 2: Schema + Audit
        schema_errors: list[str] = []
        audit_report: dict = {"passed": True, "violations": [], "warnings": []}
        try:
            schema_errors = _validate_schema(ir_dict, _IR_SCHEMA)
            log.append(
                "  Stage 2 — Schema      : "
                + ("PASS" if not schema_errors else f"FAIL ({len(schema_errors)} error(s))")
            )
            for e in schema_errors:
                log.append(f"    schema: {e.strip()}")

            audit_report = audit(
                str(ir_out), str(spec_path),
                expected_module_name=(
                    module_name if bench_type == "verilog_eval" else None
                ),
            )
            result.audit_pass     = audit_report["passed"] and not schema_errors
            result.audit_errors   = len(audit_report["violations"]) + len(schema_errors)
            result.audit_warnings = len(audit_report["warnings"])
            log.append(
                "  Stage 2 — Audit       : "
                + ("PASS" if result.audit_pass else "FAIL")
                + f" ({result.audit_errors} errors, {result.audit_warnings} warnings)"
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
            if ir_gen_idx < max_ir_retries + ir_bonus:
                accumulated_hints = merge_hints(audit_hints)
                regen_reason = "audit"
                log.append(
                    f"  → Audit FAIL — regenerating IR "
                    f"(attempt {ir_gen_idx + 2}/{max_ir_retries + ir_bonus + 1})"
                )
                continue
            else:
                log.append(
                    "  → Audit FAIL — IR regen limit reached; proceeding with flawed IR."
                )

        last_sim_log = ""

        # --- Inner loop — RTL generation + two-phase simulation ---
        for rtl_retry_idx in range(max_rtl_retries + 1):

            is_rtl_retry = rtl_retry_idx > 0
            log.append(
                f"\n  [RTL gen {rtl_retry_idx + 1}/{max_rtl_retries + 1}]"
                + (" ← with feedback" if is_rtl_retry else "")
            )

            # Stage 3: RTL generation
            try:
                _, rtl_usage = generate_rtl(
                    str(ir_out),
                    str(rtl_out),
                    sim_feedback=last_sim_log if is_rtl_retry else "",
                )
                result.total_rtl_gens  += 1
                result.rtl_success      = True
                result.tok_input       += rtl_usage.get("input_tokens",       0)
                result.tok_cache_write += rtl_usage.get("cache_write_tokens", 0)
                result.tok_cache_read  += rtl_usage.get("cache_read_tokens",  0)
                result.tok_output      += rtl_usage.get("output_tokens",      0)
                result.tok_cost_usd    += rtl_usage.get("cost_usd",           0.0)
                if bench_type == "verilog_eval":
                    _strip_extra_modules(rtl_out, module_name)
                log.append(f"  Stage 3 — Verilog Gen : SUCCESS → {rtl_out.name}")
                _say(f"RTL saved → {rtl_out}")
            except Exception as exc:
                log.append(f"  Stage 3 — Verilog Gen : FAILED — {exc}")
                result.termination = "rtl_fail"
                result.fatal_error = str(exc)
                return result

            # Every RTL candidate is judged by the benchmark; only the verdict is used.
            # A failure of the first starts the ITB.
            if not gate_done or result.repairs_used > 0:
                is_first = not gate_done
                gate_done = True
                result.bench_run = True
                result.total_sim_runs += 1
                try:
                    gate_ok, _ = run_simulation(rtl_out, testbench, module_name,
                                                bench_type=bench_type,
                                                extra_srcs=bench_extra_srcs)
                except Exception:
                    gate_ok = False
                if is_first:
                    result.first_pass = bool(gate_ok)
                if gate_ok:
                    log.append("  Stage 4 — Bench Sim   : PASS" + ("" if is_first else
                               f" (bench gate, candidate {result.repairs_used})"))
                    result.bench_pass = True
                    result.termination = "sim_pass" if is_first else "bench_gate_pass"
                    result.bench_gate_candidate = result.repairs_used
                    _snapshot(result.repairs_used)
                    done = True
                    break
                if is_first:
                    itb_dir = _generate_itb()
                else:
                    log.append("  Bench gate            : FAIL (verdict only; nothing "
                               "reaches the LLM)")

            # --- Phase 1: Internal TB simulation (with stimulus-compile retry) ---
            _MAX_STIM_RETRY = _ITB_STIM_RETRIES
            _stim_attempt   = 0
            _itb_disabled   = False  # True when stimulus compile fails permanently

            if itb_dir is None:
                # No internal TB — plan/stimulus generation failed.
                result.termination = "no_itb"
                log.append(
                    "  → No internal TB available — nothing to debug against; "
                    "stopping and reporting the benchmark verdict."
                )
                done = True
                break

            result.itb_run = True
            while True:
                result.total_sim_runs += 1
                try:
                    itb_passed, digest_text = _run_itb_sim(
                        rtl_path=rtl_out,
                        itb_run_dir=itb_dir,
                    )
                    log.append(
                        "  Stage 4 — ITB Sim     : "
                        + ("PASS" if itb_passed else "FAIL")
                    )
                    if not itb_passed:
                        for line in digest_text.splitlines()[:6]:
                            if line.strip():
                                log.append(f"             ↳ {line.strip()}")
                except subprocess.TimeoutExpired:
                    itb_passed  = False
                    digest_text = "ITB simulation timed out"
                    log.append("  Stage 4 — ITB Sim     : TIMEOUT")
                except Exception as exc:
                    itb_passed  = False
                    digest_text = str(exc)
                    log.append(f"  Stage 4 — ITB Sim     : ERROR — {exc}")

                # ITB infrastructure error (stimulus/harness, tool failure) → regenerate
                # plan+stimulus, retry (same RTL).
                _infra = not itb_passed and digest_text.startswith(_ITB_INFRA_ERRORS)
                if _infra:
                    if _stim_attempt < _MAX_STIM_RETRY:
                        _stim_attempt += 1
                        log.append(
                            f"  → ITB infrastructure error — repairing stimulus (preserving plan) "
                            f"(attempt {_stim_attempt}/{_MAX_STIM_RETRY})"
                        )
                        try:
                            stim_u = _prepare_itb_llm(
                                design_id=file_stem,
                                spec_text=spec_text,
                                llm_dir=itb_dir / "llm",
                                model=itb_model,
                                force=True,
                                repair_feedback=digest_text,
                                acceptance_retries=itb_acceptance_retries,
                            )
                            result.tok_input       += stim_u.get("input_tokens",       0)
                            result.tok_cache_write += stim_u.get("cache_write_tokens", 0)
                            result.tok_cache_read  += stim_u.get("cache_read_tokens",  0)
                            result.tok_output      += stim_u.get("output_tokens",      0)
                            result.tok_cost_usd    += compute_cost(stim_u, itb_model)
                            log.append("  → New stimulus generated — retrying ITB sim")
                            continue  # retry while loop with new stimulus
                        except Exception as exc:
                            _charge_itb_usage(result, getattr(exc, "usage", {}), itb_model)
                            log.append(f"  → Stimulus regen failed: {exc} — skipping ITB")
                            _itb_disabled = True
                            break
                    else:
                        log.append(
                            f"  → Stimulus retry limit ({_MAX_STIM_RETRY}) — skipping ITB"
                        )
                        _itb_disabled = True
                        break
                else:
                    break  # normal exit: pass or non-stimulus fail

            if not _itb_disabled:
                _say("ITB sim : " + ("PASS" if itb_passed else
                                     f"FAIL ({_itb_score(itb_dir):.1%} mismatches)"))
            if _itb_disabled:
                # No valid ITB could be obtained (paper Sec.
                _snapshot(result.repairs_used)
                result.termination = "no_itb"
                log.append("  → ITB infrastructure error — stopping on the current candidate.")
                done = True
                break

            if digest_text.startswith("ORACLE_INCONCLUSIVE:"):
                result.termination = "inconclusive"
                log.append("  → ITB reports insufficient specification evidence; preserving IR/RTL.")
                (itb_dir / "oracle_diagnosis.json").write_text(json.dumps({
                    "decision": "inconclusive", "reason": digest_text}, indent=2))
                done = True
                break
            elif not itb_passed:
                # Snapshot this round if it is the best seen so far, so a later round
                # that regresses cannot decide the final verdict.
                _score = _itb_score(itb_dir)
                _snapshot(result.repairs_used)
                if best_score is None or _score < best_score:
                    best_score  = _score
                    best_round  = (ir_gen_idx, rtl_retry_idx)
                    try:
                        best_ir  = ir_out.read_text(encoding="utf-8")
                        best_rtl = rtl_out.read_text(encoding="utf-8")
                    except OSError:
                        best_ir = best_rtl = None

                # Rule 1: repair the first candidate only on a confirmed failure.
                if (itb_confirm and not confirm_done and result.repairs_used == 0
                        and max_repairs > 0):
                    confirm_done = True
                    confirmed, held_out = _confirm_itb_failure(
                        rtl_out, itb_dir / "confirm", confirm_gen, itb_force,
                        itb_confirm_max, result, log)
                    _say("Independent ITBs: " + ", ".join(result.itb_confirm_verdicts)
                         + (" → failure confirmed" if confirmed
                            else " → not confirmed; keeping the first RTL"))
                    if not confirmed:
                        result.iterations.append(AgentIteration(
                            ir_gen_idx=ir_gen_idx, rtl_retry=rtl_retry_idx,
                            sim_passed=False, decision="itb_unconfirmed",
                            reason="ITB verdicts " + ", ".join(result.itb_confirm_verdicts),
                            hints=[], candidate=0, itb_score=_score,
                        ))
                        result.termination = "itb_unconfirmed"
                        log.append("  → Failure not confirmed by independent ITBs "
                                   f"({', '.join(result.itb_confirm_verdicts)}); "
                                   "keeping the first candidate.")
                        done = True
                        break
                    failure_confirmed = True
                    log.append("  → Failure confirmed ("
                               + ", ".join(result.itb_confirm_verdicts)
                               + "); repairing with ITB1 feedback only.")

                # Normal ITB failure → classify and route
                compile_error = ""
                sim_log_for_clf = digest_text
                if digest_text.startswith("[itb compile error]"):
                    compile_error   = digest_text[len("[itb compile error]\n"):]
                    sim_log_for_clf = ""
                elif digest_text.startswith("[itb"):
                    compile_error   = digest_text
                    sim_log_for_clf = ""

                # Close out the previous round with what its fix actually did.
                if prior_rounds and prev_score is not None:
                    if _score < prev_score:
                        _verdict = "IMPROVED"
                        # Keep what worked: it must be re-stated every round or the next
                        # regeneration reverts the repair.
                        for _h in last_hints:
                            if _h not in proven_hints:
                                proven_hints.append(_h)
                        if last_hints:
                            log.append(
                                f"  → Keeping {len(last_hints)} hint(s) from the "
                                f"previous round: they lowered the mismatch rate "
                                f"and will be restated on every later regen."
                            )
                    elif _score > prev_score:
                        _verdict = "REGRESSED"
                    else:
                        _verdict = "no change"
                    prior_rounds[-1]["text"] += (
                        f"\nAfter applying this fix, the mismatch rate went "
                        f"{prev_score:.1%} → {_score:.1%} ({_verdict})."
                    )

                if result.repairs_used >= max_repairs:
                    result.iterations.append(AgentIteration(
                        ir_gen_idx=ir_gen_idx, rtl_retry=rtl_retry_idx,
                        sim_passed=False, decision="repair_limit",
                        reason=f"repair budget ({max_repairs}) used", hints=[],
                        candidate=result.repairs_used, itb_score=_score,
                    ))
                    result.termination = "repair_limit"
                    log.append(f"  ✗ Repair budget ({max_repairs}) used — stopping.")
                    _say(f"Repair budget ({max_repairs}) used — stopping")
                    done = True
                    break

                try:
                    rtl_code_for_clf = rtl_out.read_text(encoding="utf-8")
                except OSError:
                    rtl_code_for_clf = ""

                log.append("  → Classifying ITB failure …")
                # The self-checking ITB is itself LLM-generated, so the analyzer also
                # sees its plan
                llm_files = itb_dir / "llm"
                self_check_context = {}
                for key, filename in (("plan", PLAN_JSON), ("oracle_code", STIMULUS_SV)):
                    path = llm_files / filename
                    self_check_context[key] = path.read_text() if path.exists() else "MISSING"
                reports = sorted((llm_files / "acceptance").glob("*/report.json"),
                                 key=lambda p: p.stat().st_mtime)
                self_check_context["acceptance"] = reports[-1].read_text() if reports else "MISSING"
                analysis = classify_failure(
                    sim_log=sim_log_for_clf,
                    ir_dict=ir_dict,
                    spec_text=spec_text,
                    compile_error=compile_error,
                    rtl_code=rtl_code_for_clf,
                    verbose=True,
                    prior_rounds=prior_rounds or None,
                    self_check_context=self_check_context,
                )
                # Keep exactly what the analyzer saw, one file per debug round.
                debug_dir = itb_dir / "debug"
                debug_dir.mkdir(parents=True, exist_ok=True)
                (debug_dir / f"round{len(prior_rounds) + 1}_analyzer_input.md").write_text(
                    analysis.get("input", ""), encoding="utf-8")
                decision = analysis["decision"]
                reason   = analysis["reason"]
                hints    = analysis["hints"]
                clf_u    = analysis.get("usage", {})
                result.tok_input       += clf_u.get("input_tokens",       0)
                result.tok_cache_write += clf_u.get("cache_write_tokens", 0)
                result.tok_cache_read  += clf_u.get("cache_read_tokens",  0)
                result.tok_output      += clf_u.get("output_tokens",      0)
                result.tok_cost_usd    += clf_u.get("cost_usd",           0.0)
                log.append(f"  → {decision.upper()}: {reason}")
                _say(f"Debug {len(prior_rounds) + 1}: {decision} → " + {
                    "ir_issue": "regenerating IR and RTL",
                    "rtl_issue": "regenerating RTL",
                }.get(decision, "keeping the current RTL"))
                for h in hints:
                    log.append(f"    hint: {h}")

                # Independent ITBs already agreed that the DUT violates the
                # specification, so "the ITB is wrong" or "cannot tell" contradicts that
                # evidence: regenerate the IR from the specification instead of stopping.
                # The analyzer's hints targeted the ITB and are dropped.
                if failure_confirmed and decision in ("itb_issue", "inconclusive"):
                    log.append(f"  → Overriding {decision.upper()}: independent ITBs "
                               f"confirmed this failure ({', '.join(result.itb_confirm_verdicts)}); "
                               "regenerating the IR from the specification.")
                    _say(f"Override {decision} → regenerating IR and RTL")
                    reason = (f"[{decision} overridden: independent ITBs confirmed the "
                              f"failure] {reason}")
                    decision = "ir_issue"
                    hints = [_CONFIRMED_FAILURE_HINT.format(rate=_score)]

                prior_rounds.append({
                    "text": (f"IR-gen {ir_gen_idx + 1}, RTL-try {rtl_retry_idx + 1}: "
                             f"{_score:.1%} mismatches, diagnosed [{decision}]: {reason}"
                             + "".join(f"\n  hint: {h}" for h in hints)),
                    "rtl": rtl_code_for_clf,
                })
                prev_score = _score
                last_hints = list(hints)

                result.iterations.append(AgentIteration(
                    ir_gen_idx=ir_gen_idx, rtl_retry=rtl_retry_idx,
                    sim_passed=False, decision=decision, reason=reason, hints=hints,
                    candidate=result.repairs_used, itb_score=_score,
                ))
                if decision in ("ir_issue", "rtl_issue"):
                    result.repairs_used += 1

                if decision in ("itb_issue", "inconclusive"):
                    # Do not optimize the DUT against an untrusted oracle.
                    (itb_dir / "oracle_diagnosis.json").write_text(json.dumps(analysis, indent=2))
                    result.termination = decision
                    log.append("  → Oracle diagnosis unresolved: preserving IR/RTL; "
                               "no DUT repair hints will be applied.")
                    done = True
                    break

                if decision == "ir_issue":
                    accumulated_hints = merge_hints(hints, proven=proven_hints)
                    regen_reason = "sim"
                    if ir_gen_idx >= max_ir_retries + ir_bonus:
                        log.append(
                            f"  ✗ IR regen limit reached ({max_ir_retries}) — stopping."
                        )
                        result.termination = "ir_limit"
                        done = True
                    else:
                        log.append(
                            f"  → Breaking to regen IR "
                            f"(attempt {ir_gen_idx + 2}/{max_ir_retries + ir_bonus + 1})"
                        )
                    break

                else:  # rtl_issue
                    last_sim_log = digest_text
                    if rtl_retry_idx >= max_rtl_retries:
                        accumulated_hints = merge_hints(hints, proven=proven_hints)
                        regen_reason = "sim"
                        if ir_gen_idx >= max_ir_retries + ir_bonus:
                            log.append(
                                f"  ✗ RTL retry limit ({max_rtl_retries}) and "
                                f"IR regen limit ({max_ir_retries}) both reached — stopping."
                            )
                            result.termination = "rtl_limit"
                            done = True
                        else:
                            log.append(
                                f"  → RTL limit reached; trying IR regen as fallback "
                                f"(attempt {ir_gen_idx + 2}/{max_ir_retries + ir_bonus + 1})"
                            )
                        break
                    else:
                        log.append(
                            f"  → Retrying RTL "
                            f"({rtl_retry_idx + 2}/{max_rtl_retries + 1})"
                        )
                        continue

            else:
                # Rule 2: a repaired candidate must also pass every held-out ITB.
                if itb_confirm and result.repairs_used > 0 and held_out:
                    verdicts = [_independent_itb_verdict(rtl_out, d, confirm_gen, result, log)
                                for d in held_out]
                    if any(v != "pass" for v in verdicts):
                        _snapshot(result.repairs_used)
                        result.iterations.append(AgentIteration(
                            ir_gen_idx=ir_gen_idx, rtl_retry=rtl_retry_idx,
                            sim_passed=True, decision="holdout_fail",
                            reason="held-out ITB verdicts " + ", ".join(verdicts),
                            hints=[], candidate=result.repairs_used, itb_score=0.0,
                        ))
                        result.termination = "holdout_fail"
                        log.append("  → Repaired candidate passes ITB1 but not every "
                                   "held-out ITB (" + ", ".join(verdicts) + ").")
                        done = True
                        break
                # ITB passed — the debug loop is done.
                result.itb_pass = True
                result.termination = "itb_pass"
                _snapshot(result.repairs_used)
                result.iterations.append(AgentIteration(
                    ir_gen_idx=ir_gen_idx, rtl_retry=rtl_retry_idx,
                    sim_passed=True, decision="itb_pass",
                    reason="internal TB passed", hints=[],
                    candidate=result.repairs_used, itb_score=0.0,
                ))
                log.append("  ✓ ITB PASS — debug loop complete.")
                done = True
                break

        if done:
            break

    # Rule 3: without an accepted repair, submit the first candidate.
    cand0_rtl, cand0_ir = rounds_dir / "cand0.v", rounds_dir / "cand0.json"
    if result.bench_gate_candidate is not None:
        pass  # the benchmark gate accepted the RTL on disk; it is submitted as is
    elif itb_confirm and result.repairs_used > 0 and not result.itb_pass:
        if cand0_rtl.is_file():
            rtl_out.write_text(cand0_rtl.read_text(encoding="utf-8"), encoding="utf-8")
            if cand0_ir.is_file():
                ir_out.write_text(cand0_ir.read_text(encoding="utf-8"), encoding="utf-8")
            log.append(f"\n  → ITB-confirm: no repaired candidate passed every ITB "
                       f"({result.termination}); submitting the first candidate.")
    # Restore the best round before the verdict.
    elif (result.termination not in ("itb_issue", "inconclusive")
            and not result.itb_pass and best_ir is not None and best_rtl is not None
            and best_round is not None):
        # A candidate the ITB could not simulate scores worst: the digest on disk is
        # then left over from the previous round, not from it.
        _cur = (_itb_score(itb_dir) if itb_dir is not None
                and result.termination != "no_itb" else 1.0)
        if best_score is not None and best_score < _cur:
            ir_out.write_text(best_ir, encoding="utf-8")
            rtl_out.write_text(best_rtl, encoding="utf-8")
            log.append(
                f"\n  → Keep-best: the loop ended on a worse round "
                f"({_cur:.1%} mismatches) than IR-gen {best_round[0] + 1} / "
                f"RTL-try {best_round[1] + 1} ({best_score:.1%}); restoring that "
                f"IR and RTL for the verdict."
            )

    # --- Final verdict: the benchmark testbench judges the submitted RTL ---
    if result.bench_gate_candidate is not None:
        # Every earlier candidate failed the gate; the accepted one stays submitted.
        result.iter_bench_pass = [k >= result.bench_gate_candidate
                                  for k in range(max_repairs + 1)]
    else:
        log.append("\n  → Final verdict: benchmark testbench.")
        result.bench_run = True
        result.total_sim_runs += 1
        try:
            bench_passed, snippet = run_simulation(
                rtl_out, testbench, module_name,
                bench_type=bench_type,
                extra_srcs=bench_extra_srcs,
            )
        except subprocess.TimeoutExpired:
            bench_passed, snippet = False, "Benchmark simulation timed out"
        except Exception as exc:
            bench_passed, snippet = False, str(exc)
        result.bench_pass = bench_passed
        log.append(
            "  Stage 5 — Bench Sim   : " + ("PASS" if bench_passed else "FAIL")
        )
        if not bench_passed:
            for line in snippet.splitlines()[-4:]:
                if line.strip():
                    log.append(f"             ↳ {line.strip()}")

        # Per-iteration verdicts (paper Fig.
        for k in range(max_repairs + 1):
            cand = rounds_dir / f"cand{k}.v"
            if k < result.repairs_used and cand.is_file():
                try:
                    k_pass, _ = run_simulation(cand, testbench, module_name,
                                               bench_type=bench_type,
                                               extra_srcs=bench_extra_srcs)
                except Exception:
                    k_pass = False
            else:
                k_pass = bench_passed
            result.iter_bench_pass.append(bool(k_pass))
        log.append("  Benchmark by iteration: " + "  ".join(
            f"iter{k}={'PASS' if v else 'FAIL'}" for k, v in enumerate(result.iter_bench_pass)))

        # ITB accuracy, measured against the benchmark.
        if result.itb_run and result.termination != "inconclusive":
            if result.itb_pass and not bench_passed:
                result.itb_false_positive = True
                log.append(
                    "  ⚠ ITB false positive: the internal TB passed a design "
                    "the benchmark rejects."
                )
            elif not result.itb_pass and bench_passed:
                result.itb_false_negative = True
                log.append(
                    "  ⚠ ITB false negative: the internal TB failed a design "
                    "the benchmark accepts."
                )

    if not result.termination:
        result.termination = "exhausted"
        log.append("  ✗ All retries exhausted without passing simulation.")

    return result


# --- Report builder ---

def _build_iteration_summary(res: AgentResultITB) -> list[str]:
    lines = []
    for it in res.iterations:
        mark = "✓" if it.sim_passed else "✗"
        lines.append(
            f"    {mark} IR-gen={it.ir_gen_idx + 1}  RTL-try={it.rtl_retry + 1}  "
            f"→ {it.decision.upper()}: {it.reason[:80]}"
        )
    return lines


def build_itb_report(
    results: list[AgentResultITB],
    categories: list[str],
    started_at: datetime,
    finished_at: datetime,
    per_design_logs: list[list[str]],
    max_ir_retries: int,
    max_rtl_retries: int,
) -> str:
    SEP  = "=" * 72
    SEP2 = "-" * 72

    header_lines: list[str] = [
        SEP,
        "VeriRefine Run Report",
        SEP,
        f"  Updated     : {finished_at.strftime('%Y-%m-%d %H:%M:%S')}",
        f"  Duration    : {str(finished_at - started_at).split('.')[0]}  (sum over designs)",
        f"  Model       : {_cfg.MODEL}",
        f"  Designs     : {len(results)}",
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
        if res.itb_false_positive:
            detail_lines.append("  ⚠ ITB false positive detected")
        detail_lines.append("")

    total    = len(results)
    ir_ok    = sum(1 for r in results if r.ir_success)
    audit_ok = sum(1 for r in results if r.audit_pass)
    rtl_ok   = sum(1 for r in results if r.rtl_success)
    itb_ok   = sum(1 for r in results if r.itb_pass)
    bench_ok = sum(1 for r in results if r.bench_pass)

    def pct(n, d):
        return f"{n}/{d}  ({100*n/d:.1f}%)" if d else "0/0"

    total_ir_gens  = sum(r.total_ir_gens  for r in results)
    total_rtl_gens = sum(r.total_rtl_gens for r in results)
    total_sim_runs = sum(r.total_sim_runs for r in results)
    total_cost     = sum(r.tok_cost_usd   for r in results)
    duration_str   = str(finished_at - started_at).split(".")[0]
    total_tok_in   = sum(r.tok_input + r.tok_cache_write + r.tok_cache_read for r in results)
    total_tok_out  = sum(r.tok_output for r in results)

    term_counts: dict[str, int] = {}
    for r in results:
        term_counts[r.termination] = term_counts.get(r.termination, 0) + 1

    bench_label = "VerilogEval 2.0" if categories == ["VerilogEval"] else "RTLLM 2.0"

    def _pct(n, d):
        return f"{n}/{d} ({100*n/d:.1f}%)" if d else "0/0"

    auto = [
        "",
        SEP,
        f"EXPERIMENT SUMMARY — {bench_label}",
        SEP,
        "",
        "## Overall Result",
        f"  Functional Correctness : {_pct(bench_ok, total)}",
        *([f"  First-RTL Pass         : {_pct(sum(bool(r.first_pass) for r in results), total)}"
           "  (before any ITB)",
           f"  Rescued by ITB Debug   : "
           f"{sum(r.first_pass is False and r.bench_pass for r in results)}"
           "  (first RTL failed the benchmark)"]
          if any(r.first_pass is not None for r in results) else []),
        f"  Total tokens           : {total_tok_in + total_tok_out:,}  "
        f"({(total_tok_in + total_tok_out) / 1e6:.2f}M; input incl. cache + output)",
        "",
        "## Functional Correctness by Repair Iteration",
        *[
            f"  Iteration {k}"
            + (" (first RTL)" if k == 0 else f" ({k} repair{'s' if k > 1 else ''})")
            + f" : {_pct(sum(1 for r in results if len(r.iter_bench_pass) > k and r.iter_bench_pass[k]), total)}"
            for k in range(max((len(r.iter_bench_pass) for r in results), default=0))
        ],
    ]

    failures = [r for r in results if not r.bench_pass]
    if failures:
        auto += ["", "## Simulation Failures", SEP2]
        for r in failures:
            fp_note = "  ⚠ ITB FP" if r.itb_false_positive else ("  ⚠ ITB FN" if r.itb_false_negative else "")
            auto.append(f"  ✗  {r.module_name}  [{r.termination}]{fp_note}")

    auto += [
        "",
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

    lines: list[str] = [
        SEP, "SUMMARY", SEP,
        f"  IR Generation    : {pct(ir_ok,    total)}",
        f"  Audit Pass       : {pct(audit_ok, total)}",
        f"  Verilog Gen      : {pct(rtl_ok,   total)}",
        f"  ITB Pass         : {pct(itb_ok,   total)}",
        f"  Benchmark Pass   : {pct(bench_ok, total)}",
        "",
        f"  Total IR gen calls  : {total_ir_gens}",
        f"  Total RTL gen calls : {total_rtl_gens}",
        f"  Total sim runs      : {total_sim_runs}",
        "",
        "  Termination reasons:",
    ]
    for k, v in sorted(term_counts.items()):
        lines.append(f"    {k:<14} : {v}")
    lines.append("")
    if failures:
        lines += [SEP2, "Simulation failures:", ""]
        for r in failures:
            lines.append(f"  ✗  {r.module_name} ({r.category})  [{r.termination}]")
        lines.append("")
    lines.append(SEP)

    class _Proxy:
        def __init__(self, r: AgentResultITB):
            self.module_name     = r.module_name
            self.tok_input       = r.tok_input
            self.tok_cache_write = r.tok_cache_write
            self.tok_cache_read  = r.tok_cache_read
            self.tok_output      = r.tok_output
            self.tok_cost_usd    = r.tok_cost_usd

    lines += ["", build_token_report([_Proxy(r) for r in results], _cfg.MODEL).replace(
        "TOKEN USAGE & COST  (IR generation only",
        "TOKEN USAGE & COST  (IR gen + ITB gen + RTL gen + classifier",
    )]

    return (
        "\n".join(header_lines)
        + auto_text + "\n\n"
        + "\n".join(detail_lines)
        + "\n".join(lines)
    )


# --- ITB generation only (--itb-gen) ---

@dataclass
class ITBGenResult:
    module_name: str
    category:    str
    itb_ok:      bool = False
    itb_scope:   str  = ""
    acceptance_attempts: int = 0
    error:       str  = ""
    fatal_error: str  = ""
    tok_input:       int   = 0
    tok_cache_write: int   = 0
    tok_cache_read:  int   = 0
    tok_output:      int   = 0
    tok_cost_usd:    float = 0.0
    elapsed_s:       float = 0.0


def run_design_itb_gen(design: dict, log: list[str], out_dir: Path, itb_model: str,
                       itb_force: bool, acceptance_retries: int) -> ITBGenResult:
    """Generate and accept one design's ITB from its specification."""
    name = design.get("file_name", design["module_name"])
    res = ITBGenResult(module_name=name, category=design["category"])
    llm_dir = out_dir / "itb" / name / "llm"
    try:
        usage = _prepare_itb_llm(
            design_id=name,
            spec_text=Path(design["spec_path"]).read_text(encoding="utf-8"),
            llm_dir=llm_dir, model=itb_model, force=itb_force,
            acceptance_retries=acceptance_retries,
        )
        if usage:
            _charge_itb_usage(res, usage, itb_model)
        plan = json.loads((llm_dir / PLAN_JSON).read_text())
        res.itb_ok = True
        res.itb_scope = "period_properties_only" if property_mode(plan) else "generic"
        log.append("  ITB Gen : " + ("generated" if usage else "cached (reusing llm/)")
                   + f", scope {res.itb_scope}")
    except Exception as exc:
        _charge_itb_usage(res, getattr(exc, "usage", {}), itb_model)
        res.error = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
        if is_api_error(str(exc)):
            res.fatal_error = res.error
        log.append(f"  ITB Gen : FAILED — {exc}")
    res.acceptance_attempts = len(list((llm_dir / "acceptance").glob("attempt_*")))
    return res


def build_itb_gen_report(results: list[ITBGenResult], logs: list[list[str]],
                         itb_model: str) -> str:
    SEP, SEP2 = "=" * 72, "-" * 72
    total = len(results)
    ok = [r for r in results if r.itb_ok]
    pct = (lambda n: f"{n}/{total} ({100 * n / total:.1f}%)") if total else (lambda n: "0/0")
    lines = [
        SEP, "ITB Generation Report", SEP,
        f"  Updated   : {datetime.now():%Y-%m-%d %H:%M:%S}",
        f"  ITB model : {itb_model}",
        f"  Designs   : {total}",
        SEP, "",
        "## Overall Result",
        f"  ITB accepted           : {pct(len(ok))}",
        f"  Period-property ITBs   : {sum(r.itb_scope == 'period_properties_only' for r in ok)}",
        f"  Acceptance attempts    : {sum(r.acceptance_attempts for r in results)}",
        f"  Total cost             : ${sum(r.tok_cost_usd for r in results):.4f}",
        "",
    ]
    failed = [r for r in results if not r.itb_ok]
    if failed:
        lines += ["## No accepted ITB", SEP2]
        lines += [f"  ✗  {r.module_name:<34} {r.error[:120]}" for r in failed]
        lines.append("")
    for idx, (r, dlog) in enumerate(zip(results, logs), 1):
        lines += [f"[{idx:02d}/{total:02d}] {r.module_name}", *dlog, ""]
    return "\n".join(lines) + SEP + "\n"


# --- VeriRefine workflow ---

def _itb_loop_kwargs(args) -> dict:
    max_repairs = 2
    return dict(max_ir_retries=max(_cfg.MAX_AGENTIC_IR_RETRIES, max_repairs * 4),
                max_rtl_retries=max(_cfg.MAX_AGENTIC_RTL_RETRIES, max_repairs),
                ir_gen_retries=_cfg.MAX_IR_RETRIES, itb_model=_cfg.MODEL,
                itb_force=args.force, itb_acceptance_retries=2,
                itb_confirm=True, itb_confirm_max=3,
                itb_confirm_temperature=None, max_repairs=max_repairs)


# --- Suites ---

_RATE_LIMIT_COOLDOWN = 90   # seconds between designs after an exhausted rate limit


def _print_overall(text: str) -> None:
    m = re.search(r"## Overall Result\n.*?(?=\n\n)", text, re.S)
    if m:
        print("\n" + m.group(0))


class _Stage:
    """One pipeline that records its designs in its own resumable run folder."""

    def __init__(self, out_dir: Path, order: list[str], key: str, run_one, status, report,
                 subdirs: tuple[str, ...] = ("ir", "rtl"), **meta):
        for sub in subdirs:
            (out_dir / sub).mkdir(parents=True, exist_ok=True)
        check_model(out_dir, _cfg.MODEL)
        self.out_dir, self.order, self.key = out_dir, order, key
        self.run_one, self.status, self.report = run_one, status, report
        self.meta = meta
        self.summary = None   # optional rows -> console summary text
        self.rows = load_rows(out_dir)

    def pending(self, design: dict, force: bool) -> bool:
        return needs_run(self.rows.get(design[self.key]), force, ("fatal_error",))

    def run(self, design: dict) -> dict | None:
        """Run one design and record it; None when it raised (not recorded)."""
        name = design[self.key]
        dlog: list[str] = []
        t0 = time.monotonic()
        try:
            res = self.run_one(design, dlog)
        except Exception as exc:   # e.g. an API error that outlived the retries
            print(f"  ERROR: {type(exc).__name__}: {exc} — not recorded; "
                  "rerun the same command to retry this design.", flush=True)
            return None
        res.elapsed_s = round(time.monotonic() - t0, 1)
        print("  " + self.status(res), flush=True)
        row = asdict(res)
        self.rows[name] = row
        save_log(self.out_dir, name, dlog)
        save_rows(self.out_dir, self.rows, self.order, model=_cfg.MODEL, **self.meta)
        (self.out_dir / REPORT_TXT).write_text(self.report(self.rows), encoding="utf-8")
        if "rate limit" in (res.fatal_error or "").lower():
            print(f"  → Rate limit exhausted — cooling down {_RATE_LIMIT_COOLDOWN}s.", flush=True)
            time.sleep(_RATE_LIMIT_COOLDOWN)
        return row

    def finish(self, quiet: bool = False) -> None:
        if not self.rows:
            return
        text = self.report(self.rows)
        (self.out_dir / REPORT_TXT).write_text(text, encoding="utf-8")
        if not quiet:
            if self.summary:
                print("\n" + self.summary(self.rows))
            else:
                _print_overall(text)
            print(f"\nReport ({len(self.rows)} designs) → {self.out_dir / REPORT_TXT}")


def _run_suite(stage: _Stage, designs: list[dict], force: bool) -> dict[str, dict]:
    """Run every design of `stage` that has no result yet."""
    todo = [d for d in designs if stage.pending(d, force)]
    print(f"Designs    : {len(designs)}")
    print(f"Output dir : {stage.out_dir}")
    if len(todo) < len(designs):
        print(f"Resuming   : {len(designs) - len(todo)} design(s) already done, "
              f"{len(todo)} to run (--force re-runs them)")
    print("=" * 60)
    for idx, design in enumerate(todo, 1):
        print(f"\n[{idx:02d}/{len(todo):02d}] {design[stage.key]}", flush=True)
        stage.run(design)
    stage.finish()
    return stage.rows


def _report_from_rows(out_dir: Path, rows: dict, order: list[str], cls, build, *limits) -> str:
    names = ordered_names(rows, order)
    results = [to_dataclass(cls, rows[n], {"iterations": AgentIteration}) for n in names]
    logs = [load_log(out_dir, n) for n in names]
    now = datetime.now()
    started = now - timedelta(seconds=sum(r.elapsed_s for r in results))
    return build(results, sorted({r.category for r in results}), started, now, logs, *limits)


def _itb_status(r) -> str:
    term = ("sim_pass" if r.bench_pass and r.termination != "bench_gate_pass"
            else r.termination)
    if r.first_pass:
        return (f"IR:OK  AUDIT:{'OK' if r.audit_pass else 'FAIL'}  RTL:OK  BENCH:PASS  "
                f"[{r.total_ir_gens}×IR {r.total_rtl_gens}×RTL]  term={term}")
    return (f"IR:{'OK' if r.ir_success else 'FAIL'}  AUDIT:{'OK' if r.audit_pass else 'FAIL'}  "
            f"RTL:{'OK' if r.rtl_success else 'FAIL'}  "
            f"ITB:{'PASS' if r.itb_pass else ('FAIL' if r.itb_run else '--')}  "
            f"BENCH:{'PASS' if r.bench_pass else ('FAIL' if r.bench_run else '--')}  "
            f"[{r.total_ir_gens}×IR {r.total_rtl_gens}×RTL {r.total_sim_runs}×SIM]  "
            f"term={term}")


def _itb_stage(out_dir: Path, order, key, args, run_one) -> _Stage:
    max_repairs = 2
    return _Stage(out_dir, order, key, run_one, _itb_status,
                  lambda rows: _report_from_rows(out_dir, rows, order, AgentResultITB,
                                                 build_itb_report,
                                                 max(_cfg.MAX_AGENTIC_IR_RETRIES,
                                                     max_repairs * 4),
                                                 max(_cfg.MAX_AGENTIC_RTL_RETRIES,
                                                     max_repairs)),
                  subdirs=("ir", "rtl", "itb"), itb_reference="disabled")


def _result_summary(rows: dict) -> str:
    n, ok = len(rows), sum(bool(r.get("bench_pass")) for r in rows.values())
    cost = sum(r.get("tok_cost_usd", 0.0) for r in rows.values())
    return (f"## Result  (all {n} designs in the run folder, including earlier runs)\n"
            f"  Functional Correctness : {ok}/{n} ({100 * ok / n:.1f}%)\n"
            f"  Total cost             : ${cost:.4f}")


def _verirefine_suite(designs, out_dir: Path, order, key, args) -> dict[str, dict]:
    print()
    stage = _itb_stage(out_dir, order, key, args, lambda design, log: run_design_agentic_itb(
        design, log, out_dir, **_itb_loop_kwargs(args)))
    stage.summary = _result_summary
    return _run_suite(stage, designs, args.force)


def _itb_gen_suite(designs, out_dir: Path, order, key, args) -> dict[str, dict]:
    print("\nITB generation (no RTL, no benchmark)")
    print(f"ITB model  : {_cfg.MODEL}  force: {args.force}")

    def run_one(design, log):
        return run_design_itb_gen(design, log, out_dir, _cfg.MODEL, args.force, 2)

    def status(r):
        return ("ITB:OK  scope=" + r.itb_scope if r.itb_ok else "ITB:FAIL  " + r.error[:100])

    def report(rows):
        names = ordered_names(rows, order)
        return build_itb_gen_report([to_dataclass(ITBGenResult, rows[n]) for n in names],
                                    [load_log(out_dir, n) for n in names], _cfg.MODEL)

    stage = _Stage(out_dir, order, key, run_one, status, report, subdirs=("itb",),
                   itb_model=_cfg.MODEL)
    return _run_suite(stage, designs, args.force)


# --- Design selection ---

def _select_designs(args) -> tuple[list[dict], list[dict], str]:
    """Return (all benchmark designs, selected designs, name key) for the CLI filters."""
    if args.benchmark == "verilog_eval":
        all_designs, key = discover_verilog_eval(), "file_name"
    else:
        all_designs, key = discover_designs(CATEGORIES), "module_name"
    designs = all_designs
    if args.benchmark == "rtllm" and args.category != "all":
        cats = [c.strip() for c in args.category.split(",")]
        designs = [d for d in designs if d["category"] in cats]
    names = ([n.strip() for n in args.designs.split(",") if n.strip()] if args.designs
             else [args.design] if args.design else [])
    if names:
        designs = [d for d in all_designs if d[key] in names]
        missing = sorted(set(names) - {d[key] for d in designs})
        if missing:
            sys.exit(f"ERROR: not found: {missing}")
    if args.prob_range:
        try:
            start, end = (int(x) for x in args.prob_range.split("-"))
        except ValueError:
            sys.exit("ERROR: --prob-range must be START-END (e.g. 1-50)")
        designs = designs[start - 1:end]
    if not designs:
        sys.exit("ERROR: no designs selected.")
    return all_designs, designs, key


# --- Command line ---

def add_common_args(parser: argparse.ArgumentParser) -> None:
    """Design selection and run-folder options shared by verirefine.py and vrdirect.py."""
    sel = parser.add_argument_group("design selection")
    sel.add_argument("--benchmark", default="rtllm", choices=["rtllm", "verilog_eval"],
        help="Dataset: 'rtllm' (RTLLM2.0/) or 'verilog_eval' (VerilogEval_2.0/).")
    sel.add_argument("--category", default="all",
        help="RTLLM category filter, comma-separated (ignored for verilog_eval).")
    sel.add_argument("--design", default=None, metavar="NAME")
    sel.add_argument("--designs", default=None, metavar="NAME,NAME,...")
    sel.add_argument("--prob-range", default=None, metavar="START-END",
        help="1-based inclusive range, applied after the other filters.")
    parser.add_argument("--out-dir", default=None, metavar="DIR",
        help="Run folder (default: experiments/<mode>_<benchmark>_<MMDD>). A folder is "
             "resumable: designs that already have a result are skipped.")
    parser.add_argument("--force", action="store_true",
        help="Re-run designs that already have a result in --out-dir.")


def make_out_dir(args, mode: str) -> Path:
    out_dir = Path(args.out_dir) if args.out_dir else (
        _REPO / "experiments" / f"{mode}_{args.benchmark}_{date.today():%m%d}")
    out_dir.mkdir(parents=True, exist_ok=True)
    return out_dir


# --- Main ---

def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--itb-gen", action="store_true",
        help="Only generate and accept the ITB of every design; no RTL and no benchmark.")
    add_common_args(parser)
    args = parser.parse_args()

    all_designs, designs, key = _select_designs(args)
    order = [d[key] for d in all_designs]
    out_dir = make_out_dir(args, "itb" if args.itb_gen else "verirefine")
    require_api_key(_cfg.MODEL)
    suite = _itb_gen_suite if args.itb_gen else _verirefine_suite
    suite(designs, out_dir, order, key, args)


if __name__ == "__main__":
    main()
