## Additional rules — Edge detection and signal transition capture

### Mandatory delay-register rule
Any design that detects a rising edge, falling edge, or any transition on an input
signal MUST model a delay register as an internal signal. This is the standard
sequential pattern for edge detection in synchronous digital design.

  Required internal signal (one per detected input):
    signal_name: "prev_{input_name}"   (e.g. prev_in, prev_data, prev_clk_in)
    logic_style: "sequential"
    clock_domain: {clock: <system_clock>, edge: "rising"}
    reset_behavior: null                ← CRITICAL: NO reset on the delay register
    guarded_commands:
      { "condition": "true", "action": "prev_{input_name} <= {input_name}" }
      — this single GCA captures the input at EVERY clock edge, including during reset.

  WRONG — adding reset to the delay register:
    reset_behavior: {reset_signal: rst, reset_value: 0}
    guarded_commands: [ "rst==1: prev_in <= 0", "rst==0: prev_in <= in" ]
    ← After reset deasserts, prev_in=0. If the input was high during reset and goes low
      immediately after, prev_in=0 so no falling edge is detected — SILENT BUG.

  CORRECT — always track:
    reset_behavior: null
    guarded_commands: [ "default: prev_in <= in" ]
    ← prev_in reflects what the input was on the previous clock, even across a reset.
      Reset only clears OUTPUT/capture registers, not the delay register.

  RULE: Only the output or capture register should be reset. The delay register
  must always track its input signal unconditionally.

  Do NOT use the input signal directly in an edge-detection GCA without this delay
  register. There is no other way to compare current vs previous value in synchronous RTL.

### Edge output signal rule
The edge detection output is COMBINATIONAL when the spec says the output reflects the
edge "immediately" or "on the same cycle". It is SEQUENTIAL when the spec says the
output is set "the cycle after" the transition (defer to the "Cycle after" rule in
spec_base.md for that case).

#### Combinational edge output (same-cycle detection)
  logic_style:    "combinational"
  clock_domain:   null
  reset_behavior: null
  data_type:      "wire"

  Rising edge (0 → 1):
    { "condition": "{input} == 1 && prev_{input} == 0", "action": "out = 1" }
    { "condition": "!({input} == 1 && prev_{input} == 0)", "action": "out = 0" }

  Falling edge (1 → 0):
    { "condition": "{input} == 0 && prev_{input} == 1", "action": "out = 1" }
    { "condition": "!({input} == 0 && prev_{input} == 1)", "action": "out = 0" }

  Any edge (scalar 1-bit output):
    { "condition": "{input} != prev_{input}", "action": "out = 1" }
    { "condition": "{input} == prev_{input}", "action": "out = 0" }

#### Sequential edge output ("the cycle after" detection)
When the spec says "set to 1 the cycle after the transition" (or equivalent phrasing),
the output register must be SEQUENTIAL so it captures the comparison result at the
clock edge and holds it for one cycle.

  logic_style:    "sequential"
  clock_domain:   {clock: <system_clock>, edge: "rising"}
  reset_behavior: null  (or as specified)
  data_type:      "reg"

  Any-edge, per-bit (each output bit[i] = 1 when input bit[i] transitioned):
    { "condition": "true", "action": "anyedge <= in ^ prev_in" }
    — ONE GCA using XOR. Non-blocking evaluation uses the OLD prev_in (before this
      clock edge), so anyedge[i] = in[i] XOR prev_in[i] = 1 iff bit i changed.
    — Do NOT write "prev_in != in : anyedge <= 1" — that assigns scalar 1 to all
      bits when ANY bit changes, which is wrong for per-bit independent detection.

  CRITICAL — do NOT use combinational assign for "cycle after" designs:
    WRONG:  assign anyedge = in ^ prev_in;
    After posedge clk, prev_in NBA-updates to in[N], so anyedge = in[N]^in[N] = 0
    immediately — the comparison always produces 0 at the posedge sampling instant.
    CORRECT: always @(posedge clk) anyedge <= in ^ prev_in;
    Non-blocking RHS is evaluated BEFORE prev_in updates, giving in[N]^in[N-1].

### Multi-bit edge detection rule
When detecting edges on a multi-bit input bus, choose the output style based on
whether the output is scalar (one flag for the whole bus) or per-bit (one flag
per input bit).

  Scalar output — flag fires when ANY bit of the bus transitions (combinational):
    Rising edge on any bit:   "(bus & ~prev_bus) != 0 : out = 1"
                              "!((bus & ~prev_bus) != 0) : out = 0"
    Rising edge on bit k:     "bus[k] == 1 && prev_bus[k] == 0 : out = 1"
                              "!(bus[k] == 1 && prev_bus[k] == 0) : out = 0"

  Per-bit output — each output bit[i] independently detects transitions on input bit[i]
  (use when the spec says "for each bit" or output width equals input width):
    Any edge, all bits simultaneously (SEQUENTIAL, registered one cycle after):
      { "condition": "true", "action": "anyedge <= in ^ prev_in" }
      — XOR gives per-bit result; non-blocking uses OLD prev_in before this posedge.
      — output data_type must be "reg", logic_style "sequential".

### Edge capture (hold until reset/clear) rule
When the spec says detected events must be "captured" and the output "remains 1 until
reset/clear", the output is a STICKY register — bits that are set must persist until
explicitly cleared, regardless of what happens on subsequent cycles.

#### Why 1-bit and N-bit differ

  1-bit sticky register:
    Only one event can set it; the implicit hold of a sequential register keeps it at 1
    until clear fires. No previously captured bit can be accidentally overwritten.
    Pattern — clear has priority, then set, implicit hold otherwise:
      { "condition": "reset", "action": "captured <= 0" }
      { "condition": "!reset && event_condition", "action": "captured <= 1" }
    (No third GCA needed — sequential register holds its last value by default.)

  N-bit sticky register (each bit captures a different independent event):
    A new event in cycle T may set only bit[2]; bits set in earlier cycles must NOT
    be erased when only bit[2] fires.

    WRONG — plain assignment (not sticky):
      { "condition": "true", "action": "out <= event_bits" }
      Every cycle `out` is overwritten with ONLY this cycle's new detections.
      Any bit set in a previous cycle is silently cleared → output is never sticky.

    CORRECT — OR-accumulation (sticky):
      { "condition": "reset", "action": "out <= 0" }
      { "condition": "true", "action": "out <= out | event_bits" }
      `out |` preserves all bits already set in prior cycles.
      Once bit[i] is set it holds 1 until reset, independent of other bits.

  KEY RULE: whenever the spec says "remains 1 until reset" or "captured and held"
  on a multi-bit register, the GCA MUST use OR-accumulation (out <= out | events),
  NOT plain assignment. This applies to any sticky register — edge-capture, error
  flags, interrupt-pending bits, event-logging registers, etc.

> These rules apply to any design that must detect a transition on a synchronous
> input signal. Always derive the detected edge type (rising/falling/both) and
> any capture/clear behavior from the spec. The delay-register pattern is mandatory
> for all edge detection designs.
