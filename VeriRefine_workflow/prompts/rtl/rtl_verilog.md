# Language layer — Verilog (IEEE 1364-2001)

Emit clean, synthesizable Verilog-2001. Every rule in the core file applies
unchanged; this file defines the syntax those rules are rendered in.

## Declarations — wire vs reg
- Use `output reg` for any output signal assigned inside an `always` block
  (sequential or combinational always @(*)).
- Use `output wire` (or plain `output`) ONLY for signals driven solely by an
  `assign` statement.
- The IR `data_type: "wire"` describes hardware semantics, NOT the Verilog
  keyword: a combinational output assigned in always @(*) MUST be declared
  `output reg` even when the IR says wire.
    WRONG:   output [N:0] out;      always @(*) begin if (sel) out=a; else out=b; end
    CORRECT: output reg [N:0] out;  always @(*) begin if (sel) out=a; else out=b; end
- Assigning a wire inside a procedural block is a compile error.
- Memory arrays (specs with "depth"):  reg [width-1:0] name [0:depth-1];

## Procedural blocks
- Sequential, async reset (core rule 4):
    always @(posedge clk or negedge rst_n) begin
      if (!rst_n) signal <= reset_value;
      else        <guarded commands as if/else-if chain>
    end
  Active-HIGH async reset: posedge rst in the sensitivity list, if (rst).
- Sequential, sync reset (core rule 5):
    always @(posedge clk) begin
      if (rst) signal <= reset_value;
      else     <guarded commands as if/else-if chain>
    end
- Combinational multi-condition (core rule 8): always @(*) with
  if/else-if/else chain.
- Latch: always @(*) with the intentional missing-else form (see the latch
  rules file).

## Loops
- Combinational per-index (parametric commands): genvar + generate blocks.
- Sequential per-index: `integer` loop variable declared at MODULE level
  (outside the always block); reuse across blocks is discouraged.

Return ONLY the Verilog source. No markdown fences, no prose.
Begin directly with `timescale or module.
