## Additional rules — Pure combinational logic designs

### Combinational signal rule
For any design where all outputs are determined solely by the current inputs
(no clock, no state, no memory), ALL output and internal signals MUST be modeled as:
  logic_style:    "combinational"
  clock_domain:   null
  reset_behavior: null
  data_type:      "wire"    ← for single-expression outputs (RTL will use assign)
                  "reg"     ← if the output needs multiple GCA branches (RTL will use
                              always @(*)); see spec_base.md: "Multiple GCA branches
                              (if/else cascade or case) → data_type: reg"
  actions: use blocking assignment ( = ), NEVER non-blocking ( <= )

  CRITICAL — using logic_style "sequential" for a combinational output inserts
  an unwanted register and delays the output by one clock cycle, causing all
  testbench checks to fail immediately.

### Truth table encoding rule
When the spec provides a truth table or explicit input-to-output mapping:

  **Rule A — One GCA term per output-1 row.**
  Each row where output=1 becomes one separate GCA command. Do NOT combine rows
  using `||` inside a single guard. Each guard must be a conjunction (&&) that
  explicitly mentions EVERY input variable.

  **Rule B — All input variables must appear in every guard.**
  A guard that omits a variable fires for 2^(omitted) combinations. If output is
  truly the same for all those combinations, this is fine — but verify before merging.

  **Rule C — Catch-all default last.**
  Add `"default : out = 0"` as the final command.

  Example — 3-input truth table, output=1 for rows (0,1,0) and (1,0,1):
    { "condition": "!x3 && x2 && !x1", "action": "out = 1" }
    { "condition": "x3 && !x2 && x1", "action": "out = 1" }
    { "condition": "true", "action": "out = 0" }

### Multiplexer / selector rule
For designs with a select input that chooses among N data inputs:
  - Each possible select value produces one GCA guard.
  - Cover all 2^W select values where W is the select width.
  - If the spec specifies a default output for unspecified select values, add a
    catch-all GCA; otherwise use the last valid case as the default.

  Example — 4-to-1 mux with sel[1:0]:
    { "condition": "sel == 2'b00", "action": "out = in0" }
    { "condition": "sel == 2'b01", "action": "out = in1" }
    { "condition": "sel == 2'b10", "action": "out = in2" }
    { "condition": "sel == 2'b11", "action": "out = in3" }

  For wide selectors (e.g. 256-to-1), use parametric notation:
    { "condition": "sel == i",  "action": "out = in[i]" }
  and note in the IR that RTL gen should expand this into a case statement.

### Priority encoder rule
For designs where inputs have priority order (first asserted wins):
  - Determine priority direction (which input is HIGHEST priority) from the spec
    description and worked examples BEFORE writing any GCA.
    Do NOT assume the highest-indexed bit always wins — many specs use LSB-first.
  - List guards from HIGHEST priority to LOWEST priority (as the spec defines it).
  - Each guard must explicitly exclude all higher-priority conditions.

  Priority direction vocabulary:
  • "highest bit wins" / "MSB-first" → in[N-1] guard listed first
  • "position of the first 1 bit" / "lowest set bit" / "first asserted from bit[0]"
    → in[0] guard listed first (bit[0] = highest priority, bit index = position)

  Example — LSB-first (bit[0] has highest priority, output = position of first 1 bit):
    { "condition": "in[0]",                               "action": "out = 2'b00" }
    { "condition": "!in[0] && in[1]",                     "action": "out = 2'b01" }
    { "condition": "!in[0] && !in[1] && in[2]",           "action": "out = 2'b10" }
    { "condition": "!in[0] && !in[1] && !in[2] && in[3]", "action": "out = 2'b11" }

  Example — MSB-first (in[3] has highest priority):
    { "condition": "in[3]",                                "action": "out = 2'b11" }
    { "condition": "!in[3] && in[2]",                      "action": "out = 2'b10" }
    { "condition": "!in[3] && !in[2] && in[1]",            "action": "out = 2'b01" }
    { "condition": "!in[3] && !in[2] && !in[1] && in[0]", "action": "out = 2'b00" }

  Use the spec's worked example to verify which direction is correct (see
  "Worked example verification rule" in spec_base.md).

### Karnaugh map inference rule
When the spec provides a K-map:

  **Rule A — Gray code column/row order.**
  K-map headers use Gray code: 00 01 **11 10** — the third header is "11" (value 3),
  the fourth is "10" (value 2). Read each cell's variable values directly from the
  header labels, not from the position index.

  **Rule B — One GCA term per output-1 cell.**
  Write one separate GCA command for every cell where output=1. Do NOT combine
  cells using `||` in a single guard. Each guard must be a conjunction (&&) that
  explicitly states ALL N input variables.

  Don't-care cells ('d' or 'x'): omit the corresponding variable from the guard
  to cover multiple cells — but only when ALL cells in that group are output=1.

  **Rule C — Catch-all default last.**
  Append `"default : out = 0"` as the final command.

  CITATION RULE:
    Quote only the sentence introducing the K-map verbatim. Do NOT quote cell values.

  For K-map problems whose output is a mux-input VECTOR (each bit feeds one
  data input of a multiplexer selected by the column variables):
    The vector index = BINARY VALUE of the column label (not its position):
      column "11" → bit [3],  column "10" → bit [2]
    WRONG left-to-right mapping for Gray-order columns 00, 01, 11, 10:
      visual column 3 → bit [2], visual column 4 → bit [3]
    CORRECT binary-label mapping:
      column 10 → bit [2], column 11 → bit [3]

> These rules apply to any design where all output signals are computed directly
> from input signals with no storage elements. Derive the logic from the spec's
> truth table, K-map, or boolean expression — do not introduce sequential elements.
