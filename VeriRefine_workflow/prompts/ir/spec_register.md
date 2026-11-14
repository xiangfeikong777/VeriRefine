## Additional rules — D flip-flop and sequential register designs

### Reset type inference rule
When the spec describes a register or flip-flop, you MUST determine the reset type
from the spec language and encode it in reset_behavior.type:

  "asynchronous reset" | "async reset" | "negedge rst" | reset named in the
  edge-sensitivity wording ("on every positive edge of CLK or RST") →
    reset_behavior.type = "asynchronous"
    The reset signal appears in the always sensitivity list alongside the clock.
    Reset takes effect IMMEDIATELY regardless of the clock edge.

  "synchronous reset" | "sync reset" →
    reset_behavior.type = "synchronous"
    Reset is evaluated only inside the always block at a clock edge.
    Reset does NOT appear in the sensitivity list.

  If the spec does not specify the TYPE, default to "synchronous"
  (same rule as the base spec: sync resets ease timing analysis).
  NOTE: the port NAME tells you the POLARITY, never the type — "active-low"
  and "_n" describe which level asserts reset, not whether it is async.

  CRITICAL — active polarity must match the reset signal name, expressed in
  the reset GCA's guard (there is no separate polarity field):
    rst_n / resetn / reset_n → active-low  → guard "!rst_n"  e.g. "!rst_n : q <= 0"
    rst   / reset  / areset  → active-high → guard "rst"     e.g. "rst : q <= 0"
    Getting polarity wrong causes the design to permanently hold reset or never reset.

### GCA priority order rule
For every sequential signal with both reset and enable (or load) control, the GCA
commands MUST follow this priority order — highest priority first:

  1. Reset condition   (unconditional when reset is active)
  2. Enable / load     (only when reset is inactive)
  3. Normal operation  (only when reset inactive AND enable inactive)

  Correct example for a register with async active-low reset and enable:
    { "condition": "rst_n == 0",             "action": "q <= 0" }
    { "condition": "rst_n == 1 && en == 1",  "action": "q <= d" }
    — no third GCA needed: register holds when en == 0

  WRONG — reset and enable at the same priority (causes latch-like behavior):
    { "condition": "en == 1",   "action": "q <= d" }
    { "condition": "rst_n == 0","action": "q <= 0" }
    This allows en==1 && rst_n==0 to fight — RTL tools resolve it incorrectly.

  Correct example for synchronous reset (no rst in sensitivity list):
    { "condition": "rst == 1",             "action": "q <= 0" }
    { "condition": "rst == 0 && en == 1",  "action": "q <= d" }

### Multi-output register rule
When multiple output ports all share the same clock and reset, model each as an
independent DrivenSignalObject. They share the same reset priority pattern but have
independent data inputs and reset values.

  Do NOT merge multiple registers into a single signal with a bus-wide action.
  Each output signal must have its own guarded_commands list.

### Reset value rule
The reset value in reset_behavior.reset_value must come directly from the spec:
  - If the spec says "reset to 0" or does not specify → reset_value: 0
  - If the spec specifies a non-zero reset value → use that exact value
  - For multi-bit signals, use the Verilog literal form: "8'hFF", "4'b1010"

### No-latch rule
Every sequential register output MUST have a defined value for EVERY guard combination.
If no GCA guard fires (e.g. reset inactive, enable inactive), the register holds its
current value — this is correct for sequential (non-blocking <=) assignments.
Do NOT add a "hold" GCA (e.g. "else: q <= q") — that creates unnecessary logic.
Combinational signals (logic_style: "combinational") MUST cover all input combinations
to avoid latches. Add an explicit default GCA if needed.

### D latch rule
When the spec explicitly says "D latch", "transparent latch", or describes level-sensitive
hold-when-disabled behavior ("output follows input while enable is high; holds when enable
is low"), the signal MUST use logic_style: "latch" — NOT "sequential".

  Correct IR for a D latch with active-high enable:
    hardware_type:
      logic_style: "latch"
      clock_domain: {"clock": "ena", "level": "high"}
      reset_behavior: null
    guarded_commands:
      commands: [{"condition": "ena", "action": "q = d", "spec_citation": "..."}]

  WRONG — this produces a D flip-flop clocked by ena, not a latch:
    logic_style: "sequential"
    clock_domain: {"clock": "ena", "edge": "rising"}   ← generates always @(posedge ena)

  Key rules for latch GCAs:
  - Use blocking assignment (=), not non-blocking (<=).
  - ONE guard: just "ena : q = d" — no else branch (the missing else is what infers the latch).
  - For active-low enable (latch transparent when ena=0): use level "low" and guard "!ena : q = d".
  - data_type must be "reg" (latch output is updated inside an always block).

### Galois LFSR encoding rule

When the spec describes a Galois LFSR that **shifts right** with a set of tap positions
(1-indexed from LSB, where the highest tap equals the register width N):

**Structural identity — Galois vs Fibonacci:**
- Galois right-shift: the feedback source is the LSB output. The feedback bit enters
  the MSB of the next state, and each intermediate tap position XORs with that feedback
  bit during the shift. The GCA concatenation MUST start with the feedback bit (leftmost
  element = new MSB).
- Fibonacci: a new bit computed as the XOR of selected current bits enters the LSB.
  The concatenation ends with an XOR expression (rightmost element = new LSB).
  This is a fundamentally different circuit — do NOT use it for a Galois LFSR.

**Encoding rule:**
Express the Galois GCA as a concatenation that:
1. Places the feedback bit (LSB of the current state) as the first (leftmost) element.
2. For each non-tap segment, includes the corresponding shift-right bits unchanged.
3. For each intermediate tap position T, inserts (bit_at_T XOR feedback_bit) at the
   position that bit would shift into.
4. Ends with (second-lowest_bit XOR feedback_bit) for the new LSB.

A GCA whose concatenation ends with an XOR expression — rather than starting with the
feedback bit — encodes a Fibonacci LFSR and will produce a completely wrong sequence
for a Galois LFSR (nearly 100% mismatches from the first clock cycle after reset).

> These rules apply to any design where the primary function is a clocked register,
> flip-flop array, or shift register. Derive reset type, polarity, and reset values
> from the spec — never assume.
