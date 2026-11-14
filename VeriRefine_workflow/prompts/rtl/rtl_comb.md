## Combinational logic rules

### Rule C-1 — Port declaration depends on the driving construct
For designs where ALL signals have logic_style == "combinational":
  - Use  output wire  (or plain  output) ONLY for signals driven solely by an assign statement.
  - Use  output reg  for any signal assigned inside an always @(*) block
    (multi-condition if/else or case) — even though the signal has no storage.
    This matches rtl_base.md Rule 1a: "assign a wire inside a procedural block
    is a Verilog compile error."
  - Use always @(*) when multi-condition if/else or case is needed; declare those
    outputs as  output reg.
  - NEVER use non-blocking assignments (<=) anywhere in the module.
  - NEVER write always @(posedge clk) — there is no clock in a pure combinational design.

  Quick reference:
    assign out = f(a,b);                   → output wire out
    always @(*) begin if (...) out=a; end  → output reg  out

### Rule C-2 — Mux implementation
For multiplexer-based selection (select input chooses among data inputs):

  2-to-1 mux (prefer assign + ternary):
    assign out = sel ? in1 : in0;

  Wide mux (4-to-1 or larger — prefer case statement):
    always @(*) begin
      case (sel)
        2'b00: out = in0;
        2'b01: out = in1;
        2'b10: out = in2;
        2'b11: out = in3;
      endcase
    end

  CRITICAL — every case must have a default OR must cover all 2^W combinations.
  A missing case creates a latch. Either add  default: out = 0;  OR enumerate all.

  Very wide mux (e.g. 256-to-1 with 8-bit select — use generate or indexed assign):
    assign out = in[sel];     ← works when 'in' is a packed array [N-1:0][WIDTH-1:0]
    OR:
    always @(*) begin
      out = 0;                // default (covers unspecified)
      out = in_bus[sel * WIDTH +: WIDTH];
    end

### Rule C-3 — Priority encoder / conditional chain
For designs where one input takes priority over others, or conditions are mutually
exclusive in priority order:

  Use if/else if chain in always @(*) — first matching condition wins:
    always @(*) begin
      out = 0;               // safe default
      if      (in[3]) out = 2'b11;
      else if (in[2]) out = 2'b10;
      else if (in[1]) out = 2'b01;
      else if (in[0]) out = 2'b00;
    end

  The default  out = 0;  before the chain ensures no latch if no input is asserted.

### Rule C-4 — Don't-care conditions (casez)
When the IR guards contain don't-care inputs (from K-map or truth table with X entries):
  Use casez with ? wildcard for the don't-care positions:

    always @(*) begin
      casez (sel)
        4'b1???: out = 3;   // in[3] is highest priority
        4'b01??: out = 2;
        4'b001?: out = 1;
        4'b0001: out = 0;
        default: out = 0;
      endcase
    end

  Use ? (not x or z) for don't-care in casez — ? matches both 0 and 1.
  Always include a default branch in casez to prevent latches.

### Rule C-5 — Truth table implementation
For designs where the spec provides a truth table:

  If the truth table has few rows, enumerate all combinations explicitly:
    always @(*) begin
      case ({a, b, c})
        3'b000: out = 0;
        3'b001: out = 1;
        ...
        default: out = 0;
      endcase
    end

  If the truth table has many rows with a clear boolean expression, use assign:
    assign out = (a & ~b) | (~a & b & c);   ← derived from SOP/POS minimization

  NEVER leave any input combination without an output assignment.

### Rule C-6 — Bitwise reduction
For population count, parity, or reduction operators on a bus:
  Use Verilog reduction operators when possible:
    assign parity = ^data;          // XOR reduction (odd parity)
    assign any_set = |data;         // OR reduction (any bit set)
    assign all_set = &data;         // AND reduction (all bits set)

  For population count (counting 1s), implement as a sum of individual bits:
    assign count = data[0] + data[1] + data[2] + ... + data[N-1];
  Width of count must be ceil(log2(N+1)) bits to avoid overflow.
