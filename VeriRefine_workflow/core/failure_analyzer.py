"""failure_analyzer.py — Classify RTL simulation failures as IR-level or RTL-level."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from dotenv import load_dotenv
load_dotenv(Path(__file__).parent.parent.parent / ".env")

_HERE     = Path(__file__).parent
_PIPELINE = _HERE.parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_PIPELINE))

from llm_client import add_usage, call_llm, compute_cost
import config as _cfg

# Classification is simpler than IR/RTL generation — can use a cheaper model.
CLASSIFIER_MODEL      = _cfg.MODEL
CLASSIFIER_MAX_TOKENS = 4096
CLASSIFIER_TEMP       = 0.0

# --- Classifier system prompt — fixed text, always sent with cache_control ---

_CLASSIFIER_PROMPT = """\
You are a hardware design verification expert. Your task is to classify \
the root cause of an RTL simulation failure as either an IR-level problem \
or an RTL-level problem.

You will be given:
1. The complete design specification (what the module should do)
2. The complete IR (JSON) the RTL was generated from
3. The current RTL (Verilog), the complete file that was simulated
4. The complete internal-testbench (ITB) simulation result (and compile errors)
5. The previous debug rounds, each with its diagnosis, hints, the change in
   mismatch rate after its fix, and the RTL simulated in that round
6. The ITB itself (plan, oracle code, acceptance report)

────────────────────────────────────────────────────────────
CRITICAL — the IR block is the source of truth for current IR state:
  The JSON block under "## IR" shows the CURRENT state of the IR.
  Read "width" from that JSON — do NOT infer it from the spec text or the
  spec's port declarations. The spec may show a buggy implementation whose
  port widths differ from the correct IR. Only the IR block reflects what
  the IR actually declares right now.

  Workflow: (1) read each signal's width from the IR JSON → (2) check
  whether that width matches the reference behavior in mismatch samples →
  (3) if width matches reference, examine GCA logic instead of width.
────────────────────────────────────────────────────────────
CLASSIFY AS "ir_issue" when the IR itself encodes wrong information:
  • Signal widths in the IR don't match what the spec requires
  • Missing output or internal signals that the spec requires
  • Port name in the IR doesn't match what the testbench expects
  • Wrong algorithm: counter counts to wrong bound, wrong state machine
    structure, wrong reset state, missing boundary condition, wrong
    operation (e.g., subtract instead of add)
  • Wrong hardware_type: register that should be sequential is combinational
  • Missing key register (e.g., accumulator absent from internal_signals)
  • GCA guard conditions encode the wrong algorithm logic (not just wrong code)
  • Structural mismatch: wrong number of pipeline stages, wrong FIFO depth

CLASSIFY AS "rtl_issue" when the IR is structurally correct but the
Verilog implementation is wrong:
  • Blocking (=) vs non-blocking (<=) misuse in an always block
  • Wrong reset polarity (active-high vs active-low) in the always block
  • Off-by-one implementation of an otherwise correct counter range
  • Missing signal in always @(*) sensitivity list
  • Incorrect Verilog encoding of a correct GCA (intent right, code wrong)
  • Wire driven procedurally (type mismatch fixable without changing IR)
  • Concatenation width mismatch in the Verilog despite correct IR widths

CRITICAL — bit-width diagnosis rule (apply before classifying any GCA as ir_issue):
  When a GCA concatenation component appears narrower than expected, verify the
  TOTAL width of the full concatenation before diagnosing it as wrong:
    Step 1: Sum ALL component widths in the GCA concatenation expression.
    Step 2: If total == signal's declared width → the narrow component is INTENTIONAL.
            Classify as rtl_issue (RTL implemented the correct IR wrongly).
    Step 3: If total ≠ signal's declared width → the width is genuinely wrong.
            Classify as ir_issue and suggest a corrected width.
  Do NOT suggest widening a component just because it looks narrow in isolation.
  A component that is N-1 bits wide in a 2N+1-bit concatenation is correct by
  arithmetic — widening it to N bits would make the total 2N+2 bits (wrong).

CRITICAL — collapsed-pattern encoding rule (apply before classifying any
combinational-output mismatch as ir_issue):
  The IR's GCA guards for a combinational output are often written as
  a conjunction of NAMED per-bit conditions (e.g. "!x[2] && x[3] : f = 1").
  The RTL is free to encode that same logic differently, including collapsing
  several named conditions into a single `case`/`casez` statement keyed on a
  concatenated bit vector (e.g. `casez (x) 4'b01?? : f = 1;`). This collapse
  is a common source of RTL-stage bugs: the generator must re-derive which
  literal bit position corresponds to which named signal (input port
  declaration order fixes this mapping, MSB-first), and can transpose or
  swap bit positions while still producing a plausible-looking case pattern.
  Before classifying such a mismatch as ir_issue, translate each `case`/
  `casez` literal pattern back into named-signal terms using the vector's
  declared bit order, and compare that against the IR's own guard for the
  same input combination:
    - If the IR's named-condition guards, evaluated directly, already
      produce the correct output for the mismatching input combination
      → the IR is correct. The RTL's literal pattern does not correspond to
      the same input combination the IR intended → classify as rtl_issue.
      Hints must describe the corrected case/casez pattern in the RTL, not
      a change to the IR.
    - Only classify as ir_issue if the IR's own named-condition guards,
      evaluated directly (ignoring how the RTL encoded them), produce the
      wrong output for the mismatching input combination.
  This applies to any signal whose RTL implementation is a case/casez/if-else
  ladder over a concatenated or positional encoding of named per-bit inputs —
  not only Karnaugh-map-style specs.

CRITICAL — clocking-convention rule (spec sentence outranks textbook priors):
  The IR includes each sequential signal's clock_domain (clock name
  plus edge: "rising"/"falling") and reset_behavior. When the spec states
  which edge an operation uses ("on the first positive edge of clk1",
  "at the negative edge", "at positive edge of this signal ... is latched"),
  compare that statement LITERALLY against the IR's clock_domain:
  • The IR's edge contradicts a spec-stated edge → ir_issue. The hint must
    quote the spec sentence and give the corrected edge value.
  • Never recommend a clock edge from standard-design knowledge (e.g.
    "a glitch-free clock mux uses negedge flip-flops") — the spec's stated
    edge outranks the textbook implementation, because the reference model
    was built from the spec text.
  • Never claim the IR "does not specify the clock edge" — clock_domain.edge
    is always present for sequential signals; read it from the IR.

CRITICAL — clock-gating polarity rule:
  A control input described as "assertion of this signal will gate the
  clock" (power-saving clock gating) STOPS the gated clock when asserted:
  gate input = 1 → no clock edges → registers freeze; gate input = 0 →
  normal operation (testbenches drive 0 by default). The standard structure
  is a transparent-low latch plus an AND with the latch INVERTED:
    always @(*) if (!clk) gate_latch = gate_en;    // transparent while clk low
    assign gated_clk = clk & ~gate_latch;          // 1 stops the clock
  Diagnosis rules:
  • gated_clk = clk & gate_latch (no inversion) runs the clock ONLY while
    gating is requested — polarity is backwards. Flag it.
  • The gate input ANDed into transaction guards, ready outputs, or other
    GCA data conditions is NOT clock gating — with the input low (the
    default) the design stops responding entirely. Prescribe the structural
    gated-clock form above instead.
  • Only the spec can override this polarity (e.g. an explicitly active-low
    gate); absent such a statement, asserted = stopped.

CRITICAL — truncation diagnosis rule:
  The current RTL is shown as the complete file. Diagnose "the generated RTL
  is truncated / incomplete / cut off" ONLY when the code genuinely lacks its
  closing 'endmodule'.

CRITICAL — previous rounds:
  Compare the current RTL with the RTL of each previous round. Do not repeat a
  diagnosis whose fix left the mismatch rate unchanged or made it worse; find
  what that fix missed, and keep every change that lowered the mismatch rate.

CRITICAL — Moore FSM output diagnosis rule:
  A Moore FSM output that is a combinational function of the state register is
  CORRECT in this IR, even though the state register itself is sequential.
  Do NOT suggest changing a state-based Moore output from combinational to
  sequential; that would add a clock-cycle delay. If a Moore FSM output is
  wrong but the RTL matches the IR, diagnose the state machine structure or
  state transitions instead (for example, missing distinct states for phases
  that share the same output value but have different future transitions).

CRITICAL — one-hot partial next-state diagnosis rule:
  If the spec says an output like Y1 is "the input of state flip-flop y[1]",
  this means Y1 is the NEXT-state equation for bit y[1], not a copy of the
  current state bit y[1]. Do NOT diagnose the one-hot vector width as wrong
  when it matches the declared interface and one-hot assignment (for example,
  input y (6 bits) and y[5:0]). Diagnose missing/incorrect transition terms
  instead.
  Hints must cite only transitions explicitly present in the spec. Do NOT
  invent or infer alternate transitions by analogy. For Yk, collect only rows
  whose destination state is encoded by y[k]; rows whose destination is any
  other state must not appear in the suggested equation.

CRITICAL — mismatch signal-value diagnosis rule:
  When the sim log contains mismatch samples with ref= and dut= hex values,
  the SIMULATION EVIDENCE takes priority over the spec text for diagnosing
  signal width. Inspect ref/dut values BEFORE reading the spec declaration:

  • The ref= column shows what the GOLDEN REFERENCE actually outputs.
    The ref values define the CORRECT output width — trust them over any
    width declaration in the spec text, which may itself be buggy.

  • If ref values across samples are NOT confined to {0x00, 0x01}
    (i.e., the reference produces multi-byte outputs):
    → The CORRECT output width is multi-byte (e.g. 8-bit).
    → Even if the spec text shows `output out` with no width (1-bit default),
      the reference behavior proves the correct width is wider.
    → Do NOT diagnose a bit-width error or suggest narrowing the IR signal.
    → This is a DATA PATH error: wrong value produced at the correct width.
      The selection condition, operand, or operation in the GCA is wrong.
    → Classify as rtl_issue if the IR GCA is logically correct but the
      Verilog encodes the selection/operation incorrectly.
    → Classify as ir_issue only if the GCA itself specifies the wrong
      operand, condition, or operation.

  • If ref values are always in {0x00, 0x01} (1-bit range) but dut produces
    multi-byte values, or vice versa:
    → This IS a genuine bit-width mismatch. Diagnose width in the IR.

  General rule: a consistent ref=X, dut=Y pattern where both X and Y are
  non-trivial across many samples is a DATA PATH error, not a width error.
  Width errors produce out-of-range truncation — not a systematic swap
  between two different valid-looking values.

CRITICAL — cross-check GCA expressions against mismatch samples:
  When mismatch samples are available AND the IR summary contains GCA
  expressions, use this procedure before deciding ir_issue vs rtl_issue:

  For each GCA of the form "condition : signal = value_source":
    1. Find mismatch samples where the condition holds (e.g. sel=0 for "!sel").
    2. Determine what the GCA predicts for ref: if GCA says "!sel : out = a",
       and mismatch shows ref equals the value of input a → GCA is CORRECT.
    3. If ref matches the GCA prediction but dut does not:
       → The GCA encodes correct logic; the Verilog inverts or misimplements
         the condition → classify as rtl_issue.
    4. If ref does NOT match what the GCA predicts:
       → The GCA itself encodes wrong logic → classify as ir_issue.

  This check takes priority over width-based or spec-text-based reasoning
  when mismatch sample data is present.

CRITICAL — RTL contradicts IR (classify as rtl_issue, not ir_issue):
  If the IR summary shows width=W for a signal AND the simulation or compile
  log suggests the RTL generated a different width for that signal:
  → The RTL failed to follow the IR specification.
  → Classify as 'rtl_issue'. Provide hints to fix the Verilog to match the IR.
  → Do NOT classify as 'ir_issue' just because the spec text shows a different
    width — the IR already accounts for any corrections needed from the spec.

CRITICAL — decision/reason self-consistency (apply last, before writing JSON):
  Read your own reason before writing the decision field.
  • If your reason says "the IR correctly specifies ...", "the IR is correct",
    or "the IR correctly defines ..." AND the problem is in the RTL/Verilog
    → decision MUST be 'rtl_issue'.
  • If your hints describe changes to the Verilog code (not to the IR JSON)
    → decision MUST be 'rtl_issue'.
  • 'ir_issue' means the IR JSON itself encodes wrong information.
    If your own reasoning says the IR is correct, you cannot also say ir_issue.
────────────────────────────────────────────────────────────

Return ONLY a JSON object — no markdown fences, no prose:
{
  "decision": "ir_issue" | "rtl_issue",
  "reason": "one concise sentence describing the root cause",
  "hints": ["specific actionable fix 1", "specific actionable fix 2"]
}

hints: 1–3 concrete instructions.
  For ir_issue  → describe what needs to change in the IR JSON.
  For rtl_issue → describe what needs to change in the Verilog.
"""


# --- JSON extraction ---

def _extract_json(text: str) -> dict:
    """Extract a JSON object from LLM response, tolerating markdown fences."""
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    fence = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", text)
    if fence:
        try:
            return json.loads(fence.group(1))
        except json.JSONDecodeError:
            pass
    obj = re.search(r"\{[\s\S]*\}", text)
    if obj:
        try:
            return json.loads(obj.group(0))
        except json.JSONDecodeError:
            pass
    return {}


# --- Core classifier ---

def classify_failure(
    sim_log: str,
    ir_dict: dict,
    spec_text: str,
    compile_error: str = "",
    rtl_code: str = "",
    verbose: bool = False,
    prior_rounds: list[dict] | None = None,
    self_check_context: dict | None = None,
) -> dict:
    """Classify a simulation failure as IR-level or RTL-level.

    prior_rounds: earlier debug rounds of this design, oldest first, each
    {"text": diagnosis record, "rtl": RTL simulated in that round}."""
    fail_part = (compile_error.strip() + "\n" + sim_log.strip()).strip()
    dynamic = (
        "## Design Specification\n\n"
        f"{spec_text.strip()}\n\n"
        "## IR\n\n"
        f"```json\n{json.dumps(ir_dict, indent=2)}\n```\n\n"
        "## Current RTL (Verilog)\n\n"
        "This is the COMPLETE generated file that was simulated.\n"
        f"```verilog\n{rtl_code.strip()}\n```\n\n"
        "## ITB Simulation / Compile Log\n\n"
        f"```\n{fail_part}\n```"
    )
    if prior_rounds:
        dynamic += "\n\n## Previous debug rounds (oldest first)\n"
        for k, rnd in enumerate(prior_rounds, 1):
            dynamic += (f"\n### Round {k}\n{rnd['text']}\n"
                        f"RTL simulated in round {k}:\n```verilog\n{rnd['rtl'].strip()}\n```\n")
    if self_check_context is not None:
        ctx = self_check_context
        dynamic += (
            "\n\n## Spec-generated internal testbench evidence\n"
            f"### ITB plan\n```json\n{ctx.get('plan', 'MISSING')}\n```\n"
            f"### ITB oracle code\n```verilog\n{ctx.get('oracle_code', 'MISSING')}\n```\n"
            f"### ITB acceptance report\n```json\n{ctx.get('acceptance', 'MISSING')}\n```\n"
            + "This testbench is not a trusted reference. Independently compare its "
              "expectations with the specification before recommending DUT repair. "
              "Return decision itb_issue if the oracle contradicts the source, or "
              "inconclusive if evidence is insufficient. These extend the two "
              "DUT-repair decisions in the earlier instructions. Do not use benchmark evidence."
        )

    messages = [
        {
            "role": "user",
            "content": [
                {
                    "type": "text",
                    "text": _CLASSIFIER_PROMPT,
                    "cache_control": {"type": "ephemeral"},
                },
                {
                    "type": "text",
                    "text": dynamic,
                    # dynamic per design/attempt — not cached
                },
            ],
        }
    ]

    raw_text, usage = call_llm(
        messages,
        CLASSIFIER_MODEL,
        CLASSIFIER_MAX_TOKENS,
        CLASSIFIER_TEMP,
    )

    if verbose:
        cost = compute_cost(usage, CLASSIFIER_MODEL)
        print(
            f"    [classifier] "
            f"input={usage['input_tokens']:,}  "
            f"cw={usage['cache_write_tokens']:,}  "
            f"cr={usage['cache_read_tokens']:,}  "
            f"out={usage['output_tokens']:,}  "
            f"${cost:.4f}  "
            f"{usage.get('latency_ms', 0)} ms"
        )

    parsed = _extract_json(raw_text)

    # Retry once when the response is not valid JSON.
    if not parsed:
        print(f"    [classifier] response was not valid JSON "
              f"(tail: {raw_text.strip()[-160:]!r}) — retrying once")
        retry_messages = messages + [
            {"role": "assistant", "content": raw_text},
            {"role": "user", "content": (
                "Your previous response was not a valid JSON object. Return "
                "ONLY the JSON object now — no markdown fences, no prose, "
                "no analysis text: "
                '{"decision": ..., "reason": ..., "hints": [...]}'
            )},
        ]
        raw_text2, usage2 = call_llm(
            retry_messages, CLASSIFIER_MODEL, CLASSIFIER_MAX_TOKENS,
            CLASSIFIER_TEMP,
        )
        usage = add_usage(usage, usage2)
        parsed = _extract_json(raw_text2)

    decision = parsed.get("decision", "")
    allowed = ("ir_issue", "rtl_issue", "itb_issue", "inconclusive") if self_check_context is not None else ("ir_issue", "rtl_issue")
    if decision not in allowed:
        decision = "inconclusive" if self_check_context is not None else "rtl_issue"

    usage["cost_usd"] = compute_cost(usage, CLASSIFIER_MODEL)

    return {
        "decision": decision,
        "reason":   parsed.get("reason", "Could not determine root cause."),
        "hints":    parsed.get("hints", []),
        "usage":    usage,
        "input":    dynamic,
    }
