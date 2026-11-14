### Rule S-Div — Sequential non-restoring binary divider: SR shift register implementation

The SR (packed shift register) update has TWO DISTINCT concatenation forms.
They differ by exactly one component. Implement them as separate if/else branches.

  SR declared width = 2N+1  (read N from IR: operand bit width)

  ── INTERMEDIATE step (NOT the last iteration, e.g. !cnt_flag) ──────────────
  SR <= {1'b0, mux_result[N-2:0], SR[N-1:1], carry_out, 1'b0}
  Width check: 1 + (N-1) + (N-1) + 1 + 1 = 2N+1 ✓

  ── FINAL step (last iteration, e.g. cnt_flag) ──────────────────────────────
  SR <= {1'b0, mux_result[N-1:0], SR[N-1:1], carry_out}
  Width check: 1 + N + (N-1) + 1 = 2N+1 ✓

  The ONLY difference:
    Intermediate → mux_result[N-2:0]  (N-1 bits)  +  trailing 1'b0
    Final        → mux_result[N-1:0]  (N   bits)  +  no trailing bit

  WHY the trailing 1'b0 in intermediate steps:
    Each intermediate iteration must shift one dividend bit into the partial
    remainder area. The trailing 1'b0 is that bit slot. Without it, no new
    dividend bit advances and SR stays constant — the algorithm stalls.

  WRONG — same formula for both steps (do NOT write this):
    SR <= {1'b0, mux_result[N-1:0], SR[N-1:1], carry_out}  // all steps
    ← Drops the trailing 1'b0 in intermediate steps → algorithm stalls.

  WRONG — widening mux_result in the intermediate step (do NOT write this):
    SR <= {1'b0, mux_result[N-1:0], SR[N-1:1], carry_out, 1'b0}
    Width: 1 + N + (N-1) + 1 + 1 = 2N+2 ✗  (one bit too wide)

  Concrete verification for N=8 (SR width = 17):
    Intermediate: {1'b0, mux_result[6:0], SR[7:1], carry_out, 1'b0}
                   1  +      7         +    7    +     1    +   1  = 17 ✓
    Final:        {1'b0, mux_result[7:0], SR[7:1], carry_out}
                   1  +      8         +    7    +     1       = 17 ✓

  Before writing EITHER concatenation in Verilog:
    □ Write each term and its bit count
    □ Sum all counts
    □ Confirm sum == 2N+1 (the IR-declared SR width)
    □ If sum ≠ 2N+1, fix the width — do NOT submit without verifying

SR initialization (before the first iteration):
  SR <= {N'b0, abs_input, 1'b0}
  Width: N + N + 1 = 2N+1 ✓
  Concrete (N=8): SR <= {8'b0, abs_dividend, 1'b0}  ← 8+8+1=17 ✓

Signed result correction (apply AFTER the loop completes):
  quotient  = SR[N-1:0]     (lower N bits)
  remainder = SR[2N-1:N]    (upper N bits; SR[2N] is the sign/carry extension)
  Sign rules (read sign flags from IR — do NOT hardcode):
    - Negate quotient  when: sign_dividend != sign_divisor
    - Negate remainder when: sign_dividend == 1 (remainder takes sign of dividend)
  Concrete (N=8):
    result <= {
      (dividend_sign ? -SR[15:8] : SR[15:8]),
      (dividend_sign ^ divisor_sign ? -SR[7:0] : SR[7:0])
    };
  CRITICAL — use pure N-bit negation (-SR[N-1:0]), NOT -({{1'b0}, SR[N-1:0]}).
  Prepending 1'b0 makes the operand N+1 bits → concat is 2N+2 bits → Verilog
  truncates the top bit → remainder MSB lost → wrong sign for all non-zero cases.
