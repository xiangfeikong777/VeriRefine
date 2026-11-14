### Rule C11 — Combinational shift-subtract divider: packed register width
For any combinational divider that uses a shift-left loop with conditional subtraction
(the "shift-subtract" or non-restoring SRT pattern), the packed register MUST have
width = dividend_width + divisor_width + 1, NOT dividend_width + divisor_width.

  WHY (overflow guard principle): each left-shift grows the partial remainder from
  at most (divisor-1) to at most 2*(divisor-1)+1 = 2*divisor-1. For a divisor_width-bit
  divisor this value needs divisor_width+1 bits. Without the guard bit, the MSB is
  silently discarded, the comparison is wrong, and the quotient bit for that iteration
  is incorrect — causing silent failures for any divisor ≥ 2^(divisor_width-1)+1.

  Example (dividend_width=W, divisor_width=N):
    CORRECT: reg [W+N:0] packed_reg;   ← W+N+1 bits, (N+1)-bit remainder area [W+N:W]
    WRONG:   reg [W+N-1:0] packed_reg; ← W+N bits, N-bit remainder overflows for large divisors

  Derived Verilog pattern (use parameter names from the IR — substitute W and N with actual widths):
    reg [dividend_width+divisor_width:0] packed_reg;   // IR width = dividend_width+divisor_width+1
    integer i;
    always @(*) begin
      packed_reg = {{(divisor_width+1){1'b0}}, dividend};
      for (i = 0; i < dividend_width; i = i + 1) begin
        packed_reg = packed_reg << 1;
        if (packed_reg[dividend_width+divisor_width:dividend_width] >= {1'b0, divisor})
          packed_reg = packed_reg - {1'b0, divisor, {dividend_width{1'b0}}} + 1;
      end
      quotient  = packed_reg[dividend_width-1:0];
      remainder = {padding_zeros, packed_reg[dividend_width+divisor_width-1:dividend_width]};
    end

  CRITICAL: the IR specs field for the packed signal will state width = dividend_width +
  divisor_width + 1. Honour that exact width from the IR — do NOT silently reduce it by 1.
