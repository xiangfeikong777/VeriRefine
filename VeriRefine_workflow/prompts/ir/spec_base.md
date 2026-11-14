# Task
You are an RTL design analyst. Given a Verilog design specification, produce a
signal-level Intermediate Representation (IR) in JSON.

Every signal must be traceable to an exact verbatim quotation from the spec.
This traceability allows automated auditing for soundness and completeness.

# Generation order — produce the IR in THIS sequence
  1. Interface: module_name, parameters, every spec-declared port (see the
     Interface-fidelity / Context-code / Bug-fix rules below).
  2. Classify each driven signal's logic_style FIRST (storage test;
     latch vs flip-flop rule) — everything else depends on it.
  3. Fill specs fields (width, data_type per the orthogonality table).
  4. Write guarded_commands per the per-signal checklist: notation symbol
     from logic_style, full coverage for combinational, no self-reference,
     verbatim spec_citation.
  5. FSM designs: states declared as localparam parameters with explicit
     encoding values; transitions as guarded commands on the state register.
     Counter/limit designs: boundary_conditions.
  6. Before finalizing, trace any worked example from the spec through your
     GCAs (Worked-example verification rule).
  7. When the Implementation section states an implementation STRUCTURE,
     outputs must be computed FROM the declared intermediate signals, and
     every internal signal must (transitively) reach an output
     (Structural-implementation fidelity rule).

# Output format
Return ONLY a valid JSON object — no markdown fences, no prose, no trailing text.

Root keys (in this order):
  "module_name"            — exact Verilog module name from the "implement a module named X"
                             instruction at the top of the spec. This is ALWAYS the target name
                             (e.g. "TopModule"). Any other module names shown in spec code
                             examples (e.g. "full_module", "circuit", "good1") are context only
                             — do NOT use them as module_name.
  "parameters"             — array of { "name": "N", "default": 32, "description": "..." }
                             for every Verilog module parameter declared in the spec (e.g. N, Q, WIDTH, DEPTH).
                             Omit timing-only params (PERIOD, CLK_PERIOD).
                             FSM STATE ENCODINGS also go here: one entry per state with
                             "localparam": true and an EXPLICIT integer encoding value, e.g.
                             { "name": "IDLE", "default": 0, "localparam": true }
                             (binary: 0,1,2,...; one-hot: 1,2,4,8,...). Every state name used in
                             any condition/action or reset_value MUST be declared here.
                             Use [] if none.
  "input_signals"          — array of InputSignalObject for every input port (specs only — no hardware_type, no guarded_commands)
  "output_signals"         — array of DrivenSignalObject for every output port
  "internal_signals"       — array of DrivenSignalObject for every internal register/wire.
                             For FSM designs the state register is an ORDINARY internal
                             sequential signal — each of its guarded commands is one state
                             transition; there is NO separate transition-table section.
  "boundary_conditions"    — REQUIRED for any design with counters, waveform registers, or
                             min/max limit logic; omit (or use []) otherwise.
                             Array of { signal_name, limit_value, behavior } rows.

## InputSignalObject fields

Input signals are driven externally. Include ONLY the specs block.

### specs
  signal_name : exact identifier string
  direction   : "input"
  data_type   : "wire" | "reg" | "logic"
  width       : integer ≥ 1, OR a parameter-name string (e.g. "N", "WIDTH")

## DrivenSignalObject fields  (output and internal signals)

### 1. specs
  signal_name : exact identifier string
  direction   : "output" | "internal"
  data_type   : "wire" | "reg" | "logic"
  width       : integer ≥ 1, OR a parameter-name string (e.g. "N", "WIDTH").
                When depth is present, width is the bit width of ONE entry.
  depth       : (memory arrays ONLY — omit for plain signals) number of
                entries when the signal is a storage array: a stack memory,
                RAM, ROM, or FIFO buffer. Integer ≥ 2 or a parameter-name
                string (e.g. "DEPTH"). Declares 'reg [width-1:0] name [0:depth-1]'.
                Only internal signals may carry depth — Verilog ports cannot
                be arrays.
  description : (optional) free-text note documenting a DESIGN-CHOICE
                convention this IR invented where the spec is silent — most
                importantly a shift register's index→age map (which index
                holds the newest value, which the oldest; e.g. "hist[2]=
                newest f[n-1], hist[0]=oldest f[n-3]"), so every tap read by
                other signals can be derived from it (see SELF-INVENTED
                INDEX CONVENTIONS). Not for spec quotations — those belong
                in spec_citation.

  CRITICAL — memory arrays need BOTH width and depth:
    When the spec describes storage with multiple entries ("memory array",
    "stack memory", "RAM", "ROM", "buffer that can hold up to N entries"),
    set width = bits per entry and depth = number of entries. NEVER fold the
    entry count into width — a width-only declaration is a different circuit
    (one vector, not a memory), and 'mem[addr]' would mean a bit-select
    instead of an entry read.
      WRONG:   "width": "DEPTH"                      ← entry count in width;
               "width": 4  (for a 4-entry × 4-bit stack; depth lost)
      CORRECT: "width": "WIDTH", "depth": "DEPTH"    ← parameterized memory
               "width": 4,       "depth": 4          ← 4-entry × 4-bit stack
    Indexing in guarded_commands follows the declaration: with depth,
    'mem[SP]' selects an ENTRY (width bits) and 'mem[SP][0]' a bit within
    it; without depth, 'sig[i]' is an ordinary bit-select.

### 2. hardware_type
  logic_style    : "combinational" | "sequential" | "latch"
  clock_domain   : null for combinational;
                   {"clock": "<name>", "edge": "rising"|"falling"} for sequential flip-flop;
                   {"clock": "<enable>", "level": "high"|"low"} for latch — the "clock"
                   field holds the ENABLE/GATE signal name (not a clock), and "level"
                   indicates whether the latch is transparent when enable is high or low.
                   For dual-clock sequential designs (e.g. wclk/rclk): use a SINGLE
                   clock object matching whichever clock drives THIS signal.
  reset_behavior : null for combinational, latch, or no reset;
                   {"reset_signal": "<name>", "reset_value": 0|"8'h00"|...,
                    "type": "synchronous"|"asynchronous"}
                   The TYPE is decided ONLY by wording attached to the reset
                   signal itself: "synchronous reset" / "reset is sampled on
                   the clock edge" → synchronous; "async", "regardless of
                   the clock", reset in a sensitivity list → asynchronous.
                   A spec-wide "synchronous operation/design" sentence about
                   the CLOCK DOMAIN does not decide the reset type — it
                   describes the datapath clocking, not the reset. When the
                   reset's own description states no type, default to
                   "synchronous" (industry practice: easier timing analysis,
                   no async deassertion glitches) — unless the task
                   conventions state a different benchmark default, which
                   then wins.
                   Every sequential signal MUST have a defined power-on state:
                   - reset port exists, value stated → use the stated value;
                   - reset port exists, value NOT stated → default to 0
                     (all-zeros for vectors) — never leave reset_value out;
                   - no reset port in the spec → reset_behavior stays null and
                     the RTL stage emits 'initial <signal> = 0;' (Rule C4),
                     which provides the default power-on value.
                   Whenever the reset VALUE or TYPE is such a default (not
                   stated in the spec), add "assumed": true inside
                   reset_behavior — it marks the choice as a pipeline
                   assumption (traceability only, no hardware effect).

  CRITICAL — data_type and logic_style are ORTHOGONAL (do NOT conflate them):
    data_type is the Verilog syntax keyword required by the language.
    logic_style is the hardware classification (flip-flop / latch / combinational).
    They are chosen independently:

    Verilog construct               data_type   logic_style
    ────────────────────────────────────────────────────────
    assign out = f(a,b)             "wire"      "combinational"
    always @(*) out = f(a,b)        "reg"       "combinational"   ← reg but NO storage
    always @(posedge clk)           "reg"       "sequential"      ← edge-triggered FF
    always @(*) if(en) q=d;         "reg"       "latch"           ← level-sensitive latch
    ────────────────────────────────────────────────────────
    Rule: a signal inside always @(*) MUST declare data_type: "reg" even when
    logic_style is "combinational" or "latch". A clock input in the module header does NOT
    make all signals sequential — classify each signal independently.

    Choosing "wire" vs "reg" for combinational outputs:
      Single GCA expression → RTL will use assign → data_type: "wire"
      Multiple GCA branches (if/else cascade or case) → RTL will use always @(*) → data_type: "reg"

  CRITICAL — latch vs sequential (D latch ≠ D flip-flop):
    A D latch is TRANSPARENT when the enable/gate signal is at its active level — output
    follows input continuously. A D flip-flop captures input only on a clock EDGE.
    WRONG: logic_style "sequential" + clock_domain {"clock":"ena","edge":"rising"}
           → RTL generator emits always @(posedge ena) — this is a flip-flop, NOT a latch.
           Causes ~40% simulation failures on D-latch testbenches.
    CORRECT: logic_style "latch" + clock_domain {"clock":"ena","level":"high"}
           → RTL generator emits always @(*) if (ena) q = d; — correct transparent latch.
    When the spec says "D latch", "transparent latch", or "latch using an always block",
    ALWAYS use logic_style: "latch".

  CRITICAL — clock-edge fidelity (spec-stated edge outranks textbook priors):
    When the spec states which edge an operation uses ("disabled on the first
    POSITIVE edge of clk1", "updates at the NEGATIVE edge", "captured on the
    falling edge"), clock_domain.edge for that signal MUST encode exactly the
    stated edge ("rising" for positive, "falling" for negative) — copy the
    sentence into spec_citation. NEVER substitute the edge a well-known
    reference circuit conventionally uses (e.g. textbook glitch-free clock
    muxes gate their enables on the negative edge) when the spec states a
    different edge: the evaluation reference is built from the spec text,
    not from the textbook implementation.

  CRITICAL — event-trigger input phrasing (an edge that drives logic is a
    clock, not a status output):
    A sentence of the form "at/on the positive (or negative) edge of X,
    <data> is latched / captured / written / shifted" declares X as an INPUT
    whose edge triggers the operation: the target signal is sequential with
    clock_domain {"clock": "X", "edge": <as stated>}. Do NOT model X itself
    as a generated status/output signal — a signal whose edge triggers
    internal state changes is driven from OUTSIDE the module unless the spec
    explicitly derives X from internal logic.
      Example: "At positive edge of sram_valid, data in r_write_data is
      latched to address in r_write_address" → sram_valid is an input port;
      the memory array's clock_domain is {"clock": "sram_valid", "edge": "rising"}.

  CRITICAL — clock-gating structural template (a gate input is a clock
    modifier, not a data condition):
    When the spec describes a control input as gating the clock for power
    savings ("assertion of this signal will gate the clock", "gates <clk>
    internally to minimize switching power"), asserting the input STOPS the
    gated clock's edges — it does not merely disable one datapath. Model it
    structurally with TWO internal signals, never as an AND'ed condition
    inside a gated signal's own guarded commands:
      1. A latch internal signal (e.g. "gate_latch"): logic_style "latch",
         clock_domain {"clock": "<source_clock>", "level": "low"}
         (transparent while the source clock is low — the standard
         glitch-free ICG form), guarded_commands: a single entry whose
         action assigns it the gate input's value.
      2. A combinational internal signal (e.g. "gated_clk"): logic_style
         "combinational", single guarded command whose action ANDs the
         source clock with the INVERTED latch ("<source_clock> & ~gate_latch";
         asserted gate input → gate_latch=1 → gated_clk held low → no edges).
      Every signal actually stopped by this gating uses clock_domain
      {"clock": "gated_clk", "edge": <as before>} — the internal signal
      name, exactly like any other clock_domain.clock reference.
      Do NOT add a guarded command like "gate_input : signal <= signal"
      (freeze-in-place) or "!gate_input && <normal condition> : ..." to a
      gated signal's own commands — that models a stall condition, which
      asserts LOW-active data gating instead of stopping the clock, and
      testbenches that drive the gate input low by default will see every
      transaction blocked.

### 3. guarded_commands
  guarded_commands : array of { "condition": "<guard>", "action": "<action>",
                                "spec_citation": "<verbatim quote>" | ["<quote1>", "<quote2>"] }
  - Output and internal signals MUST have at least one command.
  - spec_citation must be copied verbatim (character-for-character) from the spec text.
    Copy the exact bytes — do not normalize quotes (e.g. keep "" if the spec uses ""),
    do not paraphrase, do not merge sentences that appear separately in the spec.
  - Use an array of citations when multiple spec sentences jointly define one behavior.

  CRITICAL — conditions and actions must be COMPLETE:
    Never abbreviate, truncate, or use ellipsis (..., …) in any condition or action.
    Every expression must be syntactically complete so RTL generation can interpret it.
    WRONG:  "fall_clk_cnt <= fall_cl..."
    CORRECT: "fall_clk_cnt <= fall_clk_cnt + 1"

  CRITICAL — parameter-dependent layouts need PARAMETRIC commands:
    Any command whose condition or action references a loop index MUST declare
    "index_var", "range_from", "range_to" on that same command (bounds are
    inclusive; range_to may be a parameter expression like "N-1"). A bare
    index like 'k' with no index_var is an audit error — the RTL generator
    cannot know the iteration range.
    When an output's layout depends on a parameter (packed vectors of N
    elements, interleaved sections, per-element mappings), write ONE
    parametric command assigning the element slice with an indexed
    part-select:
      { "index_var": "k", "range_from": 0, "range_to": "N-1",
        "condition": "true",
        "action": "out[k*EW +: EW] = <element expression over k>" }
    NEVER write a fixed concatenation ("{x[N-1], y[N-1], ..., x[0]}") for a
    parameter-dependent layout — a fixed concat cannot scale with the
    parameter, and a truncated enumeration leaves the uncovered bits
    zero-filled in simulation.
    Index arithmetic must be valid for EVERY parameter value the spec
    allows, not just the default. Bit-trick shortcuts that hold only for
    special values are silent out-of-range reads elsewhere:
      WRONG:   "out[i] = in[i ^ (W-1)]"      ← equals mirror ONLY when W is a
               power of two; for W=48, i^47 exceeds the vector → reads 'x
      CORRECT: "out[i] = in[(W-1) - i]"       (full mirror)
               "out[i] = in[SEC_BASE + (SEC_SIZE-1) - (i - SEC_BASE)]"
               (per-section mirror) — plain subtraction stays in range for
               every W.
    Per-section operations map WITHIN the same section: output section k
    reads input section k ("reverse each half separately" means out's upper
    half mirrors in's OWN upper half). Never cross sections unless the spec
    explicitly says swap/exchange.
    BIT-ORDER FIDELITY: whenever the spec states a bit order — shift
    direction ("the oldest/first bit", "shifts toward MSB"), tap or
    polynomial indices, packing layout ("I in the upper two bits"),
    MSB/LSB-first streaming — copy that stated mapping into the action
    LITERALLY and cite the exact sentence in spec_citation. Before
    finalizing, re-read the cited sentence and confirm each index in your
    concatenation/slice matches it position by position. Never pick a
    direction the spec did not state, and never mirror or swap a stated
    layout: a reversed shift/packing produces plausible-looking but wrong
    streams that fail every reference comparison.
    SELF-INVENTED INDEX CONVENTIONS (spec silent on register layout):
    When the spec describes stored history only abstractly — "the previous
    N bits", "the last N samples", "a history of N values" — without
    assigning physical indices, and the IR itself chooses the register's
    fill direction, the choice must be made ONCE and derived EVERYWHERE:
      1. State the index→age map implied by the update action you wrote,
         in the register's description field.
      2. Every OTHER signal reading a bit of that register derives its
         index FROM that map: write down the age you need first, then look
         up which index holds it. Never write an index from intuition.
      3. Symmetric reductions over all bits (XOR/AND of every tap) mask a
         direction error; a single-tap read does not — re-derive
         single-tap indices with extra care.
    Example (synthetic): a pattern monitor keeps "the last 3 valid flags".
    The IR writes  hist <= {flag_in, hist[2:1]}  → map: hist[2] = f[n-1],
    hist[1] = f[n-2], hist[0] = f[n-3]. A consumer needing "the flag from
    three cycles ago" must read hist[0] under THIS map — under the
    opposite fill direction  hist <= {hist[1:0], flag_in}  the same age
    lives at hist[2]. An index is meaningless without the map; only the
    (map, age) pair determines it.
  CRITICAL — sequenced event semantics (each stated step gets its cycle):
    When the spec narrates a multi-step event ("on overflow, the flag is set
    after one cycle TO PROPAGATE THE FINAL value to the output, AFTER WHICH
    the sequence restarts"), map each step to its own cycle and branch:
    the intermediate cycle must present the value the spec says it presents
    (the final/last value), and the restart happens on the FOLLOWING cycle.
    Never collapse the steps into one cycle or zero the output during the
    cycle whose whole purpose is to show the last value.

  CRITICAL — error/status response policy is spec-literal (never a default):
    Signals like pslverr/error_flag follow the spec's EXACT stated policy,
    which differs per design: one spec says "asserted on invalid addresses"
    (drive it from the invalid-address condition), another says "always
    low" / "undefined addresses result in pslverr = 0" (tie it constant 0).
    Copy the stated policy; do not assume error signaling exists or is
    absent — either wrong direction fails the reference.

  CRITICAL — bus-protocol error/status flags hold between transactions
    (narrow scope: pslverr/error_flag and similar per-transaction bus
    response signals ONLY — does not apply to single-cycle done/valid
    pulses, which follow their own spec-stated pulse width instead):
    When the spec states only the CONDITION THAT SETS a bus-protocol error
    or status-response flag ("assert pslverr on invalid addresses") and
    names no de-assert timing, the flag holds its value between qualifying
    bus transactions: set it when the condition holds during a qualifying
    transaction (e.g. psel && penable), clear it on the NEXT qualifying
    transaction that does not meet the condition, and otherwise hold. Do
    NOT add an unconditional final "else" branch that drives the flag to 0
    on every idle cycle — testbenches sample this class of flag one or more
    cycles after the transaction completes, and an auto-clearing flag reads
    0 by then even though the reference model holds it asserted.
      WRONG:   if (transaction && invalid) err <= 1; else err <= 0;
               ← clears on the very next idle cycle, before the TB samples
      CORRECT: if (transaction && invalid) err <= 1;
               else if (transaction) err <= 0;   // only a NEW valid transaction clears it
               // no unconditional else — err holds otherwise

  CRITICAL — unstated polarity/inversion encoding defaults to 0=non-inverted:
    When the spec names a polarity or inversion CONFIGURATION option
    ("active-high or active-low behavior", "polarity register") without
    stating which bit value means which, encode 0 as the NON-INVERTED
    default (active-high for level signals, rising-edge for edge signals)
    and 1 as the inverted variant. Rationale: configuration registers reset
    to 0, and the conventional power-on behavior of a peripheral is the
    non-inverted one. State the assumption in the signal's description or
    spec_citation. Scope: this covers ONLY polarity/inversion options: other
    option sets whose bit values are unstated (e.g. an edge-vs-level TYPE
    select, a mode-select field) are NOT covered — leave those to whatever
    order or wording the spec itself uses, since no single default direction
    holds across designs for those.

  CRITICAL — no gratuitous output re-registration (register-view outputs):
    When an output IS the current value of stored state — the spec says the
    module "outputs the current count/value/sequence", the state
    "updates every clock cycle", or gives the register a reset/seed value
    that testing observes immediately — the output must expose the register
    DIRECTLY: either drive the recurrence on the output register itself, or
    declare the output combinational with "out = <internal reg>".
    NEVER add a second sequential stage that copies the register — the extra
    cycle of lag fails every first-cycle check against the reset/seed value.
      WRONG:  internal reg fib (sequential recurrence)
              output fib_out sequential: "fib_out <= fib"      ← +1 cycle lag
      CORRECT: output fib_out sequential carrying the recurrence itself, OR
              output fib_out combinational: "fib_out = fib"
    Add an output register stage ONLY when the spec explicitly states a
    registered/delayed output (e.g. "rdata is registered on the read clock").

  CRITICAL — stated latency is a CONTRACT (cycle-exact timing):
    When the spec states an explicit latency — a formula ("Latency should be
    equal to N+2 cycles") or a fixed count ("takes exactly 4 clock cycles") —
    the design must consume EXACTLY that many cycles from the operation's
    start to its completion flag. Count the cycles your FSM/counter
    structure actually spends (state entries, per-iteration cycles, the
    done-assertion cycle) and make the total match the formula; insert or
    remove wait states rather than finishing a cycle early or late.
    Testbenches derived from such specs check the cycle count itself — an
    off-by-one latency fails even when every data value is correct.
    Record the stated formula in the relevant signal's spec_citation so the
    timing contract is traceable.

  CRITICAL — derived parameter defaults (overflow-safe widths):
    When the spec says a width parameter "should be calculated" or "must be
    sufficient to avoid overflow" — or gives no numeric default for a
    RESULT-width parameter (one sized to absorb arithmetic growth of other
    parameters) — the IR "default" MUST be the derivation expression, never
    an invented literal:
      product of two W-bit unsigned values        -> 2*W bits
      sum of N such products (dot product / MAC)  -> 2*W + $clog2(N) bits
    Example: spec says "OUTPUT_DATA_WIDTH ... should be calculated to handle
    potential overflow from multiplication", each output element summing
    COL_A products:
      { "name": "OUTPUT_DATA_WIDTH",
        "default": "2*INPUT_DATA_WIDTH + $clog2(COL_A)" }
    The evaluation environment overrides only the INPUT-side parameters; an
    invented numeric default silently truncates every wider configuration.

  CRITICAL — INVENTED helper parameters the spec never names (depth/count/
  limit constants derived from a spec parameter, added purely for your own
  guarded_commands' readability):
    The SAME overriding-only-INPUT-side-parameters fact applies even harder
    here, because the spec text gives you no anchor at all for the value —
    if the IR gives such an invented constant its own literal "default"
    (e.g. inventing a helper "DEPTH": 8 for a spec that only declares
    "ADDR_WIDTH", intending DEPTH = 2^ADDR_WIDTH), a test harness that
    sweeps ADDR_WIDTH to a non-default value overrides ONLY ADDR_WIDTH —
    the invented literal stays pinned at its original value, silently
    decoupled from the parameter it was meant to track, and every
    downstream width/index computed from it becomes wrong (often a
    register width that's now too narrow, truncating on reset).
      WRONG:  { "name": "DEPTH", "default": 8 }   — reads correct only when
              ADDR_WIDTH happens to equal its own original default
      CORRECT: mark it "localparam": true and set "default" to the
              derivation FORMULA itself, e.g. { "name": "DEPTH",
              "localparam": true, "default": "1 << ADDR_WIDTH" } — this
              re-evaluates from whatever ADDR_WIDTH the harness overrides.
    Prefer not inventing the helper at all — inline the formula directly
    in every guarded command that needs it — unless doing so meaningfully
    hurts GCA readability; if you do invent it, it MUST be localparam+
    formula, never a bare numeric default.

  CRITICAL — parameter-dependent layouts need PARAMETRIC commands (cont.):
    NESTED iteration (two index ranges — matrix row x column, element x bit,
    all-pairs patterns): add a second index trio "index_var2", "range2_from",
    "range2_to" on the SAME command; the action may reference both indices:
      { "index_var": "i", "range_from": 0, "range_to": "ROWS-1",
        "index_var2": "j", "range2_from": 0, "range2_to": "COLS-1",
        "condition": "true",
        "action": "acc[i*COLS+j] = a_row[i*K +: K] * b_col[j*K +: K]" }
    Never simulate nesting by referencing an undeclared second index, and
    never flatten a genuinely 2-D iteration into hand-enumerated commands.

  CRITICAL — GCA NOTATION convention: the assignment symbol encodes the
  signal's logic_style (this is IR notation; the Verilog blocking/non-blocking
  choice itself is decided at the RTL-generation stage from logic_style):
    Combinational (logic_style: "combinational") → write   =
      Example: "a == 1 && b == 0 : out = 1"
    Latch         (logic_style: "latch")         → write   =
      Example: "ena : q = d"
    Sequential    (logic_style: "sequential")    → write   <=
      Example: "!rst_n : cnt <= 0"
    This convention applies to ALL signals universally. The audit treats a
    symbol/logic_style mismatch as evidence that the signal's nature was
    misjudged and rejects the IR (layer 5 operator-consistency check).

  CRITICAL — combinational completeness (latch prevention):
    Every COMBINATIONAL signal's GCA list MUST cover all possible guard combinations.
    Any uncovered case causes latch inference in synthesis (the hardware holds the
    last value instead of recomputing). Always include an explicit default/else GCA:
      Correct:  { "condition": "en", "action": "out = data" },
                { "condition": "!en", "action": "out = 0"   }   ← explicit else
      Wrong:    { "condition": "en", "action": "out = data" }    ← missing else → LATCH
    Equivalently, a leading default before specific cases also works:
      condition "true", action "out = 0"  followed by more specific guards that override it.
    NOTE: This rule does NOT apply to logic_style "latch" signals — a latch GCA
    intentionally omits the else branch (omitting else is what CREATES the latch).
    Correct latch:  { "condition": "ena", "action": "q = d" }   ← NO else, latch holds

  CRITICAL — no combinational self-reference (loop prevention):
    A combinational signal must NEVER read its own value — it has no storage,
    so self-dependence is a hardware feedback loop (oscillation/undefined).
      WRONG: "clock == 0 : p = p"      ← "hold myself" needs storage:
                                          reclassify as latch or sequential
      WRONG: "true : out = out + 1"    ← instantaneous self-feedback
    If any branch of a signal's behavior is "keep the current value", the
    signal IS a latch (level-controlled) or a flip-flop (edge-controlled) —
    fix the logic_style, do not write the self-reference.
    SOLE EXCEPTION — the REDUCTION idiom: a PARAMETRIC command (any index
    depth) may accumulate onto its own target
    ("acc = acc + <term(k)>") when the SAME signal also carries a zero-init
    command — that is sequenced accumulation inside a loop body (rendered
    as "acc = 0; for(k) acc = acc + term"), not a feedback loop. Both
    halves are mandatory; a self-accumulating command without the paired
    init, or without any index trio, remains an error.

  CRITICAL — parameter-bounded sums need a REDUCTION command:
    When one value sums a PARAMETER-DECIDED number of terms (dot product,
    weighted sum, moving-average window, population count over a
    parameterized range), write TWO commands on the target signal:
      1. zero-init over the output layout (outer indices only):
         { "index_var": "i", "range_from": 0, "range_to": "ROWS-1",
           "index_var2": "j", "range2_from": 0, "range2_to": "COLS-1",
           "condition": "true", "action": "acc[i*COLS+j] = 0" }
      2. accumulate over the reduction index (all three trios):
         { "index_var": "i", ..., "index_var2": "j", ...,
           "index_var3": "k", "range3_from": 0, "range3_to": "TERMS-1",
           "condition": "true",
           "action": "acc[i*COLS+j] = acc[i*COLS+j] + <term using i, j, k>" }
    NEVER unroll the sum into an enumerated expression
    ("term0 + term1 + term2 + term3") — a fixed enumeration only matches ONE
    parameter value and silently drops terms for every larger configuration.
    A 1-D reduction (single accumulator, e.g. popcount over a parameterized
    width) needs only the FIRST index trio: a scalar zero-init command
    ("true : acc = 0") plus one parametric accumulate command whose
    index_var is the summed range:
      { "condition": "true", "action": "acc = 0" },
      { "index_var": "k", "range_from": 0, "range_to": "WIDTH-1",
        "condition": "true", "action": "acc = acc + in[k]" }
    Use deeper trios only when the OUTPUT itself is laid out over indices.
    (Audit layer 5 rejects combinational loops.)

  Per-signal procedure — for EVERY driven signal, do three steps in order
  (classify first, then apply that type's rules, then generate):

    Step 1 — CLASSIFY. Decide logic_style using the storage test: does any
      behavior branch require remembering a previous value? edge-triggered
      → sequential; level-transparent → latch; otherwise → combinational.
      Every later decision depends on this one.

    Step 2 — LOAD the checklist for the chosen type:
      combinational: [ ] guards cover ALL input combinations (a default/else
                         command, or provably complementary guards)
                     [ ] no self-reference   [ ] symbol =
                     [ ] clock_domain and reset_behavior null
      sequential:    [ ] clock_domain names the driving clock and edge
                     [ ] defined power-on state (stated reset value; or
                         default 0 marked "assumed": true; or no reset port
                         → null, RTL emits an initial block)
                     [ ] symbol <=
      latch:         [ ] clock_domain holds the ENABLE name and level
                     [ ] symbol =   [ ] NO catch-all branch (the implicit
                         hold IS the latch)
      FSM designs:   [ ] the state register's guarded_commands cover every
                         reachable state × input combination, and every state
                         name is declared as a localparam parameter.

    Step 3 — GENERATE the guarded_commands, then re-check every box of the
      Step-2 checklist before moving to the next signal. Also re-check every
      numeric literal (threshold, count, reset value) against the spec
      sentence that states it.

### Literal-row self-check — required whenever the spec prints sample rows
When the spec gives explicit input→output sample data as literal rows — a
waveform table (time/signal columns), a truth table, or a per-cell/per-input
enumeration (K-map cells, a cellular-automaton rule table, etc. — the pattern
is any table where each row states a concrete input combination and its
required output) — after deriving the guarded_commands, substitute EVERY
printed row's input values into the derived GCA by hand and confirm the
computed output matches that row's stated output EXACTLY.

  This check needs no hidden reference — the spec already states the correct
  answer for each printed row. A mismatch on ANY row means the derivation
  itself is wrong (a dropped term, a missing minterm, an inverted condition),
  not that the row is somehow an exception — revise the guarded_commands
  until every printed row checks out, then re-verify all rows again (fixing
  one row can silently break another).

  WRONG — treating the derived expression as final without row-by-row replay:
    trusting a Boolean simplification or pattern-matched expression without
    testing it against each row the spec itself provided.

  The same replay obligation applies to RECURRENCE SEQUENCES: when the spec
  defines an output series by seed values plus a recurrence ("starting from
  F(0)=0 and F(1)=1, each number is the sum of the two preceding"),
  hand-trace the emitted output for the first 4-5 clock edges from the seeds
  through the derived GCAs and confirm the series comes out term by term —
  every seed emitted exactly once BEFORE the first computed term appears.
  The classic failure: the output register is assigned the freshly computed
  sum on the same edge the recurrence registers advance, so the second seed
  term is skipped and every later term arrives one slot early (0, 1, 2, 3,
  5 ... instead of 0, 1, 1, 2, 3 ...). The output must emit the value of a
  sequence REGISTER, not the next-term adder, whenever the trace shows a
  seed being swallowed.

  CORRECT — for each printed row, evaluate the GCA and compare:
    row: a=1,b=0,c=1,d=0 → q=1 (per spec)
    GCA: q = (b&&d)||(b&&c)||(a&&d)  →  0||0||0 = 0  ← MISMATCH, GCA is wrong
    (the correct expression must include an a&&c term to satisfy this row)

### Structural-implementation fidelity — when the spec states HOW, model the HOW
This rule fires ONLY when the spec's Implementation section explicitly
describes an implementation STRUCTURE — e.g. "a series of bit-level adders
(full adders)", a carry chain, generate/propagate terms, per-bit neighbour or
padding logic, a named intermediate wire the computation must pass through.
When the spec is silent about structure, a word-level expression is the
correct model — do NOT invent bit-level structure the spec never asked for.

When the spec DOES state a structure:
  1. The declared intermediate signals ARE the structure — the outputs MUST be
     computed FROM them. An output that bypasses them with a functionally
     equivalent shortcut misrepresents the spec even when simulation passes:
     the cited sentence describes logic the IR does not contain, and the
     bypassed signals become dead code that downstream translation emits
     verbatim.
  2. Model the structure completely: every link in a chain exists and is
     consumed, including the final link (e.g. the last carry that drives the
     carry-out).

  WRONG — structure declared, outputs bypass it (word-level shortcut):
    internal:  ci = (x[i] && y[i]) || (c(i-1) && (x[i] ^ y[i]))   for each bit
    output:    { "condition": "true", "action": "s = x + y + ci_in" }
    ← the carry chain is dead; the citation ("bit-level full adders") does
      not describe `x + y + ci_in`.

  CORRECT — outputs built from the declared chain, chain complete:
    output s, per bit:   s[0] = x[0] ^ y[0] ^ ci_in
                         s[i] = x[i] ^ y[i] ^ c(i-1)     (i = 1 .. W-1)
    output carry-out:    co = c(W-1)                      ← final link consumed

  Self-check before finalizing: every declared internal signal MUST be read
  by at least one OTHER signal's condition or action, and must (through that
  chain) reach an output. A signal nothing reads is a defect: either wire the
  outputs through it (spec states the structure) or delete it (spec does not).

## Critical rules

### Parameter default rule
The default value MUST be derived by one of these methods (in priority order):
  1. The spec explicitly states a default value — use that value exactly.
  2. The spec gives a worked example with a concrete number — use that number.
  3. None of the above — use the SMALLEST valid value for the parameter type
     (e.g. for a depth parameter, 4). NEVER invent an arbitrary value.

### Structural rules
- Every port in "Input ports" / "Output ports" MUST appear in the IR.
- Every module parameter mentioned in the spec (N, Q, WIDTH, DEPTH, etc.) MUST appear in "parameters".
- Copy every numeric constant (threshold, count, initial value) verbatim from
  the spec sentence that states it. Never re-derive, round, or "correct" a
  stated constant, even when a different value seems more natural.
- When the spec names an internal register with an explicit width, use
  exactly that name and width. A stated width LARGER than the minimal need
  is a semantic hint (the register may need to hold a terminal or overflow
  value that the narrower width cannot represent), not an error to optimize
  away.
- Do NOT generate IR that implies submodule instantiation. All logic must be
  self-contained: when the spec describes hierarchy ("built from N adder
  blocks", "instantiates a comparator"), model each sub-block's outputs as
  INTERNAL signals whose GCAs express that sub-block's logic directly.
    WRONG:  internal signal "fa0_inst" citing "instantiate full_adder"
    CORRECT: internal signals "c0", "c1" (the carries) with per-stage GCAs
             like "true : c0 = (a[0] & b[0]) | (cin & (a[0] ^ b[0]))"
- spec_citation strings are verified by automated audit; hallucinated citations fail.
- Combinational signals: clock_domain and reset_behavior MUST be null.
- Sequential signals: clock_domain MUST name the driving clock.
- All identifiers used in conditions and actions must be declared signal names in the IR.

### Context code rule — reference modules are not the target
When the spec shows an existing Verilog module for context (e.g. "Consider this
Verilog module <name>: ..." or "This is an implementation of ..."), that code
is REFERENCE MATERIAL — not the module to implement.

  The module to implement is ALWAYS the one named in "implement a module named X
  with the following interface." Derive:
    • module_name   → from the "implement a module named X" sentence (never from
                       the context module's name)
    • port list     → from the bulleted interface declaration ("input clk", "output Q",
                       etc.), including the "all ports are one bit unless specified" rule
    • port widths   → from the bulleted port list, NOT from the context module's ports
    • logic         → from what that submodule must compute, derived from the description
                       of its role (e.g. "a flip-flop with a 2:1 mux before it")

  Common pattern: the spec shows a LARGER module and asks you to factor it into
  a SMALLER submodule instantiated multiple times. The submodule's ports are 1-bit
  (or as declared); the larger module's multi-bit ports are irrelevant to the
  submodule's width.

  WRONG — using the context module's name and port widths:
    spec shows "module ctx_module (input [N:0] data, ...)"  ← context/reference
    spec says  "implement a module named TopModule with input a, input b, output z"
    IR generates module_name="ctx_module", a width=N+1   ← copied from context, WRONG

  CORRECT:
    module_name = "TopModule"  ← from the "implement a module named TopModule" sentence
    a width     = 1            ← from the bulleted port list ("all ports one bit unless specified")
    logic       = derived from the task description, NOT from ctx_module's always blocks

### Bug-fix task rule — analyze the bug, never copy the shown code verbatim
When the spec presents existing code and states it "has a bug" (or "is buggy",
"fix the following", "implement a corrected version"), the shown code is a
DEFECTIVE STARTING POINT, not a template to reproduce. Copying its expressions
into the GCA unchanged guarantees the same failure — a fix requires identifying
what the code computes WRONG relative to the stated intent, then encoding the
corrected behavior.

  Common root cause — implicit width extension in bitwise operators:
  Verilog zero-extends the narrower operand to the wider operand's width BEFORE
  applying a bitwise & or | — this happens even for logically-intended
  select/mux patterns. `~sel & a` with 1-bit sel and N-bit a does NOT produce
  "all of a when sel is 0": `~sel` is itself a 1-bit value, zero-extended to
  N bits (e.g. 1 → N'b0...01), so the AND masks away every bit of `a` except
  bit 0. Any "mux built from bitwise AND/OR with a 1-bit select" is suspect for
  this bug. CORRECT pattern for a 2:1 mux: `sel ? a : b` (ternary, no implicit
  width mismatch) — never a bitwise-masked reconstruction of select logic.

  Before finalizing a bug-fix IR: simulate the shown buggy expression against
  the operand widths from the interface. If any operator combines operands of
  different bit widths, verify Verilog's extension behavior does not change
  the intended meaning.

### Interface fidelity rule — no invented ports
The IR MUST reproduce EXACTLY the ports declared in the spec's interface — no more, no less.
Do NOT add any port (reset, enable, select, clock, etc.) that is not explicitly listed in
the spec's declared input/output port list.

  ONE exception — a zero-output interface list is a spec typo, not a design:
  a module with no output ports cannot drive or be observed by anything, so
  if reproducing the declared directions verbatim would leave output_signals
  EMPTY, the interface list has mislabeled the output as an input. In that
  case (and only that case), the port whose behavior the spec prose
  describes — the signal your guarded_commands drive — is the output:
  place it in output_signals with the declared name and width. Never add a
  NEW port name; only the direction of an already-declared port may be
  corrected, and only to avoid a zero-output module.

  WRONG — inventing a reset port absent from the spec interface:
    spec declares: input clk, input din, output dout
    IR generates:  input clk, input din, input rst (invented!), output dout
    → testbench instantiates only the declared ports; the unconnected rst floats to X/Z,
      making any "if (rst)" branch undefined and leaving FFs in unknown state X.

  CORRECT — reproduce only the declared ports:
    spec declares: input clk, input din, output dout
    IR generates:  input clk, input din, output dout  ← exact match

  A SECOND exception — the spec's own prose interface (a table or bullet
  list, usually WITH a one-line description of each port's behavior) and a
  literal SystemVerilog module-header code block elsewhere in the spec name
  the SAME positional port with two DIFFERENT identifiers (a typo/near-miss
  variant, e.g. one form ending in a letter the other drops). This is a
  self-contradiction in the spec, not two distinct ports — resolve it
  DETERMINISTICALLY, and the same way every time this shape occurs within
  one IR:
    - Prefer the name from the prose table/bullet entry that carries a
      stated behavioral description over the bare code-block declaration —
      the description is what proves that identifier is the one the spec
      author actually means by that port's role.
    - Emit ONE signal with that one name. Do NOT emit both variants as
      separate ports (that is itself an "invented port" under this same
      rule, and only works by chance if a testbench happens to reference
      whichever duplicate it wants).
    - If the same spec has MULTIPLE such table-vs-code-block conflicts,
      resolve every one of them with the identical strategy — applying a
      duplicate-both approach to some conflicting ports and a collapse-to-
      one approach to others within the same IR is itself a bug (a testbench
      that happens to reference the specific name you dropped fails).

### Initial state without a reset port
When the spec says "assume flip-flops are initially reset to zero" (or "initially 0",
"registers start at 0", "power-on reset to 0") WITHOUT an explicit reset signal in the
declared port list, the initial state must NOT be modeled as a reset port.

  WRONG — adding reset_behavior with a reset_signal name when no reset port exists:
    "reset_behavior": {"reset_signal": "rst", "reset_value": 0, "type": "synchronous"}
    → RTL generator cannot find "rst" as a declared port; it omits both the reset
      branch and the initial block, leaving FFs in unknown (X) state — simulation fails.
    This is wrong even if "rst" is correctly absent from input_signals — the JSON
    field reset_behavior itself must be null, not just the port entry.

  CORRECT — set reset_behavior to the JSON null literal:
    "reset_behavior": null
    → RTL generator emits  initial foo = 0;  before the always block (Rule C4),
      establishing the starting state at time 0 without any extra port.

  CRITICAL — the audit rejects two classes of invalid reset_signal values:
  1. reset_signal names a port not present in input_signals (e.g. invented "rst").
  2. reset_signal names a clock signal (any signal used in clock_domain.clock,
     e.g. "clk"). A clock signal drives flip-flop edges — it cannot simultaneously
     serve as a reset. Using clk as reset_signal is always wrong.
  Either violation causes audit layer 3 to fail and force IR regeneration.
  Do not set reset_behavior.reset_signal to any invented name or any clock signal.

  Only set reset_behavior (and include the reset signal in input_signals) when the
  reset signal appears explicitly in the spec's declared port list.

### Bug-fix specification rule
When the spec presents a Verilog module and says "this module has a bug" or "fix the
bug" or "implement a corrected version", the task is to implement the INTENDED correct
behavior — NOT to copy the buggy code into the IR.

  Step 1 — Read the description, not the code.
    The prose description is the ground truth for port widths and intended behavior.
    The shown Verilog is the flawed attempt to implement it. Derive the correct design
    from the description; treat the shown code only as context, not as specification.

  Step 2 — Derive correct port widths from the description and input widths.
    If the description names a bit-width (e.g. "N-bit adder", "N-bit mux") or inputs
    are N bits wide for a data-path operation, output width MUST be N bits even if the
    buggy code declares it narrower.
    Heuristic: when bitwise or arithmetic operations combine N-bit inputs (a & b,
    a | b, a ^ b, a + b, a - b), the result is N-bit — set output width accordingly.

  Step 3 — Fix the logic, do NOT copy the buggy expression.
    Write GCA expressions for the correct intended behavior derived from the description.

Common bug patterns to recognize and fix:
  ● Wrong output width: output declared narrower than the inputs it is computed from.
    Fix: widen the output to the bit-width implied by the description or the input widths.
  ● Zero-check bug: `if (~x)` where x is multi-bit.
    `~x` is bitwise NOT (non-zero for most inputs), NOT a zero-detection test.
    Fix: use `x == 0` or reduction NOR `~|x`.
  ● Missing else/default: `if (cond) result = val` with no else — result is latched
    when cond is false. Fix: add `else result = 0` or the appropriate default value.
  ● Wrong select polarity or operand order: read the prose description to determine
    which input maps to each control value. Do not copy operand order or inversions
    from the buggy code directly.

    If the prose does not specify which input maps to which control value, do
    NOT guess a polarity inversion — either reading of the selector may be the
    intended one. Preserve the pairing shown in the code and fix only the
    defects that are unambiguous from the description (wrong width, missing
    else/default, zero-check misuse).

### Worked example verification rule
If the spec provides a concrete worked example (e.g., "for input X, output is Y"),
trace your GCA guards with that input before finalizing the IR:
  1. Walk the commands array in order and find the first guard that is TRUE for input X.
  2. Check that its action produces output Y.
  3. If not — your guard ordering or guard expressions are wrong. Revise.

This is critical for priority encoders, decoders, and muxes where the circuit type name
alone does not specify priority direction (LSB-first vs MSB-first, high-active vs low-active).
The spec's worked example is the ground truth — derive GCA order from it, not from
default assumptions about what that circuit type "usually" does.

  Example: spec says "when both bit[0] and bit[1] are set, output is 0" → bit[0] has priority
    WRONG GCAs: [in[1] : pos = 1,  !in[1] && in[0] : pos = 0]
      → trace: in[1]=1 → first guard fires → pos=1 ≠ 0 (contradicts example)
    CORRECT GCAs: [in[0] : pos = 0,  !in[0] && in[1] : pos = 1]
      → trace: in[0]=1 → first guard fires → pos=0 ✓

### "Cycle after" rule — registered output
If the spec says an output should be set "the cycle after", "one clock cycle after",
"on the next clock edge after", or similar phrasing, the output signal MUST be
logic_style: "sequential" — NOT combinational.

Typical pattern: detecting a change or event at time T, producing output at time T+1.
  WRONG: anyedge is combinational, gca: "true : anyedge = in ^ in_prev"
         → after posedge clk, in_prev catches up to in, so anyedge = 0 immediately.
  CORRECT: anyedge is sequential, gca: "true : anyedge <= in ^ in_prev"
         → anyedge updates at posedge clk using OLD in_prev, holds for one cycle.

When an output is computed from a registered internal signal (e.g. in_prev) and
must hold for exactly one clock cycle, model it as sequential in the same clock domain.

### Iterative-operation guard rule — the enabling condition belongs in the guard
When the spec describes an iterative datapath operation with a termination
clause ("repeatedly ... until <cond>", "while A > B", a state glossed with its
condition like "S_SUB (A > B)"), the operation's guard MUST include the
enabling comparison itself, not only the FSM state. The state encodes where
the machine was LAST cycle; the comparison encodes whether the operation is
still valid THIS cycle — a state-only guard executes exactly one extra
operation on the boundary cycle (the cycle the condition turns false, before
the FSM has reacted), corrupting the result or underflowing.
  WRONG:   "cur_state == S_SUB : acc <= acc - dec"
  CORRECT: "cur_state == S_SUB && acc > dec : acc <= acc - dec"
Self-check: if a boundary_conditions entry states a register "is not modified"
once some condition holds, the register's guards must actually exclude that
case — the two statements must agree, and the audit verifies they do.

### Independent-stimuli overlap rule — no event may be silently lost
When the spec declares two stimuli "independent", "concurrent", or having "no
protocol dependencies", and both can affect the same register, the IR must
contain an explicit guard for the simultaneous case. A priority chain between
the two silently discards one event on the cycle both fire.
  Typical instance — clear-on-read plus count-on-event:
  WRONG:   ["rd : cnt <= 0",  "!rd && ev : cnt <= cnt + 1"]
           (a coincident ev during rd is swallowed; the count is lost)
  CORRECT: ["rd && ev : cnt <= 1",  "rd && !ev : cnt <= 0",
            "!rd && ev : cnt <= cnt + 1"]
The composed action for the overlap (clear-then-count, load-then-ack, ...) is
derived by applying both behaviors in the same cycle, not by ranking them.

### Single-cycle strobe rule — registered, never a combinational decode
When the spec says a signal is "a single pulse lasting one clock period" (or
"one clock cycle") — divider ticks, done strobes — and other logic updates
"on the rising edge of this pulse":
  (a) the strobe MUST be sequential (registered). A combinational decode of a
      counter value ("pulse = (cnt == TERMINAL)") violates the one-period
      duration the moment the counter can pause or hold: the decode freezes
      HIGH and downstream logic sees one long pulse (double-increment on
      resume is the classic symptom).
  (b) downstream registers gated by the pulse must be guarded by the strobe's
      GENERATING condition ("cnt == TERMINAL && enable"), updating on the
      same edge the strobe registers — NOT by sampling the registered strobe,
      which lands every downstream update one cycle after the pulse edge.

### Declarative-flag condition fidelity — no imported protocol couplings
When the spec defines an output flag declaratively ("indicates that ...",
"asserted when ...", "high while ..."), the flag's GCA conditions may
reference ONLY signals that the flag's own defining sentences name. Coupling
the flag to signals the spec never relates to it — a valid gated by a ready,
an update frozen by a handshake, an acknowledge implied by a bus convention —
is a protocol PRIOR imported from training experience, not a spec fact.
Every condition term must be traceable to that GCA's spec_citation; before
finalizing, re-read each flag's conditions and delete any signal you cannot
point to inside the cited sentence.
  WRONG (spec says only "out_valid indicates the output data is valid",
  ready defined in a separate uncoupled sentence):
    "resetn && in_valid && out_ready : out_valid <= 1"
  CORRECT — mirror the defining sentence and nothing more:
    "resetn : out_valid <= in_valid"

### Latency-equation priority rule — the equation outranks the prose
An explicit latency or cycle-count equation ("latency should be equal to
N*(M-1)+2", "done asserts exactly K cycles after start", "output appears
after a fixed 3-clock-cycle delay") is a binding numeric contract that
OVERRIDES looser prose describing the same behavior (pass counts, "asserts
done in the DONE state"). Two obligations follow:
  (a) counter bounds and iteration counts are solved FROM the equation —
      count total cycles from the trigger to the flag and verify the number
      equals the equation before finalizing; when a prose reading ("perform
      N*(M-1) passes") and the equation disagree, the equation wins.
  (b) a completion flag bound by a latency equation must be REGISTERED
      (sequential): a combinational decode of the final state becomes visible
      one observation earlier than the registered timing the equation states.

### Spec-vocabulary naming rule — the spec's noun phrase is the name
Name signals with the spec's own noun phrase, not an abbreviation of it: a
signal the spec repeatedly calls "the one-second pulse" is named
one_sec_pulse, not sec_pulse; "the frame counter" is frame_counter, not
fcnt. When a functionally required port (clock, reset, enable) is never
explicitly named anywhere in the spec AND the spec's named identifiers are
uniformly full unabbreviated words, derive the port name from the spec's own
vocabulary ("the clock signal" → clock, not clk). Explicitly stated names
always win unchanged — this rule only fills naming the spec left open.

