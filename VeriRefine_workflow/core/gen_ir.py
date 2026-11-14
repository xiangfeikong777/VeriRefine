"""gen_ir.py — IR generator with selective rule injection and richer sub-type detection.
"""

from __future__ import annotations

import json
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
load_dotenv(Path(__file__).parent.parent.parent / ".env")

import jsonschema
from llm_client import call_llm, empty_usage, add_usage, compute_cost

_HERE     = Path(__file__).parent
_PIPELINE = _HERE.parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_PIPELINE))

from .audit import audit                          # noqa: E402
from .spec_facts import extract_table_facts, try_override_minform_gcas  # noqa: E402

import config as _cfg
MODEL             = _cfg.MODEL
MAX_TOKENS        = _cfg.MAX_TOKENS
TEMPERATURE       = _cfg.TEMPERATURE
MAX_RETRIES       = _cfg.MAX_IR_RETRIES

SCHEMA_PATH   = _PIPELINE / "schemas"  / "ir_schema.json"
PROMPTS_V1    = _PIPELINE / "prompts" / "fewshots"
PROMPTS_V2    = _PIPELINE / "prompts" / "ir"
OUTPUT_DIR    = _PIPELINE / "results"  / "ir"

# --- Prompt loaders ---

def _near_miss_typo(a: str, b: str) -> bool:
    """True when a and b differ by at most 2 single-character edits (Levenshtein distance
    <= 2) — used to distinguish a benchmark spec typo from a genuinely different module
    name.
    """
    if abs(len(a) - len(b)) > 1:
        return False
    if a == b:
        return False
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1,
                        prev[j - 1] + (ca != cb))
        prev = cur
    return prev[len(b)] <= 2


def _load_prompt(filename: str) -> str:
    """Load a prompt file from VeriRefine_workflow/prompts/fewshots/ (few-shots)."""
    path = PROMPTS_V1 / filename
    if not path.exists():
        raise FileNotFoundError(f"Prompt file not found: {path}")
    return path.read_text(encoding="utf-8")


def _load_section(filename: str) -> str:
    """Load a spec section file from VeriRefine_workflow/prompts/ir/."""
    path = PROMPTS_V2 / filename
    if not path.exists():
        raise FileNotFoundError(f"Section file not found: {path}")
    return path.read_text(encoding="utf-8")


# --- Sub-type detection  (10 domain-specific types, multiple can be active) ---

# Each entry: (subtype_key, set_of_trigger_keywords)
_SUBTYPE_RULES: list[tuple[str, frozenset[str]]] = [
    ("fsm", frozenset({
        "state machine", "fsm", "finite state", "mealy", "moore",
        "sequence detect", "sequence detector", "traffic",
        "idle state", "state transition", "register state",
    })),
    ("boundary", frozenset({
        "counter", "accumulate", "waveform", "overflow",
        "saturate", "din_valid", "dout_valid", "serial input",
        "serial output", "bit-by-bit", "loop continuously",
        "bcd", "binary-coded decimal", "binary coded decimal",
    })),
    ("stack", frozenset({"stack", "lifo", "push", "pop", "last-in first-out"})),
    ("divider_seq", frozenset({
        "quotient", "remainder", "non-restoring", "serial divid",
    })),
    ("divider_comb", frozenset({
        "combinational divid", "compare higher bits",
        "extract the higher bits", "higher bits of the dividend",
    })),
    ("float", frozenset({
        "ieee 754", "floating-point", "floating point",
        "mantissa", "exponent", "significand",
    })),
    ("freq_div", frozenset({
        "freq_div", "clk_div", "frequency divid", "num_div",
        "clock divid", "duty cycle", "clk_div_p", "half-period",
    })),
    ("pipeline", frozenset({
        "pipeline", "pipelined", "multi_pipe", "partial product",
        "pipelined adder", "pipelined multiplier",
    })),
    ("fifo", frozenset({
        "fifo", "first-in first-out", "write clock", "read clock",
        "wclk", "rclk", "async fifo", "asynchronous fifo",
    })),
    ("shift", frozenset({
        "barrel shift", "logical shift", "rotate", "right shift",
        "cyclic rotation", "barrel_shift", "lfsr", "linear feedback shift",
        "shift register",
    })),
    ("register", frozenset({
        "flip-flop", "d flip-flop", "dff", "d flip",
        "synchronous reset", "asynchronous reset",
        "active-low reset", "active-high reset",
        "register with reset", "register with enable",
        "negedge rst", "areset",
    })),
    ("edge_detect", frozenset({
        "edge detect", "edge capture", "rising edge detect",
        "falling edge detect", "transition detect",
        "one-cycle pulse", "pulse detect",
        "previous value", "previous cycle", "edgecapture",
        "signal changes", "detect any edge", "changes from one clock",
        "0 to 1 transition", "1 to 0 transition",
    })),
    ("bit_op", frozenset({
        "reverse bit", "bit ordering", "bit order", "reverse the bit",
        "each bit", "per bit", "for each bit", "every bit",
        "cellular automata", "rule 90", "rule 110", "rule 30",
        "neighbour bit", "adjacent bit", "adjacent cell",
        "bit permut", "bit rotation", "rotate bit",
        "sliding window", "element-wise", "elementwise",
        "each element", "every element",
    })),
    ("comb", frozenset({
        "truth table", "karnaugh", "k-map",
        "don't care", "sum of products", "product of sums",
        "boolean function", "logic function",
        "combinational circuit", "combinational logic",
        "select line", "select input",
    })),
    ("fsm_datapath", frozenset({
        "remain in", "remain in state", "each state lasts",
        "countdown", "count down", "timer expires",
        "state duration", "cycles before", "timed state",
    })),
]

# When a sub-type is detected, automatically add these companion sub-types.
_SUBTYPE_IMPLIES: dict[str, list[str]] = {
    "float":        ["boundary"],
    "divider_seq":  ["boundary"],
    "stack":        ["boundary"],
    "fifo":         ["boundary"],
    "pipeline":     ["boundary"],
    "fsm_datapath": ["fsm", "boundary"],
}

# Sub-type key -> section file in prompts/ir/.
_SECTION_FILES: dict[str, str] = {
    "fsm":          "spec_fsm.md",
    "boundary":     "spec_boundary.md",
    "stack":        "spec_stack.md",
    "divider_seq":  "spec_divider_seq.md",
    "divider_comb": "spec_divider_comb.md",
    "float":        "spec_float.md",
    "freq_div":     "spec_freq_div.md",
    "pipeline":     "spec_pipeline.md",
    "fifo":         "spec_fifo.md",
    "shift":        "spec_shift.md",
    "register":     "spec_register.md",
    "edge_detect":  "spec_edge_detect.md",
    "bit_op":       "spec_bit_op.md",
    "comb":         "spec_comb.md",
    "fsm_datapath": "spec_fsm_datapath.md",
    "clkgen":       "spec_clkgen.md",
}


def _normalize_kmap_var_indices(spec_text: str) -> str:
    """Rewrite 1-indexed K-map variable headers to 0-indexed before passing to the IR
    model.
    """
    consecutive = re.compile(r'(?:x\[\d+\]){2,}')
    matches = consecutive.findall(spec_text)
    if not matches:
        return spec_text

    all_indices = [int(n) for m in matches for n in re.findall(r'\[(\d+)\]', m)]
    min_idx = min(all_indices) if all_indices else 0
    if min_idx == 0:
        return spec_text  # already 0-indexed, no change needed

    def _shift(m: re.Match) -> str:
        return re.sub(
            r'\[(\d+)\]',
            lambda n: f'[{int(n.group(1)) - min_idx}]',
            m.group()
        )

    return consecutive.sub(_shift, spec_text)


def _try_override_kmap_gcas(spec_text: str, ir: dict) -> dict:
    """Detect a Karnaugh map in spec_text (already 0-indexed) and replace GCA commands for
    the mapped output signal with deterministically-correct conditions derived from
    parsing the K-map table.
    """
    try:
        return _try_override_kmap_gcas_inner(spec_text, ir)
    except Exception:
        return ir  # parse failure is always safe to ignore


def _try_override_kmap_gcas_inner(spec_text: str, ir: dict) -> dict:
    lines = spec_text.splitlines()

    # Find the K-map header line: "x[M]x[N] 00 01 11 10" The PREVIOUS line contains the
    # column variable names: "x[P]x[Q]"
    header_line_idx = None
    row_vars: list[int] = []
    col_vars: list[int] = []
    col_gray_labels: list[str] = []

    hdr_re = re.compile(
        r'^\s*((?:x\[\d+\])+)\s+((?:[01]{1,3}(?:\s+|$))+)\s*$'
    )
    consec_xn_re = re.compile(r'((?:x\[\d+\])+)')

    for i, line in enumerate(lines):
        m = hdr_re.match(line)
        if not m:
            continue
        row_var_str = m.group(1)
        gray_vals = m.group(2).split()
        n_bits = len(gray_vals[0]) if gray_vals else 0
        # Validate: all values are same-length binary strings
        if not gray_vals or not all(len(v) == n_bits and set(v) <= {'0', '1'} for v in gray_vals):
            continue
        # Must match 2^k values for k = n_bits (standard K-map column count)
        if len(gray_vals) != 2 ** n_bits:
            continue
        # Look for column vars in the previous non-empty line
        if i == 0:
            continue
        prev_line = lines[i - 1]
        cm = consec_xn_re.search(prev_line)
        if not cm:
            continue
        col_var_str = cm.group(1)

        row_vars = [int(x) for x in re.findall(r'x\[(\d+)\]', row_var_str)]
        col_vars = [int(x) for x in re.findall(r'x\[(\d+)\]', col_var_str)]
        col_gray_labels = gray_vals
        header_line_idx = i
        break

    if header_line_idx is None:
        return ir

    # Validate lengths match
    n_row_vars = len(row_vars)
    n_col_vars = len(col_vars)
    if n_row_vars == 0 or n_col_vars == 0:
        return ir
    expected_row_count = 2 ** n_row_vars
    expected_col_count = 2 ** n_col_vars
    if len(col_gray_labels) != expected_col_count:
        return ir

    # Parse K-map data rows: " BITS | v | v | v | v |"
    data_rows: list[tuple[str, list[str]]] = []
    row_re = re.compile(r'^\s*([01]+)\s*\|(.+)')

    for line in lines[header_line_idx + 1:]:
        stripped = line.strip()
        if not stripped:
            break
        m = row_re.match(line)
        if not m:
            break
        row_label = m.group(1)
        if len(row_label) != n_row_vars:
            break
        cells = [c.strip().lower() for c in m.group(2).split('|') if c.strip()]
        if len(cells) < expected_col_count:
            break
        data_rows.append((row_label, cells[:expected_col_count]))

    if len(data_rows) != expected_row_count:
        return ir

    # Find the single combinational output signal to override
    output_signals = ir.get("output_signals", [])
    target_sig = None
    for sig in output_signals:
        hw = sig.get("hardware_type", {})
        if hw.get("logic_style") == "combinational" and "guarded_commands" in sig:
            if target_sig is not None:
                return ir  # multiple candidates — don't guess
            target_sig = sig
    if target_sig is None:
        if len(output_signals) == 1 and "guarded_commands" in output_signals[0]:
            target_sig = output_signals[0]
        else:
            return ir

    sig_name = target_sig.get("specs", {}).get("signal_name", "f")

    def bits_to_cond(var_indices: list[int], bits: str) -> str:
        parts = []
        for var_idx, bit in zip(var_indices, bits):
            parts.append(f'x[{var_idx}]' if bit == '1' else f'!x[{var_idx}]')
        return ' && '.join(parts)

    # Find a verbatim don't-care sentence in spec for the default citation.
    dc_m = re.search(r"d is don.t.care[^.]*\.", spec_text, re.IGNORECASE)
    default_citation = dc_m.group(0) if dc_m else "d or 0"

    gcas: list[dict] = []
    for row_label, cells in data_rows:
        row_cond = bits_to_cond(row_vars, row_label)
        for col_idx, cell_val in enumerate(cells):
            if cell_val == '1':
                col_label = col_gray_labels[col_idx]
                col_cond = bits_to_cond(col_vars, col_label)
                guard = f'{row_cond} && {col_cond}'
                gcas.append({
                    "condition": guard,
                    "action": f"{sig_name} = 1",
                    "spec_citation": f"K-map row={row_label} col={col_label} → {sig_name}=1",
                })

    gcas.append({
        "condition": "default",
        "action": f"{sig_name} = 0",
        "spec_citation": default_citation,
    })

    target_sig["guarded_commands"] = gcas
    print(f"  [kmap_override] Replaced GCA with {len(gcas) - 1} f=1 term(s) from K-map parse.")
    return ir


_PORT_SECTION_RE = re.compile(
    r"^[ \t]*(input|output)s?(?:\s+ports?)?\s*[:\uff1a]", re.IGNORECASE | re.MULTILINE
)
_CLOCK_SIGNAL_RE = re.compile(r"\bclk\w*|\w*clock\w*", re.IGNORECASE)
_PERIODIC_DELAY_RE = re.compile(
    r"toggl\w+\s+(?:its\s+output\s+)?(?:state\s+)?every|every\s+half|"
    r"half\s+of\s+the\s+(?:specified\s+)?period|initial\s+block",
    re.IGNORECASE,
)


def _is_clock_source(spec_text: str) -> bool:
    """True when the module GENERATES its clock instead of consuming one."""
    sections: dict[str, str] = {}
    matches = list(_PORT_SECTION_RE.finditer(spec_text))
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(spec_text)
        direction = match.group(1).lower()
        sections[direction] = sections.get(direction, "") + spec_text[match.end():end]
    if not sections.get("output"):
        return False
    if _CLOCK_SIGNAL_RE.search(sections.get("input", "")):
        return False
    return bool(_CLOCK_SIGNAL_RE.search(sections["output"])
                and _PERIODIC_DELAY_RE.search(spec_text))


def _detect_subtypes(spec_text: str) -> list[str]:
    """Detect all applicable design sub-types. Returns a deduplicated ordered list;
    multiple sub-types can be active.
    """
    lower = spec_text.lower()
    detected: list[str] = []
    for subtype, keywords in _SUBTYPE_RULES:
        if any(kw in lower for kw in keywords):
            detected.append(subtype)
    # Structural, not keyword-driven: see _is_clock_source.
    if _is_clock_source(spec_text):
        detected.append("clkgen")

    companion_set: set[str] = set(detected)
    for subtype in detected:
        for companion in _SUBTYPE_IMPLIES.get(subtype, []):
            companion_set.add(companion)

    seen: set[str] = set()
    result: list[str] = []
    for s in detected + sorted(companion_set - set(detected)):
        if s not in seen:
            seen.add(s)
            result.append(s)
    return result


def _assemble_format_spec(subtypes: list[str]) -> tuple[str, str]:
    """Build the two-part format spec for prompt caching: part1 — spec_base.txt (always
    loaded, stable across all designs) part2 — concatenated sub-type rule sections
    (varies per design type)
    """
    base = _load_section("spec_base.md")

    section_parts: list[str] = []
    for subtype in subtypes:
        filename = _SECTION_FILES.get(subtype)
        if not filename:
            continue
        try:
            section_parts.append(_load_section(filename))
        except FileNotFoundError:
            pass

    subtype_text = "\n\n".join(section_parts)
    return base, subtype_text


# --- Primary design type detection ---

_FSM_KEYWORDS = {
    "state machine", "fsm", "finite state", "transition",
    "idle", "mealy", "moore", "sequence detect",
    "light state", "traffic",
}
_DUAL_CLOCK_KEYWORDS = {
    "wclk", "rclk", "clk_a", "clk_b",
    "write clock", "read clock",
    "clock domain crossing", "cdc",
    "asynchronous fifo", "async fifo",
}
_SEQ_KEYWORDS = {
    "posedge", "negedge", "flip-flop",
    "synchronous", "asynchronous", "sequential",
    "clk:", "clock:", "clk,", "input clk", "input clock",
    "accumulate", "pipeline", "counter",
    "rising edge", "falling edge",
    "always @(posedge", "always@(posedge",
}


def _detect_design_type(spec_text: str) -> str:
    lower = spec_text.lower()
    if any(kw in lower for kw in _FSM_KEYWORDS):
        return "fsm"
    if any(kw in lower for kw in _DUAL_CLOCK_KEYWORDS):
        return "dual_clock"
    if any(kw in lower for kw in _SEQ_KEYWORDS):
        return "sequential"
    return "combinational"


# --- Few-shot selector ---

def _select_fewshots(design_type: str) -> list[str]:
    if design_type == "fsm":
        return [
            _load_prompt("ir_fewshot_fsm.md"),
            _load_prompt("ir_fewshot_sequential.md"),
        ]
    elif design_type in ("dual_clock", "sequential"):
        return [
            _load_prompt("ir_fewshot_sequential.md"),
            _load_prompt("ir_fewshot_combinational.md"),
        ]
    else:
        return [_load_prompt("ir_fewshot_combinational.md")]


# --- Helpers ---

def _load_schema() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def _extract_json(text: str) -> str:
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fence:
        return fence.group(1)
    start = text.find("{")
    if start == -1:
        raise ValueError("No JSON object found in LLM response.")
    depth = 0
    for i, ch in enumerate(text[start:], start):
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start : i + 1]
    raise ValueError("Unmatched braces — cannot extract JSON.")


_GCA_TRUNCATION_MARKERS = ("...", "…", "etc.", "[truncated]", "<...>")


def _check_gca_completeness(ir: dict) -> list[str]:
    """Return errors for any guarded command that appears truncated, empty, or malformed.
    """
    errors = []
    for section in ("output_signals", "internal_signals"):
        section_list = ir.get(section, [])
        if not isinstance(section_list, list):
            errors.append(
                f"  [gca_bad_shape] IR field '{section}' is a "
                f"{type(section_list).__name__}, expected a list of signal objects"
            )
            continue
        for i, sig in enumerate(section_list):
            if not isinstance(sig, dict):
                errors.append(
                    f"  [gca_bad_shape] {section}[{i}] is a {type(sig).__name__}, "
                    f"expected a signal object (dict)"
                )
                continue
            specs = sig.get("specs", {})
            name = (
                specs.get("signal_name", "<unknown>")
                if isinstance(specs, dict) else "<unknown>"
            )
            commands = sig.get("guarded_commands", [])
            if not isinstance(commands, list):
                errors.append(
                    f"  [gca_bad_shape] Signal '{name}' guarded_commands is a "
                    f"{type(commands).__name__}, expected a list of guarded-command "
                    f"objects (each with 'condition'/'action' strings)"
                )
                continue
            for idx, cmd in enumerate(commands):
                if not isinstance(cmd, dict):
                    errors.append(
                        f"  [gca_bad_shape] Signal '{name}' command {idx} is a "
                        f"{type(cmd).__name__}, expected an object with "
                        f"'condition'/'action' strings"
                    )
                    continue
                for field_name in ("condition", "action"):
                    expr = cmd.get(field_name, "")
                    if any(m in expr for m in _GCA_TRUNCATION_MARKERS):
                        errors.append(
                            f"  [gca_truncated] Signal '{name}' command {idx}: "
                            f"{field_name} appears truncated: {expr[:80]!r}"
                        )
            if not commands:
                errors.append(
                    f"  [gca_empty] Signal '{name}': guarded_commands has no entries"
                )
    return errors


def _auto_repair_ir(ir: dict, correct_module_name: str | None = None) -> dict:
    """Silently fix structurally obvious IR errors before schema validation. All rules are
    derived from schema invariants — none are design-specific.
    """
    # Overwrite module_name if the extracted name from spec/testbench differs
    if correct_module_name and ir.get("module_name") != correct_module_name:
        ir["module_name"] = correct_module_name

    ir.pop("fsm_meta", None)
    ir.pop("state_transition_table", None)

    return ir


def _validate_schema(ir: dict, schema: dict) -> list[str]:
    validator = jsonschema.Draft202012Validator(schema)
    errors    = sorted(validator.iter_errors(ir), key=lambda e: list(e.absolute_path))
    schema_errors = [
        f"  [{' > '.join(str(p) for p in e.absolute_path) or 'root'}] {e.message}"
        for e in errors
    ]
    schema_errors.extend(_check_gca_completeness(ir))
    return schema_errors


from .audit_extra import _AUDIT_EXTRA  # check-name → repair guidance for IR regen prompt

_TRUNCATION_ERRORS = frozenset({
    "Unmatched braces — cannot extract JSON.",
    "No JSON object found in LLM response.",
})


def _is_truncation_error(schema_errors: list[str]) -> bool:
    if not schema_errors:
        return False
    return all(any(te in e for te in _TRUNCATION_ERRORS) for e in schema_errors)


def _format_feedback(
    schema_errors: list[str],
    audit_report: dict | None,
    attempt: int,
) -> str:
    if _is_truncation_error(schema_errors):
        return (
            f"Attempt {attempt} failed: your previous response was incomplete "
            "— the JSON was truncated before the closing brace.\n\n"
            "Produce a SHORTER, MORE COMPACT JSON:\n"
            "- Abbreviate spec_citation strings to ≤ 60 characters (keep the key phrase)\n"
            "- Keep all signal names, widths, and condition/action values intact\n"
            "Return ONLY the corrected JSON — no prose, no markdown fences."
        )

    structural_checks = {
        "fsm_start_marker_double_counts_first_item",
        "stream_payload_updates_in_completion_state",
        "stream_payload_repeats_current_input",
        "fsm_delayed_output_not_moore",
        "fsm_delayed_output_depends_on_input",
        "fsm_delayed_output_registered",
        "fsm_completion_state_missing_resync",
        "fsm_missing_meta",
        "fsm_empty_transition_table",
        "fsm_sequence_compares_old_shift_register",
        "fsm_two_cycle_window_collapsed",
        "fsm_maintained_output_missing_in_window",
    }
    has_structural_fsm_issue = bool(
        audit_report
        and any(
            v.get("check") in structural_checks
            for v in audit_report.get("violations", [])
        )
    )

    if has_structural_fsm_issue:
        parts = [
            f"Attempt {attempt} failed. The previous IR has structural FSM/datapath "
            "errors. You MAY rewrite the affected FSM states, transition table, "
            "internal payload registers, and output guarded commands as needed to "
            "satisfy the errors below. Preserve only the module interface and "
            "unrelated signals. Return the complete corrected JSON.\n"
        ]
    else:
        parts = [
            f"Attempt {attempt} failed. Fix ONLY the issue(s) listed below — "
            "preserve all other signals, commands, and field values exactly. "
            "Return the complete corrected JSON.\n"
        ]
    if schema_errors:
        parts.append("## Schema validation errors")
        parts.extend(schema_errors)

    if audit_report:
        violations = audit_report.get("violations", [])
        warnings   = audit_report.get("warnings",  [])
        if violations:
            parts.append("\n## Audit errors (must fix)")
            for v in violations:
                detail = (
                    v.get("citation") or v.get("missing_signal")
                    or v.get("missing_state") or v.get("dangling_reference")
                    or v.get("offending_guard") or ""
                )
                if v.get("check") == "onehot_next_state_output_mismatch":
                    expected_terms = v.get("expected_terms") or []
                    mismatches = v.get("mismatches") or []
                    if expected_terms:
                        detail = (
                            "expected product terms: "
                            + "; ".join(str(t) for t in expected_terms)
                        )
                    if mismatches:
                        detail += (
                            ("; " if detail else "")
                            + "mismatches: "
                            + "; ".join(str(m) for m in mismatches)
                        )
                extra = _AUDIT_EXTRA.get(v["check"], "")
                parts.append(
                    f"  [{v['check']}] {v['message']}"
                    + (f"  →  \"{detail}\"" if detail else "")
                    + (f"\n    FIX: {extra}" if extra else "")
                )
        if warnings:
            parts.append("\n## Audit warnings (fix if possible)")
            for w in warnings:
                parts.append(f"  [{w['check']}] {w['message']}")

    parts.append("\nReturn ONLY the corrected JSON — no prose, no markdown fences.")
    return "\n".join(parts)


def _summarise_violations(
    schema_errors: list[str],
    audit_report: dict | None,
) -> list[str]:
    out = []
    out.extend(f"[schema] {e.strip()}" for e in schema_errors)
    if audit_report:
        for v in audit_report.get("violations", []):
            out.append(f"[{v['check']}] {v['message']}")
    return out


# --- Core generation ---

def _setup_ir_generation(
    spec_path: Path,
    fix_hints: list[str] | None,
    max_retries: int,
    task_conventions: str = "",
) -> tuple:
    """Load spec, detect subtypes, build the initial prompt messages and metadata."""
    spec_path = Path(spec_path)
    if not spec_path.exists():
        raise FileNotFoundError(f"Spec not found: {spec_path}")

    spec_text    = spec_path.read_text(encoding="utf-8")
    schema       = _load_schema()
    design_type  = _detect_design_type(spec_text)
    subtypes     = _detect_subtypes(spec_text)
    spec_text    = _normalize_kmap_var_indices(spec_text)
    # Deterministic truth-table facts (same parsers the audit uses).
    table_facts  = extract_table_facts(spec_text)
    fewshots     = _select_fewshots(design_type)
    base_spec, subtype_sections = _assemble_format_spec(subtypes)

    sections_loaded = ["spec_base.md"] + [
        _SECTION_FILES[s] for s in subtypes if s in _SECTION_FILES
    ]

    metadata: dict[str, Any] = {
        "design_type":             design_type,
        "subtypes":                subtypes,
        "sections_loaded":         sections_loaded,
        "table_facts_injected":    bool(table_facts),
        "attempts_used":           0,
        "max_attempts":            max_retries + 1,
        "passed":                  False,
        "per_attempt_violations":  [],
        "tokens":                  empty_usage(),
    }

    first_user_content: list[dict] = [
        {
            "type": "text",
            "text": base_spec,
            "cache_control": {"type": "ephemeral"},
        },
    ]

    if subtype_sections:
        first_user_content.append({
            "type": "text",
            "text": subtype_sections,
            "cache_control": {"type": "ephemeral"},
        })

    for fs_text in fewshots:
        first_user_content.append({
            "type": "text",
            "text": fs_text,
            "cache_control": {"type": "ephemeral"},
        })

    _type_hints: dict[str, str] = {
        "dual_clock": (
            "DUAL-CLOCK DESIGN: This design uses two independent clocks.\n"
            "Each signal that is driven by a specific clock must set clock_domain "
            "to {\"clock\": \"<that_clock_name>\", \"edge\": \"rising\"}.\n"
            "Do NOT use a clock_domain array unless a single register is literally "
            "updated by both clocks. Use separate signals for each clock domain.\n\n"
        ),
        "fsm": (
            "FSM DESIGN: Model the state register as an internal sequential signal; "
            "each of its guarded commands is one state transition "
            "(condition: 'state == <FROM> && <input cond>', action: 'state <= <TO>'). "
            "Cover EVERY state for EVERY relevant input value — a state with no "
            "command for some input value silently holds, which is usually wrong.\n"
            "STATE ENCODINGS: declare every state as an entry in 'parameters' with "
            "\"localparam\": true and an EXPLICIT integer encoding value in 'default' "
            "(binary: 0,1,2,...; one-hot: 1,2,4,8,...). Use ALL-CAPS state names "
            "(IDLE, S1, S2 …). The state register's reset_behavior.reset_value is the "
            "reset state's NAME (e.g. \"IDLE\"). Every state name used in any "
            "condition/action must be declared in 'parameters'.\n"
            "FSM OUTPUT SIGNALS: ALWAYS combinational (logic_style: 'combinational', "
            "data_type: 'wire', clock_domain: null, reset_behavior: null, blocking =).\n"
            "Moore FSM (output = f(state) only): guard is the ARRIVED state. "
            "Example: condition 'state == S4', action 'output = 1' — output is high "
            "when IN state S4.\n"
            "Mealy FSM (output = f(state, input)): guard is the TRANSITION CONDITION "
            "into the accepting state. "
            "Example: condition 'state == S4 && IN == 1', action 'output = 1' — "
            "output is high while in the penultimate state S4 AND seeing the "
            "triggering input. Use this form when the spec says 'Mealy FSM', "
            "'output is 1 at the same time as the last input bit', or "
            "'output is 1 when receiving the Nth bit'.\n\n"
        ),
        "combinational": (
            "COMBINATIONAL DESIGN: no state parameters — do not declare any "
            "\"localparam\": true entries in 'parameters'.\n\n"
        ),
        "sequential": (
            "SEQUENTIAL NON-FSM DESIGN: Do not enumerate individual state values "
            "for counters or LFSRs — model them as signals with guarded commands "
            "over their numeric values, not as named FSM states.\n\n"
        ),
    }
    type_hint = _type_hints.get(design_type, "")

    # Inject exact module name — derived from the SPEC ONLY.
    _mod_m = re.search(
        r'\bimplement\s+a\s+module\s+named\s+(\w+)',
        spec_text, re.IGNORECASE,
    )
    # Priority 1b: an early backtick-wrapped name immediately followed by the word
    # "module" — "Implement a ...
    if not _mod_m:
        _mod_m = re.search(r'`(\w+)`\s+module\b', spec_text[:400], re.IGNORECASE)
    # Priority 2: bare Verilog module declaration in spec (only when no explicit
    # instruction was found).
    if not _mod_m:
        _mod_m = re.search(r'\bmodule\s+(\w+)\s*[#(]', spec_text)
    # Priority 3: "Module Name:" labeled section
    if not _mod_m:
        _mod_m = re.search(
            r'Module\s*Name\s*\**\s*:\s*\**\s*[`\'"]{0,3}\s*(\w+)',
            spec_text, re.IGNORECASE,
        )
    # Priority 3b: "Module Name" HEADER form
    if not _mod_m:
        _mod_m = re.search(
            r'Module\s*Name\s*\**\s*\n\s*[`\'"]+\s*(\w+)\s*[`\'"]+',
            spec_text, re.IGNORECASE,
        )
    # Priority 3c: "### Interface: `X`" labeled header
    if not _mod_m:
        _mod_m = re.search(
            r'###?\s*Interface\s*:\s*\**\s*`(\w+)`',
            spec_text, re.IGNORECASE,
        )
    # Priority 4: bare "module named X" phrasing anywhere in the prose (backtick/quote-
    # tolerant)
    if not _mod_m:
        _mod_m = re.search(
            r'\bmodule\s+named\s+[`\'"]{0,3}\s*(\w+)', spec_text, re.IGNORECASE
        )
    # Priority 4b: spec-literal name (P1-P4 above) vs the deliverable- derived
    # convention hint (P5 below)
    if _mod_m and task_conventions:
        _hint_m = re.search(r"must\s+be\s+named\s+exactly\s+'?(\w+)'?",
                            task_conventions, re.IGNORECASE)
        if (_hint_m and _hint_m.group(1) != _mod_m.group(1)
                and _near_miss_typo(_mod_m.group(1), _hint_m.group(1))):
            _mod_m = _hint_m
    # Priority 5: benchmark task convention (uniform across the benchmark).
    if not _mod_m and task_conventions:
        _mod_m = re.search(r"must\s+be\s+named\s+exactly\s+'?(\w+)'?",
                           task_conventions, re.IGNORECASE)
    module_name_hint = (
        f"CRITICAL: 'module_name' in the IR must be exactly \"{_mod_m.group(1)}\" "
        "(use this exact name — do not use generic names like 'top_level_module').\n\n"
        if _mod_m else ""
    )

    hints_block = ""
    if fix_hints:
        hints_block = (
            "\n\n## Issues found in previous IR — correct ALL of the following:\n"
            + "\n".join(f"  - {h}" for h in fix_hints)
            + "\n"
            + "Ensure the regenerated IR fully addresses every issue above."
        )

    table_facts_block = f"{table_facts}\n\n" if table_facts else ""
    conventions_block = (
        f"## Benchmark task conventions (apply to every design)\n{task_conventions}\n\n"
        if task_conventions else ""
    )

    first_user_content.append({
        "type": "text",
        "text": (
            "# Your task\n\n"
            f"{conventions_block}"
            f"{type_hint}"
            f"{module_name_hint}"
            f"{table_facts_block}"
            "Generate the IR for the following spec.\n"
            "Return ONLY the JSON object — no prose, no fences.\n\n"
            f"{spec_text}"
            f"{hints_block}"
        ),
    })

    messages: list[dict] = [{"role": "user", "content": first_user_content}]
    return first_user_content, messages, metadata, _mod_m, spec_text, schema


def _ir_generation_loop(
    messages: list,
    metadata: dict,
    spec_text: str,
    _mod_m,
    schema: dict,
    spec_path: Path,
    max_retries: int,
    fix_hints: list[str] | None = None,
) -> tuple[dict, dict]:
    """Run the LLM retry loop: call → parse → schema-validate → audit → feedback."""
    ir: dict = {}
    # The module name comes from the specification only.
    _correct_name = _mod_m.group(1) if _mod_m else None

    # Retries can oscillate, so keep the attempt with the fewest issues.
    best_ir: dict | None = None
    best_n: int | None = None
    best_attempt: int | None = None
    # The first schema-valid IR produced before any audit feedback reached the model:
    # exactly what IR generation yields with the audit disabled.
    audit_feedback_sent = False

    for attempt in range(1, max_retries + 2):
        metadata["attempts_used"] = attempt
        print(
            f"  [gen_ir] attempt {attempt}/{max_retries + 1}"
            f"  (type={metadata['design_type']}, subtypes={metadata['subtypes']})",
            flush=True,
        )

        raw_text, usage = call_llm(messages, MODEL, MAX_TOKENS, TEMPERATURE)
        metadata["tokens"] = add_usage(metadata["tokens"], usage)

        try:
            json_str = _extract_json(raw_text)
            ir = json.loads(json_str)
            ir = _auto_repair_ir(ir, correct_module_name=_correct_name)
            ir = _try_override_kmap_gcas(spec_text, ir)
            ir = try_override_minform_gcas(spec_text, ir)
        except (ValueError, json.JSONDecodeError) as exc:
            schema_errors = [f"Response could not be parsed as JSON: {exc}"]
            audit_report  = None
            parsed_ok     = False
        else:
            parsed_ok     = True
            schema_errors = _validate_schema(ir, schema)
            audit_report  = None
            if not schema_errors:
                with tempfile.NamedTemporaryFile(
                    mode="w", suffix=".json", delete=False
                ) as tmp:
                    json.dump(ir, tmp, indent=2)
                    tmp_path = tmp.name
                try:
                    audit_report = audit(
                        tmp_path,
                        str(spec_path),
                        expected_module_name=_correct_name,
                    )
                finally:
                    Path(tmp_path).unlink(missing_ok=True)

        if (parsed_ok and not schema_errors and not audit_feedback_sent
                and "pre_audit_ir" not in metadata):
            metadata["pre_audit_ir"] = json.loads(json.dumps(ir))
            metadata["pre_audit_attempt"] = attempt

        passed = (
            not schema_errors
            and audit_report is not None
            and audit_report["passed"]
        )

        if passed:
            print(f"    PASS — cleared on attempt {attempt}.")
            metadata["passed"] = True
            metadata["tokens"]["cost_usd"] = compute_cost(metadata["tokens"], MODEL)
            break

        attempt_violations = _summarise_violations(schema_errors, audit_report)
        metadata["per_attempt_violations"].append(attempt_violations)

        if parsed_ok and (best_n is None or len(attempt_violations) < best_n):
            best_ir, best_n, best_attempt = ir, len(attempt_violations), attempt

        if attempt > max_retries:
            print(f"    All {max_retries + 1} attempts exhausted.")
            if best_ir is not None and best_ir is not ir:
                print(f"    Keeping best attempt {best_attempt} "
                      f"({best_n} issue(s)) instead of the last one.")
                ir = best_ir
            metadata["kept_attempt"] = best_attempt
            metadata["tokens"]["cost_usd"] = compute_cost(metadata["tokens"], MODEL)
            break

        feedback = _format_feedback(schema_errors, audit_report, attempt)
        if audit_report is not None and not audit_report["passed"]:
            audit_feedback_sent = True
        print(f"    {len(attempt_violations)} issue(s) — retrying with feedback …")
        messages.append({"role": "assistant", "content": raw_text})
        messages.append({"role": "user",      "content": feedback})
    return ir, metadata


def generate_ir(
    spec_path: str | Path,
    out_path: str | Path | None = None,
    max_retries: int = MAX_RETRIES,
    dry_run: bool = False,
    fix_hints: list[str] | None = None,
    task_conventions: str = "",
) -> tuple[dict, dict]:
    """Generate and validate an IR for the given spec file."""
    spec_path = Path(spec_path)
    if not spec_path.exists():
        raise FileNotFoundError(f"Spec not found: {spec_path}")

    first_user_content, messages, metadata, _mod_m, spec_text, schema = \
        _setup_ir_generation(spec_path, fix_hints, max_retries, task_conventions)

    if dry_run:
        print(f"=== DRY RUN — design_type: {metadata['design_type']} | subtypes: {metadata['subtypes']} ===")
        print(f"    sections: {metadata['sections_loaded']}")
        for block in first_user_content:
            label = block.get("cache_control", {}).get("type", "dynamic")
            print(f"\n--- [{label}] ---")
            print(block["text"][:300], "..." if len(block["text"]) > 300 else "")
        return {}, metadata

    ir, metadata = _ir_generation_loop(
        messages, metadata, spec_text, _mod_m, schema, spec_path, max_retries,
        fix_hints=fix_hints,
    )

    if ir:
        if out_path is None:
            OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
            out_path = OUTPUT_DIR / f"{ir.get('module_name', spec_path.stem)}.json"
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(ir, indent=2), encoding="utf-8")
        print(f"    IR saved → {out_path}")
        pre = metadata.pop("pre_audit_ir", None)
        if pre is not None:
            pre_path = out_path.with_name(out_path.stem + ".pre_audit.json")
            pre_path.write_text(json.dumps(pre, indent=2), encoding="utf-8")
    metadata.pop("pre_audit_ir", None)

    return ir, metadata
