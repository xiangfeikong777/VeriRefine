## Edge detection rules

### Rule ED-1 — Delay register implementation
Any internal signal named prev_* (or *_prev) in the IR represents a one-cycle
delayed copy of an input signal. It MUST always update, even during reset.

  CORRECT — always track, no reset condition:
    always @(posedge clk) prev_signal <= signal_in;

  If the IR shows reset_behavior: null (which it always should for a delay register):
    always @(posedge clk) prev_signal <= signal_in;

  WRONG — adding reset to the delay register:
    always @(posedge clk) begin
      if (rst) prev_signal <= 0;        ← DO NOT DO THIS
      else     prev_signal <= signal_in;
    end
    Why: after reset deasserts, prev_signal=0 regardless of what signal_in was.
    If signal_in was high during reset and goes low on the first non-reset cycle,
    the falling edge is not detected (prev_signal=0, ~signal_in=1 → 0&1=0). Silent bug.

  RULE: Only output registers and capture registers should be reset.
  The delay register never needs a reset — it just tracks the previous input value.

  Do NOT add any conditional logic inside the delay register always block.

### Rule ED-2 — Edge detection output: honor logic_style from the IR
The logic_style field in the IR is AUTHORITATIVE. Do NOT override it.

  If logic_style == "combinational" (same-cycle output):
    Use assign or always @(*). Declare output as  output wire.

    Rising edge:   assign out = signal_in & ~prev_signal;
    Falling edge:  assign out = ~signal_in & prev_signal;
    Any edge:      assign out = signal_in ^ prev_signal;

  If logic_style == "sequential" (output registered, spec says "cycle after"):
    Use always @(posedge clk) with non-blocking <=. Declare output as  output reg.

    Any edge:
      always @(posedge clk)
        out <= signal_in ^ prev_signal;
    Rising edge:
      always @(posedge clk)
        out <= signal_in & ~prev_signal;

    The non-blocking RHS is evaluated BEFORE prev_signal updates at this posedge,
    so out captures signal_in[N] ^ signal_in[N-1] — correct "cycle after" behavior.

  CRITICAL — do NOT blindly convert sequential edge outputs to assign:
    WRONG:  assign anyedge = in ^ prev_in;
    This evaluates AFTER prev_in NBA-updates to in[N], so anyedge = in[N]^in[N] = 0
    at every posedge sample — 212/228 mismatches on per-bit any-edge testbenches.
    CORRECT when IR says sequential: always @(posedge clk) anyedge <= in ^ prev_in;

### Rule ED-3 — Multi-bit edge detection
When the input is a bus and edge detection is per-bit, follow the logic_style:

  Combinational (logic_style == "combinational"):
    assign anyedge    = signal_in ^ prev_signal;   // any edge per bit
    assign posedge_bus = signal_in & ~prev_signal;
    assign negedge_bus = ~signal_in & prev_signal;
    Declare output as  output wire [N-1:0].

  Sequential (logic_style == "sequential", spec says "cycle after"):
    always @(posedge clk)
      anyedge <= signal_in ^ prev_signal;
    Declare output as  output reg [N-1:0].

  Declare prev_signal with the same width as the input bus:
    reg [N-1:0] prev_signal;
  The delay register block updates all N bits simultaneously.

### Rule ED-4 — Edge capture (hold until cleared)
When the edge must be held (captured) until a clear signal releases it:
  Implement the capture register as SEQUENTIAL:

    always @(posedge clk or negedge rst_n) begin
      if (!rst_n)
        captured <= 0;
      else if (clr)                           // clear has highest priority
        captured <= 0;
      else if (signal_in & ~prev_signal)      // rising edge detected
        captured <= 1;
      // else: holds value (no assignment needed)
    end

  The output is the capture register directly:
    assign out = captured;    ← combinational read of the register

  NEVER combine capture and output in one sequential block that both updates
  and reads in the same cycle — the update takes effect the next cycle.
