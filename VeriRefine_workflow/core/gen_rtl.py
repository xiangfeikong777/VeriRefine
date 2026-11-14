"""gen_rtl.py — Generate synthesizable Verilog from a signal-level IR JSON."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from dotenv import load_dotenv
load_dotenv(Path(__file__).parent.parent.parent / ".env")

from llm_client import call_llm, empty_usage, add_usage, compute_cost

_HERE        = Path(__file__).parent
_PIPELINE    = _HERE.parent
PROMPTS      = _PIPELINE / "prompts" / "fewshots"
PROMPTS_RTL  = _PIPELINE / "prompts" / "rtl"
OUTPUT_DIR   = _PIPELINE / "results" / "rtl"

# --- Settings — edit VeriRefine_workflow/config.py to change model / API key ---
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_PIPELINE))

import config as _cfg
MODEL               = _cfg.MODEL
MAX_TOKENS          = _cfg.MAX_TOKENS
TEMPERATURE         = _cfg.TEMPERATURE
MAX_COMPILE_RETRIES = _cfg.MAX_RTL_RETRIES

IVERILOG = os.environ.get("IVERILOG_BIN", "iverilog")

# --- Dual-backend language layers ---
LANG_FILES = {"verilog": "rtl_verilog.md", "sv": "rtl_sv.md"}
LANG_LABEL = {"verilog": "Verilog", "sv": "SystemVerilog"}

# Compile gate per language.
GATE_FLAGS = {"verilog": "-g2001", "sv": "-g2012"}

# Deterministic SystemVerilog style lint — violations feed the retry loop.
_SV_LINT = [
    (re.compile(r"\breg\b"),                     "uses 'reg' — declare logic"),
    (re.compile(r"\bwire\b"),                    "uses 'wire' — declare logic"),
    (re.compile(r"\balways\s*@"),                "bare always @ — use always_comb/always_ff/always_latch"),
    (re.compile(r"^\s*integer\s+\w+\s*;", re.M), "module-level 'integer' loop var — declare 'int' in the for header"),
]


def _sv_lint(verilog_str: str) -> str | None:
    """Return an error string if SV style rules are violated, else None."""
    msgs = [msg for rx, msg in _SV_LINT if rx.search(verilog_str)]
    if msgs:
        return ("SystemVerilog style violations — fix ALL of them:\n"
                + "\n".join(f"- {m}" for m in msgs))
    return None


# --- Prompt loader ---

def _load_prompt(filename: str) -> str:
    path = PROMPTS / filename
    if not path.exists():
        raise FileNotFoundError(f"Prompt file not found: {path}")
    return path.read_text(encoding="utf-8")


def _load_rtl_section(filename: str) -> str:
    path = PROMPTS_RTL / filename
    if not path.exists():
        raise FileNotFoundError(f"RTL section not found: {path}")
    return path.read_text(encoding="utf-8")


# --- IR type detection ---

def _detect_ir_type(ir: dict) -> str:
    """Returns "fsm" | "sequential" | "combinational" based on IR content."""
    all_signals = ir.get("output_signals", []) + ir.get("internal_signals", [])

    # FSM state encodings are declared as localparam parameters — the most
    # precise FSM cue available.
    if any(
        isinstance(p, dict) and p.get("localparam") is True
        for p in ir.get("parameters", [])
    ):
        return "fsm"

    for sig in all_signals:
        ht = sig.get("hardware_type") or {}
        rb = ht.get("reset_behavior") or {}
        rv = rb.get("reset_value", 0)
        if isinstance(rv, str) and not rv.lstrip("-").isdigit():
            return "fsm"
        for cmd in sig.get("guarded_commands", []):
            gca_text = f"{cmd.get('condition', '')} {cmd.get('action', '')}"
            if re.search(r"\bstate\b", gca_text, re.IGNORECASE):
                return "fsm"

    for sig in all_signals:
        ht = sig.get("hardware_type") or {}
        if ht.get("logic_style") == "latch":
            return "latch"

    for sig in all_signals:
        ht = sig.get("hardware_type") or {}
        if ht.get("clock_domain") is not None:
            return "sequential"

    return "combinational"


# --- IR-driven selective RTL rule injection ---

def _select_rtl_rules(ir: dict, lang: str = "verilog") -> str:
    """Build the system prompt by injecting only the rule sections relevant to the current
    IR.
    """
    sections: list[str] = [
        _load_rtl_section("rtl_core.md"),
        _load_rtl_section(LANG_FILES[lang]),
    ]

    all_sigs  = (ir.get("input_signals",    []) +
                 ir.get("output_signals",   []) +
                 ir.get("internal_signals", []))
    out_names = {s.get("specs", {}).get("signal_name", "") for s in ir.get("output_signals", [])}
    in_names  = {s.get("specs", {}).get("signal_name", "") for s in ir.get("input_signals",  [])}

    if _detect_ir_type(ir) == "fsm":
        sections.append(_load_rtl_section("rtl_fsm.md"))

    # rtl_boundary (C9: waveform/counter reversal at limit) and rtl_cyclic (C7: cyclic
    # counter wrap) only apply to register-level boundary behaviour.
    _has_for_cmds = any(
        any("index_var" in cmd for cmd in sig.get("guarded_commands", []))
        for sig in (ir.get("output_signals", []) + ir.get("internal_signals", []))
    )
    if ir.get("boundary_conditions") and not _has_for_cmds:
        sections.append(_load_rtl_section("rtl_boundary.md"))
        sections.append(_load_rtl_section("rtl_cyclic.md"))

    has_valid_out = any("valid" in n or "done" in n for n in out_names)
    has_ready_in  = any("ready" in n for n in in_names)
    if has_valid_out and has_ready_in:
        sections.append(_load_rtl_section("rtl_handshake.md"))

    clocks = {
        s.get("hardware_type", {}).get("clock_domain", {}).get("clock")
        for s in all_sigs
        if isinstance(s.get("hardware_type"), dict)
        and isinstance(s["hardware_type"].get("clock_domain"), dict)
    } - {None}
    if len(clocks) > 1:
        sections.append(_load_rtl_section("rtl_dualclock.md"))

    sequential_internal_count = sum(
        1 for s in ir.get("internal_signals", [])
        if (s.get("hardware_type") or {}).get("logic_style") == "sequential"
    )
    if has_valid_out and sequential_internal_count >= 2:
        sections.append(_load_rtl_section("rtl_pipeline.md"))

    all_gcas = " ".join(
        f"{cmd.get('condition', '')} {cmd.get('action', '')}"
        for s in (ir.get("output_signals", []) + ir.get("internal_signals", []))
        for cmd in s.get("guarded_commands", [])
    )
    if re.search(r'\+[^;]*>>\s*\d+|>>\s*\d+[^;]*\+', all_gcas):
        sections.append(_load_rtl_section("rtl_carry.md"))

    comb_internal_gcas = " ".join(
        f"{cmd.get('condition', '')} {cmd.get('action', '')}"
        for s in ir.get("internal_signals", [])
        if (s.get("hardware_type") or {}).get("logic_style") == "combinational"
        for cmd in s.get("guarded_commands", [])
    )
    if "<<" in comb_internal_gcas:
        sections.append(_load_rtl_section("rtl_divider_comb.md"))

    seq_internal_gcas = " ".join(
        f"{cmd.get('condition', '')} {cmd.get('action', '')}"
        for s in ir.get("internal_signals", [])
        if (s.get("hardware_type") or {}).get("logic_style") == "sequential"
        for cmd in s.get("guarded_commands", [])
    )
    if re.search(r"carry[_a-z0-9]*,\s*1'b0\s*\}", seq_internal_gcas):
        sections.append(_load_rtl_section("rtl_divider_seq.md"))

    # IEEE 754 floating-point: internal signals include mantissa/guard/round/sticky
    all_sig_names = {s.get("specs", {}).get("signal_name", "") for s in all_sigs}
    if any("mantissa" in n or "guard_bit" in n or "round_bit" in n
           for n in all_sig_names):
        sections.append(_load_rtl_section("rtl_float.md"))

    # Frequency divider: has a falling-edge clock domain (negedge-triggered signal)
    has_falling_edge = any(
        isinstance(s.get("hardware_type"), dict) and
        isinstance(s["hardware_type"].get("clock_domain"), dict) and
        s["hardware_type"]["clock_domain"].get("edge") == "falling"
        for s in all_sigs
    )
    if has_falling_edge:
        sections.append(_load_rtl_section("rtl_freq_div.md"))

    # Barrel shifter: combinational 'ctrl' input + 'stage' internal signals
    internal_names = {s.get("specs", {}).get("signal_name", "")
                      for s in ir.get("internal_signals", [])}
    if (any("ctrl" in n for n in in_names) and
            any("stage" in n for n in internal_names)):
        sections.append(_load_rtl_section("rtl_shift.md"))

    # Stack / LIFO: input with 'push' or 'pop'
    if any("push" in n or "pop" in n for n in in_names):
        sections.append(_load_rtl_section("rtl_stack.md"))

    # Async FIFO: dual-clock design with full/empty outputs
    if len(clocks) > 1 and any("full" in n or "empty" in n for n in out_names):
        sections.append(_load_rtl_section("rtl_fifo.md"))

    # Level-sensitive latch design
    has_latch = any(
        (s.get("hardware_type") or {}).get("logic_style") == "latch"
        for s in (ir.get("output_signals", []) + ir.get("internal_signals", []))
    )
    if has_latch:
        sections.append(_load_rtl_section("rtl_latch.md"))

    # Pure combinational design: load mux/case/casez rules
    if _detect_ir_type(ir) == "combinational":
        sections.append(_load_rtl_section("rtl_comb.md"))

    # Edge detection: any internal signal named prev_* indicates delay-register pattern
    if any(n.startswith("prev_") or n.endswith("_prev") for n in internal_names):
        sections.append(_load_rtl_section("rtl_edge_detect.md"))

    # Per-index vector operations: any signal with a parametric for-loop command
    # (index_var present) needs generate/for-loop rules
    has_for_commands = any(
        any("index_var" in cmd for cmd in sig.get("guarded_commands", []))
        for sig in (ir.get("output_signals", []) + ir.get("internal_signals", []))
    )
    if has_for_commands:
        sections.append(_load_rtl_section("rtl_for_loop.md"))

    return "\n\n".join(sections)


# --- Few-shot selector ---

def _select_fewshots(ir_type: str) -> list[str]:
    if ir_type in ("fsm", "sequential"):
        return [
            _load_prompt("rtl_fewshot_sequential.md"),
            _load_prompt("rtl_fewshot_combinational.md"),
        ]
    return [_load_prompt("rtl_fewshot_combinational.md")]


# --- Verilog extraction ---

def _extract_verilog(text: str) -> str:
    fence = re.search(r"```(?:verilog|systemverilog|sv)?\s*([\s\S]*?)```", text)
    if fence:
        return fence.group(1).strip()
    m = re.search(r"(`timescale|module\s+\w)", text)
    return text[m.start():].strip() if m else text.strip()


def _hoist_integer_decls(verilog: str) -> str:
    """Move 'integer X;' declarations to module level."""
    int_decl_re = re.compile(r'^[ \t]*(integer\s+\w+\s*;)[ \t]*$', re.MULTILINE)
    decls_seen: list[str] = []
    seen_set: set[str] = set()
    for m in int_decl_re.finditer(verilog):
        d = m.group(1)
        if d not in seen_set:
            decls_seen.append(d)
            seen_set.add(d)
    if not decls_seen:
        return verilog
    # Strip all occurrences from the body
    cleaned = int_decl_re.sub('', verilog)
    # Insert right after the module port-list closing ");"
    port_end = re.search(r'\);\s*\n', cleaned)
    if not port_end:
        return cleaned  # can't find anchor; return cleaned-only version
    pos = port_end.end()
    return cleaned[:pos] + '\n'.join(decls_seen) + '\n' + cleaned[pos:]


# --- iverilog compile check ---

def _compile_check(verilog_str: str, lang: str = "verilog") -> str | None:
    """Compile the generated RTL standalone (DUT only). Returns None if compilation
    succeeded, or an error string if it failed.
    """
    with tempfile.TemporaryDirectory() as tmp:
        v_file = Path(tmp) / ("design.sv" if lang == "sv" else "design.v")
        v_file.write_text(verilog_str, encoding="utf-8")
        cmd = [IVERILOG, GATE_FLAGS[lang], "-o", str(Path(tmp) / "sim"), str(v_file)]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if result.returncode == 0:
            return None
        return (result.stderr or result.stdout)[-1200:].strip()


# --- Port-name validator ---

def _check_port_names(verilog: str, ir: dict) -> str | None:
    """Return an error string if the generated Verilog declares ports not in the IR, else
    None.
    """
    ir_ports: set[str] = set()
    for sig in ir.get("input_signals", []) + ir.get("output_signals", []):
        name = sig.get("specs", {}).get("signal_name", "")
        if name:
            ir_ports.add(name)
    if not ir_ports:
        return None

    # Scan port declarations (input/output/inout lines) before endmodule
    endmod = verilog.find("endmodule")
    search_text = verilog[:endmod] if endmod >= 0 else verilog
    declared: set[str] = set(re.findall(
        r'\b(?:input|output|inout)\b\s+(?:(?:wire|reg|logic)\s+)?(?:signed\s+)?(?:\[[^\]]*\]\s+)?(\w+)',
        search_text,
    ))

    extra = declared - ir_ports
    if extra:
        return (
            f"Port name mismatch: generated module declares {sorted(extra)} "
            f"which are absent from the IR. "
            f"IR-declared ports are: {sorted(ir_ports)}. "
            f"Use ONLY the port names declared in the IR — copy them verbatim."
        )

    # Width consistency: an IR-declared integer width must survive into the RTL
    # declaration.
    width_errors: list[str] = []
    for sig in ir.get("input_signals", []) + ir.get("output_signals", []):
        specs = sig.get("specs", {})
        name  = specs.get("signal_name", "")
        want  = specs.get("width", 1)
        if not name or not isinstance(want, int):
            continue  # parameterized widths are not checkable here
        m = re.search(
            rf'\b(?:input|output|inout)\b\s*(?:(?:wire|reg|logic)\s+)?(?:signed\s+)?'
            rf'(?:\[\s*(\d+)\s*:\s*(\d+)\s*\]\s*)?{re.escape(name)}\b',
            search_text,
        )
        if not m:
            continue  # shared comma-list declaration — skip, don't guess
        got = abs(int(m.group(1)) - int(m.group(2))) + 1 if m.group(1) else 1
        if got != want:
            width_errors.append(
                f"port '{name}' is declared {got}-bit but the IR requires "
                f"{want}-bit ([{want - 1}:0])"
            )
    if width_errors:
        return (
            "Port width mismatch: " + "; ".join(width_errors) + ". "
            "The IR specs.width field is authoritative — declare every port "
            "with exactly that width."
        )
    return None


_MODULE_DECL_RE = re.compile(r"(?m)^\s*module\s+(\w+)")


def _check_module_name(verilog: str, ir: dict) -> str | None:
    """Return an error string if the IR's module_name is never declared, else None."""
    want = ir.get("module_name", "")
    if not want:
        return None

    declared = _MODULE_DECL_RE.findall(verilog)
    if want in declared:
        return None

    return (
        f'Module name mismatch: the IR declares module_name "{want}" but the '
        f"generated Verilog declares {declared or 'no module at all'}. "
        f'Rename the top module to "{want}" exactly — it is the name the '
        f"design is instantiated by. Keep every port name and all logic as is."
    )


_TRISTATE_RE = re.compile(r"'\s*[bBhHdD]?[0-9a-fA-FxX_]*[zZ]\b|\btri[01]?\b")


def _check_tristate(verilog: str, ir: dict) -> str | None:
    """Industry rule R7: no internal tri-state logic ('z drivers, tri nets)."""
    import json as _json
    ir_text = _json.dumps(ir)
    if "'bz" in ir_text or "'z" in ir_text or "high-impedance" in ir_text.lower():
        return None
    m = _TRISTATE_RE.search(verilog)
    if m:
        return (
            f"Tri-state construct {m.group(0)!r} found. Internal tri-state "
            f"logic is forbidden (untestable, power-hungry): replace 'z "
            f"assignments with an explicit enable-gated value or a mux. "
            f"(The IR does not call for high-impedance behavior.)"
        )
    return None


# --- Core generation ---

def generate_rtl(
    ir_path: str | Path,
    out_path: str | Path | None = None,
    sim_feedback: str = "",
    port_order: list[str] | None = None,
    lang: str = "verilog",
    previous_rtl: str = "",
) -> tuple[str, dict]:
    """Generate synthesizable RTL from an IR JSON file."""
    import json

    if lang not in LANG_FILES:
        raise ValueError(f"unknown lang {lang!r} — expected one of {sorted(LANG_FILES)}")

    ir_path = Path(ir_path)
    ir      = json.loads(ir_path.read_text(encoding="utf-8"))

    module_name = ir.get("module_name", ir_path.stem)
    ir_type     = _detect_ir_type(ir)
    ir_text     = json.dumps(ir, indent=2)

    system_prompt = _select_rtl_rules(ir, lang)
    fewshots      = _select_fewshots(ir_type)
    lang_label    = LANG_LABEL[lang]

    # Build explicit port name list from the IR for injection into the task prompt.
    _ir_port_names: list[str] = [
        s.get("specs", {}).get("signal_name", "")
        for s in ir.get("input_signals", []) + ir.get("output_signals", [])
    ]
    _ir_port_names = [p for p in _ir_port_names if p]

    # Declaration order.
    _order_override: list[str] | None = None
    if port_order and set(port_order) == set(_ir_port_names):
        _order_override = list(port_order)

    def _build_user_content(feedback: str = "") -> list[dict]:
        content: list[dict] = [
            {"type": "text", "text": system_prompt,
             "cache_control": {"type": "ephemeral"}},
        ]
        for fs in fewshots:
            content.append({"type": "text", "text": fs,
                             "cache_control": {"type": "ephemeral"}})

        task_text = (
            f"Generate the {lang_label} module for this IR (type: {ir_type}).\n"
        )
        if _ir_port_names:
            _decl_order = _order_override or _ir_port_names
            task_text += (
                f"REQUIRED — module name: \"{module_name}\". "
                f"Port names must be exactly (in order): {', '.join(_decl_order)}.\n"
            )
            if _order_override:
                task_text += (
                    "CRITICAL — the evaluation environment connects ports BY "
                    "POSITION and requires this EXACT declaration order, which "
                    "OVERRIDES the usual inputs-first convention. Declare the "
                    "module's ports in precisely the order listed above.\n"
                )
        if sim_feedback:
            task_text += (
                f"\n## Issues found in previous RTL — this Verilog must fix ALL of the following:\n"
                f"{sim_feedback}\n"
            )
        if previous_rtl:
            task_text += (
                f"\n## Previous RTL — the design that produced the issues above\n"
                f"Revise this design. Keep every part that the issues do not implicate, "
                f"change the logic the failing samples point at, and keep it consistent "
                f"with the IR below. Return the complete corrected module.\n"
                f"{previous_rtl}\n"
            )
        if feedback:
            task_text += f"\n## Previous attempt compile error — fix all issues:\n{feedback}\n"
        task_text += f"\nReturn ONLY the {lang_label} — no markdown, no prose.\n\n"
        task_text += ir_text

        content.append({"type": "text", "text": task_text})
        return content

    verilog       = ""
    total_usage   = empty_usage()
    messages: list[dict] = [{"role": "user", "content": _build_user_content()}]

    for attempt in range(1, MAX_COMPILE_RETRIES + 2):
        raw_text, usage = call_llm(messages, MODEL, MAX_TOKENS, TEMPERATURE)
        total_usage = add_usage(total_usage, usage)
        verilog     = _extract_verilog(raw_text)
        if lang == "verilog":
            # Verilog-2001 requires block-level declarations before statements; the sv
            # backend bans module-level integers instead (lint below).
            verilog = _hoist_integer_decls(verilog)

        err = (_check_module_name(verilog, ir) or _check_port_names(verilog, ir)
               or _check_tristate(verilog, ir) or _compile_check(verilog, lang)
               or (_sv_lint(verilog) if lang == "sv" else None))
        if err is None:
            if attempt > 1:
                print(f"    RTL compile OK on attempt {attempt}.")
            break

        if attempt > MAX_COMPILE_RETRIES:
            print(f"    RTL compile still failing after {attempt} attempts — saving anyway.")
            break

        print(f"    RTL compile/port error (attempt {attempt}) — retrying …")
        messages.append({"role": "assistant", "content": raw_text})
        messages.append({
            "role": "user",
            "content": (
                f"Your {lang_label} has errors. Fix ALL of them and return the "
                f"complete corrected {lang_label}.\n\n"
                f"Errors:\n{err}\n\n"
                f"Return ONLY corrected {lang_label} — no markdown, no prose."
            ),
        })

    if out_path is None:
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        out_path = OUTPUT_DIR / f"{module_name}{'.sv' if lang == 'sv' else '.v'}"

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(verilog, encoding="utf-8")

    total_usage["cost_usd"] = compute_cost(total_usage, MODEL)
    return verilog, total_usage
