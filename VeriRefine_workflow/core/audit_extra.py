# Mapping from audit check name → repair guidance injected into the IR-regen prompt.

_AUDIT_EXTRA: dict[str, str] = {
    "fsm_state_uncovered": (
        "Add GCA commands for this state to the state register signal's guarded_commands list."
    ),
    "fsm_binary_transition_incomplete": (
        "Add the missing guarded command to the state register's "
        "guarded_commands: condition '<state_reg> == <from_state> && "
        "<input> == <missing value>', action '<state_reg> <= <to_state>'.\n"
        "To determine the correct to_state, apply prefix-overlap analysis:\n"
        "  (1) Identify the target sequence prefix that the current from_state "
        "represents (the portion of the target sequence matched so far when in "
        "this state — e.g. if S2 was entered after seeing '11', it represents '11').\n"
        "  (2) Append the missing input bit to form string P.\n"
        "  (3) Find the LONGEST proper suffix of P that is also a prefix of the "
        "target sequence.\n"
        "  (4) If such a suffix exists, go to the state representing that prefix "
        "(NOT to IDLE — do NOT default to IDLE without performing this check).\n"
        "  (5) Only use IDLE if no non-empty suffix of P matches any prefix of "
        "the target sequence.\n"
        "Example: state S2 represents '11' (seen in '1101'). Missing input bit=1. "
        "P='111'. Longest suffix of '111' that is a prefix of '1101' is '11'. "
        "Therefore to_state=S2 (self-loop), NOT IDLE."
    ),
    "reset_value_unresolvable": (
        "reset_behavior.reset_value must be a numeric value, a Verilog literal "
        "(e.g. \"8'h00\"), or the NAME of a parameter declared in 'parameters'. "
        "For an FSM reset state, declare the state in 'parameters' with "
        "\"localparam\": true and an explicit integer encoding value, then set "
        "reset_value to that state's name."
    ),
    "state_encoding_exceeds_width": (
        "The state's encoding value in 'parameters' does not fit in the state "
        "register's specs.width. Either widen the state register (width >= "
        "ceil(log2(max encoding + 1))) or renumber the state encodings so every "
        "value fits."
    ),
    "state_no_outgoing_transition": (
        "Every state the FSM can enter needs at least one outgoing guarded "
        "command on the state register: condition '<state_reg> == <state> && "
        "<input cond>', action '<state_reg> <= <next state>'. Add the missing "
        "transitions (or an explicit self-loop if the spec wants the FSM to "
        "stay in that state)."
    ),
    "state_param_unused": (
        "Remove the unused \"localparam\": true parameter, or add the missing "
        "guarded commands (transitions and/or output decodes) that reference it."
    ),
    "internal_signal_unreachable": (
        "Decide which defect this is and fix accordingly. "
        "(a) If the spec's Implementation section describes the structure this "
        "signal belongs to (e.g. bit-level full adders with a carry chain, "
        "generate/propagate terms, neighbour/padding logic), the OUTPUT "
        "guarded_commands are wrong, not the signal: rewrite the outputs to be "
        "computed FROM the declared intermediate signals, bit by bit, exactly "
        "as the spec describes — do NOT keep a word-level shortcut like "
        "'out = a + b + cin' next to an unused carry chain, and complete the "
        "chain if links are missing (e.g. the final carry that drives cout). "
        "(b) Only if the spec does NOT call for this structure, DELETE the "
        "unused signal. Never leave a declared signal that no other signal "
        "reads."
    ),
    "module_name_mismatch": (
        "Copy the module name character-for-character from the spec's "
        "'module <Name>' declaration. Do not use generic names like 'top_level_module'."
    ),
    "citation_verbatim": (
        "Copy the spec sentence CHARACTER-FOR-CHARACTER — do not paraphrase, "
        "reorder words, or summarize. The audit matches word-by-word against the spec."
    ),
    "comb_gca_or_in_guard": (
        "DO NOT rewrite or change any other GCA commands. ONLY split the guard "
        "shown above that contains '||': replace it with one separate GCA command "
        "per OR-separated term. Each replacement guard must be a pure && conjunction. "
        "Example: '(!a && b) || (a && !c) : out = 1' → two commands: "
        "'!a && b : out = 1' and 'a && !c : out = 1'."
    ),
    "kmap_cell_mismatch": (
        "The exact corrected GCA expression is shown in the message above. "
        "Find the existing command for this cell (same guard variables) and correct "
        "its output value, OR add the new command if it is missing. "
        "Do NOT rewrite or remove any other GCA commands."
    ),
    "gca_operator_style_mismatch": (
        "Fix ONLY the assignment operator of the flagged command: blocking '=' "
        "for combinational/latch signals, non-blocking '<=' for sequential. "
        "Do not change the guard or the assigned value."
    ),
    "comb_missing_default": (
        "Append one final catch-all command 'default : <signal> = 0' (or the "
        "value the spec implies for the uncovered cases). Do not modify the "
        "existing commands."
    ),
    "combinational_loop": (
        "A combinational signal cannot read its own current value. If the "
        "spec wants the signal to HOLD its value in some branch, it is a "
        "latch (logic_style 'latch', drop the hold branch) or a flip-flop "
        "(logic_style 'sequential' with a clock_domain) — reclassify the "
        "signal instead of keeping the self-reference."
    ),
    "port_direction_mismatch": (
        "Move the signal to the array matching the spec's declared direction: "
        "outputs need hardware_type + guarded_commands; inputs carry specs only."
    ),
    "kmap_mux_vector_mismatch": (
        "For K-map mux-vector outputs, map each K-map column to mux input index "
        "by the BINARY VALUE of the column label, not by visual position. "
        "In Gray-order columns 00, 01, 11, 10: column 10 maps to vector bit [2] "
        "and column 11 maps to vector bit [3]. Apply only the exact bit/cell fixes "
        "listed in the audit message."
    ),
    "decimal_tt_mismatch": (
        "The exact corrected GCA expression is shown in the message above. "
        "For each listed decimal input: either change the existing command's output value "
        "to the required value, OR add a new command if none exists for that input. "
        "Do NOT rewrite or remove any other GCA commands."
    ),
    "gca_negated_conj_guard": (
        "REMOVE the guard shown above — it is a negated complex expression that "
        "overrides all more-specific guards below it (De Morgan: !(a&&b) = !a||!b). "
        "Do NOT rewrite it as an explicit OR guard either. Instead, restructure the "
        "command list so that: (1) all specific positive conditions come first, each "
        "as a plain && conjunction guard; (2) the catch-all default comes LAST as "
        "'true : <signal> <op> <default_value>'. "
        "Example — WRONG: ['a&&b : s<=1', '!(a&&b) : s<=0', 'a&&state : s<=1']. "
        "CORRECT: ['a&&b : s<=1', 'a&&state : s<=1', 'true : s<=0']."
    ),
    "for_cmd_oob_ref": (
        "REMOVE the parametric (index_var) guarded_commands entry that contains the "
        "out-of-bounds reference. Instead, add a SCALAR guarded_commands entry (no "
        "index_var) for the boundary index. Derive the scalar command by taking the "
        "parametric entry's condition/action and substituting the out-of-range "
        "reference with 0, then SIMPLIFY: "
        "(1) any AND-term that contains the raw OOB reference (not negated) → entire term = 0 → DROP it; "
        "(2) any AND-term that contains the negated OOB reference (!oob) → that factor = 1 → REMOVE only that factor. "
        "Example: interior expression '(A && B && !q[-1]) || (A && B && q[-1])'. "
        "For boundary q[0] where q[-1]=0: "
        "  '(A && B && !q[-1])' → !q[-1]=1 → keep as '(A && B)'; "
        "  '(A && B && q[-1])'  → q[-1]=0  → drop. "
        "Result: 'guard : q[0] <= (A && B)'. No literal 0 or 1 in the final GCA."
    ),
    "for_cmd_boundary_gap": (
        "IMPORTANT: Do NOT change or remove the existing parametric (index_var) "
        "guarded_commands entry — it is correct and must remain unchanged. "
        "Only ADD new scalar guarded_commands entries (no index_var) for each "
        "uncovered boundary index listed in the error message. "
        "To derive each boundary command: take the parametric entry's condition/"
        "action, substitute the out-of-range neighbour with 0, then SIMPLIFY — "
        "do NOT leave literal '0' or '!0' in the final expression. "
        "Simplification rules: (1) any AND-term that contains the raw boundary "
        "variable (no negation) → entire OR-term = 0 → drop it; "
        "(2) any AND-term that contains !boundary_variable → that factor = 1 → "
        "remove that factor, keep the rest of the AND-term. "
        "Example: interior expression '(A && B && !C) || (A && B && C)'. "
        "For boundary index where C=0: "
        "  '(A && B && !C)' → !C=1 → keep as '(A && B)'; "
        "  '(A && B && C)'  → C=0  → drop. "
        "Result: '!load : sig[0] <= (A && B)'. "
        "No literal 0 or 1 constants in the final GCA."
    ),
    "fsm_sequence_compares_old_shift_register": (
        "Do not detect a successive-cycle input sequence by comparing the old "
        "shift/history register value. Either use explicit prefix states "
        "(for 1,0,1: S0 -> S1 -> S10 -> found) with fallback/overlap rows, "
        "or compare the next shifted value such as {history[1:0], x} == 3'b101."
    ),
    "onehot_next_state_output_mismatch": (
        "For one-hot partial next-state logic, Yk is the next-state input for "
        "state bit y[k], not the current value y[k]. Derive Yk by collecting "
        "all transitions whose destination state is encoded by y[k], using "
        "source-state one-hot bits and the transition input value."
    ),
    "waveform_seq_mismatch": (
        "The simulation waveform shows the flip-flop next value does not match "
        "what the GCA computes. Do NOT rewrite other commands. Either: "
        "(a) add the missing command shown in the message, OR "
        "(b) fix the existing command whose guard incorrectly fires. "
        "ALSO check hardware_type.logic_style: if this output changes at the SAME "
        "posedge it was sampled (not one cycle later), it is COMBINATIONAL — change "
        "logic_style to 'combinational', rewrite the GCA with '=' (not '<='), and "
        "express the output as a function of inputs and the current state register."
    ),
    "waveform_comb_mismatch": (
        "The simulation waveform shows the combinational output does not match "
        "what the GCA computes at this posedge. Do NOT rewrite other commands. "
        "Either add the missing command or fix the incorrectly firing command. "
        "Also verify that the signal's hardware_type.logic_style is 'combinational' "
        "and that the GCA action uses '=' (continuous/blocking assignment). "
        "If this output actually depends on a flip-flop state register, make sure "
        "the state register signal name is referenced in the guards, not just inputs."
    ),
    "loop_index_out_of_range": (
        "A parametric guarded command is emitted once for every value of "
        "index_var from range_from to range_to, so every index expression it "
        "uses must stay inside the declared range of the signal it indexes at "
        "BOTH endpoints of that loop.\n"
        "Fix by making the index expression and the loop range agree, whichever "
        "one the spec supports:\n"
        "  (a) if element k of the result is built from element k of the "
        "operands, index them with the bare index variable — 'X[i]', not "
        "'X[i+1]' or 'X[i-1]';\n"
        "  (b) if the command genuinely relates NEIGHBOURING elements (a carry "
        "chain reading element i-1, a reversal reading element N-1-i), keep the "
        "offset and narrow range_from/range_to so the shifted expression still "
        "lands inside the operand, then add a separate scalar command for the "
        "boundary element the loop no longer covers.\n"
        "Never widen a signal just to make an out-of-range index legal: an "
        "out-of-range bit-select is not an error in Verilog, it evaluates to x, "
        "so this is silently wrong data rather than a compile failure."
    ),
    "truncated_arith_extract": (
        "A carry, borrow, or overflow bit cannot be read out of an inline "
        "arithmetic expression. Verilog sizes an expression from its context, "
        "so in 'dst = (a + b) >> N' the addition is evaluated at the "
        "destination's width and the bit above it is discarded before the shift "
        "or bit-select runs; the result is a constant 0.\n"
        "Fix by giving the full-width result its own declared signal:\n"
        "  (1) add an internal signal one bit wider than the operands "
        "(width = operand_width + 1);\n"
        "  (2) assign the sum to it with the operands explicitly zero-extended "
        "to that width, e.g. action \"wide = {1'b0, a} + {1'b0, b} + carry_in\";\n"
        "  (3) drive the sum output from the low bits of that signal "
        "(\"sum = wide[operand_width-1:0]\") and the carry output from its top "
        "bit (\"carry_out = wide[operand_width]\").\n"
        "Do not repeat the arithmetic in two commands — compute it once into "
        "the widened signal and select both results out of it, so the sum and "
        "the carry can never disagree."
    ),
    "timebase_gated_by_latching_state": (
        "Delete the named latching flag from the guards of EVERY time-base "
        "signal listed (the divider/counter and the pulse itself), leaving "
        "the rest of each guard exactly as it is. The time base keeps running "
        "under its own spec-stated enable (a start/stop or valid input) and "
        "its own terminal comparison — nothing else.\n"
        "Do NOT compensate anywhere else: the counters that must freeze "
        "already carry that flag in their OWN guards, and that is what makes "
        "them hold. Keep those guards unchanged.\n"
        "Why this is not equivalent: the spec's hold sentence describes the "
        "COUNTERS, and the sentences describing the divider and the pulse "
        "never mention it. Gating the time base with a flag that only reset "
        "can clear stops the pulse for the rest of the run, so a testbench "
        "that advances by awaiting that pulse hangs instead of reporting a "
        "mismatch."
    ),
}
