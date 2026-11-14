# Layer 5 — Generic RTL design rules (IR-level).

from __future__ import annotations

import re

from ._audit_common import make_item, _DEFAULT_GUARDS

_IDENT_RE = re.compile(r"\b[a-zA-Z_][a-zA-Z0-9_]*\b")
# A bare blocking assignment: '=' not part of ==, !=, <=, >=.
_BLOCKING_ASSIGN_RE = re.compile(r"(?<![<>=!])=(?!=)")


def _iter_driven(ir: dict):
    for key in ("output_signals", "internal_signals"):
        for sig in ir.get(key, []):
            yield sig


def _commands_of(sig: dict) -> list[tuple[str, str]]:
    """Return (condition, action) pairs for every guarded command on sig."""
    return [
        (c.get("condition", ""), c.get("action", ""))
        for c in sig.get("guarded_commands", [])
    ]


# --- R2/R3 — notation consistency: assignment symbol must match logic_style ---

def rule_operator_consistency(ir: dict) -> list[dict]:
    violations: list[dict] = []
    for sig in _iter_driven(ir):
        name = sig.get("specs", {}).get("signal_name", "?")
        style = (sig.get("hardware_type") or {}).get("logic_style", "")
        for i, (_guard, action) in enumerate(_commands_of(sig)):
            if not _guard or not action:
                continue
            expr = f"{_guard} : {action}"
            if style in ("combinational", "latch") and "<=" in action:
                violations.append(make_item(
                    5, "error", "gca_operator_style_mismatch",
                    f"Signal '{name}' is {style} but command {i} uses "
                    f"non-blocking '<=': {expr!r}. Combinational/latch logic "
                    f"must use blocking '='.",
                    signal=name, command_index=i, gca_expression=expr,
                ))
            elif style == "sequential" and "<=" not in action \
                    and _BLOCKING_ASSIGN_RE.search(action):
                violations.append(make_item(
                    5, "error", "gca_operator_style_mismatch",
                    f"Signal '{name}' is sequential but command {i} uses "
                    f"blocking '=': {expr!r}. Sequential logic must use "
                    f"non-blocking '<='.",
                    signal=name, command_index=i, gca_expression=expr,
                ))
    return violations


# --- R4 — combinational signals need a default / complete coverage (anti-latch) ---

def _normalize_guard(g: str) -> str:
    return re.sub(r"\s+", "", g)


_COMPLEMENT_OPS = [("==", "!="), ("<", ">="), (">", "<=")]


def _is_complement_pair(a: str, b: str) -> bool:
    """True when two guards are literal complements: !g vs g, or a single relational
    operator flipped (x==0 vs x!=0, cnt<N vs cnt>=N).
    """
    a, b = _normalize_guard(a), _normalize_guard(b)
    if b in (f"!{a}", f"!({a})") or a in (f"!{b}", f"!({b})"):
        return True
    for op, inv in _COMPLEMENT_OPS:
        for x, y in ((op, inv), (inv, op)):
            if x in a and a.replace(x, y, 1) == b:
                return True
    return False


# --- Exhaustive coverage proof

_MAX_ENUM_BITS = 14
_SIZED_LIT_RE = re.compile(r"(?:\d+)?'([bdohBDOH])([0-9a-fA-F_]+)")
_RANGE_SEL_RE = re.compile(r"\b([A-Za-z_]\w*)\s*\[\s*(\d+)\s*:\s*(\d+)\s*\]")
_BIT_SEL_RE = re.compile(r"\b([A-Za-z_]\w*)\s*\[\s*(\d+)\s*\]")
_PY_SAFE_RE = re.compile(r"^[\w\s()<>=!&|^~+\-*%]*$")
_BASE = {"b": 2, "d": 10, "o": 8, "h": 16}


def _guard_to_py(guard: str) -> str | None:
    """Translate one Verilog-style guard into a Python expression over the identifiers it
    reads, or None when any construct is unsupported.
    """
    g = guard.strip()
    if g.lower() in _DEFAULT_GUARDS:
        return "True"
    g = _SIZED_LIT_RE.sub(
        lambda m: str(int(m.group(2).replace("_", ""), _BASE[m.group(1).lower()])), g)
    g = _RANGE_SEL_RE.sub(
        lambda m: f"(({m.group(1)}>>{m.group(3)})&{(1 << (int(m.group(2)) - int(m.group(3)) + 1)) - 1})"
        if int(m.group(2)) >= int(m.group(3)) else m.group(0), g)
    g = _BIT_SEL_RE.sub(lambda m: f"(({m.group(1)}>>{m.group(2)})&1)", g)
    if "[" in g or "]" in g or "'" in g:
        return None
    if "~" in g:
        return None  # Python ~ is arithmetic NOT — wrong for 1-bit signals
    g = g.replace("&&", " and ").replace("||", " or ")
    g = re.sub(r"(?<![=!<>])!(?!=)", " not ", g)
    if not _PY_SAFE_RE.match(g):
        return None
    return g


def _signal_widths(ir: dict) -> dict[str, int]:
    widths: dict[str, int] = {}
    for key in ("input_signals", "output_signals", "internal_signals"):
        for sig in ir.get(key, []):
            sp = sig.get("specs", {})
            if isinstance(sp.get("width"), int):
                widths[sp.get("signal_name", "")] = sp["width"]
    return widths


def _coverage_verdict(guards: list[str], ir: dict):
    """('covered', None) | ('hole', counterexample) | ('unknown', None)."""
    py_guards = [_guard_to_py(g) for g in guards]
    if any(p is None for p in py_guards):
        return "unknown", None
    names: set[str] = set()
    for p in py_guards:
        names |= {t for t in _IDENT_RE.findall(p) if t not in ("and", "or", "not")}
    widths = _signal_widths(ir)
    if not all(n in widths for n in names):
        return "unknown", None
    order = sorted(names)
    if sum(widths[n] for n in order) > _MAX_ENUM_BITS:
        return "unknown", None
    try:
        compiled = [compile(p, "<guard>", "eval") for p in py_guards]
        total = 1
        for n in order:
            total *= 1 << widths[n]
        for combo in range(total):
            ctx, shift = {}, combo
            for n in order:
                ctx[n] = shift & ((1 << widths[n]) - 1)
                shift >>= widths[n]
            if not any(eval(c, {"__builtins__": {}}, dict(ctx)) for c in compiled):
                return "hole", ctx
    except Exception:
        return "unknown", None
    return "covered", None


# Strip assignment TARGETS from an action so the loop detector only sees the values
# being READ.
_LHS_RE = re.compile(
    r"(^|[;,])\s*[A-Za-z_]\w*\s*(\[[^\]]*\])?\s*(<=|(?<![<>=!])=(?!=))"
)


def _reads_of(action: str) -> str:
    return _LHS_RE.sub(r"\1", action)


def rule_latch_guard(ir: dict) -> list[dict]:
    """WARNING when a combinational signal has no obvious catch-all."""
    warnings: list[dict] = []
    for sig in _iter_driven(ir):
        style = (sig.get("hardware_type") or {}).get("logic_style", "")
        if style != "combinational":
            continue  # latches intentionally hold; sequential regs hold by design
        name = sig.get("specs", {}).get("signal_name", "?")
        if any("index_var" in c for c in sig.get("guarded_commands", [])):
            continue  # per-index logic — coverage semantics differ
        guards = []
        for guard, action in _commands_of(sig):
            if not guard or not action:
                continue
            guards.append(guard)
        if not guards:
            continue
        if any(g.lower() in _DEFAULT_GUARDS for g in guards):
            continue
        if len(guards) == 2 and _is_complement_pair(guards[0], guards[1]):
            continue  # literal complement pair — fully covered
        verdict, example = _coverage_verdict(guards, ir)
        if verdict == "covered":
            continue  # exhaustive proof: every input combination fires a guard
        if verdict == "hole":
            combo = ", ".join(f"{k}={v}" for k, v in sorted(example.items()))
            warnings.append(make_item(
                5, "warning", "comb_missing_default",
                f"Combinational signal '{name}' has a PROVEN coverage hole: "
                f"no guard fires when {combo} — synthesis infers a latch for "
                f"that case. Add a final 'default : {name} = 0' (or the "
                f"appropriate value).",
                signal=name, counterexample=example,
            ))
        else:
            warnings.append(make_item(
                5, "warning", "comb_missing_default",
                f"Combinational signal '{name}' has no default/catch-all "
                f"command and its guards are not an obvious complement pair — "
                f"uncovered input combinations would infer a latch in "
                f"synthesis. Add a final 'default : {name} = 0' (or the "
                f"appropriate value).",
                signal=name,
            ))
    return warnings


# --- R6 — combinational loop detection (dependency-graph cycle search) ---

def _self_read_before_write(name: str, guard: str, action: str) -> bool:
    esc = re.escape(name)
    strip_indexed = lambda s: re.sub(rf"\b{esc}\s*\[[^\]]*\]", " ", s)
    whole_read = lambda s: re.search(rf"\b{esc}\b", strip_indexed(s)) is not None
    if whole_read(guard):
        return True  # guard evaluates before any write of this command
    written = False
    for seg in re.split(r"[;,]", action):
        m = re.search(rf"(?:^|:)\s*{esc}\s*(?:\[[^\]]*\])?\s*(?:<=|=)(?!=)", seg)
        rhs = seg[m.end():] if m else seg
        if not written and whole_read(rhs):
            return True
        if m:
            written = True
    return False


def rule_comb_loop(ir: dict) -> list[dict]:
    comb_names: set[str] = set()
    for sig in _iter_driven(ir):
        if (sig.get("hardware_type") or {}).get("logic_style") == "combinational":
            n = sig.get("specs", {}).get("signal_name", "")
            if n:
                comb_names.add(n)
    if not comb_names:
        return []

    edges: dict[str, set[str]] = {n: set() for n in comb_names}
    for sig in _iter_driven(ir):
        name = sig.get("specs", {}).get("signal_name", "")
        if name not in comb_names:
            continue
        # Reduction idiom (fix4-p2)
        _has_zero_init = any(
            re.fullmatch(rf"\s*{re.escape(name)}\s*(?:\[[^\]]*\])?\s*=\s*"
                         rf"(?:0|1'b0|'0|\{{[^}}]*1'b0[^}}]*\}})\s*",
                         c.get("action", ""))
            for c in sig.get("guarded_commands", [])
        )
        for cmd in sig.get("guarded_commands", []):
            guard = cmd.get("condition", "")
            action = cmd.get("action", "")
            if not guard or not action:
                continue
            guard_reads = guard if guard.lower() not in _DEFAULT_GUARDS else ""
            # Cross-signal edges: any read of another comb signal.
            for tok in _IDENT_RE.findall(guard_reads + " " + _reads_of(action)):
                if tok in comb_names and tok != name:
                    edges[name].add(tok)
            # Self-edge: only a READ-BEFORE-WRITE of the whole vector.
            if _self_read_before_write(name, guard_reads, action):
                if "index_var" in cmd and _has_zero_init:
                    continue  # reduction idiom — exempt
                edges[name].add(name)

    violations: list[dict] = []
    # DFS cycle detection with path reporting
    WHITE, GRAY, BLACK = 0, 1, 2
    color = {n: WHITE for n in comb_names}
    reported: set[frozenset] = set()

    def dfs(node: str, path: list[str]) -> None:
        color[node] = GRAY
        path.append(node)
        for nxt in sorted(edges[node]):
            if color[nxt] == GRAY:
                cycle = path[path.index(nxt):] + [nxt]
                key = frozenset(cycle)
                if key not in reported:
                    reported.add(key)
                    violations.append(make_item(
                        5, "error", "combinational_loop",
                        f"Combinational loop: {' -> '.join(cycle)}. A signal "
                        f"with no storage cannot depend on itself in the same "
                        f"cycle — break the loop with a registered "
                        f"(sequential) stage or restructure the logic.",
                        signal=cycle[0], loop_path=cycle,
                    ))
            elif color[nxt] == WHITE:
                dfs(nxt, path)
        path.pop()
        color[node] = BLACK

    for n in sorted(comb_names):
        if color[n] == WHITE:
            dfs(n, [])
    return violations


# --- R7 — parametric index expressions stay inside the declared range ---

# Arithmetic on the loop variable only — no names, calls, or attribute access.
_INDEX_EXPR_RE = re.compile(r"^[\w\s+\-*/()]+$")


def _indexable_extent(sig: dict) -> int | None:
    """Number of selectable elements for `name[...]`, or None if unknown."""
    specs = sig.get("specs", {})
    if isinstance(specs.get("depth"), int):
        return specs["depth"]
    if isinstance(specs.get("width"), int):
        return specs["width"]
    return None


def rule_loop_index_range(ir: dict) -> list[dict]:
    extents: dict[str, int] = {}
    for key in ("input_signals", "output_signals", "internal_signals"):
        for sig in ir.get(key, []):
            extent = _indexable_extent(sig)
            name = sig.get("specs", {}).get("signal_name")
            if extent is not None and isinstance(name, str):
                extents[name] = extent

    violations: list[dict] = []
    for sig in _iter_driven(ir):
        for cmd in sig.get("guarded_commands", []):
            if not all(k in cmd for k in ("index_var", "range_from", "range_to")):
                continue
            var, lo, hi = cmd["index_var"], cmd["range_from"], cmd["range_to"]
            if not (isinstance(lo, int) and isinstance(hi, int)):
                continue
            text = f"{cmd.get('condition', '')} {cmd.get('action', '')}"
            for name, expr in re.findall(r"(\w+)\s*\[\s*([^\]:]+?)\s*\]", text):
                if name not in extents:
                    continue
                if not re.search(rf"\b{re.escape(var)}\b", expr):
                    continue
                if not _INDEX_EXPR_RE.match(expr):
                    continue
                try:
                    # Monotonic in the loop variable for the affine forms that occur
                    # here (i, i+k, i-k, k-i), so the endpoints bound it.
                    reached = [eval(expr, {"__builtins__": {}}, {var: lo}),   # noqa: S307
                               eval(expr, {"__builtins__": {}}, {var: hi})]   # noqa: S307
                except Exception:
                    continue
                if not all(isinstance(v, int) for v in reached):
                    continue
                low, high = min(reached), max(reached)
                if low < 0 or high > extents[name] - 1:
                    violations.append(make_item(
                        5, "error", "loop_index_out_of_range",
                        f"Signal '{sig.get('specs', {}).get('signal_name')}' has a "
                        f"parametric command over {var} = {lo}..{hi} that indexes "
                        f"{name}[{expr}], reaching {low}..{high}; '{name}' declares "
                        f"only indexes 0..{extents[name] - 1}.",
                        signal=sig.get("specs", {}).get("signal_name"),
                    ))
    return violations


# --- R8 — no bit-select above the destination width ---

_INLINE_ARITH_EXTRACT_RE = re.compile(
    r"\(([^()]*[+\-][^()]*)\)\s*(?:>>\s*(\d+)|\[\s*(\d+)\s*\])"
)


def rule_truncated_arith_extract(ir: dict) -> list[dict]:
    widths = _signal_widths(ir)
    violations: list[dict] = []
    for sig in _iter_driven(ir):
        name = sig.get("specs", {}).get("signal_name", "")
        dst_width = widths.get(name)
        if dst_width is None:
            continue
        for _condition, action in _commands_of(sig):
            for match in _INLINE_ARITH_EXTRACT_RE.finditer(action):
                bit = match.group(2) or match.group(3)
                # Only an extraction at or above the destination's width is lost
                if int(bit) < dst_width:
                    continue
                violations.append(make_item(
                    5, "error", "truncated_arith_extract",
                    f"Signal '{name}' is {dst_width} bit(s) wide and takes bit "
                    f"{bit} of the inline expression '({match.group(1)})'. "
                    f"Verilog sizes that expression to the destination, so the "
                    f"bit is discarded before it can be selected and the result "
                    f"is always 0.",
                    signal=name,
                ))
    return violations


# --- Rule registry ---

_RULES = [
    rule_operator_consistency,  # R2/R3
    rule_latch_guard,  # R4
    rule_comb_loop,  # R6
    rule_loop_index_range,  # R7
    rule_truncated_arith_extract,  # R8
]


def layer5_rtl_rules(ir: dict) -> list[dict]:
    items: list[dict] = []
    for rule in _RULES:
        items.extend(rule(ir))
    return items
