### Rule C5 — Carry extraction from addition
NEVER use `>> N` to extract a carry from an N-bit addition.
Verilog truncates N-bit + N-bit to N bits, so `(a + b) >> N` is ALWAYS 0.

CORRECT pattern — extend operands by 1 bit before adding:
  wire [16:0] sum17 = {1'b0, a[15:0]} + {1'b0, b[15:0]} + carry_in;
  assign result[15:0] = sum17[15:0];
  assign carry_out    = sum17[16];      // MSB is the carry

WRONG pattern (do NOT write this):
  assign carry_out = (a + b) >> 16;    // always 0!

EXCEPTION — this rule ONLY applies to carry extraction from addition.
Legitimate data shift operations (SRL, SRA, barrel shifts, Booth algorithm shifts,
multiplication partial products) MAY freely use the `>>` and `<<` operators.
  e.g., assign srl_result = a >> shamt;  // CORRECT for logical right shift
