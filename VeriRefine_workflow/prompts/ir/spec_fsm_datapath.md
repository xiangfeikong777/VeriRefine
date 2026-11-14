## Additional rules — FSM with embedded datapath or counter

### Separation of state and datapath rule
When a design contains BOTH a state machine AND a counter, timer, or accumulator
that operates within states, you MUST model them as SEPARATE internal signals.
Never encode duration or count into the state name (e.g. "STATE_A_3", "WAIT_5").

  Required structure:
    internal_signals:
      1. state register     — FSM state; its guarded_commands are the transitions,
                              states declared as localparam parameters
      2. counter/timer      — separate sequential signal with its own guarded_commands
      3. any other datapath signals (accumulators, shift registers, etc.)

  WRONG — merged state+count encoding:
    states: IDLE, STATE_A_1, STATE_A_2, STATE_A_3, STATE_B_1, STATE_B_2
    ← count baked into state name; explosion of states, IR becomes unreadable.

  CORRECT — separate signals:
    state register: IDLE, STATE_A, STATE_B, ...
    counter internal: cnt (counts cycles within a timed state)
    Transition uses: "state == STATE_A && cnt == N : state <= STATE_B"

### Counter lifecycle rule
A counter embedded in an FSM must have explicit GCA guards for ALL of:
  1. Reset on entering the timed state (when FSM transitions INTO this state)
  2. Increment each cycle while IN the timed state
  3. Stop or reset when the terminal count is reached

  The reset GCA guard must fire on the SAME cycle as the state transition:
    CORRECT: "state == PREV && <transition_condition> : cnt <= 0"
    WRONG:   adding a separate GCA that checks "state == NEW_STATE && cnt == 0"
             as a reset — this fires one cycle too late.

  Also populate boundary_conditions for the counter to document the terminal value
  and what happens when the count is reached (state transition, output assertion, etc.).

### Output depending on state AND counter rule
When an output depends on both the FSM state and the counter value:
  Model as a COMBINATIONAL output signal with guards that include both:
    { "condition": "state == STATE_A && cnt < THRESHOLD", "action": "out = VALUE_A" }
    { "condition": "state == STATE_B",                    "action": "out = VALUE_B" }

  Do NOT model such outputs as sequential — the same 1-cycle delay issue applies
  as in pure FSM designs (see spec_fsm.md FSM output rules).

### Multiple concurrent datapaths rule
Some designs have multiple counters or accumulators running in parallel within the FSM
(e.g. one counter for state duration, one accumulator tracking a running total).
Each datapath register must be a separate internal_signals entry with its own
guarded_commands and boundary_conditions.

  Order of priority within any given state's GCA guards:
    1. Reset conditions (state just entered or special override)
    2. Terminal conditions (count reached max/min)
    3. Normal increment/decrement

### State transition driven by counter expiry rule
When a state transition fires because a counter reaches a threshold:
  - The transition GCA guard MUST include BOTH the state check AND the counter check.
  - Do NOT use a separate "counter_done" flag signal — use the counter value directly.

  CORRECT:
    state register guarded command:
      condition: "state == TIMED_STATE && cnt == DURATION - 1"
      action:    "state <= NEXT_STATE"

  WRONG (indirect flag):
    internal signal "cnt_done" that checks cnt == DURATION,
    then FSM checks cnt_done — adds one extra cycle of latency.

### FSM-datapath interaction summary
  state register GCAs:  drive state-to-state transitions (use cnt threshold in the condition)
  boundary_conditions:  documents counter min/max and behavior at each limit
  internal_signals:     one entry per datapath register; GCAs handle reset/increment/hold
  output_signals:       combinational guards combine state AND counter value as needed

> These rules apply to any design where a state machine controls behavior over multiple
> clock cycles, with embedded counters or registers that track progress within each state.
> Always derive state names, counter widths, terminal counts, and output values from the
> spec. Do not hardcode any value not explicitly stated in the spec.
