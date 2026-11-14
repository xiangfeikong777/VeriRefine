#!/usr/bin/env python3
"""_audit_common.py — Shared utilities, constants, ParsedSpec class, and Layer 1 / Layer 2
audit functions. Imported by _audit_layer3, _audit_layer4, and audit_ir.
"""

import json
import re


# --- Constants ---

VERILOG_KEYWORDS: frozenset[str] = frozenset({
    "always", "assign", "begin", "case", "default", "else", "end",
    "endcase", "endmodule", "if", "inout", "input", "module", "negedge",
    "output", "parameter", "localparam", "posedge", "reg", "wire", "logic",
    "true", "false", "and", "or", "not", "xor", "nand", "nor", "buf",
    "integer", "genvar", "generate", "endgenerate", "else",
    "clog2", "signed", "unsigned", "display", "finish", "monitor",
    "readmemh", "readmemb", "bits", "size", "high", "low",
    "else", "null", "true", "false",
})

NON_STATE_CAPS: frozenset[str] = frozenset({
    "FIFO", "LIFO", "LSB", "MSB", "CLK", "RST", "FSM", "LLM", "RTL",
    "GCA", "RAM", "ROM", "LFSR", "BCD", "CLA", "IEEE", "MIPS", "ALU",
    "MAC", "CDC", "PPA", "UART", "SPI", "CPU", "IO", "DFF", "LUT",
    "FF", "MUX", "AND", "OR", "NOT", "XOR", "NOR", "NAND",
})

MIN_SENTENCE_LEN = 25

# Guard values that mean "always true / catch-all" — not subject to variable checks.
_DEFAULT_GUARDS: frozenset[str] = frozenset({
    "default", "true", "1", "else", "!false",
})


# --- Utility helpers ---

def load_json(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_text(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


def normalize_ws(s: str) -> str:
    """Collapse all runs of whitespace to a single space and strip ends."""
    return re.sub(r"\s+", " ", s).strip()


def normalize_text(s: str) -> str:
    """Normalize whitespace and quote variants for fuzzy verbatim matching."""
    s = normalize_ws(s)
    # Collapse doubled quotes (text-escape convention) to single
    s = s.replace('""', '"').replace("''", "'")
    # Normalize Unicode typographic quotes to ASCII
    s = s.replace('“', '"').replace('”', '"')
    s = s.replace('‘', "'").replace('’', "'")
    return s


def all_ir_signals(ir: dict) -> dict[str, dict]:
    """Return {signal_name: signal_object} union across all three IR arrays."""
    out: dict[str, dict] = {}
    for key in ("input_signals", "output_signals", "internal_signals"):
        for sig in ir.get(key, []):
            name = sig.get("specs", {}).get("signal_name", "")
            if name:
                out[name] = sig
    return out


def iter_citations(ir: dict):
    """Yield (signal_name, array_key, cmd_index, citation_str) for every individual
    citation string across the entire IR (guarded_commands is a flat list
    """
    for key in ("input_signals", "output_signals", "internal_signals"):
        for sig in ir.get(key, []):
            name = sig.get("specs", {}).get("signal_name", "?")
            for i, cmd in enumerate(sig.get("guarded_commands", [])):
                raw = cmd.get("spec_citation", "")
                if isinstance(raw, str):
                    yield name, key, i, raw
                elif isinstance(raw, list):
                    for citation in raw:
                        if isinstance(citation, str):
                            yield name, key, i, citation


def make_item(layer: int, severity: str, check: str, message: str, **extra) -> dict:
    return {"layer": f"layer{layer}", "severity": severity,
            "check": check, "message": message, **extra}


# --- Spec parser  (RTLLM-specific structured format) ---

class ParsedSpec:
    """Parses the fixed RTLLM design_description.txt format into named sections."""

    # Section headers.
    _SECTION_RE = re.compile(
        r"^\s*(Module\s+name|Input\s+ports?|Inputs?|Output\s+ports?|Outputs?"
        r"|Parameters?|Internal\s+registers?|Registers\s+and\s+Wires"
        r"|Internal\s+signals?|Internal\s+logic|States?|Implementation)\s*[:\uff1a]",
        re.IGNORECASE | re.MULTILINE,
    )
    # One port-declaration line.
    _PORT_NAME_ATOM = (
        r"(?:\[[\w\s:$()\-+*,]+\]\s*)?"
        r"[a-zA-Z_][a-zA-Z0-9_]*"
        r"(?:\s*\[[\w\s:$()\-+*,]+\])?"
        r"(?:\s*\([^)\n]*\))?"
    )
    _PORT_LINE_RE = re.compile(
        rf"^\s{{0,8}}({_PORT_NAME_ATOM}(?:\s*,\s*{_PORT_NAME_ATOM})*)\s*[:\uff1a]",
        re.MULTILINE,
    )
    _PORT_FIRST_IDENT_RE = re.compile(r"[a-zA-Z_][a-zA-Z0-9_]*")
    # Width extraction from one port atom: "[7:0]" (incl.
    _ATOM_WIDTH_RE = re.compile(r"\[(\d+)\s*:\s*(\d+)\]")
    _BITS_ANNOT_RE = re.compile(r"\(\s*(\d+)\s+bits?\s*\)")
    # Fallback 3: Verilog module header shown in the spec (VerilogEval bug-fix prompts
    # declare the interface only inside a code block).
    _MODULE_HEADER_RE = re.compile(
        r"\bmodule\s+(\w+)\s*(?:#\s*\([^)]*\)\s*)?\(([^;]*?)\)\s*;", re.DOTALL
    )
    _HEADER_PORT_RE = re.compile(
        r"\b(input|output)\b\s*(?:reg\s+|wire\s+|logic\s+)?(?:signed\s+)?"
        r"(?:\[[^\]]*\]\s*)?([a-zA-Z_][a-zA-Z0-9_]*)"
    )
    _MOD_NAME_RE = re.compile(
        r"Module\s+name\s*:\s*\n\s*(\w+)", re.IGNORECASE
    )
    _CAPS_RE = re.compile(r"\b([A-Z][A-Z0-9_]{1,})\b")
    # VerilogEval-style interface bullets: "- input clk" / "- output q ( 4 bits)",
    # optional trailing comma, flexible whitespace inside the (N bits) parens.
    _BULLET_PORT_RE = re.compile(
        r"^\s*-\s+(input|output)\s+([a-zA-Z_][a-zA-Z0-9_]*)\s*"
        r"(?:\(\s*(\d+)\s+bits?\s*\))?\s*,?\s*$",
        re.MULTILINE,
    )
    # ```wavedrom illustrative-timing-diagram blocks sometimes drive/probe
    # a port that is NEVER listed in the canonical Interface/port table
    _WAVEDROM_BLOCK_RE = re.compile(r"```wavedrom(.*?)```", re.DOTALL | re.IGNORECASE)
    _WAVEDROM_SIGNAL_RE = re.compile(r'"name"\s*:\s*"([A-Za-z_]\w*_[io])"')

    def __init__(self, text: str):
        self.raw = text
        self.clean = re.sub(r"\bGive\s+me\s+the\s+complete\s+code\.?\s*$", "",
                            text, flags=re.IGNORECASE).strip()

        self.module_name: str = self._parse_module_name()
        self.input_port_names: set[str] = set()
        self.output_port_names: set[str] = set()
        # Literal port widths where the spec states them ("[7:0]" → 8, "(4 bits)" → 4,
        # unmarked → 1 per the "one bit unless otherwise specified" convention).
        self.port_widths: dict[str, int] = {}
        # Ports in spec declaration order (MSB-first convention for decimal truth tables
        # follows this order, matching audit layer 3d).
        self.input_port_order: list[str] = []
        self.output_port_order: list[str] = []
        self.implementation_text: str = ""
        # Symbolic width expressions from markdown port tables, e.g.
        # {"bits": "N*IN_WIDTH"}.
        self.port_width_exprs: dict[str, str] = {}
        # False when port names come from the low-confidence bullet parser — such names
        # must not drive existence assertions (port_missing).
        self.port_names_authoritative: bool = True
        # Wavedrom-illustrated ports are independently high-confidence (narrow _i/_o-
        # suffix filter
        self.wavedrom_port_names: set[str] = set()
        self._parse_sections()

    def _parse_module_name(self) -> str:
        m = self._MOD_NAME_RE.search(self.raw)
        return m.group(1).strip() if m else ""

    def _normalize_header(self, header: str) -> str:
        h = re.sub(r"\s+", "_", header.lower()).rstrip("s")
        if h in ("input_port", "input"):
            return "input_port"
        if h in ("output_port", "output"):
            return "output_port"
        return h

    def _ports_in(self, body: str) -> list[str]:
        """Extract port names from a section body in declaration order, splitting comma
        lists.
        """
        ordered: list[str] = []
        seen: set[str] = set()
        for m in self._PORT_LINE_RE.finditer(body):
            for part in m.group(1).split(","):
                part = part.strip()
                # Width may precede the name ("[7:0]freq") — skip past it.
                bare = re.sub(r"^\[[^\]]*\]\s*", "", part)
                ident = self._PORT_FIRST_IDENT_RE.match(bare)
                if not ident:
                    continue
                name = ident.group(0)
                if name not in seen:
                    seen.add(name)
                    ordered.append(name)
                wm = self._ATOM_WIDTH_RE.search(part)
                if wm:
                    hi, lo = int(wm.group(1)), int(wm.group(2))
                    self.port_widths[name] = abs(hi - lo) + 1
                elif "[" not in part:
                    self.port_widths[name] = 1
                # else: parameterized bracket — width unknown, leave absent
        return ordered

    def _parse_markdown_tables(self) -> tuple[list[str], list[str], dict[str, str]]:
        """Specs may declare ports in markdown tables under 'Inputs'/'Outputs'
        headings, with a machine-readable Width column that may hold a parameterized
        expression (e.g. 'N*IN_WIDTH').
        """
        lines = self.clean.splitlines()
        heading = ""
        inputs: list[str] = []
        outputs: list[str] = []
        width_exprs: dict[str, str] = {}
        i = 0
        while i < len(lines):
            ln = lines[i].strip()
            if ln.startswith("#"):
                heading = ln.lstrip("#").strip().lower()
                i += 1
                continue
            is_table_header = (
                ln.startswith("|") and i + 1 < len(lines)
                and re.fullmatch(r"\|[\s\-:|]+\|?", lines[i + 1].strip()) is not None
            )
            if not is_table_header:
                i += 1
                continue
            headers = [c.strip().strip("`").lower()
                       for c in ln.strip("|").split("|")]
            name_col = next(
                (j for j, c in enumerate(headers)
                 if c in ("name", "signal", "port", "signal name", "port name")),
                None)
            width_col = next(
                (j for j, c in enumerate(headers) if "width" in c), None)
            if name_col is None:  # e.g. a Parameter table — not a port table
                i += 2
                continue
            j = i + 2
            while j < len(lines) and lines[j].strip().startswith("|"):
                cells = [c.strip().strip("`").strip()
                         for c in lines[j].strip().strip("|").split("|")]
                j += 1
                if len(cells) <= name_col:
                    continue
                name = cells[name_col]
                if not re.fullmatch(r"[A-Za-z_]\w*", name):
                    continue
                if "output" in heading:
                    if name not in outputs:
                        outputs.append(name)
                elif "input" in heading:
                    if name not in inputs:
                        inputs.append(name)
                if width_col is not None and len(cells) > width_col and cells[width_col]:
                    width_exprs[name] = cells[width_col]
            i = j
        return inputs, outputs, width_exprs

    _BULLET_NOISE = {"input", "inputs", "output", "outputs", "signal", "name",
                     "note", "example", "parameters", "parameter"}

    def _parse_bullet_ports(self) -> tuple[list[str], list[str], dict[str, str]]:
        """Bullet-style interface sections, e.g. #### Inputs: - Inputs: -
        **`data_in`** (8-bits, [7:0]): ...
        """
        pat_bold = re.compile(r"^\s*[-*]\s*\*\*`?([A-Za-z_]\w*)`?\*\*\s*(?:\(([^)]*)\))?\s*:")
        pat_widthfirst = re.compile(r"^\s*[-*]\s*\[(\d+)\s*:\s*(\d+)\]\s*([A-Za-z_]\w*)\s*:")
        pat_tick = re.compile(r"^\s*[-*]\s*`([A-Za-z_]\w*)`\s*(?:\(([^)]*)\))?\s*:")
        heading = re.compile(r"^\s*(?:#{1,6}\s*)?(?:[-*]\s*)?\**([A-Za-z][A-Za-z /]{2,40})\**\s*:?\s*$")

        def width_from(parens: str | None) -> str | None:
            if not parens:
                return None
            m = re.search(r"\[(\d+)\s*:\s*(\d+)\]", parens)
            if m:
                return str(abs(int(m.group(1)) - int(m.group(2))) + 1)
            m = re.search(r"\b(\d+)\s*-?\s*bits?\b", parens, re.IGNORECASE)
            if m:
                return m.group(1)
            return None

        inputs: list[str] = []
        outputs: list[str] = []
        widths: dict[str, str] = {}
        context = ""
        for ln in self.clean.splitlines():
            hm = heading.match(ln)
            if hm and not any(p.match(ln) for p in (pat_bold, pat_widthfirst, pat_tick)):
                low = hm.group(1).lower()
                if "input" in low:
                    context = "input"
                elif "output" in low:
                    context = "output"
                else:
                    context = ""
                continue
            if not context:
                continue
            name, width = None, None
            m = pat_widthfirst.match(ln)
            if m:
                width = str(abs(int(m.group(1)) - int(m.group(2))) + 1)
                name = m.group(3)
            else:
                m = pat_bold.match(ln) or pat_tick.match(ln)
                if m:
                    name = m.group(1)
                    width = width_from(m.group(2) if m.lastindex and m.lastindex >= 2 else None)
            if not name or name.lower() in self._BULLET_NOISE:
                continue
            bucket = inputs if context == "input" else outputs
            if name not in bucket:
                bucket.append(name)
            if width:
                widths[name] = width
        return inputs, outputs, widths

    def _parse_sections(self):
        sections: dict[str, str] = {}
        matches = list(self._SECTION_RE.finditer(self.clean))

        for idx, m in enumerate(matches):
            header = self._normalize_header(m.group(1))
            start = m.end()
            end = matches[idx + 1].start() if idx + 1 < len(matches) else len(self.clean)
            sections[header] = self.clean[start:end]

        self.input_port_order = self._ports_in(sections.get("input_port", ""))
        self.output_port_order = self._ports_in(sections.get("output_port", ""))
        self.input_port_names = set(self.input_port_order)
        self.output_port_names = set(self.output_port_order)

        # Fallback for interface-bullet specs (VerilogEval style)
        if not self.input_port_names and not self.output_port_names:
            for m in self._BULLET_PORT_RE.finditer(self.clean):
                name = m.group(2)
                if m.group(1) == "input":
                    if name not in self.input_port_names:
                        self.input_port_order.append(name)
                    self.input_port_names.add(name)
                else:
                    if name not in self.output_port_names:
                        self.output_port_order.append(name)
                    self.output_port_names.add(name)
                self.port_widths[name] = int(m.group(3)) if m.group(3) else 1

        # Markdown-table specs: ports declared in tables under
        # 'Inputs'/'Outputs' headings.
        _t_in, _t_out, _t_widths = self._parse_markdown_tables()
        self.port_width_exprs = _t_widths
        if not self.input_port_names and not self.output_port_names:
            self.input_port_order = _t_in
            self.output_port_order = _t_out
            self.input_port_names = set(_t_in)
            self.output_port_names = set(_t_out)

        # Bullet-style interface sections.
        if not self.input_port_names and not self.output_port_names:
            _b_in, _b_out, _b_widths = self._parse_bullet_ports()
            self.input_port_order = _b_in
            self.output_port_order = _b_out
            self.input_port_names = set(_b_in)
            self.output_port_names = set(_b_out)
            for _n, _w in _b_widths.items():
                self.port_width_exprs.setdefault(_n, _w)
            if _b_in or _b_out:
                self.port_names_authoritative = False

        # Wavedrom-illustrated ports
        for block in self._WAVEDROM_BLOCK_RE.findall(self.clean):
            for name in self._WAVEDROM_SIGNAL_RE.findall(block):
                if name in self.input_port_names or name in self.output_port_names:
                    continue
                if name.endswith("_i"):
                    self.input_port_order.append(name)
                    self.input_port_names.add(name)
                else:
                    self.output_port_order.append(name)
                    self.output_port_names.add(name)
                self.wavedrom_port_names.add(name)
                # Width deliberately left UNSET

        # Fallback 3 for bug-fix specs whose interface appears only as a Verilog module
        # header in a code block.
        if not self.input_port_names and not self.output_port_names:
            target = None
            named = re.search(
                r"\bimplement\s+a\s+module\s+named\s+(\w+)", self.clean, re.IGNORECASE
            )
            headers = list(self._MODULE_HEADER_RE.finditer(self.clean))
            if named:
                target = next(
                    (h for h in headers if h.group(1) == named.group(1)), None
                )
            if target is None and headers:
                target = headers[0]
            if target is not None:
                for pm in self._HEADER_PORT_RE.finditer(target.group(2)):
                    name = pm.group(2)
                    if pm.group(1) == "input":
                        if name not in self.input_port_names:
                            self.input_port_order.append(name)
                        self.input_port_names.add(name)
                    else:
                        if name not in self.output_port_names:
                            self.output_port_order.append(name)
                        self.output_port_names.add(name)

        self.implementation_text = sections.get("implementation", self.clean)

    @property
    def all_port_names(self) -> set[str]:
        return self.input_port_names | self.output_port_names

    def fsm_state_candidates(self) -> set[str]:
        fsm_markers = {"state", "fsm", "transition", "moore", "mealy",
                       "idle", "detect", "sequence"}
        impl_lower = self.implementation_text.lower()
        if not any(kw in impl_lower for kw in fsm_markers):
            return set()
        caps = set(self._CAPS_RE.findall(self.implementation_text))
        return caps - NON_STATE_CAPS

    def sentences(self) -> list[str]:
        raw_parts = re.split(r"(?<=[.!?])\s+|\n{1,}", self.implementation_text)
        return [
            p.strip() for p in raw_parts
            if len(p.strip()) >= MIN_SENTENCE_LEN
            and not re.match(r"^\s*\w[\w\s\[\]:,]+$", p.strip())
        ]


# --- Layer 1 — Soundness (citation verbatim existence) ---

def _citation_matches(citation: str, norm_spec: str) -> bool:
    """Return True if the citation is traceable to the spec."""
    norm_cite = normalize_text(citation)
    if norm_cite in norm_spec:
        return True
    # Quote-normalized match: single ↔ double ASCII quote interchangeability
    quote_norm_cite = norm_cite.replace("'", '"')
    quote_norm_spec = norm_spec.replace("'", '"')
    if quote_norm_cite in quote_norm_spec:
        return True
    # Partial: all significant words present individually
    words = [w for w in re.findall(r"[a-zA-Z0-9_']+", norm_cite) if len(w) >= 4]
    if not words:
        return True  # empty / trivial citation — let it pass
    missing = sum(1 for w in words if w not in norm_spec)
    if missing == 0:
        return True
    # Lenient match for longer citations: allow 1 missing word.
    return missing == 1 and len(words) >= 8


def layer1_soundness(ir: dict, spec: ParsedSpec) -> list[dict]:
    norm_spec = normalize_text(spec.raw)
    violations: list[dict] = []

    for sig_name, array_key, cmd_idx, citation in iter_citations(ir):
        if not _citation_matches(citation, norm_spec):
            violations.append(make_item(
                1, "error", "citation_verbatim",
                "spec_citation not found verbatim in design_description.txt",
                signal=sig_name,
                array=array_key,
                command_index=cmd_idx,
                citation=citation,
            ))
    return violations


# --- Layer 2 — Completeness ---

def layer2_completeness(
    ir: dict, spec: ParsedSpec,
) -> tuple[list[dict], list[dict]]:
    violations: list[dict] = []
    warnings: list[dict] = []
    ir_signal_names = set(all_ir_signals(ir).keys())

    # Existence assertions require authoritative port names — soft (bullet-parsed) names
    # only feed the name-matched checks below.
    if getattr(spec, "port_names_authoritative", True):
        for missing in sorted(spec.all_port_names - ir_signal_names):
            violations.append(make_item(
                2, "error", "port_missing_from_ir",
                f"Port '{missing}' declared in spec but absent from IR signal arrays",
                missing_signal=missing,
            ))
    else:
        # Wavedrom-illustrated ports assert existence UNCONDITIONALLY, even when this
        # design's other (bullet-parsed) ports are soft
        for missing in sorted(
                getattr(spec, "wavedrom_port_names", set()) - ir_signal_names):
            violations.append(make_item(
                2, "error", "port_missing_from_ir",
                f"Port '{missing}' declared in spec but absent from IR signal arrays",
                missing_signal=missing,
            ))

    # Port-width match against spec markdown tables.
    width_exprs = getattr(spec, "port_width_exprs", {}) or {}
    if width_exprs:
        def _norm_width(w) -> str:
            s = str(w).replace(" ", "").replace("`", "")
            m = re.fullmatch(r"\[(.+)-1:0\]", s)
            if m:
                s = m.group(1)
            return s
        for key in ("input_signals", "output_signals"):
            for sig in ir.get(key, []):
                nm = sig.get("specs", {}).get("signal_name", "")
                if nm not in width_exprs:
                    continue
                ir_w = _norm_width(sig.get("specs", {}).get("width", ""))
                sp_w = _norm_width(width_exprs[nm])
                if not sp_w:
                    continue
                same = ir_w == sp_w
                if not same:
                    try:
                        same = int(ir_w) == int(sp_w)
                    except ValueError:
                        pass
                if not same:
                    violations.append(make_item(
                        2, "error", "port_width_mismatch",
                        f"Port '{nm}' has IR width '{ir_w}' but the spec's "
                        f"port table states '{sp_w}'. Copy the spec table's "
                        f"width expression exactly.",
                        signal=nm,
                        ir_width=ir_w,
                        spec_width=sp_w,
                    ))

    # Direction consistency: a port present in the IR but in the WRONG array is
    # invisible to the union check above.
    ir_inputs = {
        s.get("specs", {}).get("signal_name", "")
        for s in ir.get("input_signals", [])
    }
    ir_outputs = {
        s.get("specs", {}).get("signal_name", "")
        for s in ir.get("output_signals", [])
    }
    ambiguous = spec.input_port_names & spec.output_port_names  # malformed spec
    for name in sorted((spec.output_port_names - ambiguous) & ir_inputs - ir_outputs):
        violations.append(make_item(
            2, "error", "port_direction_mismatch",
            f"Port '{name}' is declared as an OUTPUT in the spec but appears in "
            f"the IR's input_signals. Move it to output_signals with "
            f"hardware_type and guarded_commands.",
            missing_signal=name,
        ))
    # When the spec declares NO output ports at all, its interface list is defective (a
    # module must have at least one output)
    if spec.output_port_names:
        for name in sorted((spec.input_port_names - ambiguous) & ir_outputs - ir_inputs):
            violations.append(make_item(
                2, "error", "port_direction_mismatch",
                f"Port '{name}' is declared as an INPUT in the spec but appears in "
                f"the IR's output_signals. Move it to input_signals (specs only).",
                missing_signal=name,
            ))

    # A module with zero output ports cannot drive or be observed by any environment
    if not ir.get("output_signals"):
        violations.append(make_item(
            2, "error", "no_output_ports",
            "The IR declares zero output ports. A module with no outputs is "
            "unobservable, so the spec's interface list almost certainly "
            "mislabels the output as an input. Promote the port whose "
            "behavior the spec prose describes (the signal your "
            "guarded_commands drive) to output_signals, keeping its width.",
        ))

    norm_spec = normalize_ws(spec.raw)
    for sig_name in sorted(ir_signal_names):
        if sig_name not in norm_spec:
            warnings.append(make_item(
                2, "warning", "signal_name_not_in_spec",
                f"IR signal '{sig_name}' does not appear anywhere in the spec text",
                signal=sig_name,
            ))

    # FSM state coverage: a state named in the spec and declared as a localparam must
    # be referenced by some guarded command.
    declared_states = {
        p.get("name", "")
        for p in ir.get("parameters", [])
        if isinstance(p, dict) and p.get("localparam")
    }
    declared_states.discard("")
    fsm_states = spec.fsm_state_candidates() & declared_states
    if fsm_states:
        _gca_parts = []
        for _key in ("input_signals", "output_signals", "internal_signals"):
            for _sig in ir.get(_key, []):
                for _cmd in _sig.get("guarded_commands", []):
                    _gca_parts.append(_cmd.get("condition", ""))
                    _gca_parts.append(_cmd.get("action", ""))
        all_gca_text = " ".join(_gca_parts)
        for state in sorted(fsm_states):
            if not re.search(rf"\b{re.escape(state)}\b", all_gca_text):
                violations.append(make_item(
                    2, "error", "fsm_state_uncovered",
                    f"FSM state '{state}' is declared as a localparam and "
                    f"mentioned in the spec, but no guarded command references "
                    f"it — dead state",
                    missing_state=state,
                ))

    return violations, warnings


# --- Layer 3 — Internal Consistency ---

def _parse_conjunction_guard(guard: str, input_names: set[str]) -> dict[str, int] | None:
    """Parse a simple AND-only guard like '!a && b && !c && d' into {a:0, b:1, c:0, d:1}.
    """
    g = guard.strip()
    # Unwrap a single balanced outer paren layer
    if g.startswith("(") and g.endswith(")") and g.count("(") == 1:
        g = g[1:-1].strip()
    # Reject any guard that still contains OR, comparisons, or brackets
    if any(tok in g for tok in ("||", "==", "!=", "[", ">", "<")):
        return None
    result: dict[str, int] = {}
    for part in re.split(r"\s*&&\s*", g):
        part = part.strip().strip("()")
        negated = part.startswith("!")
        name = part[1:].strip() if negated else part
        if name not in input_names:
            return None
        if name in result:
            return None  # duplicate
        result[name] = 0 if negated else 1
    return result or None


# --- K-map parsing and evaluation helpers (used by Layer 3c) ---

def _split_varstr(varstr: str, known_names: set[str]) -> list[str] | None:
    """Split a K-map variable string (e.g. 'ab' or 'x[0]x[1]') into individual signal names
    by greedy left-to-right matching against known_names. Returns None if the string
    cannot be fully decomposed.
    """
    result: list[str] = []
    s = varstr
    while s:
        matched = False
        for name in sorted(known_names, key=len, reverse=True):
            if s.startswith(name):
                result.append(name)
                s = s[len(name):]
                matched = True
                break
        if not matched:
            return None
    return result or None


def _eval_guard_at(guard: str, var_assignment: dict[str, int]) -> bool | None:
    """Evaluate a pure && conjunction guard against a variable assignment. Handles plain
    names ('a') and bit-indexed names ('x[0]'). Returns True/False, or None if the guard
    is too complex to evaluate.
    """
    g = guard.strip()
    if g.startswith("(") and g.endswith(")") and g.count("(") == 1:
        g = g[1:-1].strip()
    if "||" in g or "==" in g or "!=" in g or ">" in g or "<" in g:
        return None
    for part in re.split(r"\s*&&\s*", g):
        part = part.strip().strip("()")
        negated = part.startswith("!")
        name = (part[1:] if negated else part).strip()
        if name not in var_assignment:
            return None
        if var_assignment[name] != (0 if negated else 1):
            return False
    return True


def _eval_gca_at(
    commands: list[dict],
    var_assignment: dict[str, int],
) -> tuple[int, str | None]:
    """Evaluate an ordered guarded-command list for a specific input assignment."""
    for cmd in commands:
        guard  = cmd.get("condition", "").strip()
        action = cmd.get("action", "").strip()
        if not guard or not action:
            continue
        expr = f"{guard} : {action}"
        if guard.lower() in _DEFAULT_GUARDS:
            m = re.search(r"=\s*(?:1'b)?([01])\s*$", action)
            return (int(m.group(1)) if m else 0), expr
        result = _eval_guard_at(guard, var_assignment)
        if result is None:
            continue
        if result:
            m = re.search(r"=\s*(?:1'b)?([01])\s*$", action)
            return (int(m.group(1)) if m else 0), expr
    return 0, None


def _parse_kmap(spec_text: str, known_names: set[str]) -> tuple[list[str], dict] | None:
    """Parse a K-map table from spec text."""
    lines = spec_text.split("\n")

    data_row_re = re.compile(r"^\s*([01]{1,2})\s*\|(.+)\|\s*$")

    data_indices: list[int] = []
    for i, line in enumerate(lines):
        m = data_row_re.match(line)
        if not m:
            continue
        cells = [c.strip() for c in m.group(2).split("|")]
        if cells and all(c in ("0", "1", "d", "x") for c in cells):
            data_indices.append(i)

    if not data_indices:
        return None

    # Group consecutive data lines; take first group with 2 or 4 rows
    groups: list[list[int]] = []
    cur = [data_indices[0]]
    for idx in data_indices[1:]:
        if idx == cur[-1] + 1:
            cur.append(idx)
        else:
            groups.append(cur)
            cur = [idx]
    groups.append(cur)

    kmap_rows: list[int] | None = None
    for grp in groups:
        if len(grp) in (2, 4):
            kmap_rows = grp
            break
    if kmap_rows is None or kmap_rows[0] < 2:
        return None

    header_line  = lines[kmap_rows[0] - 1]  # row-var-string + col-headers
    col_var_line = lines[kmap_rows[0] - 2]  # col-var-string only

    col_var_str  = col_var_line.strip()
    header_tokens = header_line.split()
    if len(header_tokens) < 3:
        return None
    row_var_str = header_tokens[0]
    col_headers = header_tokens[1:]

    if not all(re.fullmatch(r"[01]+", h) for h in col_headers):
        return None
    col_bits = len(col_headers[0])

    row_bits = len(data_row_re.match(lines[kmap_rows[0]]).group(1))  # type: ignore[union-attr]

    row_vars = _split_varstr(row_var_str, known_names)
    col_vars = _split_varstr(col_var_str, known_names)
    if row_vars is None or col_vars is None:
        return None
    if len(row_vars) != row_bits or len(col_vars) != col_bits:
        return None

    truth_table: dict = {}
    for line_idx in kmap_rows:
        m = data_row_re.match(lines[line_idx])
        if not m:
            continue
        row_h = m.group(1)
        cells = [c.strip() for c in m.group(2).split("|")]
        row_vals = {row_vars[b]: int(row_h[b]) for b in range(row_bits)}
        for col_h, cell in zip(col_headers, cells):
            col_vals = {col_vars[b]: int(col_h[b]) for b in range(col_bits)}
            assignment = {**row_vals, **col_vals}
            key = tuple(sorted(assignment.items()))
            truth_table[key] = int(cell) if cell in ("0", "1") else "d"

    return row_vars + col_vars, truth_table


def _parse_kmap_mux_vector(
    spec_text: str,
    known_names: set[str],
) -> tuple[list[str], dict[int, dict]] | None:
    """Parse K-map mux-vector specs where table columns are selector values and the module
    emits mux input bits (e.g. mux_in[3:0]).
    """
    # Applies to any spec whose K-map columns select a mux-input vector — gate on
    # multiplexer wording, not on one benchmark's signal name.
    _low = spec_text.lower()
    if "mux" not in _low and "multiplexer" not in _low:
        return None

    lines = spec_text.split("\n")
    data_row_re = re.compile(r"^\s*([01]{1,2})\s*\|(.+)\|\s*$")

    data_indices: list[int] = []
    for i, line in enumerate(lines):
        m = data_row_re.match(line)
        if not m:
            continue
        cells = [c.strip() for c in m.group(2).split("|")]
        if cells and all(c in ("0", "1", "d", "x") for c in cells):
            data_indices.append(i)

    if not data_indices:
        return None

    groups: list[list[int]] = []
    cur = [data_indices[0]]
    for idx in data_indices[1:]:
        if idx == cur[-1] + 1:
            cur.append(idx)
        else:
            groups.append(cur)
            cur = [idx]
    groups.append(cur)

    kmap_rows: list[int] | None = None
    for grp in groups:
        if len(grp) in (2, 4):
            kmap_rows = grp
            break
    if kmap_rows is None or kmap_rows[0] < 1:
        return None

    header_tokens = lines[kmap_rows[0] - 1].split()
    if len(header_tokens) < 3:
        return None
    row_var_str = header_tokens[0]
    col_headers = header_tokens[1:]
    if not all(re.fullmatch(r"[01]+", h) for h in col_headers):
        return None

    first_row = data_row_re.match(lines[kmap_rows[0]])
    if not first_row:
        return None
    row_bits = len(first_row.group(1))
    row_vars = _split_varstr(row_var_str, known_names)
    if row_vars is None or len(row_vars) != row_bits:
        return None

    truth_by_index: dict[int, dict] = {}
    for col_h in col_headers:
        truth_by_index.setdefault(int(col_h, 2), {})

    for line_idx in kmap_rows:
        m = data_row_re.match(lines[line_idx])
        if not m:
            continue
        row_h = m.group(1)
        cells = [c.strip() for c in m.group(2).split("|")]
        row_vals = {row_vars[b]: int(row_h[b]) for b in range(row_bits)}
        key = tuple(sorted(row_vals.items()))
        for col_h, cell in zip(col_headers, cells):
            truth_by_index[int(col_h, 2)][key] = (
                int(cell) if cell in ("0", "1") else "d"
            )

    return row_vars, truth_by_index


def _parse_decimal_tt(spec_text: str) -> tuple[set[int], set[int]] | None:
    """Parse a decimal-specified truth table from spec text."""
    m1 = re.search(r'logic-?1\s+when\s+([\d\s,or]+?)appears', spec_text, re.I)
    if not m1:
        return None

    def parse_nums(text: str) -> set[int]:
        return {int(n) for n in re.findall(r'\b(\d+)\b', text)}

    output1 = parse_nums(m1.group(1))
    if not output1:
        return None

    m_dc = re.search(r'numbers?\s+([\d,\s]+(?:and\s+\d+)?)\s+never\s+occur', spec_text, re.I)
    m_dc2 = re.search(r"don'?t-?care[^:]*:\s*([\d,\s]+(?:(?:and|or)\s+\d+)?)", spec_text, re.I)
    dc = (parse_nums(m_dc.group(1)) if m_dc
          else parse_nums(m_dc2.group(1)) if m_dc2
          else set())
    return output1, dc
