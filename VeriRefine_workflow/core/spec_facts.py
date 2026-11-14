"""spec_facts.py — Deterministic truth-table facts for prompt-time injection."""

from __future__ import annotations

from .audit._audit_common import (
    ParsedSpec,
    _parse_decimal_tt,
    _parse_kmap,
    _parse_kmap_mux_vector,
)

import re
from itertools import combinations

# Mirror of the audit layer-3d applicability gates (see _audit_layer3.py): decimal
# tables only when every input is 1-bit and the space is small.
_MAX_DECIMAL_INPUTS = 12

# Minimum-form dc resolution is only tractable/meaningful for small tables.
_MAX_MINFORM_INPUTS = 6

# "Determine the output out_sop in minimum sum-of-products form" — associates an output
# name with the requested minimal form.
_MINFORM_SOP_RE = re.compile(
    r"output\s+(\w+)\s+in\s+minim\w*\s+sum[-\s]of[-\s]products", re.IGNORECASE
)
_MINFORM_POS_RE = re.compile(
    r"output\s+(\w+)\s+in\s+minim\w*\s+product[-\s]of[-\s]sums", re.IGNORECASE
)


# --- Quine-McCluskey don't-care resolution ---

def _prime_implicants(care_ones: set[int], dc: set[int], nbits: int) -> set[tuple[int, int]]:
    """Return prime implicants as (value, mask) pairs; mask bits are wildcards."""
    terms: set[tuple[int, int]] = {(m, 0) for m in care_ones | dc}
    primes: set[tuple[int, int]] = set()
    while terms:
        merged: set[tuple[int, int]] = set()
        used: set[tuple[int, int]] = set()
        tl = sorted(terms)
        for i in range(len(tl)):
            for j in range(i + 1, len(tl)):
                (v1, m1), (v2, m2) = tl[i], tl[j]
                if m1 != m2:
                    continue
                diff = v1 ^ v2
                if diff and (diff & (diff - 1)) == 0:  # single-bit difference
                    merged.add((v1 & ~diff, m1 | diff))
                    used.add(tl[i])
                    used.add(tl[j])
        primes |= terms - used
        terms = merged
    return primes


def _implicant_covers(imp: tuple[int, int], minterm: int) -> bool:
    value, mask = imp
    return (minterm & ~mask) == value


def _all_min_covers(
    care_ones: set[int], primes: set[tuple[int, int]], nbits: int
) -> list[set[tuple[int, int]]] | None:
    """All covers of care_ones that are minimal by (term count, literal count)."""
    plist = [p for p in primes if any(_implicant_covers(p, m) for m in care_ones)]
    if not care_ones:
        return [set()]
    if len(plist) > 16:
        return None  # combinatorial safety valve — fall back to free dc cells

    def literals(cover) -> int:
        return sum(nbits - bin(mask).count("1") for _v, mask in cover)

    for k in range(1, len(plist) + 1):
        found = [
            set(combo)
            for combo in combinations(plist, k)
            if all(any(_implicant_covers(p, m) for p in combo) for m in care_ones)
        ]
        if found:
            best = min(literals(c) for c in found)
            return [c for c in found if literals(c) == best]
    return None


def _resolve_dc_sop(
    ones: set[int], dc: set[int], nbits: int
) -> tuple[set[int], set[int], set[int]] | None:
    """Resolve dc cells under minimum-SOP semantics."""
    covers = _all_min_covers(ones, _prime_implicants(ones, dc, nbits), nbits)
    if covers is None:
        return None
    forced_1, forced_0, free = set(), set(), set()
    for cell in dc:
        hit = [any(_implicant_covers(p, cell) for p in c) for c in covers]
        if all(hit):
            forced_1.add(cell)
        elif not any(hit):
            forced_0.add(cell)
        else:
            free.add(cell)
    return forced_1, forced_0, free


def _resolve_dc_pos(
    ones: set[int], dc: set[int], nbits: int
) -> tuple[set[int], set[int], set[int]] | None:
    """Minimum-POS resolution = minimum-SOP resolution of the complement."""
    universe = set(range(2 ** nbits))
    zeros = universe - ones - dc
    res = _resolve_dc_sop(zeros, dc, nbits)
    if res is None:
        return None
    g_forced_1, g_forced_0, free = res
    # complement: cell forced into the zero-cover → f = 0; excluded → f = 1
    return g_forced_0, g_forced_1, free

_HEADER = (
    "## Machine-parsed truth table (derived deterministically from the spec "
    "table — treat as authoritative)\n"
)
_GCA_INSTRUCTION = (
    "For each 1-bit combinational output defined by this table, emit exactly "
    "one guarded command per output=1 row, with 'condition' a pure && "
    "conjunction over ALL inputs (no ||, no ==) and 'action' the output "
    "assignment, plus one final command with condition 'default' and action "
    "'<output> = 0'. Do not emit commands for don't-care rows.\n"
)


def _guard(items) -> str:
    """Render a sorted (name, bit) assignment as a pure && conjunction."""
    return " && ".join(f"{'!' if v == 0 else ''}{k}" for k, v in sorted(items))


def _facts_from_kmap(spec: ParsedSpec, expanded_names: set[str]) -> str | None:
    km = _parse_kmap(spec.raw, expanded_names)
    if km is None:
        return None
    var_order, truth_table = km
    ones, dcs = [], []
    for key, val in sorted(truth_table.items()):
        if val == 1:
            ones.append(_guard(key))
        elif val == "d":
            dcs.append(_guard(key))
    if not ones:
        return None  # all-zero table — nothing useful to constrain
    lines = [_HEADER]
    lines.append(f"K-map variables: {', '.join(var_order)}")
    lines.append("Rows where the output is 1 (every other non-don't-care row is 0):")
    lines += [f"  {g}" for g in ones]
    if dcs:
        lines.append("Don't-care rows (either value acceptable):")
        lines += [f"  {g}" for g in dcs]
    lines.append("")
    lines.append(_GCA_INSTRUCTION)
    return "\n".join(lines)


def _facts_from_mux_vector(spec: ParsedSpec, expanded_names: set[str]) -> str | None:
    mv = _parse_kmap_mux_vector(spec.raw, expanded_names)
    if mv is None:
        return None
    row_vars, truth_by_index = mv
    lines = [_HEADER]
    lines.append(
        "Mux-vector K-map: each column label's BINARY VALUE selects the mux "
        "input index (Gray-ordered columns 00, 01, 11, 10 map to indices "
        "0, 1, 3, 2 — by value, NOT by visual position)."
    )
    lines.append(f"Row variables: {', '.join(row_vars)}")
    emitted = False
    for idx in sorted(truth_by_index):
        cells = truth_by_index[idx]
        ones = [_guard(key) for key, val in sorted(cells.items()) if val == 1]
        dcs = [_guard(key) for key, val in sorted(cells.items()) if val == "d"]
        lines.append(f"mux input [{idx}] = 1 when: " + ("; ".join(ones) if ones else "(never)"))
        if dcs:
            lines.append(f"mux input [{idx}] don't-care when: " + "; ".join(dcs))
        emitted = emitted or bool(ones)
    if not emitted:
        return None
    lines.append("")
    lines.append(_GCA_INSTRUCTION)
    return "\n".join(lines)


def _facts_from_decimal_tt(spec: ParsedSpec) -> str | None:
    dt = _parse_decimal_tt(spec.raw)
    if dt is None:
        return None
    output1, dc = dt
    inputs = spec.input_port_order
    n = len(inputs)
    if n == 0 or n > _MAX_DECIMAL_INPUTS:
        return None
    # Same gates as audit layer 3d: all inputs 1-bit, decimals within range.
    if any(spec.port_widths.get(name) != 1 for name in inputs):
        return None
    if max(output1 | dc | {0}) >= 2 ** n:
        return None

    def bits(dec: int) -> str:
        # Declaration order, MSB first — identical to audit layer 3d mapping.
        return _guard(
            {inputs[i]: (dec >> (n - 1 - i)) & 1 for i in range(n)}.items()
        )

    header_lines = [
        _HEADER,
        f"Inputs in MSB..LSB order: {', '.join(inputs)} "
        f"(decimal value = {' + '.join(f'{2 ** (n - 1 - i)}*{inputs[i]}' for i in range(n))})",
    ]

    minform_block = _render_minform_outputs(spec, output1, dc, n, bits)
    if minform_block is not None:
        return "\n".join(header_lines + minform_block)

    lines = header_lines
    lines.append("Output is 1 exactly for these input combinations:")
    lines += [f"  {dec}: {bits(dec)}" for dec in sorted(output1)]
    if dc:
        lines.append("Don't-care combinations (never occur — either value acceptable):")
        lines += [f"  {dec}: {bits(dec)}" for dec in sorted(dc)]
    lines.append("Every remaining combination must produce 0.")
    lines.append("")
    lines.append(_GCA_INSTRUCTION)
    return "\n".join(lines)


def _render_minform_outputs(
    spec: ParsedSpec, output1: set[int], dc: set[int], n: int, bits
) -> list[str] | None:
    """Per-output rendering when the spec requests minimum SOP/POS forms."""
    minform: dict[str, str] = {}
    for m in _MINFORM_SOP_RE.finditer(spec.raw):
        minform[m.group(1)] = "sop"
    for m in _MINFORM_POS_RE.finditer(spec.raw):
        minform[m.group(1)] = "pos"
    minform = {k: v for k, v in minform.items() if k in spec.output_port_names}
    if not minform or not dc or n > _MAX_MINFORM_INPUTS:
        return None
    # Partial mapping is ambiguous (which table do unmapped outputs follow?) — fall back
    # to the generic rendering rather than guess.
    one_bit_outputs = [
        o for o in spec.output_port_order if spec.port_widths.get(o) == 1
    ]
    if set(minform) != set(one_bit_outputs):
        return None

    lines: list[str] = []
    for out in spec.output_port_order:
        form = minform.get(out)
        if form is None:
            continue
        resolve = _resolve_dc_sop if form == "sop" else _resolve_dc_pos
        res = resolve(set(output1), set(dc), n)
        if res is None:
            return None  # not tractable — generic rendering is safer
        forced_1, _forced_0, free = res
        label = "sum-of-products" if form == "sop" else "product-of-sums"
        lines.append(
            f"\nOutput '{out}' (minimum {label} form — don't-care rows take the "
            f"value assigned by the minimal cover):"
        )
        lines.append(f"'{out}' = 1 exactly for:")
        lines += [f"  {dec}: {bits(dec)}" for dec in sorted(output1 | forced_1)]
        if free:
            lines.append(
                "Rows where equally-minimal covers disagree — either value is "
                "acceptable (omitting them, i.e. 0, is fine):"
            )
            lines += [f"  {dec}: {bits(dec)}" for dec in sorted(free)]
        lines.append(f"Every other combination: '{out}' = 0.")
    lines.append("")
    lines.append(
        "For each output above, emit exactly one guarded command per listed "
        "'= 1' row, with 'condition' a pure && conjunction over ALL inputs "
        "(no ||, no ==) and 'action' the output assignment, plus one final "
        "command with condition 'default' and action '<output> = 0'.\n"
    )
    return lines


# --- Post-generation deterministic override ---

def _sentence_around(raw: str, start: int, end: int) -> str:
    """Verbatim sentence of raw containing [start:end) — audit-safe citation."""
    s = raw.rfind(".", 0, start) + 1
    e = raw.find(".", end)
    e = e + 1 if e != -1 else len(raw)
    return " ".join(raw[s:e].split())


def try_override_minform_gcas(spec_text: str, ir: dict) -> dict:
    """Deterministically rewrite GCAs of minimum-SOP/POS outputs. Never raises."""
    try:
        return _try_override_minform_inner(spec_text, ir)
    except Exception:
        return ir  # an override is an optimization


def _try_override_minform_inner(spec_text: str, ir: dict) -> dict:
    spec = ParsedSpec(spec_text)
    dt = _parse_decimal_tt(spec.raw)
    if dt is None:
        return ir
    output1, dc = dt
    inputs = spec.input_port_order
    n = len(inputs)
    if n == 0 or n > _MAX_MINFORM_INPUTS or not dc:
        return ir
    if any(spec.port_widths.get(name) != 1 for name in inputs):
        return ir
    if max(output1 | dc | {0}) >= 2 ** n:
        return ir

    minform: dict[str, tuple[str, str]] = {}  # name -> (form, citation)
    for regex, form in ((_MINFORM_SOP_RE, "sop"), (_MINFORM_POS_RE, "pos")):
        for m in regex.finditer(spec.raw):
            minform[m.group(1)] = (form, _sentence_around(spec.raw, m.start(), m.end()))
    if not minform:
        return ir

    def guard_for(dec: int) -> str:
        return _guard(
            {inputs[i]: (dec >> (n - 1 - i)) & 1 for i in range(n)}.items()
        )

    overridden: list[str] = []
    for sig in ir.get("output_signals", []):
        name = sig.get("specs", {}).get("signal_name", "")
        entry = minform.get(name)
        if entry is None:
            continue
        if (sig.get("hardware_type") or {}).get("logic_style") != "combinational":
            continue  # mislabeled style — leave for the audit to flag
        form, citation = entry
        resolve = _resolve_dc_sop if form == "sop" else _resolve_dc_pos
        res = resolve(set(output1), set(dc), n)
        if res is None:
            continue
        forced_1, _forced_0, _free = res
        cmds = [
            {
                "condition": guard_for(dec),
                "action": f"{name} = 1",
                "spec_citation": citation,
            }
            for dec in sorted(output1 | forced_1)
        ]
        cmds.append(
            {"condition": "default", "action": f"{name} = 0", "spec_citation": citation}
        )
        sig["guarded_commands"] = cmds
        overridden.append(name)

    if overridden:
        print(
            f"  [minform_override] Rewrote GCAs of {', '.join(overridden)} "
            f"from QM-resolved truth table."
        )
    return ir


def extract_table_facts(spec_text: str) -> str | None:
    """Return a prompt-injectable facts block for a fully-parsed truth table, or None when
    the spec contains no completely-parseable table.
    """
    spec = ParsedSpec(spec_text)
    if not spec.input_port_order:
        return None

    expanded: set[str] = set(spec.input_port_names)
    for name in spec.input_port_order:
        width = spec.port_widths.get(name)
        if isinstance(width, int) and width > 1:
            for bit in range(width):
                expanded.add(f"{name}[{bit}]")

    for extractor in (
        lambda: _facts_from_kmap(spec, expanded),
        lambda: _facts_from_mux_vector(spec, expanded),
        lambda: _facts_from_decimal_tt(spec),
    ):
        try:
            block = extractor()
        except Exception:
            block = None  # a facts block is an optimization — never fatal
        if block:
            return block
    return None
