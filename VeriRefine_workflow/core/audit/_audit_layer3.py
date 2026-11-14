# Layer 3 — IR consistency sub-checks.
import json
import re

from ._audit_common import (
    VERILOG_KEYWORDS, NON_STATE_CAPS, _DEFAULT_GUARDS,
    make_item, all_ir_signals, ParsedSpec,
    _parse_conjunction_guard,
    _eval_guard_at, _eval_gca_at,
    _parse_kmap, _parse_kmap_mux_vector, _parse_decimal_tt,
)

# --- Layer 3 — consistency sub-checks (called by layer3_consistency) ---

def _l3_module_header(
    ir: dict,
    spec: ParsedSpec,
    expected_module_name: str | None,
) -> list[dict]:
    """Module-name mismatch and reset-signal reference checks."""
    violations: list[dict] = []
    ir_module = ir.get("module_name", "")
    if ir_module:
        if expected_module_name:
            # Testbench DUT name is authoritative (e.g. VerilogEval TopModule).
            if ir_module != expected_module_name:
                violations.append(make_item(
                    3, "error", "module_name_mismatch",
                    f"IR module_name '{ir_module}' does not match testbench DUT "
                    f"name '{expected_module_name}'",
                    ir_module_name=ir_module,
                    spec_module_name=spec.module_name,
                ))
        else:
            # No testbench available: fall back to substring check against spec.
            if ir_module not in spec.raw:
                violations.append(make_item(
                    3, "error", "module_name_mismatch",
                    f"IR module_name '{ir_module}' does not appear in design_description.txt",
                    ir_module_name=ir_module,
                    spec_module_name=spec.module_name,
                ))

    # --- Layer 3g — Reset signal reference check ---
    _input_signal_names: set[str] = {
        s.get("specs", {}).get("signal_name", "")
        for s in ir.get("input_signals", [])
    }
    _input_signal_names.discard("")

    # Collect all signal names used as clocks across the IR.
    _clock_signal_names: set[str] = set()
    for _k3g in ("input_signals", "output_signals", "internal_signals"):
        for _s3g in ir.get(_k3g, []):
            _cd3g = (_s3g.get("hardware_type") or {}).get("clock_domain")
            if isinstance(_cd3g, dict):
                _ck3g = _cd3g.get("clock", "")
                if _ck3g:
                    _clock_signal_names.add(_ck3g)

    for _key_rb in ("output_signals", "internal_signals"):
        for _sig_rb in ir.get(_key_rb, []):
            _sn_rb = _sig_rb.get("specs", {}).get("signal_name", "?")
            _rb = (_sig_rb.get("hardware_type") or {}).get("reset_behavior")
            if not _rb:
                continue
            _rst_sig = _rb.get("reset_signal")
            if not _rst_sig:
                continue
            if _rst_sig not in _input_signal_names:
                violations.append(make_item(
                    3, "error", "undeclared_reset_signal",
                    f"Signal '{_sn_rb}' reset_behavior references reset_signal "
                    f"'{_rst_sig}' which is not declared in input_signals. "
                    f"If the spec declares a reset port, add '{_rst_sig}' to "
                    f"input_signals. If no reset port exists in the spec's "
                    f"declared port list, set reset_behavior to null — the RTL "
                    f"generator emits 'initial {_sn_rb} = 0' automatically.",
                    signal=_sn_rb,
                    reset_signal=_rst_sig,
                ))
            elif _rst_sig in _clock_signal_names:
                violations.append(make_item(
                    3, "error", "clock_used_as_reset_signal",
                    f"Signal '{_sn_rb}' reset_behavior.reset_signal is '{_rst_sig}', "
                    f"which is a clock signal (used in clock_domain.clock). "
                    f"A clock signal cannot serve as a reset — they are orthogonal. "
                    f"If no reset port exists in the spec's declared port list, "
                    f"set reset_behavior to null — the RTL generator emits "
                    f"'initial {_sn_rb} = 0' automatically.",
                    signal=_sn_rb,
                    reset_signal=_rst_sig,
                ))
    return violations


def _l3_gca_guards(
    ir: dict,
    spec: ParsedSpec,
) -> list[dict]:
    """GCA guard quality: unknown identifiers, OR guards, omitted inputs, negated conj.
    """
    violations: list[dict] = []
    ir_signal_names = set(all_ir_signals(ir).keys())
    fsm_states = spec.fsm_state_candidates()
    # Declared parameters (module params AND localparam state encodings) are legal
    # identifiers in any condition/action
    param_names = {
        p.get("name", "")
        for p in ir.get("parameters", [])
        if isinstance(p, dict)
    }
    param_names.discard("")
    for key in ("output_signals", "internal_signals"):
        for sig in ir.get(key, []):
            name = sig.get("specs", {}).get("signal_name", "?")
            commands = sig.get("guarded_commands", [])

            def _check_expr(expr: str, cmd_label, extra_known: set[str] = frozenset()) -> None:
                tokens = set(re.findall(r"\b([a-zA-Z_][a-zA-Z0-9_]*)\b", expr))
                unknown = (
                    tokens
                    - ir_signal_names
                    - param_names
                    - VERILOG_KEYWORDS
                    - fsm_states
                    - NON_STATE_CAPS
                    - extra_known
                )
                # Single-letter lowercase unknowns are loop indices used without
                # index_var metadata
                index_like = {
                    u for u in unknown
                    if len(u) == 1 and u.islower()
                }
                for u in sorted(index_like):
                    violations.append(make_item(
                        3, "error", "undeclared_index_identifier",
                        f"Identifier '{u}' in GCA of '{name}' (cmd {cmd_label}) "
                        f"looks like a loop index, but the command declares no "
                        f"index_var. Either add index_var/range_from/range_to "
                        f"to make this a parametric command, or replace '{u}' "
                        f"with a declared signal/parameter.",
                        signal=name,
                        command_index=cmd_label,
                        unknown_identifier=u,
                        gca_expression=expr,
                    ))
                unknown = {
                    u for u in unknown
                    if not u.isupper()
                    and len(u) > 1
                    and not u[0].isdigit()
                }
                for u in sorted(unknown):
                    violations.append(make_item(
                        3, "warning", "unknown_gca_identifier",
                        f"Identifier '{u}' in GCA expression of '{name}' "
                        f"(cmd {cmd_label}) is not an IR signal name or known keyword",
                        signal=name,
                        command_index=cmd_label,
                        unknown_identifier=u,
                        gca_expression=expr,
                    ))

            for i, cmd in enumerate(commands):
                _idx_known = {cmd.get("index_var", ""), cmd.get("index_var2", ""),
                              cmd.get("index_var3", "")}
                _idx_known.discard("")
                expr = f"{cmd.get('condition', '')} {cmd.get('action', '')}"
                _check_expr(
                    expr,
                    i,
                    extra_known=_idx_known,
                )

    # --- Layer 3b — Combinational 1-bit output GCA guard quality ---
    all_input_names: set[str] = {
        s.get("specs", {}).get("signal_name", "")
        for s in ir.get("input_signals", [])
    }
    all_input_names.discard("")

    # Parameter-expression widths (e.g. "N", "WIDTH-1") are schema-legal strings.
    total_input_bits = sum(
        w for w in (
            s.get("specs", {}).get("width", 1)
            for s in ir.get("input_signals", [])
        )
        if isinstance(w, int)
    )

    # Guard-quality rules apply to small K-map / truth-table input spaces only.
    if 3 <= total_input_bits <= 8:
        for sig in ir.get("output_signals", []) + ir.get("internal_signals", []):
            hw = sig.get("hardware_type", {})
            if hw.get("logic_style") != "combinational":
                continue
            if sig.get("specs", {}).get("width", 0) != 1:
                continue

            sig_name = sig.get("specs", {}).get("signal_name", "?")
            cmds     = [c for c in sig.get("guarded_commands", []) if "index_var" not in c]

            for i, cmd in enumerate(cmds):
                guard = cmd.get("condition", "").strip()
                if not guard:
                    continue

                if guard.lower() in _DEFAULT_GUARDS:
                    continue

                # ERROR: OR operator in guard — forces one-term-per-combination style
                if "||" in guard:
                    violations.append(make_item(
                        3, "error", "comb_gca_or_in_guard",
                        f"Combinational output '{sig_name}' GCA cmd {i}: guard "
                        f"contains '||'. Split into one separate GCA term per "
                        f"input combination; never use OR inside a guard.",
                        signal=sig_name,
                        command_index=i,
                        offending_guard=guard,
                    ))
                    continue

                # WARNING: guard omits one or more input variables
                parsed = _parse_conjunction_guard(guard, all_input_names)
                if parsed is not None:
                    missing = all_input_names - set(parsed.keys())
                    if missing:
                        violations.append(make_item(
                            3, "warning", "comb_gca_omits_inputs",
                            f"Combinational output '{sig_name}' GCA cmd {i}: guard "
                            f"does not mention input(s) {sorted(missing)} — this term "
                            f"fires for 2^{len(missing)} combinations; verify all "
                            f"covered combinations produce output=1.",
                            signal=sig_name,
                            command_index=i,
                            omitted_inputs=sorted(missing),
                        ))

    # --- Layer 3b-ext — Negated-conjunction guard check (all signals) ---
    def _is_single_negated_expr(guard: str) -> bool:
        """True iff guard is exactly !(inner_expr) — one negation wrapping the whole thing.
        """
        s = guard.lstrip()
        if not s.startswith('!('):
            return False
        depth = 0
        for i, ch in enumerate(s):
            if ch == '(':
                depth += 1
            elif ch == ')':
                depth -= 1
                if depth == 0:
                    return s[i + 1:].strip() == ''
        return False

    for sig in ir.get("output_signals", []) + ir.get("internal_signals", []):
        sig_name_nc = sig.get("specs", {}).get("signal_name", "?")
        cmds_nc = [c for c in sig.get("guarded_commands", []) if "index_var" not in c]
        n_cmds_nc = len(cmds_nc)
        for i_nc, cmd_nc in enumerate(cmds_nc):
            guard_nc = cmd_nc.get("condition", "").strip()
            if not guard_nc:
                continue
            if guard_nc.lower() in _DEFAULT_GUARDS:
                continue
            # Flag only single-negation guards: !(A && B) — NOT !(A) && !(B).
            if not _is_single_negated_expr(guard_nc):
                continue
            # Check that the inner expression contains && or || (i.e. it IS compound)
            inner = guard_nc.lstrip()[2:-1]  # strip leading !( and trailing )
            if "&&" not in inner and "||" not in inner:
                continue
            # Skip if this is the LAST command: !(complex_guard) at the end is a valid
            # catch-all equivalent to 'true'.
            if i_nc == n_cmds_nc - 1:
                continue
            violations.append(make_item(
                3, "error", "gca_negated_conj_guard",
                f"Signal '{sig_name_nc}' GCA cmd {i_nc}: guard '{guard_nc}' uses "
                f"a negated conjunction/disjunction. By De Morgan's law this expands "
                f"to an OR expression that fires for MANY combinations — it will "
                f"override all more-specific guards listed below it. "
                f"REMOVE this guard. Use 'true : {sig_name_nc} <op> 0' (or the "
                f"appropriate default value) as the LAST command in the list instead.",
                signal=sig_name_nc,
                command_index=i_nc,
                offending_guard=guard_nc,
            ))

    return violations


def _l3_comb_spec(
    ir: dict,
    spec: ParsedSpec,
) -> tuple:
    """K-map, mux-vector, and decimal truth-table verification (spec only)."""
    violations: list[dict] = []
    kmap_result = None
    dt_result = None
    all_input_names: set[str] = {
        s.get("specs", {}).get("signal_name", "")
        for s in ir.get("input_signals", [])
    }
    all_input_names.discard("")
    # --- Layer 3c — K-map cell-level verification ---
    all_input_names_expanded: set[str] = set(all_input_names)
    for s in ir.get("input_signals", []):
        name  = s.get("specs", {}).get("signal_name", "")
        width = s.get("specs", {}).get("width", 1)
        if name and isinstance(width, int) and width > 1:
            for bit in range(width):
                all_input_names_expanded.add(f"{name}[{bit}]")

    kmap_result = _parse_kmap(spec.raw, all_input_names_expanded)
    if kmap_result is not None:
        _var_order, truth_table = kmap_result
        for sig in ir.get("output_signals", []) + ir.get("internal_signals", []):
            hw = sig.get("hardware_type", {})
            if hw.get("logic_style") != "combinational":
                continue
            if sig.get("specs", {}).get("width", 0) != 1:
                continue
            sig_name = sig.get("specs", {}).get("signal_name", "?")
            commands = [c for c in sig.get("guarded_commands", []) if "index_var" not in c]
            for key, expected in truth_table.items():
                if expected == "d":
                    continue
                var_assignment = dict(key)
                actual, firing_expr = _eval_gca_at(commands, var_assignment)
                if actual != expected:
                    assignment_str = ", ".join(
                        f"{k}={v}" for k, v in sorted(var_assignment.items())
                    )
                    guard_str = " && ".join(
                        f"{'!' if v == 0 else ''}{k}"
                        for k, v in sorted(var_assignment.items())
                    )
                    if actual == 1 and firing_expr:
                        # A specific command is firing with wrong value — tell model
                        # exactly which expression to change, not to add a new one.
                        fix_msg = (
                            f"Change the existing command "
                            f"'{firing_expr}' → '{guard_str} : {sig_name} = 0'. "
                            f"Do NOT add a new command for this cell."
                        )
                    else:
                        # Missing command — tell model to add it.
                        fix_msg = (
                            f"Add command: '{guard_str} : {sig_name} = 1'."
                        )
                    violations.append(make_item(
                        3, "error", "kmap_cell_mismatch",
                        f"K-map cell ({assignment_str}): output '{sig_name}' "
                        f"should be {expected} but GCA produces {actual}. {fix_msg}",
                        signal=sig_name,
                        expected_value=expected,
                        actual_value=actual,
                        var_assignment=dict(key),
                    ))

    # --- Layer 3c-ext — K-map mux-vector verification ---
    mux_kmap_result = _parse_kmap_mux_vector(spec.raw, all_input_names_expanded)
    if mux_kmap_result is not None:
        _row_vars, truth_by_mux_index = mux_kmap_result

        def _eval_bit_gca(commands: list[dict], sig_name: str, bit_idx: int, ctx: dict[str, int]) -> tuple[int, str | None]:
            bit_assign_re = re.compile(
                rf"\b{re.escape(sig_name)}\[{bit_idx}\]\s*=\s*(?:1'b)?([01])\b"
            )
            for cmd in commands:
                guard = cmd.get("condition", "").strip()
                action = cmd.get("action", "").strip()
                if not guard or not action:
                    continue
                m = bit_assign_re.search(action)
                if not m:
                    continue
                expr = f"{guard} : {action}"
                fires = True if guard.lower() in _DEFAULT_GUARDS else _eval_guard_at(guard, ctx)
                if fires:
                    return int(m.group(1)), expr
            return 0, None

        for sig in ir.get("output_signals", []) + ir.get("internal_signals", []):
            hw = sig.get("hardware_type", {})
            if hw.get("logic_style") != "combinational":
                continue
            specs = sig.get("specs", {})
            sig_name = specs.get("signal_name", "?")
            width = specs.get("width", 1)
            if not isinstance(width, int) or width <= 1:
                continue
            if not re.search(rf"\b{re.escape(sig_name)}\s*\[", spec.raw):
                continue
            commands = [c for c in sig.get("guarded_commands", []) if "index_var" not in c]
            for bit_idx, truth_table in sorted(truth_by_mux_index.items()):
                if bit_idx >= width:
                    continue
                for key, expected in truth_table.items():
                    if expected == "d":
                        continue
                    var_assignment = dict(key)
                    actual, firing_expr = _eval_bit_gca(commands, sig_name, bit_idx, var_assignment)
                    if actual == expected:
                        continue
                    assignment_str = ", ".join(
                        f"{k}={v}" for k, v in sorted(var_assignment.items())
                    )
                    guard_str = " && ".join(
                        f"{'!' if v == 0 else ''}{k}"
                        for k, v in sorted(var_assignment.items())
                    )
                    if actual == 1 and firing_expr:
                        fix_msg = (
                            f"Change existing command '{firing_expr}' → "
                            f"'{guard_str} : {sig_name}[{bit_idx}] = 0'."
                        )
                    else:
                        fix_msg = (
                            f"Add command: '{guard_str} : {sig_name}[{bit_idx}] = 1'."
                        )
                    violations.append(make_item(
                        3, "error", "kmap_mux_vector_mismatch",
                        f"K-map mux column with binary value {bit_idx} maps to "
                        f"'{sig_name}[{bit_idx}]'. For row ({assignment_str}), "
                        f"'{sig_name}[{bit_idx}]' should be {expected} but GCA "
                        f"produces {actual}. {fix_msg}",
                        signal=sig_name,
                        bit_index=bit_idx,
                        expected_value=expected,
                        actual_value=actual,
                        var_assignment=dict(key),
                    ))

    # --- Layer 3d — Decimal-specified truth table verification ---
    dt_result = None  # set inside the block only when the spec matches
    if kmap_result is None:
        all_single_bit = all(
            s.get("specs", {}).get("width", 1) == 1
            for s in ir.get("input_signals", [])
        )
        if all_single_bit and all_input_names:
            dt_result = _parse_decimal_tt(spec.raw)
            if dt_result is not None:
                output1_decimals, dc_decimals = dt_result
                input_names_ordered = [
                    s.get("specs", {}).get("signal_name", "")
                    for s in ir.get("input_signals", [])
                ]
                input_names_ordered = [n for n in input_names_ordered if n]
                n = len(input_names_ordered)
                max_dec = max(output1_decimals | dc_decimals | {0})
                if n > 0 and n <= 12 and max_dec < 2 ** n:
                    for dec in range(2 ** n):
                        if dec in dc_decimals:
                            continue
                        expected = 1 if dec in output1_decimals else 0
                        var_assignment = {
                            input_names_ordered[i]: (dec >> (n - 1 - i)) & 1
                            for i in range(n)
                        }
                        for sig in ir.get("output_signals", []) + ir.get("internal_signals", []):
                            hw = sig.get("hardware_type", {})
                            if hw.get("logic_style") != "combinational":
                                continue
                            if sig.get("specs", {}).get("width", 0) != 1:
                                continue
                            sig_name = sig.get("specs", {}).get("signal_name", "?")
                            commands = [c for c in sig.get("guarded_commands", []) if "index_var" not in c]
                            actual, firing_expr = _eval_gca_at(commands, var_assignment)
                            if actual != expected:
                                assignment_str = ", ".join(
                                    f"{k}={v}" for k, v in sorted(var_assignment.items())
                                )
                                guard_str = " && ".join(
                                    f"{'!' if v == 0 else ''}{k}"
                                    for k, v in sorted(var_assignment.items())
                                )
                                # Is firing_expr a non-default command?
                                is_non_default_fire = False
                                if firing_expr:
                                    sep = re.search(r"\s:\s", firing_expr)
                                    if sep:
                                        fg = firing_expr[:sep.start()].strip().lower()
                                        is_non_default_fire = fg not in _DEFAULT_GUARDS
                                if is_non_default_fire:
                                    fix_msg = (
                                        f"Change the existing command '{firing_expr}' → "
                                        f"'{guard_str} : {sig_name} = {expected}'. "
                                        f"Do NOT add a new command for this cell."
                                    )
                                else:
                                    fix_msg = (
                                        f"Add command: '{guard_str} : {sig_name} = {expected}'."
                                    )
                                violations.append(make_item(
                                    3, "error", "decimal_tt_mismatch",
                                    f"Decimal input {dec} ({assignment_str}): output '{sig_name}' "
                                    f"should be {expected} but GCA produces {actual}. {fix_msg}",
                                    signal=sig_name,
                                    decimal_input=dec,
                                    expected_value=expected,
                                    actual_value=actual,
                                    var_assignment=var_assignment,
                                ))

    return violations, kmap_result, dt_result


def _l3_waveform(
    ir: dict,
    spec: ParsedSpec,
) -> tuple:
    """Simulation waveform consistency checks."""
    violations: list[dict] = []
    # --- Layer 3f — Simulation waveform verification ---

    def _parse_waveform(spec_text: str) -> tuple[list[str], list[dict]] | None:
        """Parse a simulation waveform table from spec text."""
        lines = spec_text.split("\n")
        header_idx: int | None = None
        col_names: list[str] = []
        for i, line in enumerate(lines):
            parts = line.split()
            if len(parts) >= 3 and "time" in parts and "clk" in parts:
                header_idx = i
                col_names = parts
                break
        if header_idx is None:
            return None

        time_re = re.compile(r"^\s*\d+ns\b")
        rows: list[dict] = []
        for line in lines[header_idx + 1:]:
            if not time_re.match(line):
                continue
            parts = line.split()
            if len(parts) < len(col_names):
                continue
            rows.append({col_names[j]: parts[j] for j in range(len(col_names))})

        signal_cols = [c for c in col_names if c not in ("time", "clk")]
        posedge_rows: list[dict] = []
        for i, row in enumerate(rows):
            if row.get("clk") != "1":
                continue
            prev_clk = rows[i - 1].get("clk") if i > 0 else "0"
            if prev_clk != "0":
                continue
            if any(row.get(c) == "x" for c in signal_cols):
                continue
            posedge_rows.append(row)
        return col_names, posedge_rows

    waveform_active = False
    wf_parsed = _parse_waveform(spec.raw)
    if wf_parsed is not None:
        wf_col_names, wf_posedge_rows = wf_parsed
        wf_signal_cols = {c for c in wf_col_names if c not in ("time", "clk")}

        # Classify IR signals as input, sequential (registered), or combinational.
        def _is_1bit(s: dict) -> bool:
            return s.get("specs", {}).get("width", 1) == 1

        wf_ir_input_names: set[str] = {
            s.get("specs", {}).get("signal_name", "")
            for s in ir.get("input_signals", [])
            if _is_1bit(s)
        } & wf_signal_cols
        wf_ir_seq_names: set[str] = {
            s.get("specs", {}).get("signal_name", "")
            for s in (ir.get("output_signals", []) + ir.get("internal_signals", []))
            if s.get("hardware_type", {}).get("logic_style") == "sequential"
            and _is_1bit(s)
        } & wf_signal_cols

        # Context vars for GCA evaluation: inputs + current registered state values.
        wf_context_names: set[str] = wf_ir_input_names | wf_ir_seq_names

        for i, row in enumerate(wf_posedge_rows):
            # Build full eval context: inputs + all sequential signals at this row
            eval_ctx: dict[str, int] = {}
            ok = True
            for col in wf_context_names:
                val = row.get(col, "x")
                if val == "x":
                    ok = False
                    break
                try:
                    eval_ctx[col] = int(val)
                except ValueError:
                    ok = False
                    break
            if not ok:
                continue

            for sig in ir.get("output_signals", []) + ir.get("internal_signals", []):
                hw       = sig.get("hardware_type", {})
                logic_st = hw.get("logic_style", "")
                specs    = sig.get("specs", {})
                sig_name = specs.get("signal_name", "?")
                if sig_name not in wf_signal_cols:
                    continue
                # Only verify 1-bit signals — multi-bit GCAs use multi-valued actions
                # incompatible with the 0/1 evaluator
                if specs.get("width", 1) != 1:
                    continue

                # var_assignment for GCA evaluation: full eval context + sig's own
                # current value (enables self-feedback guards like 'state && a && !b')
                var_assignment: dict[str, int] = dict(eval_ctx)
                cur_val = row.get(sig_name, "x")
                if cur_val != "x":
                    try:
                        var_assignment[sig_name] = int(cur_val)
                    except ValueError:
                        pass

                commands = [c for c in sig.get("guarded_commands", []) if "index_var" not in c]
                actual, _expr = _eval_gca_at(commands, var_assignment)

                # Fix-suggestion context: INPUTS ONLY for the guard hint.
                fix_items = sorted(
                    (k, v) for k, v in var_assignment.items()
                    if k in wf_ir_input_names
                )
                # input_str: show all context (inputs + state vars) except sig_name
                input_str = ", ".join(
                    f"{k}={v}" for k, v in sorted(var_assignment.items())
                    if k != sig_name
                )
                # guard_str: inputs only — LLM refines with state feedback as needed
                guard_str = " && ".join(
                    f"{'!' if v == 0 else ''}{k}" for k, v in fix_items
                )

                if logic_st == "combinational":
                    # Combinational: GCA output must match the value at this row
                    cur_int = var_assignment.get(sig_name)
                    if cur_int is None or actual == cur_int:
                        continue
                    waveform_active = True
                    fix_msg = (
                        f"Add command: '{guard_str} : {sig_name} = {cur_int}'."
                        if actual == 0
                        else f"The GCA is firing incorrectly — check which existing "
                             f"command matches ({input_str}) and change its action "
                             f"to produce {cur_int}."
                    )
                    violations.append(make_item(
                        3, "error", "waveform_comb_mismatch",
                        f"Waveform posedge at {row.get('time','?')}: combinational "
                        f"output '{sig_name}' GCA predicts {actual} but waveform "
                        f"shows {cur_int}. State/inputs: {input_str}. {fix_msg}",
                        signal=sig_name,
                        waveform_time=row.get("time", "?"),
                        expected_value=cur_int,
                        actual_value=actual,
                        var_assignment=dict(fix_items),
                    ))

                elif logic_st == "sequential":
                    # Sequential: GCA output must predict the value at the NEXT posedge
                    if i + 1 >= len(wf_posedge_rows):
                        continue
                    next_row = wf_posedge_rows[i + 1]
                    next_val = next_row.get(sig_name, "x")
                    if next_val == "x":
                        continue
                    try:
                        expected_next = int(next_val)
                    except ValueError:
                        continue
                    if actual == expected_next:
                        continue
                    waveform_active = True
                    fix_msg = (
                        f"Add command: '{guard_str} : {sig_name} <= {expected_next}'."
                        if actual == 0
                        else (
                            f"The GCA is firing incorrectly — check which existing "
                            f"command matches ({input_str}) and change its action "
                            f"or guard to produce {expected_next}."
                        )
                    )
                    violations.append(make_item(
                        3, "error", "waveform_seq_mismatch",
                        f"Waveform posedge at {row.get('time','?')}: sequential "
                        f"signal '{sig_name}' next value should be {expected_next} "
                        f"but GCA produces {actual}. "
                        f"State/inputs at this edge: {input_str}. {fix_msg}",
                        signal=sig_name,
                        waveform_time=row.get("time", "?"),
                        expected_next=expected_next,
                        actual_next=actual,
                        var_assignment=dict(fix_items),
                    ))

    return violations, waveform_active


def _l3_for_commands(
    ir: dict,
    spec: ParsedSpec,
) -> list[dict]:
    """for_commands OOB reference, boundary gap, and one-hot next-state output checks.
    """
    violations: list[dict] = []
    all_input_names: set[str] = {
        s.get("specs", {}).get("signal_name", "")
        for s in ir.get("input_signals", [])
    }
    all_input_names.discard("")
    # --- Layer 3e-pre — Out-of-bounds literal index reference check ---
    _sig_widths: dict[str, int] = {}
    for _key in ("input_signals", "output_signals", "internal_signals"):
        for _s in ir.get(_key, []):
            _specs = _s.get("specs", {})
            _n = _specs.get("signal_name", "")
            _d = _specs.get("depth")
            _bound = _d if _d is not None else _specs.get("width", 1)
            if _n and isinstance(_bound, int):
                _sig_widths[_n] = _bound

    _oob_re = re.compile(r'\b(\w+)\[(-?\d+)\]')
    _oob_seen: set[tuple] = set()  # deduplicate: (sig_name, ref, idx)
    for _sig in ir.get("output_signals", []) + ir.get("internal_signals", []):
        _sig_name = _sig.get("specs", {}).get("signal_name", "?")
        for _cmd in _sig.get("guarded_commands", []):
            _expr = f"{_cmd.get('condition', '')} {_cmd.get('action', '')}"
            for _m in _oob_re.finditer(_expr):
                _ref = _m.group(1)
                _idx = int(_m.group(2))
                if _ref not in _sig_widths:
                    continue
                _w = _sig_widths[_ref]
                if _idx < 0 or _idx >= _w:
                    _key = (_sig_name, _ref, _idx)
                    if _key in _oob_seen:
                        continue
                    _oob_seen.add(_key)
                    violations.append(make_item(
                        3, "error", "for_cmd_oob_ref",
                        f"Signal '{_sig_name}': GCA expression references "
                        f"'{_ref}[{_idx}]' which is out of bounds "
                        f"(valid index range [0:{_w-1}]). "
                        f"Out-of-range neighbours must be substituted as 0. "
                        f"Replace this for_commands entry with a scalar 'commands' "
                        f"entry for the boundary index, with the out-of-range "
                        f"reference already replaced by 0 and the expression simplified "
                        f"(terms containing the raw OOB reference = 0; "
                        f"terms containing !OOB reference = keep, factor removed).",
                        signal=_sig_name,
                        ref_signal=_ref,
                        oob_index=_idx,
                        valid_width=_w,
                    ))

    # --- Layer 3e — for_commands boundary coverage check ---
    def _compact_ranges(idxs: list[int]) -> str:
        """Compress [0, 1, 511] → '0:1, 511' for readable messages."""
        if not idxs:
            return ""
        groups: list[list[int]] = [[idxs[0]]]
        for x in idxs[1:]:
            if x == groups[-1][-1] + 1:
                groups[-1].append(x)
            else:
                groups.append([x])
        return ", ".join(
            str(g[0]) if len(g) == 1 else f"{g[0]}:{g[-1]}"
            for g in groups
        )

    for sig in ir.get("output_signals", []) + ir.get("internal_signals", []):
        specs    = sig.get("specs", {})
        sig_name = specs.get("signal_name", "?")
        # For memory arrays (specs.depth present) the per-index space is ENTRIES
        # (depth); for plain vectors it is bits (width).
        depth    = specs.get("depth")
        span     = depth if depth is not None else specs.get("width", 1)
        all_cmds = sig.get("guarded_commands", [])
        for_cmds = [c for c in all_cmds if "index_var" in c]
        scalar_cmds = [c for c in all_cmds if "index_var" not in c]

        if not for_cmds or not isinstance(span, int) or span <= 1:
            continue

        for fcmd in for_cmds:
            # Skip for_commands that already have OOB errors — the OOB error provides
            # more targeted guidance than the gap warning would.
            _fcmd_expr = f"{fcmd.get('condition', '')} {fcmd.get('action', '')}"
            _has_oob = any(
                (_sig_name, _m.group(1), int(_m.group(2))) in _oob_seen
                for _m in _oob_re.finditer(_fcmd_expr)
                if _m.group(1) in _sig_widths
                and (int(_m.group(2)) < 0 or int(_m.group(2)) >= _sig_widths[_m.group(1)])
            )
            if _has_oob:
                continue

            try:
                rf = int(fcmd.get("range_from", 0))
                rt = int(fcmd.get("range_to",   span - 1))
            except (ValueError, TypeError):
                continue  # skip symbolic range expressions (e.g. "WIDTH-1")

            if rf <= 0 and rt >= span - 1:
                continue  # full range covered — no gap

            # Collect gap indices not already covered by scalar commands
            scalar_text = " ".join(
                f"{cmd.get('condition', '')} {cmd.get('action', '')}"
                for cmd in scalar_cmds
            )
            gap_indices: list[int] = []
            for idx in list(range(rf)) + list(range(rt + 1, span)):
                # Note: no trailing \b — ] is a non-word char so \b after it never
                # fires.
                if not re.search(
                    rf"\b{re.escape(sig_name)}\[{idx}\]", scalar_text
                ):
                    gap_indices.append(idx)

            if not gap_indices:
                continue  # all gaps handled by scalar commands

            gap_str = _compact_ranges(sorted(gap_indices))
            violations.append(make_item(
                3, "warning", "for_cmd_boundary_gap",
                f"Signal '{sig_name}' (index space 0..{span - 1}): the parametric "
                f"guarded command covers i={rf}..{rt} but index(es) [{gap_str}] "
                f"have no update rule. Add scalar guarded_commands entries (no "
                f"index_var) for each uncovered index, applying the same logic "
                f"with out-of-range neighbour indices treated as 0.",
                signal=sig_name,
                for_range=[rf, rt],
                index_span=span,
                uncovered_indices=gap_indices,
            ))

    # --- Layer 3h — One-hot partial next-state output verification ---
    def _parse_onehot_assignment(spec_text: str) -> tuple[str, dict[str, int]] | None:
        m = re.search(r"\b([a-zA-Z_]\w*)\s*\[\s*(\d+)\s*:\s*0\s*\]\s*=", spec_text)
        if not m:
            return None
        vec_name = m.group(1)
        mapping: dict[str, int] = {}
        for bits, state in re.findall(r"\b([01]+)\s*\(\s*([A-Za-z_]\w*)\s*\)", spec_text):
            if bits.count("1") != 1:
                continue
            bit_idx = len(bits) - 1 - bits.index("1")
            mapping[state] = bit_idx
        return (vec_name, mapping) if mapping else None

    def _parse_arrow_transitions(spec_text: str) -> list[tuple[str, int, str]]:
        rows: list[tuple[str, int, str]] = []
        transition_re = re.compile(
            r"\b([A-Za-z_]\w*)\s*(?:\([^)]*\))?\s*--\s*([01])\s*-->\s*([A-Za-z_]\w*)"
        )
        for m in transition_re.finditer(spec_text):
            rows.append((m.group(1), int(m.group(2)), m.group(3)))
        return rows

    def _parse_requested_next_outputs(spec_text: str, vec_name: str) -> dict[str, int]:
        requests: dict[str, int] = {}
        req_re = re.compile(
            rf"\b(output\s+signal\s+)?([A-Za-z_]\w*)\s+should\s+be\s+the\s+input\s+of\s+"
            rf"state\s+flip-flop\s+{re.escape(vec_name)}\[(\d+)\]",
            re.IGNORECASE,
        )
        for m in req_re.finditer(spec_text):
            requests[m.group(2)] = int(m.group(3))
        return requests

    def _eval_simple_guard(guard: str, ctx: dict[str, int]) -> bool | None:
        g = guard.strip()
        if g.lower() in _DEFAULT_GUARDS:
            return True
        # Convert a small Verilog-like boolean expression to Python booleans.
        g = re.sub(r"\s+", " ", g)
        g = g.replace("&&", " and ").replace("||", " or ")
        g = g.replace("&", " and ").replace("|", " or ")
        g = re.sub(r"(?<![=!<>])!(?!=)", " not ", g)
        g = re.sub(r"~", " not ", g)

        refs = sorted(ctx.keys(), key=len, reverse=True)
        for ref in refs:
            g = re.sub(rf"(?<![A-Za-z0-9_]){re.escape(ref)}(?![A-Za-z0-9_])", str(bool(ctx[ref])), g)
        if re.search(r"\b[A-Za-z_]\w*(?:\[\d+\])?\b", g.replace("True", "").replace("False", "").replace("and", "").replace("or", "").replace("not", "")):
            return None
        try:
            return bool(eval(g, {"__builtins__": {}}, {}))
        except Exception:
            return None

    def _eval_output_commands(sig: dict, ctx: dict[str, int]) -> int:
        sig_name = sig.get("specs", {}).get("signal_name", "")
        for cmd in sig.get("guarded_commands", []):
            if "index_var" in cmd:
                continue  # scalar evaluation only
            guard = cmd.get("condition", "")
            action = cmd.get("action", "")
            if not guard or not action:
                continue
            fires = _eval_simple_guard(guard, ctx)
            if not fires:
                continue
            m = re.search(rf"\b{re.escape(sig_name)}\s*=\s*(?:1'b)?([01])\b", action)
            return int(m.group(1)) if m else 0
        return 0

    onehot = _parse_onehot_assignment(spec.raw)
    if onehot is not None:
        vec_name, state_to_bit = onehot
        transitions = _parse_arrow_transitions(spec.raw)
        requests = _parse_requested_next_outputs(spec.raw, vec_name)
        vec_width = max(state_to_bit.values(), default=-1) + 1
        scalar_inputs = sorted(
            n for n in all_input_names
            if n != vec_name
            and not re.search(r"clk|clock|reset|rst|areset", n, re.IGNORECASE)
        )
        if transitions and requests and len(scalar_inputs) == 1:
            trans_input = scalar_inputs[0]
            output_by_name = {
                s.get("specs", {}).get("signal_name", ""): s
                for s in ir.get("output_signals", [])
            }
            for out_name, target_bit in requests.items():
                sig = output_by_name.get(out_name)
                if sig is None:
                    continue
                mismatches: list[str] = []
                expected_terms: list[str] = []
                for src_state, bit_val, dst_state in transitions:
                    src_bit = state_to_bit.get(src_state)
                    dst_bit = state_to_bit.get(dst_state)
                    if src_bit is None or dst_bit is None:
                        continue
                    expected = 1 if dst_bit == target_bit else 0
                    if expected:
                        expected_terms.append(
                            f"{vec_name}[{src_bit}] && "
                            f"{trans_input if bit_val else '!' + trans_input}"
                        )
                    ctx = {trans_input: bit_val}
                    for bit_idx in range(vec_width):
                        ctx[f"{vec_name}[{bit_idx}]"] = 1 if bit_idx == src_bit else 0
                    actual = _eval_output_commands(sig, ctx)
                    if actual != expected:
                        mismatches.append(
                            f"{src_state} --{bit_val}--> {dst_state}: "
                            f"expected {out_name}={expected}, got {actual}"
                        )
                if mismatches:
                    violations.append(make_item(
                        3, "error", "onehot_next_state_output_mismatch",
                        f"Output '{out_name}' is the next-state input for "
                        f"{vec_name}[{target_bit}], but its GCA does not match "
                        f"the one-hot transition graph. Derive it from incoming "
                        f"transitions to states encoded by {vec_name}[{target_bit}], "
                        f"not by copying the current bit.",
                        signal=out_name,
                        vector_signal=vec_name,
                        target_bit=target_bit,
                        expected_terms=expected_terms,
                        mismatches=mismatches[:6],
                    ))

    return violations


# --- Layer 3c — BCD / packed-decimal-digit register: flat binary literal check ---

_BCD_MENTION_RE = re.compile(
    r"\bbcd\b|binary[\s-]coded decimal", re.IGNORECASE
)


def _l3_bcd_packed_digit_arithmetic(ir: dict, spec: ParsedSpec) -> list[dict]:
    violations: list[dict] = []

    if not _BCD_MENTION_RE.search(spec.raw):
        return violations

    all_sigs = ir.get("output_signals", []) + ir.get("internal_signals", [])

    # Phase 1 — identify which registers are actually BCD-packed
    bcd_names: set[str] = set()
    boundary_by_name = {
        bc.get("signal_name"): bc.get("limit_value")
        for bc in ir.get("boundary_conditions", [])
        if bc.get("signal_name")
    }
    for sig in all_sigs:
        specs_ = sig.get("specs", {})
        name   = specs_.get("signal_name", "")
        width  = specs_.get("width", 1)
        hw     = sig.get("hardware_type", {})
        if not name or hw.get("logic_style") != "sequential":
            continue
        if not isinstance(width, int) or width < 8 or width % 4 != 0:
            continue  # too narrow to hold >=2 packed BCD digits

        cmds = sig.get("guarded_commands", [])
        cited = any(
            _BCD_MENTION_RE.search(c.get("spec_citation", "") or "") for c in cmds
        )

        limit = boundary_by_name.get(name)
        decimal_bound = (
            isinstance(limit, (int, float))
            and ((int(limit) + 1) & int(limit)) != 0  # limit+1 is not a power of 2
        )

        if cited or decimal_bound:
            bcd_names.add(name)

    if not bcd_names:
        return violations

    # Phase 2 — scan every GCA in the IR
    for sig in all_sigs:
        owner = sig.get("specs", {}).get("signal_name", "?")
        cmds = sig.get("guarded_commands", [])

        for cmd in cmds:
            expr = f"{cmd.get('condition', '')} {cmd.get('action', '')}".strip()
            for bcd_name in bcd_names:
                slice_re = re.compile(
                    rf"\b{re.escape(bcd_name)}\s*\[\s*\d+\s*(?::\s*\d+\s*)?\]"
                )
                if slice_re.search(expr):
                    continue  # this expression already treats it as a digit slice

                incr_re = re.compile(
                    rf"\b{re.escape(bcd_name)}\s*<=\s*{re.escape(bcd_name)}\s*\+\s*1\b"
                )
                # Verilog sized literals are `<width>'<radix><digits>` (e.g. 8'h12,
                # 16'd0)
                sized_re = re.compile(
                    rf"\b{re.escape(bcd_name)}\s*(?:==|<=)\s*\d+'([bBoOdDhHxX])([0-9a-fA-F_]+)\b"
                )
                bare_re = re.compile(
                    rf"\b{re.escape(bcd_name)}\s*(?:==|<=)\s*(\d+)\b(?!\s*')"
                )

                hit = None
                if incr_re.search(expr):
                    hit = expr
                else:
                    sm = sized_re.search(expr)
                    if sm and sm.group(1).lower() == "d":
                        digits = sm.group(2).replace("_", "")
                        if digits.isdigit() and int(digits) > 9:
                            hit = expr
                    if hit is None:
                        bm = bare_re.search(expr)
                        if bm and int(bm.group(1)) > 9:
                            hit = expr

                if hit is not None:
                    violations.append(make_item(
                        3, "error", "bcd_signal_flat_binary_literal",
                        f"GCA of '{owner}' touches BCD-packed register '{bcd_name}' "
                        f"with a flat, un-sliced expression ('{hit}'). Any comparison, "
                        f"increment, or plain assignment (including a reset value) "
                        f"against a BCD-packed register must operate on its 4-bit "
                        f"digit slices (e.g. '{bcd_name}[3:0]', '{bcd_name}[7:4]'), and "
                        f"any literal value 10 or greater written against it must be "
                        f"the BCD-PACKED encoding of that decimal value (e.g. decimal "
                        f"12 as BCD is 8'h12, NOT the bare literal 12, which Verilog "
                        f"reads as straight binary 8'b0000_1100) — this applies "
                        f"whether the literal appears in the register's own GCA "
                        f"(including its reset value) or in another signal's GCA that "
                        f"merely reads this register.",
                        signal=owner,
                        referenced_bcd_signal=bcd_name,
                        offending_expression=hit,
                    ))

    return violations


# --- Layer 3i — Duplicate guard detection ---

def _l3_gca_duplicate_guard(ir: dict) -> list[dict]:
    violations: list[dict] = []
    for sig in ir.get("output_signals", []) + ir.get("internal_signals", []):
        sig_name = sig.get("specs", {}).get("signal_name", "?")
        cmds = [c for c in sig.get("guarded_commands", []) if "index_var" not in c]
        seen: dict[str, tuple[int, str]] = {}
        for i, cmd in enumerate(cmds):
            guard = cmd.get("condition", "").strip()
            action = cmd.get("action", "").strip()
            if not guard or not action:
                continue
            if guard.lower() in _DEFAULT_GUARDS:
                continue  # a repeated catch-all is a different (rarer) issue
            norm_guard = re.sub(r"\s+", " ", guard)
            if norm_guard not in seen:
                seen[norm_guard] = (i, action)
                continue
            first_idx, first_action = seen[norm_guard]
            if action == first_action:
                violations.append(make_item(
                    3, "warning", "gca_duplicate_guard",
                    f"Signal '{sig_name}' GCA cmd {i}: guard '{guard}' duplicates "
                    f"cmd {first_idx}'s guard with the identical action. Every "
                    f"guard in a signal's commands list must be unique — remove "
                    f"the duplicate.",
                    signal=sig_name,
                    command_index=i,
                    duplicate_of_index=first_idx,
                    offending_guard=guard,
                ))
            else:
                violations.append(make_item(
                    3, "error", "gca_duplicate_guard",
                    f"Signal '{sig_name}' GCA cmd {i}: guard '{guard}' duplicates "
                    f"cmd {first_idx}'s guard but assigns a conflicting action "
                    f"('{action}' vs '{first_action}'). Guards for the same "
                    f"signal must be mutually exclusive, or if a guard is "
                    f"legitimately repeated its action must be identical — a "
                    f"repeated guard with a different action is ambiguous and "
                    f"the RTL generator can pick either one, silently producing "
                    f"the wrong circuit for this input combination. Merge these "
                    f"into a single command with one correct action.",
                    signal=sig_name,
                    command_index=i,
                    duplicate_of_index=first_idx,
                    offending_guard=guard,
                    first_action=first_action,
                    conflicting_action=action,
                ))
    return violations


# --- Layer 3k — Output-unreachable internal signals (dead declarations) ---

_BC_RESET_RE = re.compile(
    r"resets?\s+to\s*0\b|wraps?\s+to\s*0\b|reset.{0,10}to\s+zero", re.IGNORECASE)
_BC_SIZED_LIT_RE = re.compile(r"(\d+)'([bhdo])([0-9a-fA-F_]+)")


def _bc_sized_to_int(m: re.Match) -> int:
    base = {"b": 2, "h": 16, "d": 10, "o": 8}[m.group(2).lower()]
    return int(m.group(3).replace("_", ""), base)


def _bc_signal_equals_value(cond: str, signal: str, target: int) -> bool:
    """True if *cond* contains 'signal == <literal>' as one contiguous comparison whose
    literal numerically equals target (plain decimal or a Verilog sized literal, e.g.
    4'hF, 2'b11)
    """
    for m in re.finditer(rf"\b{re.escape(signal)}\b\s*==\s*([0-9][0-9a-zA-Z_']*)", cond):
        lit = m.group(1)
        if re.fullmatch(r"\d+", lit) and int(lit) == target:
            return True
        sm = _BC_SIZED_LIT_RE.fullmatch(lit)
        if sm and _bc_sized_to_int(sm) == target:
            return True
    return False


def _l3_boundary_condition_not_implemented(ir: dict) -> list[dict]:
    """A boundary_conditions entry describing "signal resets to 0 when it reaches
    limit_value" must be backed by a matching guarded_command on that SAME signal
    (condition testing signal==limit_value, action resetting it to 0).
    """
    violations: list[dict] = []
    all_sigs = {
        s.get("specs", {}).get("signal_name", ""): s
        for s in ir.get("output_signals", []) + ir.get("internal_signals", [])
    }
    all_sigs.pop("", None)

    for bc in ir.get("boundary_conditions") or []:
        name = bc.get("signal_name")
        limit = bc.get("limit_value")
        behavior = bc.get("behavior", "") or ""
        if not name or limit is None:
            continue
        try:
            limit_int = int(limit)
        except (TypeError, ValueError):
            continue  # parametric/expression limit — not text-matchable
        if not _BC_RESET_RE.search(behavior):
            continue
        base = re.match(r"(\w+)", name)
        base = base.group(1) if base else name
        sig = all_sigs.get(base)
        if sig is None:
            continue
        if not re.search(rf"\b{re.escape(base)}\b.{{0,25}}(reaches|==|equals)",
                         behavior, re.IGNORECASE):
            continue
        cmds = [c for c in sig.get("guarded_commands", []) if isinstance(c, dict)]
        if not cmds:
            continue
        implements = any(
            _bc_signal_equals_value(str(c.get("condition", "")), base, limit_int)
            and (
                re.search(rf"\b{re.escape(base)}\b\s*<=\s*0\b", str(c.get("action", "")))
                or re.search(rf"\b{re.escape(base)}\b\s*=\s*0\b", str(c.get("action", "")))
            )
            for c in cmds
        )
        if not implements:
            violations.append(make_item(
                3, "error", "boundary_condition_not_implemented",
                f"boundary_conditions documents that '{base}' resets to 0 "
                f"when it reaches {limit_int}, but none of {base}'s own "
                f"guarded_commands implement that reset — the IR is "
                f"self-contradictory. Add a guarded command "
                f"'{base} == {limit_int} : {base} <= 0' (with correct "
                f"priority relative to any other special-case rollover for "
                f"this signal, e.g. an outer multi-stage carry).",
                signal=base, limit_value=limit_int,
            ))
    return violations


_SHIFT_DOC_INDEX_RE = re.compile(r"\[\s*\d+")
_SHIFT_DOC_AGE_RE = re.compile(
    r"x\[n|age|oldest|newest|previous|cycles?\s+ago|n-\d", re.IGNORECASE)
_SHIFT_MAP_LINE_RE = re.compile(r"\[\s*(\d+)\s*\]\s*=\s*x\[n-(\d+)\]")


def _derive_shift_age_map(action: str, signal: str, width: int) -> dict | None:
    """Mechanically compute the TRUE index→age map from a pure-shift update."""
    m = re.search(rf"\b{re.escape(signal)}\b\s*<=\s*\{{(.*)\}}\s*$", action.strip())
    if not m:
        return None
    elems = [e.strip() for e in m.group(1).split(",")]
    sources: list = []
    for e in elems:
        ms = re.fullmatch(rf"{re.escape(signal)}\s*\[\s*(\d+)\s*(?::\s*(\d+)\s*)?\]", e)
        if ms:
            hi = int(ms.group(1))
            lo = int(ms.group(2)) if ms.group(2) is not None else hi
            if lo > hi:
                return None
            sources.extend(("self", j) for j in range(hi, lo - 1, -1))
        else:
            if re.search(rf"\b{re.escape(signal)}\b", e):
                return None
            sources.append(("new", None))
    if len(sources) != width:
        return None
    nxt = {width - 1 - k: src for k, src in enumerate(sources)}
    ages: dict[int, int] = {}
    for _ in range(width + 1):
        for i, (kind, j) in nxt.items():
            if kind == "new":
                ages[i] = 1
            elif j in ages:
                ages[i] = ages[j] + 1
    return ages if len(ages) == width else None


def _fmt_map(m: dict) -> str:
    return ", ".join(f"[{i}]=x[n-{k}]" for i, k in sorted(m.items(), reverse=True))


def _l3_shift_tap_underived(ir: dict) -> list[dict]:
    """A self-invented shift-register index convention must be documented and every
    asymmetric tap read derived from it.
    """
    violations: list[dict] = []

    param_defaults: dict[str, int] = {}
    for p in ir.get("parameters", []) or []:
        if isinstance(p, dict) and isinstance(p.get("default"), int):
            param_defaults[str(p.get("name", ""))] = p["default"]

    sigs = []
    for grp in ("output_signals", "internal_signals"):
        for s in ir.get(grp, []):
            if not isinstance(s, dict):
                continue
            sp = s.get("specs", {})
            texts = [
                f"{c.get('condition', '')} : {c.get('action', '')}"
                for c in s.get("guarded_commands", []) if isinstance(c, dict)
            ]
            sigs.append((sp.get("signal_name", ""), sp.get("width", 1),
                         str(sp.get("description", "") or ""), texts))

    for name, width, desc, texts in sigs:
        if not name:
            continue
        is_shift = any(
            re.search(rf"\b{re.escape(name)}\b\s*<=\s*\{{[^}}]*\b{re.escape(name)}\s*\[", t)
            for t in texts)
        if not is_shift:
            continue

        width_int = width if isinstance(width, int) else param_defaults.get(str(width))

        risky: list[tuple[str, list[int]]] = []
        for oname, _ow, _od, otexts in sigs:
            if oname == name or not oname:
                continue
            taps = {
                int(m.group(1))
                for t in otexts
                for m in re.finditer(rf"\b{re.escape(name)}\s*\[\s*(\d+)\s*\]", t)
            }
            if not taps:
                continue
            if width_int is not None and taps == {width_int - 1 - k for k in taps}:
                continue  # reversal-symmetric read — direction-invariant
            risky.append((oname, sorted(taps)))
        if not risky:
            continue

        # MAP-line mechanical verification.
        _upd_text = next(
            (t.split(" : ", 1)[-1] for t in texts
             if re.search(rf"\b{re.escape(name)}\b\s*<=\s*\{{[^}}]*\b{re.escape(name)}\s*\[", t)),
            "")
        true_map = (_derive_shift_age_map(_upd_text, name, width_int)
                    if width_int is not None else None)

        documented = {int(i): int(k) for i, k in _SHIFT_MAP_LINE_RE.findall(desc)}
        if documented and true_map is not None:
            if documented != true_map:
                violations.append(make_item(
                    3, "error", "shift_map_inconsistent",
                    f"'{name}': the documented map {_fmt_map(documented)} "
                    f"CONTRADICTS the update expression "
                    f"'{_upd_text.strip()}', whose true map is "
                    f"{_fmt_map(true_map)}. Fix the MAP line to match the "
                    f"expression (or change the expression), then RE-DERIVE "
                    f"every tap read of '{name}' from the corrected map — "
                    f"taps derived from the wrong map read the wrong "
                    f"history bit.",
                    signal=name,
                ))
            continue  # verified consistent (or flagged) — done either way

        if _SHIFT_DOC_INDEX_RE.search(desc) and _SHIFT_DOC_AGE_RE.search(desc):
            continue  # prose documentation is accepted

        readers = "; ".join(f"'{c}' reads {name}{taps}" for c, taps in risky)
        map_hint = (
            f" The true map computed from your update expression is: MAP: "
            f"{_fmt_map(true_map)} — copy this line into the description "
            f"verbatim." if true_map is not None else "")
        violations.append(make_item(
            3, "error", "shift_tap_underived",
            f"'{name}' is updated as a shift register (its update action "
            f"concatenates new data with a slice of itself), and other "
            f"signals read individual bits of it ({readers}) — but the "
            f"index→age mapping implied by the update action is not "
            f"documented, so those tap indices cannot be verified against "
            f"the ages they intend to read. Add a machine-checkable line "
            f"to '{name}''s description in exactly this grammar: "
            f"MAP: [<index>]=x[n-<age>], ... (newest value = x[n-1])."
            f"{map_hint} Then re-derive every listed tap index FROM that "
            f"map: state the age each consumer needs first, then look up "
            f"which index holds that age. Do not keep an index chosen by "
            f"intuition — a tap that reads the wrong age produces a "
            f"plausible-looking stream that fails every reference "
            f"comparison.",
            signal=name, readers=[c for c, _ in risky],
        ))
    return violations


_SHIFT_NEWEST_WORD_RE = re.compile(
    r"\b(?:youngest|newest|most\s+recent(?:ly)?)\b", re.IGNORECASE)
_SHIFT_OLDEST_WORD_RE = re.compile(
    r"\b(?:oldest|least\s+recent)\b", re.IGNORECASE)


def _l3_shift_position_claim_underived(ir: dict, spec: ParsedSpec) -> list[dict]:
    """A pure-shift register's OWN update expression must match a position claim the spec
    states about that same signal, even when NO other signal reads an individual tap of
    it
    """
    violations: list[dict] = []
    raw = getattr(spec, "raw", "") or ""
    if not raw:
        return violations
    sentences = re.split(r"(?<=[.!?])\s+|\n+", raw)
    param_defaults: dict[str, int] = {}
    for p in ir.get("parameters", []) or []:
        if isinstance(p, dict) and isinstance(p.get("default"), int):
            param_defaults[str(p.get("name", ""))] = p["default"]

    for grp in ("output_signals", "internal_signals"):
        for s in ir.get(grp, []):
            sp = s.get("specs", {})
            name = sp.get("signal_name", "")
            width = sp.get("width", 1)
            if not name:
                continue
            texts = [str(c.get("action", "")) for c in s.get("guarded_commands", [])
                    if isinstance(c, dict)]
            upd_text = next(
                (t for t in texts if re.search(
                    rf"\b{re.escape(name)}\b\s*<=\s*\{{[^}}]*\b{re.escape(name)}\s*\[", t)),
                None)
            if upd_text is None:
                continue  # not a pure self-referencing shift update

            claim = None
            for sent in sentences:
                idx_m = re.search(rf"\b{re.escape(name)}\s*\[\s*(\d+)\s*\]", sent)
                if not idx_m:
                    continue
                if _SHIFT_NEWEST_WORD_RE.search(sent):
                    claim = (int(idx_m.group(1)), 1, sent.strip())
                elif _SHIFT_OLDEST_WORD_RE.search(sent):
                    claim = (int(idx_m.group(1)), None, sent.strip())
                if claim:
                    break
            if claim is None:
                continue

            width_int = width if isinstance(width, int) else param_defaults.get(str(width))
            if width_int is None:
                continue
            claimed_idx, claimed_age, sent_text = claim
            if claimed_age is None:
                claimed_age = width_int  # oldest = highest age

            true_map = _derive_shift_age_map(upd_text, name, width_int)
            if true_map is None:
                continue
            true_age = true_map.get(claimed_idx)
            if true_age is None or true_age == claimed_age:
                continue

            violations.append(make_item(
                3, "error", "shift_position_claim_underived",
                f"the spec states \"{sent_text}\" — '{name}[{claimed_idx}]' "
                f"should hold age {claimed_age} "
                f"({'newest' if claimed_age == 1 else 'oldest'}), but the "
                f"update expression '{upd_text.strip()}' actually puts age "
                f"{true_age} there (true map: {_fmt_map(true_map)}). Fix "
                f"the concatenation so index {claimed_idx} holds age "
                f"{claimed_age}, matching the spec's own stated position — "
                f"do not just relocate the error to a different tap.",
                signal=name,
            ))
    return violations


def _l3_unconsumed_inputs(ir: dict) -> list[dict]:
    """Every declared input port must drive logic somewhere in the IR."""
    violations: list[dict] = []
    ins = [s.get("specs", {}).get("signal_name", "")
           for s in ir.get("input_signals", []) if isinstance(s, dict)]
    ins = [n for n in ins if n]
    if not ins:
        return violations

    hay: list[str] = []
    for grp in ("output_signals", "internal_signals"):
        for s in ir.get(grp, []):
            if not isinstance(s, dict):
                continue
            for c in s.get("guarded_commands", []):
                hay.append(json.dumps(c) if isinstance(c, dict) else str(c))
            ht = s.get("hardware_type") or {}
            if isinstance(ht, dict):
                cd = ht.get("clock_domain")
                for d in (cd if isinstance(cd, list) else [cd] if cd else []):
                    if isinstance(d, dict):
                        hay.append(str(d.get("clock", "")))
                rb = ht.get("reset_behavior") or {}
                if isinstance(rb, dict):
                    hay.append(str(rb.get("reset_signal", "")))
    for b in ir.get("boundary_conditions", []) or []:
        hay.append(json.dumps(b) if isinstance(b, (dict, list)) else str(b))
    blob = " ".join(hay)

    for name in ins:
        # Spec-sanctioned dead ports keep their names honest about it.
        if re.search(r"(?i)unused|reserved|spare|\bnc\b", name):
            continue
        if not re.search(rf"\b{re.escape(name)}\b", blob):
            violations.append(make_item(
                3, "error", "input_unconsumed",
                f"input port '{name}' is declared but consumed nowhere — no "
                f"GCA condition/action, clock_domain, or reset_behavior "
                f"references it. A spec feature tied to this input is likely "
                f"unmodeled; add the logic that uses it (or drop the port if "
                f"the spec does not declare it).",
                signal=name,
            ))
    return violations


def _l3_observation_only_strobes(ir: dict, spec: ParsedSpec) -> set[str]:
    """Internal strobes that are REQUIRED to exist while consumed by nobody."""
    raw = getattr(spec, "raw", "") or ""
    if not raw or not _STROBE_SENT_RE.search(raw):
        return set()
    exempt: set[str] = set()
    for sig in ir.get("internal_signals", []):
        specs = sig.get("specs", {}) if isinstance(sig, dict) else {}
        name = specs.get("signal_name", "")
        blob = f"{name} {specs.get('description', '')}"
        if name and re.search(r"pulse|strobe|tick", blob, re.IGNORECASE):
            exempt.add(name)
    return exempt


def _l3_unreachable_internal_signals(ir: dict, spec: ParsedSpec | None = None) -> list[dict]:
    violations: list[dict] = []
    outputs = {
        s.get("specs", {}).get("signal_name", "")
        for s in ir.get("output_signals", [])
    }
    outputs.discard("")
    if not outputs:
        return violations  # no_output_ports (layer 2) owns this case

    internal = {
        s.get("specs", {}).get("signal_name", ""): s
        for s in ir.get("internal_signals", [])
    }
    internal.pop("", None)
    if not internal:
        return violations

    def _texts(sig: dict) -> str:
        return " ".join(
            f"{c.get('condition', '')} {c.get('action', '')}"
            for c in sig.get("guarded_commands", [])
            if isinstance(c, dict)
        )

    # consumers[n] = names of OTHER signals whose GCA text mentions n
    all_sigs = {
        **internal,
        **{
            s.get("specs", {}).get("signal_name", ""): s
            for s in ir.get("output_signals", [])
        },
    }
    all_sigs.pop("", None)
    consumers: dict[str, set[str]] = {n: set() for n in internal}
    for reader_name, reader_sig in all_sigs.items():
        text = _texts(reader_sig)
        for n in internal:
            if n == reader_name:
                continue  # self-reference does not make a signal live
            if re.search(rf"\b{re.escape(n)}\b", text):
                consumers[n].add(reader_name)

    # Reachability: live = internal signals that (transitively) feed an output
    live: set[str] = {
        n for n in internal if any(c in outputs for c in consumers[n])
    }
    if spec is not None:
        live |= _l3_observation_only_strobes(ir, spec) & set(internal)
    changed = True
    while changed:
        changed = False
        for n in internal:
            if n not in live and any(c in live for c in consumers[n]):
                live.add(n)
                changed = True

    for n in sorted(set(internal) - live):
        direct = sorted(consumers[n])
        detail = (
            f"it is read only by {direct} — a chain that never reaches an output"
            if direct else "no other signal's condition/action reads it"
        )
        violations.append(make_item(
            3, "error", "internal_signal_unreachable",
            f"Internal signal '{n}' never reaches any output: {detail}. "
            f"Either the output logic bypassed the structure this signal was "
            f"declared for (rewrite the output guarded_commands to be built "
            f"FROM the declared intermediate signals, as the spec's "
            f"implementation describes), or the signal is superfluous "
            f"(delete it). Declared-but-unused logic misrepresents the spec "
            f"and is emitted as dead code by downstream translation.",
            signal=n,
            direct_consumers=direct,
        ))
    return violations


# --- Layer 3j — Concatenation width verification ---

def _split_top_level(s: str, sep: str) -> list[str]:
    """Split *s* on *sep* only at bracket depth 0 (respects (), [], {})."""
    parts: list[str] = []
    depth = 0
    cur = ""
    i, n, L = 0, len(s), len(sep)
    while i < n:
        ch = s[i]
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        if depth == 0 and s[i:i + L] == sep:
            parts.append(cur)
            cur = ""
            i += L
            continue
        cur += ch
        i += 1
    parts.append(cur)
    return parts


def _segment_bit_width(
    seg: str,
    sig_widths: dict[str, int],
    array_names: frozenset[str] = frozenset(),
) -> int | None:
    """Resolve the bit width of one concatenation segment, or None if unverifiable."""
    seg = seg.strip()
    if not seg:
        return None
    if seg[0] in "!~":
        return _segment_bit_width(seg[1:], sig_widths, array_names)
    if seg[0] == "(" and seg[-1] == ")":
        depth = 0
        balanced_whole = True
        for idx, ch in enumerate(seg):
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0 and idx != len(seg) - 1:
                    balanced_whole = False
                    break
        if balanced_whole:
            return _segment_bit_width(seg[1:-1], sig_widths, array_names)
    # Top-level bitwise operators: XOR/AND/OR preserve operand width, they do not sum it
    # — bail out unless every operand agrees on one width.
    for op in ("^", "&", "|"):
        parts = _split_top_level(seg, op)
        if len(parts) > 1:
            widths = [_segment_bit_width(p, sig_widths, array_names) for p in parts]
            if any(w is None for w in widths) or len(set(widths)) != 1:
                return None
            return widths[0]
    m = re.fullmatch(r"(\d+)\s*'\s*[bBhHdDoO][0-9a-fA-FxzXZ_]+", seg)
    if m:
        return int(m.group(1))
    m = re.fullmatch(r"([A-Za-z_]\w*)\[\s*\d+\s*\]\[\s*\d+\s*\]", seg)
    if m:
        # entry-then-bit select — one bit of a memory-array entry
        return 1 if m.group(1) in array_names else None
    m = re.fullmatch(r"([A-Za-z_]\w*)\[\s*(\d+)\s*:\s*(\d+)\s*\]", seg)
    if m:
        if m.group(1) in array_names:
            return None  # part-select of a whole array — not legal, never guess
        return abs(int(m.group(2)) - int(m.group(3))) + 1
    m = re.fullmatch(r"([A-Za-z_]\w*)\[\s*\d+\s*\]", seg)
    if m:
        if m.group(1) in array_names:
            # entry access: width of one entry (unresolvable if width is symbolic)
            return sig_widths.get(m.group(1))
        return 1
    if re.fullmatch(r"[A-Za-z_]\w*", seg) and seg in sig_widths:
        return None if seg in array_names else sig_widths[seg]
    return None  # unresolvable shape — never guess


def _extract_braced(text: str, start: int) -> str | None:
    """text[start] must be '{'. Return the substring through its matching '}'."""
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return text[start:i + 1]
    return None


def _l3_concat_width(ir: dict) -> list[dict]:
    violations: list[dict] = []
    sig_widths: dict[str, int] = {}
    array_set: set[str] = set()
    for key in ("input_signals", "output_signals", "internal_signals"):
        for s in ir.get(key, []):
            specs_ = s.get("specs", {})
            name = specs_.get("signal_name", "")
            width = specs_.get("width", 1)
            if name and isinstance(width, int):
                sig_widths[name] = width
            if name and specs_.get("depth") is not None:
                array_set.add(name)
    array_names = frozenset(array_set)

    for sig in ir.get("output_signals", []) + ir.get("internal_signals", []):
        specs = sig.get("specs", {})
        sig_name = specs.get("signal_name", "?")
        target_width_default = specs.get("width", 1)
        is_array = specs.get("depth") is not None
        cmd_labels = list(enumerate(sig.get("guarded_commands", [])))
        # For a memory array the assignment target is 'name[idx] <= {…}' — an ENTRY
        # (width bits).
        assign_re = re.compile(
            (rf"\b{re.escape(sig_name)}\[[^\]]+\]" if is_array
             else rf"\b{re.escape(sig_name)}")
            + r"(\[\s*(\d+)\s*:\s*(\d+)\s*\])?"
            + r"\s*(?:<=|=(?!=))\s*\{"
        )
        for label, cmd in cmd_labels:
            action = cmd.get("action", "").strip()
            if not action:
                continue
            for m in assign_re.finditer(action):
                brace_start = m.end() - 1
                braced = _extract_braced(action, brace_start)
                if braced is None:
                    continue
                # A bit-select immediately after the closing brace re-slices the
                # concatenation result before assignment, e.g. `w = {a, b, c}[31:24]`
                after = action[brace_start + len(braced):].lstrip()
                if after.startswith("["):
                    continue
                segments = _split_top_level(braced[1:-1], ",")
                widths = [
                    _segment_bit_width(seg, sig_widths, array_names)
                    for seg in segments
                ]
                if any(w is None for w in widths):
                    continue  # not fully resolvable — skip, do not guess
                total = sum(widths)
                if m.group(1):
                    target_width = abs(int(m.group(2)) - int(m.group(3))) + 1
                else:
                    target_width = target_width_default
                if not isinstance(target_width, int) or total == target_width:
                    continue
                violations.append(make_item(
                    3, "error", "concat_width_mismatch",
                    f"Signal '{sig_name}' GCA cmd {label}: concatenation "
                    f"'{braced}' totals {total} bits but the assignment target "
                    f"is {target_width} bits wide. Verilog silently truncates "
                    f"(if too wide) or zero-extends (if too narrow) a "
                    f"width-mismatched concatenation instead of raising an "
                    f"error — this corrupts every bit position from the first "
                    f"mismatched segment onward. Recount or re-derive the "
                    f"segments so their widths sum to exactly {target_width}.",
                    signal=sig_name,
                    command_index=label,
                    concat_expression=braced,
                    concat_total_width=total,
                    target_width=target_width,
                ))
    return violations


_BC_FREEZE_RE = re.compile(
    r"\bnot\s+(?:be\s+)?(?:further\s+)?(?:modified|changed|updated|altered|"
    r"decremented|incremented)\b", re.IGNORECASE)
_BC_FREEZE_COND_RE = re.compile(
    r"\bwhen\s+(\w+)\s+(?:equals|==|reaches|is\s+equal\s+to)\s+(\w+)",
    re.IGNORECASE)
_ARITH_SELF_RE_TMPL = r"\b{sig}\b\s*<?=\s*\b{sig}\b\s*[-+]"


def _l3_boundary_freeze_not_encoded(ir: dict) -> list[dict]:
    """A boundary_conditions entry stating "when A equals B, ..."""
    violations: list[dict] = []
    driven = ir.get("output_signals", []) + ir.get("internal_signals", [])
    by_name = {s.get("specs", {}).get("signal_name", ""): s for s in driven}
    by_name.pop("", None)

    def _mentions_both(sig_obj: dict, a: str, b: str) -> bool:
        blob = " ".join(
            [str(sig_obj.get("specs", {}).get("description", ""))] +
            [str(c.get("condition", "")) + " " + str(c.get("action", ""))
             for c in sig_obj.get("guarded_commands", []) if isinstance(c, dict)]
        )
        return (re.search(rf"\b{re.escape(a)}\b", blob) is not None and
                re.search(rf"\b{re.escape(b)}\b", blob) is not None)

    for bc in ir.get("boundary_conditions") or []:
        name = bc.get("signal_name") or ""
        behavior = str(bc.get("behavior", "") or "")
        base = re.match(r"(\w+)", name)
        base = base.group(1) if base else name
        sig = by_name.get(base)
        if sig is None or not _BC_FREEZE_RE.search(behavior):
            continue
        cond_m = _BC_FREEZE_COND_RE.search(behavior)
        if not cond_m or cond_m.group(1) != base:
            continue
        operand = cond_m.group(2)
        arith_re = re.compile(_ARITH_SELF_RE_TMPL.format(sig=re.escape(base)))
        allowed = {base, operand} | {
            n for n, o in by_name.items() if _mentions_both(o, base, operand)
        }
        for c in sig.get("guarded_commands", []):
            if not isinstance(c, dict):
                continue
            if not arith_re.search(str(c.get("action", ""))):
                continue
            cond_ids = set(re.findall(r"[A-Za-z_]\w*", str(c.get("condition", ""))))
            if cond_ids & allowed:
                continue
            violations.append(make_item(
                3, "error", "boundary_freeze_not_encoded",
                f"boundary_conditions states '{base}' is not modified once "
                f"{base} equals {operand}, but the guard "
                f"'{c.get('condition')}' on the arithmetic update "
                f"'{c.get('action')}' references neither operand of that "
                f"comparison — the update fires one extra time on the "
                f"boundary cycle (state guards say where the FSM WAS, not "
                f"whether the operation is still valid). Add the enabling "
                f"comparison to the guard, e.g. "
                f"'{c.get('condition')} && {base} > {operand}'.",
                signal=base,
            ))
    return violations


_LATENCY_SENT_RE = re.compile(
    r"(?:fixed\s+latency|latency\s*(?:of|is|should\s+be|:)|"
    r"\d+\s*(?:clock\s+)?cycles?\s+(?:from|after))", re.IGNORECASE)


def _l3_latency_flag_combinational(ir: dict, spec: ParsedSpec) -> list[dict]:
    """A completion/status flag bound by an explicit cycle-count latency statement must be
    REGISTERED.
    """
    violations: list[dict] = []
    raw = getattr(spec, "raw", "") or ""
    if not raw:
        return violations
    sentences = re.split(r"(?<=[.!?])\s+|\n+", raw)
    for s in ir.get("output_signals", []):
        specs = s.get("specs", {})
        name = specs.get("signal_name", "")
        ht = s.get("hardware_type") or {}
        if not name or ht.get("logic_style") != "combinational":
            continue
        for sent in sentences:
            if (_LATENCY_SENT_RE.search(sent)
                    and re.search(rf"\b{re.escape(name)}\b", sent)
                    # a spec that itself declares the flag combinational ("Despite being
                    # combinational, data_out ...") states an effective latency
                    and not re.search(r"combinationa?l|combinatorial",
                                      sent, re.IGNORECASE)):
                violations.append(make_item(
                    3, "error", "latency_flag_combinational",
                    f"the spec states a cycle-count latency for '{name}' "
                    f"(\"{sent.strip()[:140]}\") but the IR models it as "
                    f"combinational — a combinational decode is visible one "
                    f"testbench observation before the registered timing "
                    f"the latency statement demands. Model '{name}' as "
                    f"sequential (registered).",
                    signal=name,
                ))
                break
    return violations


_STROBE_SENT_RE = re.compile(
    r"single\s+pulse|pulse[^.\n]{0,50}last(?:ing|s)?[^.\n]{0,30}one\s+"
    r"(?:clock|cycle|period)|one[- ](?:clock[- ])?cycle\s+pulse",
    re.IGNORECASE)


def _l3_strobe_combinational(ir: dict, spec: ParsedSpec) -> list[dict]:
    """A spec-mandated single-cycle strobe modeled as a combinational decode of a
    counter/state is wrong whenever the decoded register can pause or hold
    """
    violations: list[dict] = []
    raw = getattr(spec, "raw", "") or ""
    if not raw or not _STROBE_SENT_RE.search(raw):
        return violations
    for grp in ("output_signals", "internal_signals"):
        for s in ir.get(grp, []):
            specs = s.get("specs", {})
            name = specs.get("signal_name", "")
            ht = s.get("hardware_type") or {}
            if ht.get("logic_style") != "combinational":
                continue
            desc = str(specs.get("description", ""))
            if not re.search(r"pulse|strobe|tick", name + " " + desc,
                             re.IGNORECASE):
                continue
            violations.append(make_item(
                3, "error", "strobe_combinational",
                f"the spec states a single-pulse/one-cycle-duration "
                f"contract, but '{name}' is modeled as combinational — a "
                f"combinational decode of a pausable counter freezes HIGH "
                f"while the counter holds, violating the one-cycle "
                f"duration (double-increment on resume is the classic "
                f"symptom). Model '{name}' as sequential (registered "
                f"single-cycle strobe), and gate downstream counters with "
                f"the strobe's GENERATING condition (terminal count && "
                f"enable) so they update on the strobe's own edge.",
                signal=name,
            ))
    return violations


_PHASE_DURATION_TMPL = (
    r"\b{st}\b[^.\n]{{0,60}}last(?:s|ing)?\s+(?:for\s+)?one\s+"
    r"(?:clock\s+)?cycle")


def _l3_phase_output_registered_late(ir: dict, spec: ParsedSpec) -> list[dict]:
    """A REGISTERED output asserted under a bare `state == S` guard becomes visible one
    cycle AFTER the FSM enters S (the guard reads the registered state).
    """
    violations: list[dict] = []
    raw = getattr(spec, "raw", "") or ""
    if not raw:
        return violations
    state_regs = {
        s.get("specs", {}).get("signal_name", "")
        for s in ir.get("internal_signals", [])
        if "state" in s.get("specs", {}).get("signal_name", "").lower()
    }
    state_regs.discard("")
    if not state_regs:
        return violations
    for s in ir.get("output_signals", []):
        specs = s.get("specs", {})
        name = specs.get("signal_name", "")
        ht = s.get("hardware_type") or {}
        if ht.get("logic_style") != "sequential" or not name:
            continue
        for c in s.get("guarded_commands", []):
            if not isinstance(c, dict):
                continue
            cond = str(c.get("condition", "")).strip()
            cond = re.sub(r"^\s*!?\w*rese?t\w*\s*&&\s*", "", cond)
            m = re.fullmatch(r"\s*(\w+)\s*==\s*(\w+)\s*", cond)
            if not m or m.group(1) not in state_regs:
                continue
            action = str(c.get("action", ""))
            # any non-zero assignment counts
            if not re.search(rf"\b{re.escape(name)}\b\s*<?=", action):
                continue
            if re.search(rf"\b{re.escape(name)}\b\s*<?=\s*"
                         rf"(?:1'b0\b|0\b|'0\b|\d+'[bhd]0+\b)", action):
                continue
            st = m.group(2)
            if re.search(_PHASE_DURATION_TMPL.format(st=re.escape(st)),
                         raw, re.IGNORECASE):
                violations.append(make_item(
                    3, "error", "phase_output_registered_late",
                    f"'{name}' is registered and asserted under the bare "
                    f"guard '{m.group(1)} == {st}', but the spec says the "
                    f"{st} phase lasts one clock cycle — a registered "
                    f"state-decode asserts one full cycle AFTER entry, so "
                    f"the output misses its phase (a stated 1-cycle "
                    f"latency measures as 2). Either model '{name}' as a "
                    f"combinational decode of the state, or keep it "
                    f"registered and guard it with the transition-INTO-"
                    f"{st} condition instead.",
                    signal=name,
                ))
                break
    return violations


def _l3_recurrence_double_advance(ir: dict) -> list[dict]:
    """An output register fed by the next-term ADDER of a two-register recurrence, on the
    same edge the register pair advances, emits every term one slot early and swallows
    the second seed (fibonacci
    """
    violations: list[dict] = []
    seq_names, comb_sums = set(), {}
    for grp in ("output_signals", "internal_signals"):
        for s in ir.get(grp, []):
            name = s.get("specs", {}).get("signal_name", "")
            ht = s.get("hardware_type") or {}
            if ht.get("logic_style") == "sequential":
                seq_names.add(name)
    for s in ir.get("internal_signals", []):
        name = s.get("specs", {}).get("signal_name", "")
        ht = s.get("hardware_type") or {}
        if ht.get("logic_style") != "combinational":
            continue
        for c in s.get("guarded_commands", []):
            if not isinstance(c, dict):
                continue
            m = re.search(r"=\s*(.+)$", str(c.get("action", "")))
            if not m:
                continue
            ids = re.findall(r"[A-Za-z_]\w*", m.group(1))
            regs = [i for i in ids if i in seq_names]
            if "+" in m.group(1) and len(set(regs)) == 2:
                comb_sums[name] = tuple(dict.fromkeys(regs))
    if not comb_sums:
        return violations

    def _assigns(sig_obj, target_re):
        return any(re.search(target_re, str(c.get("action", "")))
                   for c in sig_obj.get("guarded_commands", [])
                   if isinstance(c, dict))

    by_name = {s.get("specs", {}).get("signal_name", ""): s
               for g in ("output_signals", "internal_signals")
               for s in ir.get(g, [])}
    for out in ir.get("output_signals", []):
        oname = out.get("specs", {}).get("signal_name", "")
        ht = out.get("hardware_type") or {}
        if ht.get("logic_style") != "sequential":
            continue
        for sum_name, (a, b) in comb_sums.items():
            if not _assigns(out, rf"\b{re.escape(oname)}\b\s*<?=\s*"
                                 rf"{re.escape(sum_name)}\b"):
                continue
            sa, sb = by_name.get(a), by_name.get(b)
            if sa is None or sb is None:
                continue
            adv_ab = _assigns(sa, rf"\b{re.escape(a)}\b\s*<?=\s*"
                                  rf"{re.escape(b)}\b")
            adv_bs = _assigns(sb, rf"\b{re.escape(b)}\b\s*<?=\s*"
                                  rf"{re.escape(sum_name)}\b")
            if adv_ab and adv_bs:
                violations.append(make_item(
                    3, "error", "recurrence_double_advance",
                    f"'{oname}' registers the next-term adder "
                    f"'{sum_name}' on the same edge the recurrence pair "
                    f"advances ({a} <= {b}, {b} <= {sum_name}) — the "
                    f"emitted series skips the second seed term and every "
                    f"later term arrives one slot early. Hand-trace the "
                    f"first 4 emitted values from the seeds. The output "
                    f"must emit a sequence REGISTER (e.g. "
                    f"'{oname} <= {b}'), not the adder.",
                    signal=oname,
                ))
    return violations


def _strobe_signals(ir: dict, spec: ParsedSpec) -> list[str]:
    """Registered signals that carry the spec's single-pulse contract — shared trigger
    basis for the strobe family of checks.
    """
    raw = getattr(spec, "raw", "") or ""
    if not raw or not _STROBE_SENT_RE.search(raw):
        return []
    out = []
    for grp in ("output_signals", "internal_signals"):
        for s in ir.get(grp, []):
            specs = s.get("specs", {})
            name = specs.get("signal_name", "")
            ht = s.get("hardware_type") or {}
            desc = str(specs.get("description", ""))
            if (ht.get("logic_style") == "sequential" and name
                    and re.search(r"pulse|strobe|tick", name + " " + desc,
                                  re.IGNORECASE)):
                out.append(name)
    return out


def _l3_strobe_signal_missing(ir: dict, spec: ParsedSpec) -> list[dict]:
    """When the spec describes a single-cycle pulse, that pulse must EXIST as a declared
    signal — this benchmark's testbenches whitebox-probe it by name (stopwatch
    """
    raw = getattr(spec, "raw", "") or ""
    if not raw or not _STROBE_SENT_RE.search(raw):
        return []
    for grp in ("output_signals", "internal_signals"):
        for s in ir.get(grp, []):
            specs = s.get("specs", {})
            blob = (specs.get("signal_name", "") + " "
                    + str(specs.get("description", "")))
            if re.search(r"pulse|strobe|tick", blob, re.IGNORECASE):
                return []
    return [make_item(
        3, "error", "strobe_signal_missing",
        "the spec describes a single-cycle pulse but no declared signal "
        "models it — the pulse must exist as its own registered signal "
        "(named after the spec's noun phrase), even when no other signal "
        "consumes it: testbenches probe spec-described internals by name. "
        "Drive it from its generating condition; gate downstream logic "
        "with that same generating condition, not by sampling the pulse.",
    )]


_SELF_INC_RE = re.compile(r"(\w+)\s*<?=\s*\1\s*[+\-]")
_DEASSERT_RE = re.compile(r"<?=\s*(?:1'b)?0\b|<?=\s*'0\b")


def _l3_latching_signals(ir: dict) -> set[str]:
    """Driven signals that, once asserted, are cleared only by reset."""
    latching: set[str] = set()
    for grp in ("output_signals", "internal_signals"):
        for sig in ir.get(grp, []):
            if not isinstance(sig, dict):
                continue
            name = sig.get("specs", {}).get("signal_name", "")
            reset_sig = ((sig.get("hardware_type") or {}).get("reset_behavior")
                         or {}).get("reset_signal") or ""
            asserted = cleared = False
            for c in sig.get("guarded_commands", []):
                if not isinstance(c, dict):
                    continue
                cond, action = str(c.get("condition", "")), str(c.get("action", ""))
                # A command whose guard is the reset itself says nothing about steady-
                # state behaviour.
                if reset_sig and re.fullmatch(
                        rf"\s*!?\s*{re.escape(reset_sig)}\s*", cond):
                    continue
                if _DEASSERT_RE.search(action):
                    cleared = True
                elif re.search(rf"\b{re.escape(name)}\b\s*<?=", action):
                    asserted = True
            if name and asserted and not cleared:
                latching.add(name)
    return latching


def _l3_timebase_gated_by_latching_state(ir: dict, spec: ParsedSpec) -> list[dict]:
    """The time base feeding a spec-required strobe must not be gated by a latching
    downstream flag.
    """
    strobes = _strobe_signals(ir, spec)
    if not strobes:
        return []
    latching = _l3_latching_signals(ir)
    if not latching:
        return []

    driven = {}
    for grp in ("output_signals", "internal_signals"):
        for sig in ir.get(grp, []):
            if isinstance(sig, dict):
                driven[sig.get("specs", {}).get("signal_name", "")] = sig
    driven.pop("", None)

    # Time base = the strobe plus any self-incrementing counter its guards compare
    # against (the divider that actually paces the pulse).
    timebase = set(strobes)
    for name in list(strobes):
        for c in driven.get(name, {}).get("guarded_commands", []) or []:
            if not isinstance(c, dict):
                continue
            for other, sig in driven.items():
                if other in timebase or not re.search(
                        rf"\b{re.escape(other)}\b", str(c.get("condition", ""))):
                    continue
                if any(_SELF_INC_RE.search(str(cc.get("action", "")))
                       for cc in sig.get("guarded_commands", [])
                       if isinstance(cc, dict)):
                    timebase.add(other)

    violations: list[dict] = []
    for name in sorted(timebase):
        for c in driven.get(name, {}).get("guarded_commands", []) or []:
            if not isinstance(c, dict):
                continue
            cond = str(c.get("condition", ""))
            for flag in sorted(latching):
                if flag == name or flag in timebase:
                    continue
                if not re.search(rf"\b{re.escape(flag)}\b", cond):
                    continue
                violations.append(make_item(
                    3, "error", "timebase_gated_by_latching_state",
                    f"'{name}' is part of the time base that produces the "
                    f"spec's single-cycle pulse, but its guard \"{cond}\" "
                    f"references '{flag}', which is never cleared except by "
                    f"reset. Once '{flag}' asserts, the pulse stops forever "
                    f"and a testbench that advances by awaiting it hangs. "
                    f"Remove the '{flag}' term from '{name}''s guards — keep "
                    f"the time base running under its own spec-stated enable "
                    f"only. The counters that must hold their value already "
                    f"do so through '{flag}' in THEIR OWN guards.",
                    signal=name,
                ))
                break
    return violations


def _l3_strobe_sampled_downstream(ir: dict, spec: ParsedSpec) -> list[dict]:
    """Counters gated by SAMPLING a registered single-cycle strobe update one cycle after
    the strobe's edge — a testbench that awaits the strobe's rising edge and then reads
    the counter sees the stale value (stopwatch
    """
    violations: list[dict] = []
    strobes = _strobe_signals(ir, spec)
    if not strobes:
        return violations

    # Each strobe's own literal asserting condition ("X <= 1" guard) — the LITERAL TEXT
    # gets embedded in the error message.
    strobe_expr: dict[str, str] = {}
    for grp in ("output_signals", "internal_signals"):
        for s in ir.get(grp, []):
            name = s.get("specs", {}).get("signal_name", "")
            if name not in strobes:
                continue
            for c in s.get("guarded_commands", []):
                if not isinstance(c, dict):
                    continue
                if re.search(rf"\b{re.escape(name)}\b\s*<?=\s*1(?:'b1)?\b",
                             str(c.get("action", ""))):
                    strobe_expr[name] = str(c.get("condition", ""))
                    break

    for grp in ("output_signals", "internal_signals"):
        for s in ir.get(grp, []):
            specs = s.get("specs", {})
            name = specs.get("signal_name", "")
            ht = s.get("hardware_type") or {}
            if (ht.get("logic_style") != "sequential" or not name
                    or name in strobes):
                continue
            for c in s.get("guarded_commands", []):
                if not isinstance(c, dict):
                    continue
                cond = str(c.get("condition", ""))
                hit = next((p for p in strobes
                            if re.search(rf"\b{re.escape(p)}\b", cond)), None)
                if hit:
                    expr = strobe_expr.get(hit)
                    fix = (
                        f"Replace '{hit}' in '{name}''s guard with this "
                        f"EXACT boolean expression, copied verbatim (do "
                        f"NOT introduce a new registered/counter signal — "
                        f"the replacement must be the raw comparison, "
                        f"evaluated combinationally, not sampled through "
                        f"any register): \"{expr}\""
                        if expr else
                        f"Replace '{hit}' in '{name}''s guard with the "
                        f"raw boolean expression that sets '{hit}' to 1 — "
                        f"evaluated combinationally, not through any "
                        f"register."
                    )
                    violations.append(make_item(
                        3, "error", "strobe_sampled_downstream",
                        f"'{name}' is gated by sampling the registered "
                        f"strobe '{hit}' — it updates one cycle AFTER the "
                        f"strobe's edge, so an observer synchronized to "
                        f"the strobe reads the stale value. {fix} Both "
                        f"'{name}' and '{hit}' must update on the same "
                        f"clock edge.",
                        signal=name,
                    ))
                    break
    return violations


def _l3_phase_decode_input_conjunct(ir: dict, spec: ParsedSpec) -> list[dict]:
    """A combinational phase output that decodes state PLUS a negated input deasserts
    combinationally the moment that input rises
    """
    violations: list[dict] = []
    inputs = {s.get("specs", {}).get("signal_name", "")
              for s in ir.get("input_signals", [])}
    inputs.discard("")
    state_regs = {
        s.get("specs", {}).get("signal_name", "")
        for s in ir.get("internal_signals", [])
        if "state" in s.get("specs", {}).get("signal_name", "").lower()
    }
    state_regs.discard("")
    if not inputs or not state_regs:
        return violations
    st_alt = "|".join(re.escape(r) for r in state_regs)
    pure_re = re.compile(rf"^\s*(?:{st_alt})\s*==\s*\w+\s*$")
    for s in ir.get("output_signals", []):
        specs = s.get("specs", {})
        name = specs.get("signal_name", "")
        ht = s.get("hardware_type") or {}
        if ht.get("logic_style") != "combinational" or not name:
            continue
        asserting = []
        for c in s.get("guarded_commands", []):
            if isinstance(c, dict) and re.search(
                    rf"\b{re.escape(name)}\b\s*=\s*1(?:'b1)?\b",
                    str(c.get("action", ""))):
                asserting.append(str(c.get("condition", "")).strip())
        if not any(pure_re.fullmatch(cond) for cond in asserting):
            continue
        for cond in asserting:
            if pure_re.fullmatch(cond):
                continue
            if not re.search(rf"(?:{st_alt})\s*==", cond):
                continue
            neg = next((i for i in inputs
                        if re.search(rf"!\s*{re.escape(i)}\b", cond)), None)
            if neg:
                violations.append(make_item(
                    3, "error", "phase_decode_input_conjunct",
                    f"'{name}' mixes a pure state decode with the guard "
                    f"'{cond}', which conjoins the negated input "
                    f"'!{neg}' — the output deasserts combinationally in "
                    f"the SAME cycle '{neg}' rises, instead of staying "
                    f"asserted through the phase's final cycle and "
                    f"deasserting via the state transition one cycle "
                    f"later. Decode the phase from the STATE ONLY; let "
                    f"the state machine's transition (which '{neg}' "
                    f"triggers) end the phase.",
                    signal=name,
                ))
                break
    return violations


def _split_conjuncts(cond: str) -> list[str]:
    return [t.strip() for t in cond.split("&&") if t.strip()]


def _strip_reset_conjunct(cond: str) -> str:
    return re.sub(r"^\s*!?\w*rese?t\w*\s*&&\s*", "", cond).strip()


def _is_zero_clear(name: str, action: str) -> bool:
    return bool(re.fullmatch(
        rf"\s*{re.escape(name)}\s*<?=\s*(?:0|1'b0|'b0|\d+'[bhd]0+)\s*",
        action))


def _l3_completion_guard_style_mismatch(ir: dict) -> list[dict]:
    """PILOT CHECK, WARNING severity only (does not gate audit_passed or force a retry —
    recorded for corpus observation before any future promotion).
    """
    violations: list[dict] = []
    state_regs = {
        s.get("specs", {}).get("signal_name", "")
        for s in ir.get("internal_signals", [])
        if "state" in s.get("specs", {}).get("signal_name", "").lower()
    }
    state_regs.discard("")
    if not state_regs:
        return violations

    # transitions[state_reg] = [(condition_text, target_state), ...]
    transitions: dict[str, list[tuple[str, str]]] = {sr: [] for sr in state_regs}
    for s in ir.get("internal_signals", []):
        name = s.get("specs", {}).get("signal_name", "")
        if name not in state_regs:
            continue
        for c in s.get("guarded_commands", []):
            if not isinstance(c, dict):
                continue
            m = re.search(rf"\b{re.escape(name)}\b\s*<?=\s*(\w+)",
                          str(c.get("action", "")))
            if m:
                transitions[name].append(
                    (_strip_reset_conjunct(str(c.get("condition", ""))), m.group(1)))

    # by_target[target_state] = [(signal_name, style, condition), ...]
    by_target: dict[str, list[tuple[str, str, str]]] = {}
    for grp in ("output_signals", "internal_signals"):
        for s in ir.get(grp, []):
            name = s.get("specs", {}).get("signal_name", "")
            if not name or name in state_regs:
                continue
            ht = s.get("hardware_type") or {}
            if ht.get("logic_style") != "sequential":
                continue
            for c in s.get("guarded_commands", []):
                if not isinstance(c, dict):
                    continue
                action = str(c.get("action", ""))
                if _is_zero_clear(name, action):
                    continue
                cond = _strip_reset_conjunct(str(c.get("condition", "")))
                if not cond:
                    continue
                matched = False
                for sr in state_regs:
                    bm = re.fullmatch(rf"{re.escape(sr)}\s*==\s*(\w+)", cond)
                    if bm:
                        by_target.setdefault(bm.group(1), []).append(
                            (name, "bare", cond))
                        matched = True
                        break
                    conjs = _split_conjuncts(cond)
                    if not conjs:
                        continue
                    src_m = re.fullmatch(rf"{re.escape(sr)}\s*==\s*(\w+)", conjs[0])
                    if not src_m:
                        continue
                    remainder = set(conjs[1:])
                    for trans_cond, target in transitions.get(sr, []):
                        t_conjs = _split_conjuncts(trans_cond)
                        if not t_conjs or t_conjs[0] != conjs[0]:
                            continue
                        if remainder <= set(t_conjs[1:]):
                            by_target.setdefault(target, []).append(
                                (name, "predecessor", cond))
                            matched = True
                            break
                    if matched:
                        break

    for target, entries in by_target.items():
        styles = {style for _, style, _ in entries}
        if len(styles) < 2:
            continue
        detail = "; ".join(f"'{n}' ({style}: \"{c}\")" for n, style, c in entries)
        violations.append(make_item(
            3, "warning", "completion_guard_style_mismatch",
            f"signals reaching state '{target}' use inconsistent guard "
            f"styles — {detail}. A 'bare state==TARGET' guard is a "
            f"registered decode that lands one cycle AFTER the FSM enters "
            f"TARGET; a guard matching the predecessor state's own "
            f"transition-into-TARGET condition lands on the SAME edge. If "
            f"these signals are meant to become valid together (a "
            f"completion flag and the data/status it gates), mixing the "
            f"two styles makes one visible a cycle before/after the "
            f"other — align them to the same style.",
            target_state=target,
        ))
    return violations


def _l3_phase_signal_negated_exit_input(ir: dict) -> list[dict]:
    """A combinational output asserted while the FSM occupies state S has its guard conjoin
    the NEGATION of an input that is ALSO a bare (non-negated) conjunct in state S's own
    transition-OUT-of-S condition
    """
    violations: list[dict] = []
    inputs = {s.get("specs", {}).get("signal_name", "")
              for s in ir.get("input_signals", [])}
    inputs.discard("")
    if not inputs:
        return violations
    state_regs = {
        s.get("specs", {}).get("signal_name", "")
        for s in ir.get("internal_signals", [])
        if "state" in s.get("specs", {}).get("signal_name", "").lower()
    }
    state_regs.discard("")
    if not state_regs:
        return violations

    # exit_inputs[(state_reg, SRC_STATE)] = set of bare (non-negated) input conjuncts
    # appearing in a transition OUT of SRC_STATE (to a DIFFERENT target
    exit_inputs: dict[tuple[str, str], set[str]] = {}
    for s in ir.get("internal_signals", []):
        name = s.get("specs", {}).get("signal_name", "")
        if name not in state_regs:
            continue
        for c in s.get("guarded_commands", []):
            if not isinstance(c, dict):
                continue
            cond = _strip_reset_conjunct(str(c.get("condition", "")))
            conjs = _split_conjuncts(cond)
            if not conjs:
                continue
            src_m = re.fullmatch(rf"{re.escape(name)}\s*==\s*(\w+)", conjs[0])
            if not src_m:
                continue
            src = src_m.group(1)
            m = re.search(rf"\b{re.escape(name)}\b\s*<?=\s*(\w+)",
                          str(c.get("action", "")))
            if not m or m.group(1) == src:
                continue
            for term in conjs[1:]:
                if term in inputs:
                    exit_inputs.setdefault((name, src), set()).add(term)

    if not exit_inputs:
        return violations

    for s in ir.get("output_signals", []) + ir.get("internal_signals", []):
        name = s.get("specs", {}).get("signal_name", "")
        ht = s.get("hardware_type") or {}
        if ht.get("logic_style") != "combinational" or not name:
            continue
        for c in s.get("guarded_commands", []):
            if not isinstance(c, dict):
                continue
            action = str(c.get("action", ""))
            if not re.search(rf"\b{re.escape(name)}\b\s*=\s*1(?:'b1)?\b", action):
                continue
            cond = _strip_reset_conjunct(str(c.get("condition", "")))
            conjs = _split_conjuncts(cond)
            for (sr, src), bare_inputs in exit_inputs.items():
                if conjs[:1] != [f"{sr} == {src}"]:
                    continue
                for inp in bare_inputs:
                    if f"!{inp}" in conjs or f"! {inp}" in conjs:
                        violations.append(make_item(
                            3, "error", "phase_signal_negated_exit_input",
                            f"'{name}' asserts under '{cond}', negating "
                            f"'{inp}' — but '{inp}' (bare, non-negated) is "
                            f"also what triggers {sr}'s own transition OUT "
                            f"of '{src}'. This cuts '{name}''s assertion "
                            f"window short by exactly the cycle {inp} "
                            f"arrives, instead of lasting the full '{src}' "
                            f"occupancy and dropping only when {sr} itself "
                            f"leaves '{src}'. Drive '{name}' from "
                            f"'{sr} == {src}' alone (or an equivalent "
                            f"phase-decode that does not reference "
                            f"'{inp}').",
                            signal=name,
                        ))
    return violations


def _l3_invented_param_literal_default(ir: dict, spec: ParsedSpec) -> list[dict]:
    """An INVENTED parameter (name never appears in the spec text) whose literal integer
    default equals 2^(another parameter's own default in the same IR) is a silently-
    derived quantity given a fixed value instead of the
    """
    violations: list[dict] = []
    raw = getattr(spec, "raw", "") or ""
    params = ir.get("parameters", [])
    other_defaults = []
    for p in params:
        d = p.get("default")
        if isinstance(d, int) and not p.get("localparam"):
            other_defaults.append((p.get("name", ""), d))
    for p in params:
        name = p.get("name", "")
        default = p.get("default")
        if (not name or p.get("localparam")
                or not isinstance(default, int)
                or re.search(rf"\b{re.escape(name)}\b", raw)):
            continue
        for other_name, other_default in other_defaults:
            if other_name == name or other_default <= 0:
                continue
            if default == (1 << other_default):
                violations.append(make_item(
                    2, "error", "invented_param_literal_default",
                    f"parameter '{name}' (default {default}) is never "
                    f"named in the spec and its value equals 2^{other_default} "
                    f"— exactly 2 raised to parameter '{other_name}''s own "
                    f"default — meaning '{name}' is a SILENTLY DERIVED "
                    f"quantity given a fixed literal instead of the "
                    f"derivation formula. A test harness overrides only "
                    f"spec-named parameters; sweeping '{other_name}' to a "
                    f"non-default value leaves '{name}' pinned at "
                    f"{default}, corrupting every width/index computed "
                    f"from it. Mark '{name}' \"localparam\": true with "
                    f"\"default\": \"1 << {other_name}\" (or the actual "
                    f"derivation expression), or better, inline that "
                    f"expression directly wherever '{name}' would have "
                    f"been used and drop the parameter entirely.",
                    signal=name,
                ))
                break
    return violations


def layer3_consistency(
    ir: dict,
    spec: ParsedSpec,
    expected_module_name: str | None = None,
) -> list[dict]:
    violations: list[dict] = []
    violations += _l3_module_header(ir, spec, expected_module_name)
    violations += _l3_gca_guards(ir, spec)
    comb_viols, kmap_result, dt_result = _l3_comb_spec(ir, spec)
    violations += comb_viols
    wf_viols, waveform_active = _l3_waveform(ir, spec)
    violations += wf_viols
    violations += _l3_for_commands(ir, spec)
    violations += _l3_bcd_packed_digit_arithmetic(ir, spec)
    violations += _l3_gca_duplicate_guard(ir)
    violations += _l3_unconsumed_inputs(ir)
    violations += _l3_boundary_condition_not_implemented(ir)
    violations += _l3_boundary_freeze_not_encoded(ir)
    violations += _l3_invented_param_literal_default(ir, spec)
    violations += _l3_latency_flag_combinational(ir, spec)
    violations += _l3_strobe_combinational(ir, spec)
    violations += _l3_strobe_signal_missing(ir, spec)
    violations += _l3_strobe_sampled_downstream(ir, spec)
    violations += _l3_timebase_gated_by_latching_state(ir, spec)
    violations += _l3_phase_output_registered_late(ir, spec)
    violations += _l3_phase_decode_input_conjunct(ir, spec)
    violations += _l3_phase_signal_negated_exit_input(ir)
    violations += _l3_completion_guard_style_mismatch(ir)
    violations += _l3_recurrence_double_advance(ir)
    violations += _l3_shift_tap_underived(ir)
    violations += _l3_shift_position_claim_underived(ir, spec)
    violations += _l3_unreachable_internal_signals(ir, spec)
    violations += _l3_concat_width(ir)
    # Suppress comb_gca_omits_inputs when a cell-level verifier already ran
    if (kmap_result is not None) or (dt_result is not None) or waveform_active:
        violations = [v for v in violations if v.get("check") != "comb_gca_omits_inputs"]
    return violations
