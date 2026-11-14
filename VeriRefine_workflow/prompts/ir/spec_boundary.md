## Additional rules — Counters, boundaries, and valid-signal persistence

### Boundary condition rule
For any design with a counter, accumulator, waveform generator, or register that has
a min or max limit:
  - You MUST populate "boundary_conditions" with one row per limit per signal.
  - The "behavior" field MUST state EXACTLY which registers change and which do NOT.
  - CRITICAL — simultaneous update trap: when BOTH a data register AND a state/direction
    register change at a boundary, you MUST decide which happens first:
      CORRECT: "when wave==31: state transitions to DECREMENT. wave is NOT incremented
               this cycle — it stays at 31. Decrementing begins next cycle from 31."
      WRONG:   "when wave==31: wave increments to 32 and state transitions to DECREMENT."
               (wave overflows to 0, then decrements — catastrophically wrong)
    The guarded_commands MUST reflect the correct behavior: use if/else so only ONE
    of {data update, state update} fires at the boundary, never both.

### Terminal-count look-ahead rule

For any sequential status signal that indicates a countdown counter has reached its
terminal value (0 or any lower bound) — e.g. signals named `tc`, `done`, `expired`,
`timeout`, `term_count` — the GCAs MUST use LOOK-AHEAD behavior: the status register
must assert in the SAME clock cycle that the counter reaches the terminal value, NOT
one cycle later.

WRONG — lag-behind (reflects pre-edge counter; asserts one cycle too late):
  "counter == 0 : status <= 1"   ← fires when counter IS already 0; misses the cycle
  "counter != 0 : status <= 0"      it FIRST reaches 0 (when counter was 1)

CORRECT — look-ahead (reflects post-edge counter; asserts in the correct cycle):
  "load && data == 0          : status <= 1"  ← loading 0: next counter is 0
  "load && data != 0          : status <= 0"  ← loading non-zero: next counter ≠ 0
  "!load && counter == 1      : status <= 1"  ← decrement from 1→0: next counter is 0
  "!load && counter == 0      : status <= 1"  ← already 0: stays 0
  "!load && counter > 1       : status <= 0"  ← still counting: next counter > 0

The look-ahead GCAs share the SAME priority structure as the counter's GCAs, so
the RTL generator encodes them in a single merged if/else chain naturally:
  if (load) { counter <= data; status <= (data == 0); }
  else if (counter != 0) { counter <= counter-1; status <= (counter == 1); }
  else { status <= 1; }  // counter is 0, stays 0

This rule applies to ANY decrement-to-boundary counter regardless of counter width,
boundary value, or the name of the status signal. Replace 0/1 with the actual boundary
and (boundary+1) when the terminal value is not 0.

### Valid/done signal behavior rule

For any output signal named *_valid, *_done, or similar completion signals,
the behavior (1-cycle pulse vs. persistent) MUST be derived entirely from the spec.

  1-cycle pulse — use when the spec says:
    "assert done when X occurs"
    "signal done each time [event]"
    "done in the cycle immediately after [event]"
    → assert on the cycle the condition is met; clear the following cycle (or return
      to normal FSM state). Do NOT hold the signal beyond that cycle.

  Persistent (hold until release) — use when the spec says:
    "wait until ack / acknowledge"
    "stays high until [condition]"
    "waits for the user to acknowledge"
    → hold the signal high; clear only when the release condition is met.

  Default: follow what the spec explicitly states. If the spec asks for done once per
  completed item, it is a 1-cycle pulse. Do NOT assume persistence unless the spec
  names an explicit release condition (ack, reset, next transaction start, etc.).

  GCA structure for 1-cycle pulse (FSM-driven):
    The done/valid signal is a Moore output of the FSM state that represents
    "transaction complete". It goes high when entering that state and returns
    to 0 when the FSM leaves it. Model as a combinational output:
      "state == COMPLETE : done = 1"
      "state != COMPLETE : done = 0"

  GCA structure for persistent valid (hold until release):
    "completion_condition       : valid_out <= 1"   ← assert when complete
    "release_condition          : valid_out <= 0"   ← clear when released
    Do NOT add a third GCA for the "in-progress" case — the register holds
    its previous value automatically when neither guard fires.

> Note: a polling testbench pattern (`while(dout_valid == 0)`) implies the spec
> requires persistent valid. Only use persistent hold behavior when the spec explicitly
> states the signal stays high until consumed or acknowledged. Otherwise default to
> 1-cycle pulse.

### Multi-digit cascaded counter rule
When a design has multiple cascaded counter stages where each stage overflows into the
next at a maximum value (any radix, any width), apply the following rules:

#### Carry/enable outputs are COMBINATIONAL
  Enable or carry signals that indicate "stage N should increment this cycle" are pure
  functions of current stage values — they require no clock and no state register.
  WRONG: logic_style "sequential" for carry/enable outputs — introduces a 1-cycle lag.
  CORRECT: logic_style "combinational", data_type "wire", assignment operator "=".

#### Compound carry condition for higher-order enables
  The enable for stage N must fire only when ALL lower stages [0..N-1] are simultaneously
  at their maximum value. Checking stage N-1 alone is insufficient.

  WRONG — single-stage check (fires even when lower stages are not at max):
    "stage[1] == MAX : carry[1] = 1"    ← fires whenever stage 1 == MAX, ignores stage 0
    "stage[2] == MAX : carry[2] = 1"    ← fires whenever stage 2 == MAX, ignores stages 0,1

  CORRECT — compound condition (all lower stages must be at max simultaneously):
    "stage[0] == MAX                               : carry[0] = 1"
    "stage[0] == MAX && stage[1] == MAX            : carry[1] = 1"
    "stage[0] == MAX && stage[1] == MAX && stage[2] == MAX : carry[2] = 1"

  General rule: carry/enable for stage N = 1 iff stage[0]==MAX AND stage[1]==MAX AND
  … AND stage[N]==MAX. Add explicit else/default GCAs setting carry to 0 (combinational
  completeness rule applies).

#### Counter stage update GCAs also require compound conditions
  Flat independent-stage guards will silently overflow a stage without propagating carry
  when multiple stages are simultaneously at max.

  WRONG — flat guards evaluated as priority chain:
    "stage[0] == MAX : stage[0] <= 0; stage[1] <= stage[1] + 1"
    "stage[1] == MAX : stage[1] <= 0; stage[2] <= stage[2] + 1"
    ← When stage[0]==MAX AND stage[1]==MAX, only the first guard fires:
      stage[1] increments from MAX to MAX+1 (overflow). stage[1] guard never fires.

  CORRECT — complete GCA list for a 4-stage cascaded counter (generic names s0..s3):
    "s0==MAX && s1==MAX && s2==MAX && s3==MAX : s0<=0; s1<=0; s2<=0; s3<=0"  ← full wrap
    "s0==MAX && s1==MAX && s2==MAX            : s2<=0; s3<=s3+1"
    "s0==MAX && s1==MAX                       : s1<=0; s2<=s2+1"
    "s0==MAX                                  : s0<=0; s1<=s1+1"
    "else                                     : s0<=s0+1"
  For N stages: N+1 carry/wrap GCAs are needed (one for each carry depth 1..N,
  the deepest being the full-wrap), plus the else clause.

  CRITICAL — full-wrap guard is mandatory and must be listed FIRST:
    The guard where ALL stages simultaneously equal MAX must appear before all
    partial-carry guards and must reset every stage to 0. Without it, the highest
    stage (s3 in the example above) increments past MAX — an invalid state — because
    the partial-carry guards check only lower stages; they never test whether the
    highest stage is also at its limit.
    This applies to every cascaded counter: any number of stages, any radix, any
    per-stage maximum value.

### Packed-digit (BCD) register variant of the cascaded counter rule
The stages in the cascaded counter rule above need not be separate top-level signals.
When the spec says a single register holds multiple digits in BCD (Binary-Coded
Decimal) or similar packed-digit form — even if it never spells out the exact bit
ranges — treat each digit as one stage occupying its own fixed-width bit-slice of that
one register (standard BCD convention: 4 bits per digit, least-significant digit in the
low bits, next digit in the next-higher 4 bits, and so on), and apply every rule above
to those slices unchanged:
  - Compare and assign the digit SLICE (e.g. "reg_name[3:0]", "reg_name[7:4]"), never
    the packed register's full value against a decimal literal, and never a flat
    "reg_name <= reg_name + 1" on the whole packed register — once any digit's value
    would exceed its own per-digit maximum, straight binary addition produces a code
    that is not a valid digit in that slice, instead of carrying into the next digit.
  - Each digit's own per-stage MAX is whatever bound the spec states for that digit
    (they are not required to share the same MAX — e.g. one digit of a field may max
    out at a smaller value than another, or a field's top digit may wrap to a non-zero
    reset target) — do not assume every digit uses the same MAX or wraps to 0.
  - The full-wrap-first ordering, the compound "all lower digits simultaneously at
    MAX" carry condition, and the carry-out-to-the-next-cascaded-field pattern all
    apply exactly as written above, substituting "digit slice of one register" for
    "stage N".

### Cyclic counter rule
For multi-cycle designs (floating-point units, serial algorithms) that use a counter
to sequence stages, the counter MUST cycle back to 0 after the final step:
- GCA: "counter == FINAL_STEP : counter <= 0"  (not "counter < FINAL_STEP : counter + 1")
- This allows the module to accept and process new inputs continuously.
- CRITICAL — count ALL stages and assign counter=0 as IDLE only:
  counter=0 must be IDLE (no computation, no input capture). Input must be captured
  at counter=1. When the counter wraps FINAL_STEP→0, counter=0 is a safe "gap" before
  counter=1 captures the next input. If you capture input at counter=0, the new input
  overwrites registers the instant the counter wraps, corrupting the pipeline.
  Count ALL processing steps: for each distinct computation phase (input capture,
  special-case handling, normalization, main computation, rounding, output assembly),
  assign a separate counter value. Counter width = ceil(log2(FINAL_STEP+1)) bits.
  FINAL_STEP is the last active stage; the counter resets to 0 (IDLE) after that.

### Waveform-derived recurrence rule
When the spec says to infer a sequential circuit from a waveform table, the table is
only a finite sample of the behavior. Do NOT memorize only the listed rows as separate
state transitions. First infer the compact recurrence that explains the rows, then
write GCAs for that recurrence so it continues correctly after the visible trace.

For waveform rows showing a register repeatedly adding or subtracting a fixed step
until a boundary, encode the arithmetic recurrence and its wrap/saturate boundary:
  WRONG — enumerates only observed samples and stops after the last shown state:
    "!a && q == 4 : q <= 5"
    "!a && q == 5 : q <= 6"
    "!a && q == 6 : q <= 0"
    "!a && q == 0 : q <= 1"
    "else : q <= q"
  CORRECT — infers the repeating behavior and extrapolates unshown states:
    "a : q <= 4"
    "!a && q == 6 : q <= 0"
    "!a && q != 6 : q <= q + 1"

Before finalizing waveform-derived IR, perform an extrapolation check:
  1. Identify the last two or more non-boundary transitions under the same input guard.
  2. If they share a fixed delta or shift pattern, use that recurrence for all states
     except explicit boundaries.
  3. Ensure states not displayed in the waveform but reachable by the recurrence are
     covered by the GCA. A default hold is valid only when the waveform demonstrates
     holding behavior for the same guard, not merely because the trace ended.
