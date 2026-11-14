# Layer 4 — FSM / state-parameter integrity sub-checks.
import re

from ._audit_common import (
    make_item, ParsedSpec,
)

# Verilog sized/based literal ("8'h00", "1'b0", "'d15") or plain integer.
_VERILOG_LITERAL_RE = re.compile(
    r"^\s*\d*\s*'\s*[bBdDhHoO]\s*[0-9a-fA-F_xXzZ]+\s*$|^\s*\d+\s*$"
)


# --- Helpers ---

def _param_entries(ir: dict) -> list[dict]:
    params = ir.get("parameters", [])
    return [p for p in params if isinstance(p, dict) and p.get("name")]


def _localparam_values(ir: dict) -> dict[str, "int | str"]:
    """{name: default} for parameters flagged localparam (state encodings)."""
    return {
        p["name"]: p.get("default")
        for p in _param_entries(ir)
        if p.get("localparam") is True
    }


def _all_param_names(ir: dict) -> set[str]:
    return {p["name"] for p in _param_entries(ir)}


def _driven_signals(ir: dict):
    for key in ("output_signals", "internal_signals"):
        for sig in ir.get(key, []):
            yield sig


def _scalar_cmds(sig: dict) -> list[tuple[str, str]]:
    """(condition, action) pairs, excluding parametric for-loop commands."""
    return [
        (c.get("condition", ""), c.get("action", ""))
        for c in sig.get("guarded_commands", [])
        if isinstance(c, dict) and "index_var" not in c
    ]


def _reset_value_of(sig: dict):
    rb = (sig.get("hardware_type") or {}).get("reset_behavior")
    if isinstance(rb, dict):
        return rb.get("reset_value")
    return None


# --- State-parameter structural checks ---

def _l4_state_params(ir: dict) -> list[dict]:
    violations: list[dict] = []
    localparams = _localparam_values(ir)
    param_names = _all_param_names(ir)

    # --- reset_value resolvability (all driven sequential signals) ---
    for sig in _driven_signals(ir):
        name = sig.get("specs", {}).get("signal_name", "?")
        rv = _reset_value_of(sig)
        if isinstance(rv, str) and not _VERILOG_LITERAL_RE.match(rv) \
                and rv not in param_names:
            violations.append(make_item(
                4, "error", "reset_value_unresolvable",
                f"Signal '{name}' reset_behavior.reset_value is '{rv}', which is "
                f"neither a Verilog literal nor a declared parameter name. If it "
                f"is an FSM reset state, declare it in 'parameters' with "
                f"\"localparam\": true and an explicit integer encoding value; "
                f"otherwise use a numeric or Verilog-literal reset value.",
                signal=name,
                reset_value=rv,
            ))

    if not localparams:
        return violations

    clock_sigs: set[str] = set()
    reset_sigs: set[str] = set()
    for sig in _driven_signals(ir):
        cd = (sig.get("hardware_type") or {}).get("clock_domain")
        if isinstance(cd, dict):
            clock_sigs.add(cd.get("clock", ""))
        rb = (sig.get("hardware_type") or {}).get("reset_behavior")
        if isinstance(rb, dict):
            reset_sigs.add(rb.get("reset_signal", ""))
    clock_sigs.discard("")
    reset_sigs.discard("")
    one_bit_inputs: set[str] = {
        s.get("specs", {}).get("signal_name", "")
        for s in ir.get("input_signals", [])
        if s.get("specs", {}).get("width") == 1
        and s.get("specs", {}).get("data_type") == "wire"
        and s.get("specs", {}).get("signal_name", "") not in clock_sigs
        and s.get("specs", {}).get("signal_name", "") not in reset_sigs
    }
    one_bit_inputs.discard("")

    referenced_params: set[str] = set()
    _cond_eq_re = re.compile(r"\b(\w+)\s*==\s*([01])\b")

    for sig in _driven_signals(ir):
        specs = sig.get("specs", {})
        sname = specs.get("signal_name", "")
        width = specs.get("width", 1)
        if not sname:
            continue
        cmds = _scalar_cmds(sig)
        rv = _reset_value_of(sig)

        # Which localparam states this signal COMPARES itself to / ASSIGNS.
        guard_states: set[str] = set()
        assigned_states: set[str] = set()
        for cond, act in cmds:
            for p in localparams:
                if re.search(rf"\b{re.escape(sname)}\s*==\s*{re.escape(p)}\b", cond):
                    guard_states.add(p)
                if re.search(rf"\b{re.escape(sname)}\s*<=\s*{re.escape(p)}\b", act):
                    assigned_states.add(p)
            # any mention counts toward "referenced" (incl.
            text = f"{cond} {act}"
            for p in localparams:
                if re.search(rf"\b{re.escape(p)}\b", text):
                    referenced_params.add(p)
        if isinstance(rv, str) and rv in localparams:
            assigned_states.add(rv)
            referenced_params.add(rv)

        is_state_register = bool(guard_states or assigned_states)
        if not is_state_register:
            continue

        used_states = guard_states | assigned_states

        # --- encoding fits declared width ---
        if isinstance(width, int) and width >= 1:
            for p in sorted(used_states):
                val = localparams.get(p)
                if isinstance(val, int) and val >= (1 << width):
                    violations.append(make_item(
                        4, "error", "state_encoding_exceeds_width",
                        f"State register '{sname}' has width {width} "
                        f"(max value {(1 << width) - 1}) but state '{p}' is "
                        f"encoded as {val}. Widen the register in specs.width "
                        f"or fix the state's encoding value in parameters.",
                        signal=sname,
                        state=p,
                        encoding_value=val,
                        declared_width=width,
                    ))

        # --- every entered state has an outgoing transition ---
        for p in sorted(assigned_states - guard_states):
            violations.append(make_item(
                4, "warning", "state_no_outgoing_transition",
                f"State '{p}' is entered by '{sname}' (assignment or reset) "
                f"but never appears in any of '{sname}''s guard conditions — "
                f"the FSM would silently hold there forever. Add guarded "
                f"commands with condition '{sname} == {p} && <input cond>' "
                f"covering its outgoing transitions (or a self-loop if the "
                f"spec wants it to stay).",
                signal=sname,
                state=p,
            ))

        # --- binary-input transition completeness ---
        if one_bit_inputs:
            for p in sorted(guard_states):
                state_conds = [
                    cond for cond, _act in cmds
                    if re.search(rf"\b{re.escape(sname)}\s*==\s*{re.escape(p)}\b", cond)
                ]
                # catch-all: a guard that is ONLY the state comparison
                has_catch_all = any(
                    re.fullmatch(
                        rf"\(?\s*{re.escape(sname)}\s*==\s*{re.escape(p)}\s*\)?",
                        cond.strip(),
                    )
                    for cond in state_conds
                )
                if has_catch_all:
                    continue
                covered: dict[str, set[int]] = {}
                for cond in state_conds:
                    for m in _cond_eq_re.finditer(cond):
                        isig, val = m.group(1), int(m.group(2))
                        if isig in one_bit_inputs:
                            covered.setdefault(isig, set()).add(val)
                for isig, vals in covered.items():
                    for missing_val in ({0, 1} - vals):
                        covered_val = next(iter(vals - {missing_val}))
                        violations.append(make_item(
                            4, "error", "fsm_binary_transition_incomplete",
                            f"State '{p}' of register '{sname}' has a guard for "
                            f"'{isig} == {covered_val}' but none for "
                            f"'{isig} == {missing_val}'. Add a guarded command "
                            f"with condition '{sname} == {p} && {isig} == "
                            f"{missing_val}' and the correct next-state action "
                            f"(usually back to the reset state if the sequence "
                            f"is broken, or a self-loop).",
                            signal=sname,
                            from_state=p,
                            input_signal=isig,
                            missing_value=missing_val,
                            covered_value=covered_val,
                        ))

    # --- declared-but-unused state parameters ---
    for p in sorted(set(localparams) - referenced_params):
        violations.append(make_item(
            4, "warning", "state_param_unused",
            f"Parameter '{p}' is declared with \"localparam\": true but is "
            f"never referenced in any guarded command or reset_value. Remove "
            f"it, or add the missing transitions/outputs that use it.",
            state=p,
        ))

    return violations


# --- Successive-cycle sequence-detector shift-register timing check ---

def _l4_fsm_sequence_detector(
    ir: dict,
    spec: "ParsedSpec | None",
) -> list[dict]:
    """Successive-cycle shift-register timing check (independent of fsm_meta)."""
    violations: list[dict] = []
    # Comparing the old history-register value to the full pattern detects one cycle
    # late; the guard must include the current input.
    if spec is not None:
        spec_lower_seq = spec.raw.lower()
        successive_seq_cue = (
            "successive clock cycles" in spec_lower_seq
            or "successive cycles" in spec_lower_seq
            or "produced the values" in spec_lower_seq
        )
        if successive_seq_cue:
            input_names_seq = {
                s.get("specs", {}).get("signal_name", "")
                for s in ir.get("input_signals", [])
                if s.get("specs", {}).get("width") == 1
            }
            input_names_seq.discard("")
            seq_regs: dict[str, str] = {}
            for sig in ir.get("internal_signals", []):
                sig_name = sig.get("specs", {}).get("signal_name", "")
                if not sig_name:
                    continue
                for cmd in sig.get("guarded_commands", []):
                    if "index_var" in cmd:
                        continue
                    expr = f"{cmd.get('condition', '')} {cmd.get('action', '')}"
                    if re.search(
                        rf"\b{re.escape(sig_name)}\s*<=\s*\{{\s*{re.escape(sig_name)}\s*\[",
                        expr,
                    ):
                        for inp in input_names_seq:
                            if re.search(rf"\b{re.escape(inp)}\b", expr):
                                seq_regs[sig_name] = inp

            if seq_regs:
                state_sig = None
                for sig in ir.get("internal_signals", []):
                    name = sig.get("specs", {}).get("signal_name", "")
                    if name.lower() in {"state", "current_state", "fsm_state"}:
                        state_sig = sig
                        break
                if state_sig:
                    for idx, cmd in enumerate(state_sig.get("guarded_commands", [])):
                        if "index_var" in cmd:
                            continue
                        guard = cmd.get("condition", "")
                        action = cmd.get("action", "")
                        expr = f"{guard} : {action}"
                        for seq_reg, inp in seq_regs.items():
                            if (
                                re.search(rf"\b{re.escape(seq_reg)}\s*==\s*\d+'\s*b[01_xzXZ]+", guard)
                                and not re.search(rf"\b{re.escape(inp)}\b", guard)
                                and "{" not in guard
                            ):
                                violations.append(make_item(
                                    4, "error", "fsm_sequence_compares_old_shift_register",
                                    f"State transition command {idx} compares old shift/history "
                                    f"register '{seq_reg}' to a complete input sequence without "
                                    f"including current input '{inp}'. Since '{seq_reg}' is updated "
                                    "on the same clock edge, the guard detects the sequence one "
                                    "cycle late. Compare the next shifted value or use explicit "
                                    "prefix-match states.",
                                    signal=seq_reg,
                                    input_signal=inp,
                                    command_index=idx,
                                    gca_expression=expr,
                                ))

    return violations


def layer4_fsm_integrity(ir: dict, spec: ParsedSpec | None = None) -> list[dict]:
    violations: list[dict] = []
    violations += _l4_state_params(ir)
    violations += _l4_fsm_sequence_detector(ir, spec)
    return violations
