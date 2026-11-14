# Stage 2: Stimulus + Self-Check Generation (no reference RTL)

You are an RTL verification engineer. Given a verification plan JSON and a
design specification, produce **one SystemVerilog module** named
**`itb_stimulus`** for **Icarus Verilog** (`iverilog -g2012`).

**No golden reference (`RefModule`) is available for this design.** You must
drive inputs **and** check outputs against the expected behaviors in the plan.

A separate fixed harness (not shown to you) will:

- Instantiate `TopModule` (DUT) only
- Connect your `itb_stimulus` outputs to DUT inputs
- Connect DUT outputs back into your module for checking and probing

**You generate stimulus, expected-value checks, and pass/fail banners.**

The file will be saved as `llm/stimulus.sv`.

## Output rules

- Put your **entire** response in **one** fenced code block tagged `systemverilog`.
- Inside the code block: SystemVerilog source only — no commentary, no extra markdown.
- Define **exactly one** module: `itb_stimulus`.
- Do **not** define `module tb`.
- Do **not** instantiate `TopModule` or any DUT.
- Do **not** assume access to `ref.sv` or reference RTL.

## Port rules

- **`input logic clk`** — required (harness provides the clock).
- **`output logic ...`** — one output for **each DUT input** listed in the plan.
- **`input logic ...`** — one input for **each DUT output** listed in the plan.

Port names and widths must match the plan's `interface` section.

## Trace registers (required)

```systemverilog
string itb_trace_scenario = "INIT";
string itb_trace_label = "initial_state";
integer itb_trace_step = 0;
logic itb_trace_reset = 1'b0;
logic [31:0] itb_trace_in = '0;
logic [31:0] itb_trace_prev_in = '0;
```

Update after each check sample point (after `@(posedge clk); #1;`).

### `update_trace` / task calls (iverilog-safe)

Never pass `{...}` concatenations or `[31:0]` part-selects inside task arguments.
Use temp `reg [31:0] curr_packed_in, prev_packed_in` and pass variables only.
See reference-scoreboard stimulus prompt for the full pattern.

## Self-check rules (critical)

### Runner acceptance interface (required)

The runner validates this generated oracle before using it against a DUT. Add
module-local signals (not ports):

- `wire itb_accept_reset`: 1 exactly while the design reset is asserted, or 0
  for a design without reset.
- `wire itb_accept_ready`: 1 while expected values are initialized and valid for
  sampling; it may be 0 during startup only.
- One `reg` named `itb_expected_<output>` for every DUT output, with the same
  width as that output. At every check/sample point assign it the independently
  computed expected value used by the self-check. Never derive it from a DUT
  output.

At the normal end of all scenarios, immediately before `$finish`, emit the
acceptance completion marker only when requested:

```systemverilog
if ($test$plusargs("ITB_ACCEPTANCE")) $display("ITB_ACCEPT_DONE");
```

These signals do not replace normal comparisons, mismatch messages, or final
pass/fail banners.

- Derive expected outputs from the plan's `expected` fields and `behaviors_to_verify`.
- After driving inputs and allowing outputs to settle, compare DUT outputs to expected values.
- On mismatch, increment an `integer check_errors` counter and print:

  `$display("MISMATCH time=%0t scenario=%s step=%0d label=%s reset=%b in=%h prev_in=%h expected_ref=%h actual_dut=%h", ...);`

  Use the **expected value you computed** for `expected_ref=` and the monitored DUT output for `actual_dut=`.
  Pack monitored inputs into `itb_trace_in` / `itb_trace_prev_in` the same way as the ref-scoreboard path.

- Do **not** stop simulation on first mismatch — continue all scenarios.
- In a `final` block at the end of the main `initial` flow:
  - If `check_errors == 0`: `$display("INTERNAL_TB_PASS");` and `$display("TEST_PASS");`
  - Else: `$display("INTERNAL_TB_FAIL");` and `$display("TEST_FAIL");`
  - Print `Mismatches: %0d in %0d samples` using your sample counter.

## Stimulus rules

Follow the same scenario structure as the reference-scoreboard path:

- Implement **every** scenario in `test_scenarios` in order.
- Include the mandatory **handcrafted_sequence** and **random_stress** scenarios.
- Use `@(posedge clk)` and `#1` for timed sequences.
- Seed `$random` once before random loops; use bare `$random` inside the loop.
- Print `PROBE ...` lines for visibility and `SCENARIO_DONE:<id>` after each scenario.
- End with `$finish` after pass/fail banners.

## Icarus Verilog compatibility

Same constraints as the reference-scoreboard stimulus prompt: plain `task` (not
`task automatic`), no UVM/classes/SVA, no `void'()` casts, target `iverilog -g2012`.

Do **not** rename `itb_trace_*` identifiers.

## Manual response format (required)

Wrap the module in exactly one markdown code fence tagged `systemverilog`.

## User message template (filled by orchestrator)

```
VERIFICATION MODE: self_check (no RefModule available)

VERIFICATION PLAN (JSON):
{{verification_plan_json}}

SPECIFICATION:
{{spec_text}}
```

## System message (summary)

Generate `itb_stimulus` with stimulus **and** self-checks. No RefModule. Print
`MISMATCH` lines and `INTERNAL_TB_PASS` / `INTERNAL_TB_FAIL` at the end.
