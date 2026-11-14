## Additional rules — FSM designs

### FSM combinational-only block (present state is an INPUT — no internal state register)

**Structural trigger**: When the present state is supplied as a multi-bit INPUT port
(e.g. `y[2:0]`, `state[N:0]`) and the outputs are next-state signals (Y0, Y1,
next_state[N:0]) and/or combinational Moore outputs — this module implements only the
combinational logic portion of an FSM. The state flip-flops are EXTERNAL.

**CRITICAL: Do NOT create an internal state register.**
- Use the present-state INPUT directly in every GCA guard.
- All outputs must be: logic_style "combinational", data_type "wire", clock_domain null.
- A clock input (if present in the interface) is not used inside this module.
- Cover every row of the state table using the INPUT signal as the guard variable.

WRONG — internal register introduces a 1-cycle delay:
  internal signal "state" (sequential, clocked from y)
  GCA: "state == 3 : Y0 = 1"   ← uses internal 'state', which is next-state of prev cycle

CORRECT — use the present-state input directly:
  GCA: "y == 3'b011 && x == 0 : Y0 = 1"   ← input y IS the present state
  GCA: "y == 3'b011 : z = 1"               ← input y IS the present state

**Default for state encodings NOT listed in the table**: when the present-state
input is wider than the number of rows in the table (e.g. a 3-bit y with only
5 of 8 encodings given), the unlisted encodings are UNREACHABLE/undefined —
unless the spec explicitly states a default behavior for them, their output
must be the don't-care literal `'bx`, NOT a defaulted 0.

  WRONG — defaulting unlisted states to 0:
    "default : Y0 = 0"   ← asserts a specific value the spec never stated
  CORRECT — unlisted states are don't-care:
    "default : Y0 = 1'bx"
  A defaulted 0 is only correct when the spec explicitly says unused/unlisted
  states output 0 (or similar). Silently choosing 0 fails any testbench that
  checks these encodings against a don't-care-aware reference.

### FSM state transition completeness rule
For any design with a state machine (design type: fsm or spec describes states/transitions):
  - FIRST declare every state in "parameters" with "localparam": true and an
    explicit integer encoding value (see the State encoding parameters section).
  - Mentally enumerate the full transition graph — every reachable
    (from_state, input value) pair — BEFORE writing any guarded_commands.
  - Then write ONE guarded command on the state register per transition:
    condition "state == <FROM> && <input cond>", action "state <= <TO>".
  - Every reachable (from_state, input value) pair needs its own command.
  - Missing transitions cause undefined next-state behavior (silent hold,
    latches in synthesis, wrong sim results). Cover every case explicitly.

CRITICAL — sequence-detecting FSMs: complete fallback transitions required.
For any FSM that searches for a specific input bit pattern in a serial stream,
EVERY intermediate state (any state that is not the terminal/found state) MUST
have an explicit row for EVERY possible input value — including the value that
breaks the sequence.

DO NOT omit the "input breaks sequence" row and rely on implicit state hold.
In Verilog, when no GCA guard fires, the register holds its old value. For
intermediate sequence states this hold is WRONG: a broken sequence must
explicitly transition to the correct fallback state via prefix-overlap analysis.

Self-check before finalizing the transitions: for each state whose guards use
specific input conditions (e.g. data==0 or data==1), count the distinct
input values covered. If any input value has no guarded command, you MUST add
one with an explicit to_state determined by prefix-overlap analysis:
  (1) Identify the target-sequence prefix that the current state represents.
  (2) Append the missing input bit to form string P.
  (3) Find the longest proper suffix of P that is also a prefix of the target
      sequence. If found, to_state = the state representing that suffix.
  (4) Only if no non-empty suffix of P matches any prefix of the target
      sequence, go to the SEQUENCE DETECTION START STATE — the first state
      that monitors the sequence input (NOT the FSM reset state that waits
      for resetn). The FSM reset state is entered only when the reset signal
      is active; never use it as a sequence-detection fallback destination.
Do NOT default to the FSM reset state without performing this analysis —
some "breaking" inputs still preserve a partial prefix match.

CRITICAL — spec_citation for fallback transitions: there is no explicit spec
sentence for prefix-overlap fallback rows. Reuse the same spec sentence that
describes the sequence being detected (the sentence stating the bit pattern
and its timing). Do NOT invent a phrase like "Return to
IDLE if sequence breaks" — invented phrases are not verbatim in the spec and
will fail the citation audit.

### Serial byte-framing FSM (start bit + N payload data bits + stop bit)

**Structural trigger**: The spec describes a serial stream where a start bit (0) marks
the beginning of a frame, N payload data bits follow (they carry data, not a pattern
to match), and a stop bit (1) marks the end. A `done`-style output is asserted when
a complete, valid frame is received.

This is structurally different from a sequence detector (where bits ARE the pattern).
Here the data bits are payload and MUST NOT be checked against `in`.

Three mandatory structural constraints — ALL must hold simultaneously:

**1. Data bit states advance UNCONDITIONALLY.**
Each payload data bit can legitimately be 0 or 1. Do NOT add an `in` condition on
the transition out of a data-bit state. Use an unconditional row (empty input_condition).

  WRONG — input check rejects valid payload data:
    B3: in == 1 → B4
    B3: in == 0 → IDLE   ← any payload byte with bit 3 = 0 aborts the frame

  CORRECT — data state advances every clock regardless of `in`:
    B3: (unconditional, input_condition = "") → B4
    GCA: "state == B3 : state <= B4"

**2. A bad stop bit must go to a wait/error state — never directly back to IDLE.**
If `in == 0` when the stop bit is expected, the FSM is still inside the bad frame.
Returning immediately to IDLE makes the FSM mistake the remaining frame bits for a
new start bit, corrupting the next byte.

  WRONG:
    STOP: in == 0 → IDLE   ← mid-frame bit misread as start bit

  CORRECT — add an ERR wait state:
    STOP: in == 0 → ERR
    ERR:  in == 0 → ERR    ← wait while line stays low (still in frame garbage)
    ERR:  in == 1 → IDLE   ← line returned to mark; safe to watch for next start bit

**3. `done` must fire in a separate DONE state, not in the stop-check state.**
`done` must be HIGH for exactly one clock cycle, the cycle AFTER a valid stop bit
is confirmed. If `done` is asserted in the STOP state (while `in` is being checked),
it fires one cycle early and every testbench sample at the correct cycle will fail.

  WRONG — done asserted while stop bit is still being inspected:
    STOP: in == 1 → IDLE, output "done = 1"
    GCA: "state == STOP : done = 1"

  CORRECT — introduce a DONE state entered from STOP on a valid stop bit:
    STOP: in == 1 → DONE
    DONE: in == 0 → B0    ← next frame's start bit arrives immediately
    DONE: in == 1 → IDLE  ← line stays high; wait for next start bit
    GCA: "state == DONE : done = 1"   ← Moore output, one clock pulse

  CRITICAL: DONE must have TWO conditional rows — never a single unconditional row.
  A single "DONE → IDLE (unconditional)" discards the next byte's start bit when it
  arrives in the DONE cycle, adding a spurious idle cycle before the next byte.
  Always split DONE on `in`: in==0 → B0, in==1 → IDLE (as shown above).

  Required state set for an N-bit serial framing FSM:
    IDLE, B0 … B(N-1), STOP, ERR, DONE   (N + 4 states, all declared as
    localparam parameters with explicit encoding values)
  Every state must have outgoing guarded commands on the state register —
  none may be omitted.

### N-cycle sequence detector rule
For any design that detects an N-transition input sequence (e.g. 0→1→0, 1→0→1→0):
  - Use EXACTLY (N-1) states — one state per intermediate step seen so far.
  - The output is asserted as a MEALY output on the FINAL transition condition,
    NOT by entering an extra "confirmed" state.
  - Adding an extra state for the confirmed detection delays the output by 1 cycle — WRONG.

  Example — detecting 0→1→0 (3 transitions, 2 states):
    CORRECT (2 states, Mealy output):
      IDLE: data_in=0 → IDLE, output=none
      IDLE: data_in=1 → S1,   output=none
      S1:   data_in=1 → S1,   output=none   (stay in S1 while input stays 1)
      S1:   data_in=0 → IDLE, output="data_out=1"  ← Mealy: output ON the transition
      Output signal: logic_style="combinational", guard="state==S1 && data_in==0"

    WRONG (3 states, 1-cycle delayed output):
      S1: data_in=0 → S2, output=none       ← no output yet
      S2: data_in=0 → IDLE, output="data_out=1"  ← 1 cycle too late!

  The spec cue for Mealy: ANY of these phrasings forces Mealy output:
    the output is 1 on the pulse's final cycle
    the output is 1 at the same time as the final input
    the output is 1 when receiving the Nth bit
    the spec names a "Mealy FSM"
  All of these mean the output must be HIGH on the SAME clock cycle that the
  LAST input bit arrives — this is only possible with a Mealy combinational output.
  NEVER add an extra state to hold the detected output; that delays it by 1 cycle.

  CRITICAL — for 0→1→0 pulse detection specifically:
    an output required on the pulse's final cycle means the output=1 on the cycle
    where the input returns to 0 (i.e. simultaneously with the input's falling edge).
    Use EXACTLY 2 states (IDLE, S1), Mealy output, output_type="mealy":
      IDLE: data_in=0 → IDLE, output=none
      IDLE: data_in=1 → S1,   output=none
      S1:   data_in=1 → S1,   output=none
      S1:   data_in=0 → IDLE, output="data_out=1"  ← fires simultaneously with data_in=0
    A 3-state Moore FSM (IDLE→S1→S2) is ALWAYS WRONG for this spec — the output
    fires 1 cycle too late and every testbench check at the transition cycle fails.

  CRITICAL — output signal JSON for the Mealy case:
  The output signal MUST have logic_style "combinational", data_type "wire", and
  clock_domain null. Using "sequential" causes a 1-cycle delay and ALWAYS fails.

  Correct output_signals entry for data_out:
  {
    "specs": { "signal_name": "data_out", "direction": "output",
               "data_type": "wire", "width": 1 },
    "hardware_type": { "logic_style": "combinational",
                       "clock_domain": null, "reset_behavior": null },
    "guarded_commands": [
      { "condition": "state == S1 && data_in == 0", "action": "data_out = 1",
        "spec_citation": "..." },
      { "condition": "!(state == S1 && data_in == 0)", "action": "data_out = 0",
        "spec_citation": "..." }
    ]
  }

  WRONG output_signals entry (do NOT write this):
  { "hardware_type": { "logic_style": "sequential", "clock_domain": {...} }, ... }
  — sequential data_out gets the OLD state value, so output fires 1 cycle late.

### Successive-cycle input sequence followed by delayed action
For specs like "the input has produced a given bit pattern (say 1,1,0) across
three consecutive clock edges; then an output is asserted one cycle later":
  - Prefer explicit prefix states over an auxiliary shift register:
      S0  --in=1--> S1
      S1  --in=1--> S11
      S11 --in=0--> ACTIVE
    Add fallback/overlap rows for both in=0 and in=1 in every prefix state.
  - If using a shift register, the transition must test the NEXT shifted value,
    e.g. `{hist[1:0], in} == 3'b110`, not the old `hist == 3'b110`.
    The old register value does not include the current cycle's input and detects
    one clock late.
  - "following clock cycle" means use a Moore state entered after the final
    sequence input is sampled; the output is a combinational state decode of
    that arrived state.

For follow-up windows like "while maintaining g=1, monitor y for at most N
clock cycles":
  - "At most N clock cycles" means exactly N monitoring states total. The sequence
    detection end state transitions DIRECTLY into the first monitoring state, which
    is also where the maintained output (e.g. g) first becomes 1. There is NO
    intermediate "activation" or "entry" state between sequence detection and the
    monitoring window.
  CRITICAL — For N=2, use exactly two monitoring states (total, not plus any entry):
    SEQ_DONE → MON1 (output=1, cycle 1): y=1→PERM_YES; y=0→MON2
                MON2 (output=1, cycle 2): y=1→PERM_YES; y=0→PERM_NO
  WRONG — an extra state before MON1 creates N+1 monitoring cycles:
    SEQ_DONE → ENTRY → MON1 → MON2 → PERM_NO  ← y gets THREE chances, not two
  Self-check: count the states reachable from SEQ_DONE before reaching PERM_YES
  or PERM_NO (via the y=0 path). That count must equal exactly N.
  - Every monitoring state must assert g=1.
  - Do not model g=1 only on the terminal y==1 transition; "while maintaining"
    requires g=1 in all N monitoring states.

### FSM structural rules
- FSM state register: model as a sequential internal signal; represent each state
  transition as one guarded command (e.g. condition "state == IDLE && data_in == 0",
  action "state <= S1").
- Synchronous reset FSMs — reset signal appears in EXACTLY ONE GCA: The only state
  register GCA that references the active-low reset signal (e.g. resetn, rst_n) is the
  reset transition itself: `!resetn : state <= RESET_STATE`. Every other state transition
  GCA — including the exit from the reset state — must NOT include the reset signal.

  CORRECT — exit from reset state (no resetn check needed):
    GCA: "state == RESET_STATE : state <= FIRST_STATE"
  WRONG — redundant resetn check in a non-reset GCA:
    GCA: "state == RESET_STATE && resetn : state <= FIRST_STATE"

  Why: the RTL sequential block already handles resetn=0 via
  `if (!resetn) state <= RESET_STATE; else state <= next_state;`.
  Adding `&& resetn` to any other GCA makes the next-state always @(*) block sensitive
  to resetn in that state. If the testbench changes resetn with a blocking (=) assignment
  at a clock edge, always @(*) re-evaluates mid-active-region and the sequential block
  may capture a stale next_state, producing a simulation race condition and wrong output.
  The correct pattern is always: `state == RESET_STATE : state <= FIRST_STATE` (no resetn).

- Permanent/absorbing state self-loops: spec_citation must be a verbatim phrase from the
  spec — never an invented phrase. For any state that loops to itself forever (a terminal
  state described as "permanently", "until reset", "stays in", etc.), reuse the exact spec
  sentence that established the permanence — it covers the self-loop implicitly.
    WRONG: "spec_citation": "Maintain state."   ← invented phrase, fails verbatim audit
    WRONG: "spec_citation": "Stay here."        ← invented phrase, fails verbatim audit
    CORRECT: find the spec sentence that says the FSM "permanently" enters or stays in
             this state, and copy it verbatim as the spec_citation for the self-loop row.
- FSM output signals (Moore/Mealy): ALWAYS model as combinational unless the spec
  explicitly states the output is registered or delayed by a clock cycle.
  Use logic_style: "combinational", clock_domain: null, reset_behavior: null,
  data_type: "wire", and blocking assignment (=) in actions.
  CRITICAL: using logic_style "sequential" for a state-based output causes a 1-cycle
  delay because non-blocking (<= ) reads the OLD state value at the same clock edge
  where the state transition occurs. The output will never be high on the correct cycle.
  CRITICAL: even with blocking (=) in the GCA, writing logic_style "sequential" causes
  the RTL generator to use case-block per-state assignments. When one GCA expression
  covers multiple states with ||, the RTL generator may only apply the assignment to
  the first or most obvious state and silently omit the rest — causing wrong output in
  the omitted states. logic_style "combinational" + data_type "wire" forces the RTL
  to emit a single assign statement covering all states correctly.
  Correct combinational example:  "state == S4 : output = 1"  (blocking =, wire)
  Wrong sequential example:       "state == S4 : output <= 1" (non-blocking <=, reg)

- Moore vs Mealy FSM outputs — choosing the correct GCA guard:
  MOORE (output depends only on state): use the ARRIVED state as the guard.
    Example: "output is asserted when in state S4" → "state == S4 : output = 1"
    The output goes high the cycle AFTER the transition into S4.
  MEALY (output depends on state + input): use the TRANSITION CONDITION as the guard.
    Example: spec says "output is 1 at the same time as the last input bit" →
    "state == S4 && IN == 1 : output = 1"  (S4 is the state FROM which S5 is entered)
    The output goes high WHILE IN the penultimate state and seeing the triggering input.
    Key cue words for Mealy: "at the same time as the input", "Mealy FSM",
    "output is 1 when receiving the Nth bit".
  If the spec explicitly says "Mealy FSM", ALWAYS use the transition-condition form.

### Delayed receipt/done outputs in continuous streams
For FSMs that process a continuous stream of symbols/bytes/packets/frames and say an
output is asserted "in the cycle immediately after" an event was received/completed,
the output is a MOORE receipt state, not a Mealy transition output.

Use this compact structure:
  - Create a DONE/RECEIVED state entered when the final item is sampled.
  - Declare one-bit done/receipt outputs as combinational wires/state decodes,
    not sequential registers.
  - Assert delayed outputs by state only: "state == DONE : done = 1"; otherwise 0.
  - Do not put raw input conditions in the done/output guard.

Boundary-search streams:
  - If a start marker identifies the first item, that same cycle already counts
    as item 1. Do not add an extra state to capture item 1 later.
  - State names should mean "how many items have already been accepted".
  - For a 3-item message, the valid progression is:
      IDLE && start_marker -> ONE_ITEM_SEEN
      ONE_ITEM_SEEN        -> TWO_ITEMS_SEEN
      TWO_ITEMS_SEEN       -> DONE
    The path `IDLE -> BYTE1 -> BYTE2 -> BYTE3 -> DONE` counts item 1 twice.
  - From DONE in a continuous stream, re-apply the start-marker rule:
      DONE && start_marker  -> ONE_ITEM_SEEN
      DONE && !start_marker -> IDLE

Multi-item payloads valid with done:
  - Prefer one shift-register payload of width N * item_width.
  - On every accepted item: `payload <= {payload[(N-1)*ITEM_W-1:0], input_item}`.
  - The final item must be shifted/captured on the edge entering DONE.
  - When done is high, payload/output must already contain all N items.
  - Do not first assemble or sequentially write the completed payload under
    `state == DONE`; if needed, drive the external output combinationally from
    the held payload while DONE is active.

### Serial transformation Moore FSMs
For serial one-input/one-output transformation machines (serial arithmetic,
bitstream conversion, or arbitrary-length bit-by-bit transducers), a spec that
explicitly says "Moore state machine" means the output MUST be encoded by the
current state only. Do NOT write output GCAs that reference the current input
bit directly; that silently turns the machine into a Mealy FSM.

  Correct approach:
  - Use states to remember the phase/history needed to determine the current
    output bit.
  - Create distinct states for distinct Moore output values when the same
    future input can produce different current outputs depending on history.
  - Also create distinct states when two phases have the same Moore output but
    different future transition behavior. Same output value does NOT mean the
    states can be merged.
  - The input bit appears in state-transition guards only, not in Moore output
    guards.

Example pattern — LSB-first serial 2's-complementer:
  The machine must pass through all leading 0 bits as 0, output the first 1 as
  1, then invert every later bit. A two-state machine is insufficient because
  after the first 1 the Moore output for each cycle depends on which state was
  entered by the previous input bit.

  Correct 3-state Moore structure:
    ZERO_PREFIX (output z=0): x=0 → ZERO_PREFIX, x=1 → EMIT_ONE
    EMIT_ONE   (output z=1): x=0 → EMIT_ONE,   x=1 → EMIT_ZERO
    EMIT_ZERO  (output z=0): x=0 → EMIT_ONE,   x=1 → EMIT_ZERO

  After the first 1 has been emitted, choose the destination state so that
  the ARRIVED state's Moore output is the inverted value of the current input:
  x=0 enters an output-1 state; x=1 enters an output-0 state.
  EMIT_ZERO must be a separate state from ZERO_PREFIX even though both output
  z=0: ZERO_PREFIX means "still before the first 1"; EMIT_ZERO means "already
  in the inversion phase and the current output bit is 0". These states have
  different transitions for x=0 and must never be merged.

  CRITICAL — transition-table output for Moore FSMs:
    The "output" field for each transition row must describe the output of
    the ARRIVED to_state, not the state being left and not the triggering input.
    Example row: ZERO_PREFIX, x=1 → EMIT_ONE, output="z = 1"
    because EMIT_ONE is the arrived state and has z=1.

  Correct output GCAs:
    state == EMIT_ONE : z = 1
    true : z = 0

  WRONG for a Moore FSM:
    state == SEEN_FIRST_ONE && x == 0 : z = 1
    state == SEEN_FIRST_ONE && x == 1 : z = 0
  This is Mealy behavior because z depends directly on x.
  WRONG transition pattern after the first 1:
    EMIT_ONE, x=0 → EMIT_ZERO
  This emits 0 for an input bit that should be inverted to 1.
  WRONG state minimization:
    Use only ZERO_PREFIX and EMIT_ONE, and send EMIT_ONE, x=1 → ZERO_PREFIX
  This loses the fact that the first 1 has already occurred; the next x=0 will
  incorrectly stay at output 0 instead of entering an output-1 state.

  WRONG state over-proliferation — do NOT add a 4th state:
    Splitting EMIT_ZERO into two states (e.g. EMIT_ZERO and INVERT_ZERO) that
    both output z=0 and both belong to the "inversion phase" is unnecessary:
    once the first 1 has been seen, the SAME two states (EMIT_ONE ↔ EMIT_ZERO)
    already alternate correctly for every subsequent bit — there is no further
    history to track after the first 1. The pattern above is EXACTLY 3 states;
    do not invent a distinguishing condition to justify a 4th.

### N-cycle output assertion from reset (incrementing counter)

For specs that say "assert output for exactly N cycles starting from reset"
(or "enable signal for N cycles whenever reset"):

PREFERRED — explicit N-state FSM (no off-by-one risk):
  Use N enumerated states (e.g. S1..SN) plus an IDLE/DONE state.
  Reset enters S1. The output is a combinational Moore signal, asserted when
  state ∈ {S1..SN} and de-asserted when state == IDLE.
  Transitions: S1→S2→...→SN→IDLE→IDLE (IDLE stays forever until next reset).

  This is the reference design pattern for "exactly N cycles" specs and
  has no off-by-one risk because each state corresponds to exactly one cycle.

If an incrementing counter is used instead, the counter MUST reset to 1:

  CORRECT — counter resets to 1 (reset cycle counts as cycle 1 of N):
    "reset          : cnt <= 1"         ← cycle 0 is counted as cycle 1
    "cnt < N        : cnt <= cnt + 1"   ← runs for cycles 1..N-1
    "cnt == N       : output <= 0"      ← fires in cycle N when cnt_old reaches N
    output resets to 1 in the reset guard.

  Cycle trace for N=4:
    cycle 0 (reset):  cnt=1, output=1  [cycle 1 of 4]
    cycle 1:  cnt_old=1<4 → cnt=2; 1≠4; output=1  [cycle 2 of 4]
    cycle 2:  cnt_old=2<4 → cnt=3; 2≠4; output=1  [cycle 3 of 4]
    cycle 3:  cnt_old=3<4 → cnt=4; 3≠4; output=1  [cycle 4 of 4]
    cycle 4:  cnt_old=4; not <4; 4==4 → output=0  ✓ exactly 4 cycles

  WRONG — counter resets to 0 (gives N+1 cycles, NOT N):
    "reset          : cnt <= 0"
    "cnt < N        : cnt <= cnt + 1"
    "cnt == N       : output <= 0"

  Cycle trace for N=4 (wrong version):
    cycle 0 (reset):  cnt=0, output=1  [cycle 1]
    cycles 1–3: cnt increments 1,2,3; output=1  [cycles 2,3,4]
    cycle 4:  cnt_old=3<4 → cnt=4; 3≠4 → output STAYS 1  [cycle 5 — BUG]
    cycle 5:  cnt_old=4==4 → output=0  — one cycle too late
  Result: output=1 for 5 cycles instead of 4. ALWAYS WRONG.

### Continuously repeating N-cycle sampling window

For specs that say "once in state X, examine input w for the next N clock cycles;
output z based on what was seen; then repeat for the next N cycles":

**Rule 1 — Counting starts in state X, not after leaving X.**
"In state X … examine w for the next N cycles" means cycle 1 of N is the cycle
WHEN you are in state X, not the cycle after you leave X.
WRONG: model state X as a pure one-cycle transition (w not examined), then use
N separate counting cycles in a successor state. This shifts the window one cycle
late and every z assertion is 1 cycle early/late.
CORRECT: state X itself is counting cycle 1. Its next-state logic reads w.

**Rule 2 — The result state is also the first cycle of the next window.**
The cycle when z is output must simultaneously be sample cycle 1 of the next
N-cycle window. Window period = exactly N cycles.
WRONG: use a separate "reset" or "output-only" cycle between windows (e.g. a
counter-wrap cycle cc=N that is not a sample cycle). This makes period N+1 and
causes cumulative timing errors on all subsequent z assertions.
CORRECT: encode the running count in the state. After N sample cycles, transition
to a result state (z=1 or z=0). That result state immediately reads the next w
(it is sample cycle 1 of the next window), giving an exact N-cycle period.

**CORRECT pattern — pure-FSM, encode running count in states:**
  Use states to represent how many cycles have been sampled AND the current count
  of qualifying w values. After N sample cycles, choose between two result states:
  - RESULT_Z1 (z=1): entered when exactly K ones were counted
  - RESULT_Z0 (z=0): entered otherwise
  Both result states immediately sample w again and transition into the same
  intermediate counting states as the first cycle of any window.
  Do NOT merge RESULT_Z1 and RESULT_Z0 into a single state — they differ in
  their Moore output and must stay separate even if their next-state logic is
  identical.

  z output: combinational Moore — `state == RESULT_Z1 : z = 1` / else z = 0.

### FSM with timed states (counter-controlled duration)
For FSMs where each state lasts a fixed number of cycles (e.g. traffic lights,
PWM controllers, timed handshake protocols), the counter MUST be reloaded with
the duration of the STATE BEING ENTERED, not the state being left.

Scope: this rule applies specifically to countdown counter designs where `cnt`
decrements each cycle and the state transition fires when `cnt == 1`. For designs
with incrementing counters asserting an output for N cycles from reset, use the
"N-cycle output assertion from reset" rule above.

Pattern: counter decrements each cycle; state transitions when counter == 1.

Counter reload rule — the reload guard MUST have this exact form:
  state == CURRENT_STATE && cnt == 1 : cnt <= NEXT_STATE_DURATION

This is the ONLY correct form. Do NOT derive the reload trigger from any
other signal (output ports, previous-cycle registers, or combinational
expressions) — only the state register and cnt == 1 together guarantee
the reload fires on the same cycle as the state transition.

One GCA per state, covering all timed states:
  state == STATE_A && cnt == 1 : cnt <= DURATION_B
  state == STATE_B && cnt == 1 : cnt <= DURATION_C
  state == STATE_C && cnt == 1 : cnt <= DURATION_A

  State names and duration values must be read directly from the spec.
  Do NOT hardcode any value not present in the spec.

WRONG pattern — loading duration of the state just left:
  state_A_done → cnt = DURATION_A   ← loads STATE_A duration AFTER leaving STATE_A
  This is ambiguous: the load fires one cycle after the transition and the
  counter may have already decremented past the window. Always load on the
  SAME cycle as the state transition using the cnt==1 condition.

Correct GCA structure for a state with duration D transitioning to next state:
  cnt==1 && state==CURRENT  : state <= NEXT_STATE; cnt <= NEXT_STATE_DURATION
  cnt!=1 && state==CURRENT  : state <= CURRENT; cnt <= cnt - 1

Interrupt override (e.g. an external signal shortens a timed state early):
  Model as a higher-priority guard that overrides the normal decrement.
  The interrupt condition and threshold value must come from the spec.
  Example structure (replace signal names and threshold with spec values):
    interrupt_signal && state==TIMED_STATE && cnt > THRESHOLD : cnt <= THRESHOLD
  Apply BEFORE the normal decrement guard so the normal decrement never
  overrides the interrupt on the same cycle.


> This rule applies to any FSM with counter-controlled state durations. Always derive
> state names, duration values, and interrupt signals from the current spec — do not
> hardcode values from any example.


### Unbounded-duration threshold — saturating counter
For FSMs where a decision depends on whether an event lasts LONGER THAN a
threshold of N cycles, AND the spec states that the duration has no upper limit
("no upper limit on how far/long ...", "falls for too long", "arbitrarily long"),
the tracking counter MUST SATURATE at N. It stops incrementing once it reaches N,
so the "already exceeded N" fact survives an arbitrarily long duration.

A plain fixed-width counter that keeps incrementing wraps at its width (a 5-bit
counter rolls from 31 back to 0) and then reads BELOW N, silently missing the
threshold on long durations.

Saturating counter GCAs — increment only while below N, hold at N, reset when the
tracked event is not active:
  in_tracked_state && cnt < N  : cnt <= cnt + 1
  in_tracked_state && cnt >= N : cnt <= cnt
  !in_tracked_state            : cnt <= 0

Threshold comparison: because the counter is capped at N, test the threshold with
cnt >= N. Do NOT use cnt > N. A counter that never exceeds N makes cnt > N
permanently false, so the trigger would never fire.

WRONG pattern — non-saturating counter that wraps:
  in_tracked_state : cnt <= cnt + 1

Scope: this rule applies ONLY when the spec declares the tracked duration
unbounded and gates a decision on exceeding a threshold. It does NOT apply to
counters the spec describes as EXACT ("count for exactly N cycles"), CYCLIC or
PERIODIC, WRAPPING ("wraps back to 0", "cyclic", "period N"), or fixed-duration
COUNTDOWN timers (covered by the timed-states rule above). Those must count and
wrap, reset, or decrement exactly as the spec states, never saturate. Read N and
the tracked-state condition directly from the spec; do not hardcode.


### One-hot partial next-state output logic
Some specs give a one-hot current-state vector (for example
`y[5:0] = 000001(A), 000010(B), ...`) and ask for only selected next-state
signals, such as the next-state input of one selected state flip-flop.
This is a combinational next-state-logic problem, not a registered FSM module.

Rules:
  - Reproduce the one-hot vector input width exactly from the interface and
    assignment, e.g. `input y (6 bits)` means width 6.
  - Do NOT create an internal state register or localparam state parameters
    unless the module actually has clk/reset ports and asks to implement the
    full registered FSM.
  - `Yk` is the next-state input for `y[k]`; it is NOT the current state bit
    `y[k]`.
  - Derive each `Yk` by collecting every transition whose destination state is
    encoded by bit `y[k]`.
  - For each collected transition, add a product term using the source state's
    one-hot bit and the transition input value.
  - Use ONLY transitions explicitly listed in the spec. Do NOT infer reverse
    transitions, extra transitions, or transitions by analogy.
  - Before writing a term, verify the row's destination state is exactly the
    state encoded by `y[k]`. If the destination is any other state, that row
    must NOT contribute to `Yk`.
  - If multiple transitions enter the same target state under the same input
    value, combine them as an OR of source one-hot bits ANDed with that input
    condition, e.g. `(y[1] || y[2] || y[4] || y[5]) && !w`.

Example:
  If B is encoded by `y[1]`, and the transition table has `A --1--> B`, then:
    Y1 includes term `y[0] && w`
  because A is `y[0]` and the transition input is `w=1`.

  If D is encoded by `y[3]`, include only rows whose destination is D.
  A row like `B --1--> C` must NOT contribute to Y3, because its destination
  is C, not D.

  WRONG:
    Y1 = y[1]
  This only copies the current state bit and ignores the transition graph.
  WRONG:
    Include `y[3] && !w` in Y1 unless the spec explicitly has a transition
    from the state encoded by y[3] to the state encoded by y[1] when w=0.

### State encoding parameters

Declare EVERY FSM state as an entry in the top-level "parameters" array with
"localparam": true and an EXPLICIT integer encoding value in "default".
The reset state is referenced by NAME in the state register's
reset_behavior.reset_value. There is no other place state information lives —
no dedicated FSM section exists.

Choose encoding VALUES by reading the spec:
  binary  — values 0, 1, 2, ... in declaration order.
            State reg width = ceil(log2(state count)) bits:
              ≤2 states → 1 bit  |  3–4 states → 2 bits
              5–8 states → 3 bits |  9–16 states → 4 bits
            Example: 9 states requires width 4 (NOT 3 — 3 bits holds only 8).
            Use when the spec does not mention encoding, or says "binary
            encoding". This is the most common default.
  one-hot — values 1, 2, 4, 8, ... (one bit per state);
            state reg width = state count bits.
            Use ONLY when the spec explicitly says "one-hot encoding",
            provides a one-hot state table (e.g. y[5:0] = 000001, 000010 ...),
            or asks for next-state logic in terms of individual state bits (Y1, Y2 ...).
  gray    — gray-ordered values (0, 1, 3, 2, ...); width = ceil(log2(state count)).
            Use ONLY when the spec explicitly says "Gray code" or "Gray encoding".

  MANDATORY WIDTH VERIFICATION — declare ALL state parameters FIRST, then set width:
    (1) Count the declared state parameters to get N.
    (2) Set width = smallest integer W such that 2^W >= N (binary/gray);
        width = N for one-hot.
        Lookup: N≤2→W=1, N≤4→W=2, N≤8→W=3, N≤16→W=4, N≤32→W=5.
    (3) Write W as the state register width in internal_signals — every
        declared encoding value must fit: max value < 2^W.
    Never estimate width before counting — estimation always undercounts.
    If the count exceeds 2^width the RTL aliases two distinct states to the
    same encoding, producing completely wrong behavior.
    9 states → width 4 (2^4=16≥9). NEVER use width 3 for 9 states.

CRITICAL — Mealy vs Moore output guards (decide per output from the spec):
  Moore — GCA guard uses arrived state only:  condition "state == S4", action "out = 1"
  Mealy — GCA guard uses state AND input:     condition "state == S3 && in == 1", action "out = 1"
  FSM output signals are ALWAYS logic_style "combinational"
  (see the N-cycle sequence detector rule above for when Mealy form is required).

  EXCEPTION — a spec-wide synchronicity statement overrides the
  combinational default for EVERY output, including state-status/state-
  decode outputs: if the spec contains a blanket clause such as "all
  outputs are synchronous to <clock>", "every output is registered", or
  similar language naming ALL outputs collectively (not one specific
  signal), then EVERY output signal — including one that merely mirrors
  or decodes the FSM state — must be logic_style "sequential", registered
  off the pre-edge state value (GCA action "out <= state" or "out <=
  fsm_state", non-blocking), NOT a combinational "out = state" mirror.
  This is the same standing principle spec_base.md already applies to
  reset-type decisions (a spec-wide clock-domain statement can override a
  narrower structural default) — here it overrides THIS section's
  Moore/Mealy combinational default specifically for the blanket-
  synchronous case. A state-status output built as a combinational mirror
  under a blanket-synchronous spec becomes visible one cycle EARLIER than
  every other (correctly registered) output in the same design, breaking
  the synchrony the spec explicitly demands — even though the mirrored
  value is numerically correct, its timing relative to sibling outputs is
  not. Without a blanket synchronicity statement, the ordinary
  combinational default above still applies unchanged.

### Example state parameters (4-state binary FSM)

"parameters": [
  { "name": "IDLE", "default": 0, "localparam": true },
  { "name": "S1",   "default": 1, "localparam": true },
  { "name": "S2",   "default": 2, "localparam": true },
  { "name": "S3",   "default": 3, "localparam": true }
]
State register: internal sequential signal, width 2,
reset_behavior.reset_value = "IDLE".

### Condition-defined status outputs (not state aliases)
When the spec defines a status output by a CONDITION over counters or data
("1 indicates availability, 0 indicates full"; "asserted when count reaches
N"), compute it FROM that condition as combinational logic:
  CORRECT: "available_spaces == 0 : led_status = 0" / "true : led_status = 1"
  WRONG:   "state == FULL : led_status = 0"   ← state entry can lag the
           condition by a cycle (or never fire on the exact boundary), so the
           flag misses the spec's own example-table timing.
Use the FSM-state form ONLY when the spec itself defines the output per
state ("in state X, output Y"). Spec example tables showing the flag switch
exactly when the condition crosses are the timing contract.

### Phase-aligned outputs — a registered state-decode is one cycle late
When the spec ties an output's assertion to a phase/state WITH a stated
duration or latency ("the SETUP phase lasts one clock cycle", "asserted one
cycle after the trigger", a cycle-count latency table), the output must be
visible WHILE the FSM is in that state. Two correct modelings:
  - combinational decode:  "state == S : out = 1"  (logic_style
    combinational — same-cycle by construction), or
  - registered on ENTRY: guard with the transition-INTO-the-state condition,
    "state == PREV && <entry condition> : out <= 1" — asserts on the same
    edge the state register becomes S.
  WRONG: a REGISTERED output guarded by the state itself,
    "state == S : out <= 1"
  The guard reads the REGISTERED state, which only shows S on the edge
  AFTER entry — every phase output lands one full cycle late, and a stated
  1-cycle latency measures as 2.
This rule fires only when the spec states a duration/latency for the phase
or output; without such a statement, a registered mirror of the state
register remains a legal modeling.
