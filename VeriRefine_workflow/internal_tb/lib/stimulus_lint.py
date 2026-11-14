"""Check and lightly sanitize generated stimulus for Icarus Verilog."""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path


class StimulusLintError(ValueError):
    pass


def _iverilog_syntax_check(text: str) -> str | None:
    """Compile the stimulus standalone with iverilog; return the error text or None."""
    iverilog = shutil.which("iverilog")
    if not iverilog:
        return None
    with tempfile.TemporaryDirectory() as td:
        stim = Path(td) / "stimulus.sv"
        stim.write_text(text, encoding="utf-8")
        try:
            r = subprocess.run(
                [iverilog, "-g2012", "-t", "null", str(stim)],
                capture_output=True, text=True, timeout=30,
            )
        except (subprocess.TimeoutExpired, OSError):
            return None
        if r.returncode != 0:
            return (r.stderr or r.stdout).strip()[-400:]
    return None


_UNSUPPORTED_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"^\s*import\s+", re.MULTILINE), "SystemVerilog import statements"),
    (re.compile(r"\binterface\s+\w+"), "SystemVerilog interfaces"),
    (re.compile(r"\bclass\s+\w+"), "SystemVerilog classes"),
    (re.compile(r"\bpackage\s+\w+"), "SystemVerilog packages"),
    (re.compile(r"\b(?:assert|assume|cover)\s+property\b"), "SVA property assertions"),
    (re.compile(r"\bunique0?\s+case\b"), "unique/priority case"),
    (re.compile(r"\b(?:covergroup|coverpoint)\b"), "functional coverage constructs"),
    (re.compile(r"\bref\s+(?:input|output|inout)\b"), "ref ports"),
    (re.compile(r"\b\$\$"), "display system functions ($$...)"),
]


def _strip_markdown_fences(text: str) -> str:
    """Remove LLM markdown fences even when the closing fence is missing."""
    out = text.strip()
    out = re.sub(r"^```(?:json|systemverilog|verilog|sv)?\s*\n?", "", out, flags=re.I)
    out = re.sub(r"\n?```\s*$", "", out)
    if out.startswith("```"):
        out = re.sub(r"^```\w*\s*", "", out)
    return out


def _to_verilog2001_types(text: str) -> str:
    """Downgrade common SystemVerilog types for older iverilog builds."""
    out = text
    out = re.sub(r"\binput\s+logic\b", "input", out)
    out = re.sub(r"\boutput\s+logic\b", "output reg", out)
    out = re.sub(r"\bstring\b", "reg [255:0]", out)
    out = re.sub(r"\blogic\b", "reg", out)
    out = re.sub(r"(\breg\s+(?:\[[^\]]+\]\s*)?)'0\b", r"\g<1>0", out)
    return out


def _count_begin_end(text: str) -> tuple[int, int]:
    """Count Verilog begin/end keywords (endmodule is not a closing end)."""
    # "// end of reset" or $display("...
    text = re.sub(r'/\*.*?\*/|//[^\n]*|"(?:\\.|[^"\\])*"', " ", text, flags=re.S)
    begins = len(re.findall(r"\bbegin\b", text, re.IGNORECASE))
    ends = len(re.findall(r"\bend\b(?!\s*module\b)", text, re.IGNORECASE))
    return begins, ends


def detect_truncation(text: str) -> list[str]:
    """Heuristics for LLM output cut off before the module was finished."""
    issues: list[str] = []
    stripped = text.strip()
    if not stripped:
        issues.append("Empty stimulus body.")
        return issues

    begins, ends = _count_begin_end(stripped)
    if begins != ends:
        issues.append(
            f"Unbalanced begin/end ({begins} begin vs {ends} end) — "
            "every begin needs a matching end; the output may also be truncated."
        )

    last_line = stripped.splitlines()[-1].strip()
    if re.search(r"(\(|\{|=|&&|\|\||,\s*)$", last_line):
        issues.append(
            f"Incomplete last line (truncated mid-statement): {last_line[:80]!r}"
        )
    elif last_line.startswith("//") and "(" in last_line and ")" not in last_line:
        issues.append(f"Truncated comment on last line: {last_line[:80]!r}")

    return issues


def _ensure_endmodule(text: str, *, module_name: str = "itb_stimulus") -> str:
    """Append endmodule only when the body looks complete aside from a missing footer.
    """
    has_module = bool(re.search(rf"\bmodule\s+{re.escape(module_name)}\b", text))
    has_endmodule = bool(re.search(r"\bendmodule\b", text))
    if has_module and not has_endmodule and not detect_truncation(text):
        return text.rstrip() + "\nendmodule\n"
    return text


def sanitize_stimulus_sv(text: str, *, module_name: str = "itb_stimulus") -> str:
    """Apply safe, mechanical transforms before lint/compile."""
    out = text.replace("\r\n", "\n")
    out = _strip_markdown_fences(out)

    # iverilog-friendly always blocks.
    out = re.sub(r"\balways_comb\b", "always @(*)", out)
    out = re.sub(r"\balways_ff\b", "always @(posedge clk)", out)

    # Plain tasks/functions for iverilog -g2012.
    out = re.sub(r"\btask\s+automatic\b", "task", out)
    out = re.sub(r"\bfunction\s+automatic\b", "function", out)

    # Remove unsupported import/package lines.
    out = re.sub(r"^\s*import\s+[^;]+;\s*\n", "", out, flags=re.MULTILINE)

    out = _to_verilog2001_types(out)
    out = _seed_literal_random(out, module_name=module_name)
    out = _ensure_endmodule(out, module_name=module_name)
    return out


_RANDOM_LITERAL_RE = re.compile(
    r"\$random\s*\(\s*([+-]?(?:[0-9]+\s*'[sS]?[bBoOdDhH][0-9a-fA-F_xXzZ?]+|[0-9]+))\s*\)"
)


def _seed_literal_random(text: str, *, module_name: str = "itb_stimulus") -> str:
    """Rewrite `$random(<literal>)` to use one module-level seed variable."""
    m = _RANDOM_LITERAL_RE.search(text)
    if not m:
        return text
    out = _RANDOM_LITERAL_RE.sub("$random(itb_seed)", text)
    header = re.search(rf"\bmodule\s+{re.escape(module_name)}\b[^;]*;", out)
    if not header:
        return text
    decl = f"\n    integer itb_seed = {m.group(1)};\n"
    return out[:header.end()] + decl + out[header.end():]


def random_seed_issues(text: str) -> list[str]:
    # Mask comments and strings before examining executable calls.
    code = re.sub(r'/\*.*?\*/|//[^\n]*|"(?:\\.|[^"\\])*"',
                  lambda m: ' ' * len(m.group()), text, flags=re.S)
    literal = r"(?:[0-9]+\s*'[sS]?[bBoOdDhH][0-9a-fA-F_xXzZ?]+|[0-9]+|'[01xXzZ])"
    return ["$random seed is a literal; declare integer seed, initialize it once "
            "before the stimulus loop, then call $random(seed). Do not reseed every sample."
            for _ in re.finditer(r'\$random\s*\(\s*[+-]?'+literal+r'\s*\)', code)]


def lint_stimulus_sv(text: str, *, module_name: str = "itb_stimulus") -> list[str]:
    """Return human-readable issues. Empty list means no blocking problems found."""
    issues: list[str] = []

    if not re.search(rf"\bmodule\s+{re.escape(module_name)}\b", text):
        issues.append(f"Missing module {module_name}.")

    if not re.search(r"\bendmodule\b", text):
        issues.append(
            "Missing endmodule (the output may be truncated)."
        )

    issues.extend(detect_truncation(text))
    issues.extend(random_seed_issues(text))

    for trace_name in (
        "itb_trace_scenario",
        "itb_trace_label",
        "itb_trace_step",
        "itb_trace_reset",
        "itb_trace_in",
        "itb_trace_prev_in",
    ):
        if trace_name not in text:
            issues.append(f"Missing trace register {trace_name} (required by harness).")

    if "void'(" in text:
        issues.append("Uses void'() casts — not supported by iverilog.")

    code = re.sub(r'/\*.*?\*/|//[^\n]*|"(?:\\.|[^"\\])*"', " ", text, flags=re.S)
    for pattern, label in _UNSUPPORTED_PATTERNS:
        if pattern.search(code):
            issues.append(f"Uses {label} — not supported by iverilog -g2012.")

    # Driven outputs must be logic/reg, not bare wire outputs in procedural blocks.
    ports_text = re.sub(r'/\*.*?\*/|//[^\n]*|"(?:\\.|[^"\\])*"', " ", text, flags=re.S)
    ports_text = re.sub(r"\b(task|function)\b.*?\bend\1\b", "", ports_text, flags=re.S)
    if re.search(r"\boutput\s+wire\b", ports_text):
        issues.append(
            "Uses `output wire` for driven stimulus ports — use `output reg` instead."
        )

    if re.search(r"\boutput\s+(?!reg\b|wire\b)", ports_text):
        issues.append(
            "Uses bare `output` ports — declare driven stimulus ports as `output reg`."
        )

    return issues


def lint_acceptance_interface(text: str, output_names: list[str]) -> list[str]:
    """Check the small runner-facing interface used by generic ITB acceptance.

    These names are deliberately module-local rather than ports: the acceptance
    harness observes them hierarchically and never changes normal DUT simulation.
    """
    code = re.sub(r'/\*.*?\*/|//[^\n]*|"(?:\\.|[^"\\])*"', " ", text, flags=re.S)
    issues: list[str] = []
    for name in ("itb_accept_reset", "itb_accept_ready"):
        if not re.search(rf"\b{name}\b", code):
            issues.append(f"Missing generic acceptance signal {name}")
    for output in output_names:
        if not re.fullmatch(r"[A-Za-z_]\w*", output):
            issues.append(f"Unsupported output identifier {output!r}")
            continue
        shadow = f"itb_expected_{output}"
        if not re.search(rf"\b{re.escape(shadow)}\b", code):
            issues.append(f"Missing generic acceptance shadow {shadow}")
    executable = re.sub(r'/\*.*?\*/|//[^\n]*', " ", text, flags=re.S)
    if "ITB_ACCEPT_DONE" not in executable or not re.search(
            r"\$test\$plusargs\s*\(\s*\"ITB_ACCEPTANCE\"\s*\)", executable):
        issues.append("Missing guarded ITB_ACCEPT_DONE completion marker")
    return issues


def require_clean_stimulus(text: str, *, module_name: str = "itb_stimulus") -> str:
    """Sanitize, lint, and return stimulus body or raise."""
    cleaned = sanitize_stimulus_sv(text, module_name=module_name)
    issues = lint_stimulus_sv(cleaned, module_name=module_name)
    if issues:
        detail = "\n".join(f"  - {item}" for item in issues)
        raise StimulusLintError(
            "Generated stimulus failed iverilog compatibility checks:\n"
            f"{detail}"
        )
    syntax_err = _iverilog_syntax_check(cleaned)
    if syntax_err:
        raise StimulusLintError(
            "Generated stimulus failed the iverilog syntax check:\n"
            f"{syntax_err}"
        )
    return cleaned
