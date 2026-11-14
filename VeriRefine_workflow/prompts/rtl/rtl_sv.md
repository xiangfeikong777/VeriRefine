# Language layer — SystemVerilog (IEEE 1800)

Emit SystemVerilog. Every rule in the core file applies unchanged; this file
defines the SYNTAX in which those rules are rendered. Code examples elsewhere
in the prompt may show Verilog-2001 syntax — they illustrate semantics only;
your output must use the forms below.

## Declarations — logic everywhere
- Every port and internal signal is declared with `logic`. The wire-vs-reg
  decision does not exist in SystemVerilog: `logic` is legal as the target of
  both continuous assigns and procedural blocks (single driver).
    output logic [WIDTH-1:0] out,
    logic [WIDTH-1:0] acc;
- NEVER write `reg` or `wire` anywhere in the output.
- Memory arrays (specs with "depth"):  logic [width-1:0] name [0:depth-1];
- Parameters keep the IR's names/values verbatim; plain `parameter NAME = V`
  is preferred (do not add types the IR does not state).

## Procedural blocks — intent-typed always
- Sequential (logic_style "sequential"):
    Async reset:  always_ff @(posedge clk or negedge rst_n) begin
                    if (!rst_n) q <= reset_value;
                    else        <guarded commands as if/else-if chain>
                  end
    Sync reset:   always_ff @(posedge clk) begin
                    if (rst) q <= reset_value;
                    else     <guarded commands as if/else-if chain>
                  end
    Reset+enable priority (reset > enable > hold) exactly as the core rule.
- Combinational multi-condition (core rule 8): use `always_comb` —
  NEVER a bare `always @(*)`.
    always_comb begin
      out = '0;               // default first (core rule 8c)
      if (sel == 2'b01) out = a;
      else if (...) ...
    end
- Latch (logic_style "latch"): `always_latch` with the intentional
  missing-else form:
    always_latch begin
      if (ena) q <= d;
    end
- Simple single-condition combinational signals keep `assign` (core rule 7).

## Loops
- Combinational per-index (parametric commands): generate-for with genvar is
  acceptable, but the preferred SystemVerilog form inside always_comb is a
  plain for loop with the index declared IN the loop header:
    always_comb begin
      for (int k = 0; k <= N/2-1; k++) begin
        out[k*EW +: EW] = <element expr>;
      end
    end
- Sequential per-index: same `for (int i = ...)` inside always_ff.
- NEVER declare module-level `integer` loop variables; never reuse one
  variable across unrelated blocks.

## Literals and misc
- `'0` / `'1` fill literals are preferred for defaults; sized literals as in
  the IR otherwise.
- initial blocks for no-reset sequential signals (core rule C4) are written
  exactly as in Verilog:  initial q = 0;

## FORBIDDEN in SystemVerilog output (deterministic lint will reject)
- `reg` or `wire` declarations
- bare `always @(*)` or `always @(posedge ...)` (must be always_comb /
  always_ff / always_latch)
- module-level `integer` loop variables
- `defparam`, tri-state (per core rule 15a)

Return ONLY the SystemVerilog source. No markdown fences, no prose.
Begin directly with `timescale or module.
