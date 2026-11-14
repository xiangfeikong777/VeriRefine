# Fixed-period property stimulus

Generate only a compact SystemVerilog module `itb_stimulus`. This is PROPERTY
mode. The runner injects an executable period monitor and the `itb_finish` task.
These instructions override generic self-check/expected-waveform instructions.

- Use input `clk` supplied by the harness (10 ns period), input ports for DUT
  outputs, and `output reg` ports for DUT inputs. Do not instantiate a DUT.
- Declare integer localparams matching acceptance.periods parameters and ratios.
- Expose `itb_accept_reset` as a wire indicating asserted reset and
  `itb_accept_ready` as a wire constant 1. Initialize driven inputs at time zero.
- Include itb_trace_scenario and itb_trace_label (reg [255:0]), itb_trace_step
  (integer), itb_trace_reset, itb_trace_in and itb_trace_prev_in (reg [31:0]).
- Implement the plan's stimulus scenarios using shared tasks and loops. Preserve
  scenario IDs and print `SCENARIO_DONE:<id>` after each completed scenario.
- After reset, allow at least 8*max(division ratios) uninterrupted input cycles in
  each steady-state scenario. Drive reset away from clock edges and never leave
  it asserted for the entire run. Include a mid-operation reset scenario.
- Call `itb_finish;` exactly once after all scenarios. Its definition is supplied
  by the runner. Do not define that task, call $finish/$fatal/$stop, or emit any
  pass/fail/inconclusive or acceptance completion banners yourself.
- Do not generate any expected waveform, reference counters, output comparisons,
  period checks, MISMATCH messages or verdict logic. Do not declare itb_expected_*
  or identifiers beginning pp_. Do not branch on ITB_ACCEPTANCE.
- Treat plan properties other than accepted fixed periods as unverified in this
  first implementation. Do not invent startup phase, reset-value or duty-cycle
  assertions. The runner records this limited coverage.
- Use Icarus-compatible tasks and loops. Seed $random with an integer variable,
  never a literal. Return one complete module without explanatory prose.

## User message template
The plan and specification follow.
