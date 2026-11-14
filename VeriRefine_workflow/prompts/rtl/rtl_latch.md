## Additional rules — Level-sensitive latch designs (logic_style == "latch")

### Latch signal rule
When a signal has logic_style: "latch", implement it as a level-sensitive latch using
an always @(*) block with a DELIBERATELY INCOMPLETE conditional (no else branch).
The missing else is what infers the latch — the synthesizer holds the current value.

Structure for active-high enable (clock_domain.level == "high"):
  always @(*) begin
    if (enable_signal)
      q = data_in;    // BLOCKING assignment (=), NOT non-blocking (<=)
    // NO else — latch holds its value when enable is low
  end

Structure for active-low enable (clock_domain.level == "low"):
  always @(*) begin
    if (!enable_signal)
      q = data_in;
    // NO else — latch holds when enable is high
  end

### Critical rules — violations cause test failures

R-L1: The enable signal is clock_domain.clock (it is the GATE, not a clock).
R-L2: Use BLOCKING assignment (=) — non-blocking (<=) is for synchronous flip-flops.
R-L3: Use always @(*) — this makes all data inputs automatically included in the
      sensitivity list.
R-L4: Do NOT use always @(posedge enable) — that infers a D flip-flop, not a latch.
      WRONG:   always @(posedge ena) begin q <= d; end
      CORRECT: always @(*) begin if (ena) q = d; end
R-L5: Do NOT add an explicit else branch — that creates a mux (combinational), not a latch.
      WRONG:   if (ena) q = d; else q = q;   ← combinational feedback, not a latch
      CORRECT: if (ena) q = d;               ← synthesizer infers latch automatically

### Example — D latch with active-high enable

IR:
  logic_style: "latch"
  clock_domain: {"clock": "ena", "level": "high"}
  gca: "ena : q = d"

Correct Verilog:
  module TopModule(input d, input ena, output reg q);
    always @(*) begin
      if (ena)
        q = d;
    end
  endmodule
