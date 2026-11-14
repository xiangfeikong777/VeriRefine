## Additional rules — Sequential (non-restoring) binary divider

### Iterative algorithm initialization rule
For designs that process input data bit-by-bit (serial dividers, shift-based multipliers):
- The shift register or accumulator MUST be initialized with ALL input bits, not a slice.
- Dropping any bit during initialization causes wrong results for ALL inputs.

  CORRECT: shift_reg <= {PADDING_ZEROS, full_input, TRAILING_ZERO}
  WRONG:   shift_reg <= {PADDING_ZEROS, full_input[N-1:1]}  ← drops LSB!

### Non-restoring serial binary division algorithm
For sequential dividers that compute one quotient bit per clock cycle using shift-subtract:

Core data structure: a PACKED SHIFT REGISTER = [partial_remainder | quotient_bits_building]
  Total width = (divisor_bits + 1) + dividend_bits
  Initialization: load FULL dividend into the quotient-building half; remainder half = 0
  Also compute negated_divisor = two's_complement(zero_extend(divisor)) for subtract-by-add

Initialization of shift register (CRITICAL — must include ALL input bits):
  Correct: shift_reg <= {ZEROS(N), full_dividend, 1'b0}
           (N zeros for the empty remainder area, then ALL N dividend bits, then
            trailing 0 for the first quotient slot; total = N + N + 1 = 2N+1 bits ✓)
  WRONG:   shift_reg <= {ZEROS(N-1), full_dividend, 1'b0}  ← only 2N bits, too narrow!
  WRONG:   shift_reg <= {ZEROS(N), dividend[N-1:1], 1'b0}   ← drops dividend LSB!
  WRONG:   shift_reg <= {ZEROS(N), dividend} << 1             ← also drops MSB if too wide

Each iteration (one clock cycle):
  1. sub_result (combinational, divisor_bits+1 wide):
       sub_result = {1'b0, shift_reg[2*N-1:N]} + neg_divisor
       ← zero-extend partial_rem by 1 bit; neg_divisor is also (N+1) bits
       ← WRONG: {shift_reg[2*N-1:N], ZEROS} — this MULTIPLIES, does not extend!
  2. carry = !sub_result[N]  ← sub_result[N] is the SIGN bit of the (N+1)-bit result:
                                sub_result[N]=1 means the result is NEGATIVE (subtraction FAILED).
                                Therefore carry = !sub_result[N]; carry=1 means SUCCEEDED.
       CRITICAL: carry = !sub_result[N], NOT sub_result[N].
       Using sub_result[N] directly as carry inverts the mux — the restoring and keeping
       branches are swapped, producing garbage output for every input.
  3. mux_result (MANDATORY combinational intermediate, N+1 bits wide):
       ALWAYS model mux_result as a SEPARATE combinational internal signal.
       mux_result = carry ? sub_result[N:0] : {1'b0, shift_reg[2*N-1:N]}
       ← carry=1: keep sub_result (subtraction succeeded)
       ← carry=0: restore partial remainder (prepend 1'b0 to keep N+1 width)
       Width = N+1 bits. For N=8: wire [8:0] mux_result.

       CRITICAL — do NOT embed the ternary inline inside the shift_reg concatenation.
       Embedding the ternary creates mismatched branch widths that Verilog silently
       zero-extends, making the concatenation too wide and truncating from the MSB.
       A standalone mux_result signal eliminates this entire class of errors.

  4. Shift register update — TWO DISTINCT GCAs required (intermediate vs. final):

     INTERMEDIATE STEPS (when cycle_counter < N, i.e. NOT the last cycle, e.g. !cnt[3]):
       shift_reg <= {1'b0, mux_result[N-2:0], shift_reg[N-1:1], carry, 1'b0}
       //           ↑ sign-ext   ↑ N-1 bits   ↑ N-1 bits shift  ↑CO  ↑ scratch
       //           1 + (N-1) + (N-1) + 1 + 1 = 2N+1 bits ✓

       CRITICAL — mux_result[N-2:0] uses EXACTLY N-1 bits here. This is CORRECT.
       Do NOT widen to mux_result[N-1:0] (N bits). Width arithmetic proof:
         1 + (N-1) + (N-1) + 1 + 1 = 2N+1 ✓  (matches SR width)
         1 + N     + (N-1) + 1 + 1 = 2N+2 ✗  (one bit too wide — WRONG)
       The N-1 bit count is intentional: the leading 1'b0 occupies the N-th position.
       If a GCA uses mux_result[N-2:0] and the total width is 2N+1 ✓, the GCA is correct.

       The key: shift_reg[N-1] (old MSB of the quotient area) slides into the new LSB
       of the partial-remainder area at position N. This is the "next dividend bit" that
       advances the algorithm each cycle. Without it, the algorithm stalls: SR never changes.

     FINAL STEP (when cycle_counter == N, e.g. cnt[3]=1 for N=8):
       shift_reg <= {1'b0, mux_result[N-1:0], shift_reg[N-1:1], carry}
       //           1 + N + (N-1) + 1 = 2N+1 bits ✓
       The final step latches the complete N-bit remainder from mux_result[N-1:0] directly.
       No extra dividend bit is shifted in because all N bits have already been consumed.

     Concrete signals and GCAs for N=8 (generalize bit indices for other N):
       Internal signals to declare:
         sub_result  : combinational, width=9,  sub_result  = {1'b0, SR[15:8]} + NEG_DIVISOR
         carry_out   : combinational, width=1,  carry_out   = !sub_result[8]
         mux_result  : combinational, width=9,  mux_result  = carry_out ? sub_result : {1'b0, SR[15:8]}

       INTERMEDIATE shift GCA (guard: !cnt[3], fires for counts 1–7):
         SR <= {1'b0, mux_result[6:0], SR[7:1], carry_out, 1'b0}
         // width check: 1 + 7 + 7 + 1 + 1 = 17 bits ✓
         // SR[7] (old quotient-area MSB) slides into new SR[8] (remainder LSB) ← CRITICAL

       FINAL latch GCA (guard: cnt[3], fires for count 8):
         SR <= {1'b0, mux_result[7:0], SR[7:1], carry_out}
         // width check: 1 + 8 + 7 + 1 = 17 bits ✓
         // SR[15:8] = mux_result[7:0] (final remainder), SR[7:0] = {SR[7:1], CO} (quotient)

       WRONG — same formula for both steps (do NOT write this):
         SR <= {1'b0, mux_result[7:0], SR[7:1], carry_out}  // for ALL steps
         // Correct only for the final step. For intermediate steps, mux_result[7:0]
         // simply restores the old remainder — no dividend bit is advanced.
         // The algorithm stalls: SR[15:8] stays constant, wrong output for every input.

       WRONG — ternary embedded in concat (do NOT write this):
         SR <= {carry_out ? sub_result[7:0] : SR[15:8], SR[6:0], carry_out}
         // Only 16 bits — missing the leading 1'b0, SR[2N] slot is lost.

Control: cycle_counter + active_flag
  - New operation: load inputs, active_flag <= 1, cycle_counter <= 1
  - Each active cycle: cycle_counter increments
  - When cycle_counter reaches dividend_bits: latch result, active_flag <= 0

Result after loop: for N-bit operands with (2N+1)-bit SR:
  quotient  = SR[N-1:0]      (lower N bits)
  remainder = SR[2N-1:N]     (next-upper N bits; SR[2N] is the sign/carry extension)
  result    = {remainder[N-1:0], quotient[N-1:0]}   (upper half=remainder, lower half=quotient)

For 8-bit operands (N=8), SR is 17 bits wide:
  quotient  = SR[7:0]
  remainder = SR[15:8]
  result[15:8] = SR[15:8]  (remainder)
  result[7:0]  = SR[7:0]   (quotient)
  result <= {SR[15:8], SR[7:0]}

CRITICAL — SR width MUST be 2N+1 bits (NOT 2N). For 8-bit: declare as reg [16:0] SR.
  WRONG: reg [15:0] SR  ← 16 bits, drops the carry extension bit, quotient/remainder
         bits overlap and the result extraction SR[15:9] / SR[7:0] is incorrect.
  CORRECT: reg [16:0] SR  ← 17 bits for 8-bit operands.

Apply sign correction for signed division (CRITICAL — use pure N-bit negation):
  CORRECT: result <= {(-mux_result[N-1:0]), (-{SR[N-2:0], carry_out})}
           Both operands are exactly N bits → concat is exactly 2N bits ✓
           (e.g. N=8: {(-mux_result[7:0]), (-{SR[7:1], carry_out})} → 16 bits)
  WRONG:   result <= {(-{1'b0, mux_result[N-1:0]}), (-{1'b0, SR[N-2:0], carry_out})}
           Prepending 1'b0 makes each operand N+1 bits → concat is 2N+2 bits → Verilog
           truncates the TOP 2 bits → remainder loses its MSB, byte boundary shifts
           by 1 → remainder is off by ±1 for every non-zero case.

Valid/ready: result_valid MUST be cleared by result_ready, NEVER by operation_start.

> Quotient/remainder formulas SR[N-1:0] / SR[2N-1:N] and SR width (2N+1) generalize to any N-bit divider.
