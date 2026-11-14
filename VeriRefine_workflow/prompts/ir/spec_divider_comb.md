## Additional rules — Combinational shift-subtract divider

### Combinational shift-subtract divider algorithm
For combinational dividers whose spec describes "compare higher bits to divisor, subtract if larger,
shift, repeat for each dividend bit" (non-restoring/SRT style):

Use a PACKED REGISTER approach:
  Total width = dividend_width + divisor_width + 1  (e.g. W=16, N=8 → 25 bits)
  packed = {ZEROS(divisor_width+1), dividend}    — (divisor_width+1) zeros in upper, dividend in lower

CRITICAL — packed register width MUST be dividend_width + divisor_width + 1:

  WHY the +1 overflow guard bit is mandatory (general behavioral principle):
  Each left-shift brings the next dividend bit into the LSB of the partial remainder area.
  After the shift, the partial remainder can grow to 2*(divisor-1)+1 = 2*divisor-1.
  For a divisor_width-bit divisor: max partial remainder = 2^(divisor_width+1) - 3,
  which requires divisor_width+1 bits — one more than the divisor width alone.
  Without the guard bit, the MSB is silently discarded during the shift, producing an
  incorrect comparison and a wrong quotient bit. This causes silent failures whenever
  the partial remainder overflows divisor_width bits (e.g. divisor ≥ 2^(divisor_width-1)+1).

  Example (dividend_width=W, divisor_width=N):
    WRONG:      reg [W+N-1:0] packed  ← W+N bits. Upper field is N bits; overflows when
                partial remainder ≥ 2^N (any divisor ≥ 2^(N-1)+1 can trigger this). Silent failures.
    CORRECT:    reg [W+N:0]   packed  ← W+N+1 bits. Upper field is N+1 bits; handles all cases.
    ALSO WRONG: reg [2*W-1:0] packed  ← 2W bits. Upper field is W bits, too wide vs N-bit
                divisor — comparison field too wide, always wrong.

> The packed-register formula and width calculation generalize to any (W-bit dividend, N-bit divisor) combinational divider.

Loop count = EXACTLY dividend_width (NOT divisor_width, NOT dividend_width/2):
  For a 16-bit dividend: loop 16 times. For 8-bit: loop 8 times.
  WRONG: loop 8 times for 16-bit dividend — only 8 quotient bits computed, remainder always 0.

Signal width in IR:
  packed: width = dividend_width + divisor_width + 1  (e.g. W=16, N=8 → 25)

GCA expression template (using symbolic names):
  "true : packed = {(divisor_width+1){1'b0}, dividend};
   for i = 0 to dividend_width-1:
     packed = packed << 1;
     if (packed[dividend_width+divisor_width:dividend_width] >= {1'b0, divisor})
       packed = packed - {1'b0, divisor, {dividend_width{1'b0}}} + 1;
   quotient  = packed[dividend_width-1:0];
   remainder = packed[dividend_width+divisor_width-1:dividend_width]"
  (The guard bit packed[dividend_width+divisor_width] is guaranteed 0 after the final
   subtraction since the final remainder is always < divisor < 2^divisor_width.)

CRITICAL — do NOT use a named begin block (begin : label) for the always body:
  Named blocks with output reg assignments cause syntax errors in some iverilog versions.
  Use a plain always @(*) begin ... end without a label.

All working variables: use module-scope reg (not local declarations).
All signals: logic_style "combinational", clock_domain null, reset_behavior null.
