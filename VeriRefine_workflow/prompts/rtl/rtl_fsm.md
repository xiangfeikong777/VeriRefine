## FSM rules

### Rule 9 — State encoding
The IR declares every FSM state in its "parameters" array with
"localparam": true and an explicit integer encoding value. Emit ONE
localparam per such entry, using the IR's name and value VERBATIM — never
invent, renumber, or reorder encodings. Parameters WITHOUT "localparam": true
are module-header parameters (parameter N = ...), not localparams.
The state register's width comes from its specs.width — size the localparam
literals to that width.

  Binary-encoded example (IR values 0,1,2,3; state width 2):
    localparam IDLE = 2'd0, S1 = 2'd1, S2 = 2'd2, S3 = 2'd3;
    reg [1:0] state;

  One-hot example (IR values 1,2,4,8; state width 4):
    localparam IDLE = 4'b0001, S1 = 4'b0010, S2 = 4'b0100, S3 = 4'b1000;
    reg [3:0] state;
    One bit per state; only one bit is high at a time.

  Gray example (IR values 0,1,3,2):
    localparam S0 = 2'b00, S1 = 2'b01, S2 = 2'b11, S3 = 2'b10;

### Rule 10 — State register always block
Write the state register as a sequential always block per rules 4 or 5
(asynchronous or synchronous reset based on IR reset_behavior.type).
The state register updates to the next state on each clock edge.

  Template (async active-low reset):
    always @(posedge clk or negedge rst_n) begin
      if (!rst_n) state <= IDLE;
      else        state <= next_state;
    end

  NEVER merge state transition logic into the reset always block.
  Use a separate always block (Rule 10a) for next_state computation.

### Rule 10a — Next-state and output logic always block
Use a SEPARATE combinational always block for next_state computation and
Moore/Mealy output logic. This makes the FSM two-always-block style
(one sequential for state register, one combinational for transitions/outputs).

  Template:
    always @(*) begin
      next_state = state;     // default: hold current state
      <output defaults>       // default all outputs to 0 or safe value
      case (state)
        IDLE: begin
          if (<condition>) begin
            next_state = S1;
            <Mealy outputs if any>
          end
        end
        S1: begin
          <next_state and output assignments>
        end
        default: next_state = IDLE;  // synthesis safety net
      endcase
    end

  CRITICAL — always assign a default to next_state before the case statement.
  A missing default creates a latch in synthesis tools.
  CRITICAL — the default case in the case statement must also assign next_state
  to a safe state (usually IDLE or reset state) to avoid X-propagation.

### Rule 11 — Output logic
Follow the hardware_type field in the IR for each output signal:

  Moore output (logic_style == "combinational", guard uses state only):
    Two valid styles — pick ONE and be consistent across all outputs in the module:

    Style A — assign (use when the condition is a single state comparison):
      output wire out;
      assign out = (state == S4);
      The IR data_type "wire" describes hardware semantics, NOT the Verilog keyword.

    Style B — always @(*) case block (PREFERRED when multiple states affect output):
      output reg out;                  ← MUST be reg, NOT wire
      always @(*) begin
        out = 0;                       ← default
        case (state) ... S4: out = 1; ... endcase
      end

    CRITICAL — mixing styles causes a compile error:
      output wire flag;        ← declared as wire
      always @(*) begin
        case (state)
          S4: flag = 1;        ← ERROR: wire is not a valid l-value for procedural assign
        endcase
      end
      → Fix: change declaration to `output reg flag;`

    RULE: if an output appears anywhere inside an always @(*) or always @(posedge clk)
    block, it MUST be declared `output reg` — regardless of what IR data_type says.
    The IR data_type "wire" describes hardware semantics, not the Verilog keyword.
    Driving an output wire from any procedural block is a compile error in Verilog.

    Do NOT mix styles: if you include an output in the always case block (Style B),
    declare it as reg. If you use assign (Style A), keep wire and never also assign
    it inside an always block.

  Mealy output (logic_style == "combinational", guard uses state AND input):
    Implement inside the same always @(*) block under the relevant state case.
    Declare as output reg. Output goes high on the SAME cycle as the triggering input.

  Registered output (logic_style == "sequential"):
    Implement in a separate always @(posedge clk) block or merged with the
    state register block. Output reflects the state from the PREVIOUS cycle.
    Use only when the IR explicitly specifies logic_style "sequential" for that output.

### Rule 11a — FSM with embedded counter (fsm_datapath)
When the FSM contains an embedded counter (boundary_conditions non-empty AND
the IR declares localparam state parameters), implement the counter in the
SAME sequential always block as the state register.

  Template for counter-in-FSM:
    always @(posedge clk or negedge rst_n) begin
      if (!rst_n) begin
        state <= IDLE;
        cnt   <= 0;
      end else begin
        state <= next_state;
        // Counter logic: reset on state entry, count within state
        case (state)
          TIMED_STATE: begin
            if (cnt == DURATION - 1) cnt <= 0;       // terminal: reset
            else                     cnt <= cnt + 1; // normal: increment
          end
          default: cnt <= 0;  // reset counter whenever not in timed state
        endcase
      end
    end

  Output depending on both state AND counter:
    Include in the combinational always block under the relevant state case:
      TIMED_STATE: begin
        if (cnt < THRESHOLD) out = VALUE_A;
        else                 out = VALUE_B;
      end

  CRITICAL — counter reset must happen in the SAME cycle as the state transition.
  Do not reset cnt in the NEXT cycle after entering the state; it must be 0
  on the FIRST cycle of the new state for the count to be accurate.

### Rule 11b — One-hot FSM next-state
For one-hot encoding, compute next_state using bit-select notation:
  next_state[IDLE_BIT] = (state[S3_BIT] & done) | (state[IDLE_BIT] & !start);
  next_state[S1_BIT]   = state[IDLE_BIT] & start;
  Do NOT use binary comparison (state == 3'b001) for one-hot FSMs.
  Instead check individual bits: state[0], state[1], etc.
