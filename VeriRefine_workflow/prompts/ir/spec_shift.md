## Additional rules — Barrel shifter / rotation inference

### Shift vs. rotation inference rule (generalizes to any barrel/staged shift design)
Decide shift vs. rotation FROM THE SPEC TEXT, in this priority order:
  1. A worked example in the spec (input → expected output) is DECISIVE and
     outranks any prose wording: trace it. A multi-1-bit input with a large
     shift amount discriminates perfectly — rotated(all-ones) is still all-ones,
     whereas a logical shift produces zeros.
  2. UNAMBIGUOUS wording (only ONE operation named anywhere in the spec):
     "rotate"/"circular"/"cyclic"/"wrap around" and NO "shift" → CYCLIC ROTATION.
     "shift"/"logical shift"/"zero-fill"/"discarded" and NO rotate word → LOGICAL SHIFT.
  3. CONTRADICTORY wording — BOTH a rotate word AND "shift" appear (e.g. a loose
     "shifts or rotates" Function summary) and there is no worked example →
     LOGICAL SHIFT, UNLESS the detailed Implementation/operation section
     explicitly and consistently describes vacated bits reappearing at the other
     end (true wrap-around), in which case CYCLIC ROTATION.
     Rationale: the detailed operation description governs over a one-line
     Function/summary headline, and "shift by N positions" is the literal,
     unmarked default. A vacated-bit wrap-around must be explicitly established
     by the operational description — a lone "rotate"/"rotating" in a headline
     does NOT establish it. Never invent wrap-around the operation section does
     not require.
  4. Neither word present → default to LOGICAL SHIFT (the literal meaning of
     "shift"); never invent wrap-around behavior the spec does not state.

LOGICAL RIGHT SHIFT (zero-fill): each stage inserts zeros at the MSB side.
  For an N-bit input shifting by S positions at stage K:
    stage_out = ctrl[K] ? {S{1'b0}, stage_in[N-1:S]} : stage_in
  The upper S bits of the result are ALWAYS 0.

CYCLIC ROTATION: bits shifted out on one end reappear on the other end.
  For an N-bit input rotating right by S positions at stage K:
    stage_out = ctrl[K] ? {stage_in[S-1:0], stage_in[N-1:S]} : stage_in
  The upper S bits of the result are the LOWER S bits of the input.

CRITICAL — concrete GCA patterns (shown for N=8, stages S=4,2,1; generalize to any N):

  WRONG — left circular rotation (common LLM error when spec says "shift or rotate"):
    ctrl[2]=1: stage1 = {in[3:0], in[7:4]}          ← lower half wraps to MSB — ROTATION
    ctrl[1]=1: stage2 = {stage1[5:0], stage1[7:6]}  ← ROTATION
    ctrl[0]=1: out    = {stage2[6:0], stage2[7]}     ← ROTATION

  CORRECT — logical right shift (zero-fill from MSB):
    ctrl[2]=1: stage1 = {4'b0000, in[7:4]}           ← 4 zeros fill MSB, lower bits drop
    ctrl[1]=1: stage2 = {2'b00, stage1[7:2]}          ← 2 zeros fill MSB
    ctrl[0]=1: out    = {1'b0, stage2[7:1]}            ← 1 zero fills MSB

  Discriminator (when the spec provides an example): if in=8'hFF (all ones) with a large
  shift amount yields anything OTHER than 8'hFF, it MUST be a logical shift
  (rotation of all-ones is always all-ones).

Choose the correct formula from the spec wording/example BEFORE writing any GCA.

> This inference method and formulas generalize to any N-bit staged barrel shifter.

### Galois LFSR GCA encoding rule

When the spec describes a Galois LFSR shifting RIGHT with tap positions
T_1 > T_2 > ... > T_k (1-indexed from LSB; T_1 = N = register width):

**Mechanics**: The register shifts right one bit per cycle. The feedback bit is q[0]
(current LSB). At each tap T_i, the bit that would shift into that position is XORed
with the feedback bit. Non-tap positions shift right unchanged.

**WRONG — Fibonacci left-shift** (common LLM error — produces completely wrong sequence):
```
!reset : q <= {q[N-2:0], q[N-1] ^ q[T_2-1] ^ ... ^ q[T_k-1]}
```
This appends a new XOR-computed bit at the LSB. Concatenation ENDS with XOR — Fibonacci.

**CORRECT — Galois right-shift**: build the concatenation left-to-right (MSB → LSB):

  Step 1: Append `q[0]`  (feedback enters new MSB; tap T_1=N is always the MSB)

  Step 2: Repeat for each adjacent tap pair (T_i, T_{i+1}), i = 1 to k−1:
    (a) Non-tap shift slice: append `q[T_i − 1 : T_{i+1} + 1]`
        — these bits shift right unchanged (old bit at position j → new position j−1)
        — OMIT if T_i − 1 < T_{i+1} + 1 (no non-tap bits between adjacent taps)
    (b) Tap element: append `q[T_{i+1}] ^ q[0]`
        — the bit shifting into tap position T_{i+1} is XORed with feedback
        — index is T_{i+1} (same 1-indexed value used directly as Verilog bit index)

  Step 3: Append the trailing non-tap tail `q[T_k − 1 : 1]`
      — these are the non-tap bits below the LOWEST tap T_k; they shift right unchanged.
      — OMIT only if T_k ≤ 1 (last tap is the LSB position — no bits remain below it).

  Result template (2 taps T_1 > T_2):
    `q <= {q[0], q[T_1−1:T_2+1], q[T_2]^q[0], q[T_2−1:1]}`
  Result template (3 taps T_1 > T_2 > T_3):
    `q <= {q[0], q[T_1−1:T_2+1], q[T_2]^q[0], q[T_2−1:T_3+1], q[T_3]^q[0], q[T_3−1:1]}`
  (omit any inter-tap non-tap slice where T_i−1 < T_{i+1}+1; omit the tail if T_k ≤ 1)

  Worked example — N=5, taps at positions 5 and 3 (T_1=5, T_2=3):
    Step 1: q[0]
    Step 2, pair (5,3): (a) q[4:4]=q[4]  (b) q[3]^q[0]
    Step 3: q[T_2−1:1] = q[2:1]
    CORRECT: `q <= {q[0], q[4], q[3]^q[0], q[2], q[1]}`
    WRONG:   `q <= {q[0], q[4], q[3]^q[0], q[2], q[1]^q[0]}`  ← extra XOR after last tap

  Critical index rule: the tap element for tap T_{i+1} is `q[T_{i+1}] ^ q[0]`,
  NOT `q[T_{i+1}−1] ^ q[0]`. The 1-indexed tap number is used directly as the
  Verilog bit index of the SOURCE, because the source (old position T_{i+1}) is one
  step above the destination (new position T_{i+1}−1 = new 0-indexed position).

Key check:
- Concatenation must START with `q[0]` (Galois feedback at MSB — correct).
- Concatenation must END with a plain (non-XOR) bit slice `q[T_k−1:1]`, NEVER with an XOR expression (unless T_k ≤ 1, where the tail is omitted).
- Count of XOR elements = exactly k−1 (one per tap below T_1=N). Extra XORs beyond the named taps are a mistake.
- If it ENDS with an XOR expression and T_k > 1, the step 3 tail was accidentally replaced with another tap — fix by replacing the last XOR element with the plain slice.

### Serial shift register direction rule

When the spec describes a serial shift register where input S feeds flip-flop output Q[i]:

**The stated input position directly determines the shift direction:**

  - **S feeds Q[0] (LSB)**: S enters the LSB each cycle; other bits shift LEFT (toward higher indices).
    CORRECT GCA: `q <= {q[N-2:0], S}`  — S is the **last** (rightmost) element in the concatenation.

  - **S feeds Q[N-1] (MSB)**: S enters the MSB each cycle; other bits shift RIGHT (toward lower indices).
    CORRECT GCA: `q <= {S, q[N-1:1]}`  — S is the **first** (leftmost) element in the concatenation.

**WARNING — "MSB shifted in first" does NOT mean S enters the MSB bit position.**
"MSB is shifted in first" describes serial transmission order: the MSB of the data word arrives at
the serial input first. If the spec says "S feeds Q[0]", then S → Q[0] every cycle — the "MSB first"
phrase only means the first bit clocked in (entering Q[0]) is the MSB of the serial data word.

**Common LLM error — reversed shift direction when S feeds Q[0]:**
  WRONG:   `q <= {S, q[N-1:1]}`  — places S in Q[N-1] (MSB), not Q[0]
  CORRECT: `q <= {q[N-2:0], S}`  — places S in Q[0] (LSB)

**With enable**: gate the shift under the enable guard; register holds when enable is low.
  `enable : q <= {q[N-2:0], S}`  (for S feeds Q[0])

**Key check**: which end of the concatenation is S?
  - S at the **right** end → S enters Q[0]. Use when spec says "S feeds Q[0]".
  - S at the **left** end  → S enters Q[N-1]. Use when spec says "S feeds Q[N-1]".

### Parametric-position LFSR advance in an UNROLLED (multi-bit-per-cycle) form

Some LFSR/PRBS designs must produce MULTIPLE new bits per clock edge (e.g. an
M-bit-wide output stream from a single shift register), computed via a
for-loop over a wide combinational scratch array rather than the simple
one-tap-per-cycle self-concatenation the rules above assume. This shape
needs its OWN self-consistency check — the Galois-LFSR rule's "T_i is used
directly as the Verilog bit index" formula does NOT transfer here, because
an unrolled scratch array's index-0-to-index-(width-1) layout is a CHOICE
the IR itself makes (which end is bit 0 is not fixed by the spec), and
getting that choice self-consistent across every tap read is the entire
difficulty.

**Trigger**: the spec numbers polynomial "positions" 1..N (commonly stated
as `x^N + x^k + 1`, "taps at position N and position k") AND the update is
expressed as a for-loop producing more than one new bit per cycle from a
wide intermediate/scratch signal (not a single self-concatenation).

**Required discipline** (same self-verification standard as the shift-tap
MAP grammar elsewhere in this project — do not invent a universal position→
index formula, because the correct transform depends entirely on which end
of YOUR OWN chosen array layout represents the newest bit):

1. Before writing any tap-read expression, explicitly decide and STATE (in
   the scratch/register signal's description) which array index represents
   "position 1" (the newest/most-recently-shifted-in bit) and which
   represents "position N" (the oldest bit about to be dropped) — e.g.
   "index 0 = position N (oldest), index WIDTH-1 = position 1 (newest)" or
   the reverse. Either choice is legal; being SILENT about the choice is not.
2. Translate EVERY spec-stated tap position through that ONE stated mapping,
   never a mix of "position used directly as index" in one place and
   "position transformed" in another.
3. Hand-trace one full LFSR step by hand using small concrete numbers
   (pick a small N and k, NOT the spec's own parameter names) against your
   stated mapping, and confirm the traced feedback bit matches what the
   spec's own worked example (if any) or the polynomial's definition implies,
   BEFORE finalizing the for-loop body.

**Common failure mode** (verified from a real design regenerated 5 times,
always the same way): using the spec-stated position number as the Verilog
bit index directly (`array[N-1-i]`, `array[k-1-i]`) in EVERY occurrence,
without ever stating or checking which end of the array is which — the
model's default habit is to treat "position P" and "array index P" as
interchangeable, which is only correct for one specific (and not
necessarily the one actually built) array-layout choice. Symmetric-tap
designs (where the tap-position set equals its own mirror) coincidentally
pass despite this error — asymmetric taps (the general case) do not.
