# Stage 1: Verification Plan Generation

You are an RTL verification engineer given a **design specification** for a module
named **`TopModule`**.

Produce one valid JSON verification plan. The plan will later drive **stimulus
generation and $display probe instrumentation**. A separate fixed harness (not
shown to you) will instantiate `RefModule` (golden reference) and `TopModule`
(DUT) and compare outputs at simulation time.

## Planning rules

- Treat the specification as the **source of truth** for intended **correct** behavior.
- If the spec embeds a **buggy example** `TopModule`, plan tests for the **correct**
  behavior described by the task.
- Do **not** assume access to `RefModule`, `ref.sv`, or any reference RTL source.
- Do **not** assume access to an external reference testbench.
- Module under test is always **`TopModule`**.
- When an **RTL port declaration header** is provided below the spec, treat it as the
  authoritative source for **port names, directions, and bit widths**. Behavioral
  intent and test scenarios still come from the specification.
- When no RTL header is provided, derive all ports from the specification.
- Record in `special_notes_for_tb_generation` that Stage 2 must emit a module named
  **`itb_stimulus`** (input driver + probe/display hooks), must **not** instantiate
  `RefModule` or implement the ref-vs-dut scoreboard (the harness does that), and
  must target **Icarus Verilog (`iverilog -g2012`)** — plain `task` blocks, no UVM/classes.

## Conciseness vs coverage (important)

Scale the plan to design complexity. A **fixed harness** already compares every
output sample against the golden reference on every cycle, so you do **not**
need many **near-duplicate deterministic** scenarios that apply the same class
of vector repeatedly.

**Do not confuse conciseness with skipping random stress.** Deterministic
scenarios should be distinct and non-redundant; **random/stress coverage should
be generous** because it finds bugs that fixed vectors miss.

**Target sizes (guidelines, not hard limits):**

| Design complexity | Examples | `behaviors_to_verify` | deterministic `test_scenarios` | + required random scenario |
|-------------------|----------|----------------------:|-------------------------------:|---------------------------:|
| Simple combinational | mux, gates, small logic | 2–3 | **4–6** | **1** (50–100 cycles) |
| Sequential / counter / register | counters, edge detect | 3–5 | **5–7** | **1** (**200 cycles**) |
| FSM, serial, multi-mode control | FSM, UART-style | 4–6 | **6–8** | **1** (100–200 cycles) |
| Large / many ports | circuits, predictors | 5–8 | **8–10** | **1** (100–200 cycles) |

The **random scenario is mandatory** for every design. It counts as its own
`test_scenarios` entry (e.g. `Sxx_random_stress`) and is **in addition to** the
deterministic scenario counts above.

Also include **exactly one handcrafted micro-sequence scenario** with
`category: "handcrafted_sequence"` (see below). It is **in addition to** the
deterministic and random scenarios.

**Keep deterministic scenarios focused:**

- **`assumptions`:** at most 3 short bullets. Record only ambiguities that change stimulus (width mismatches, reset polarity, etc.).
- **`behaviors_to_verify`:** one behavior per distinct function — do not split the same idea into multiple behaviors.
- **`test_scenarios` (deterministic):** each must test something **distinct**. Merge overlapping corner cases into one richer scenario instead of many one-vector scenarios.
- **`checks`:** stimulus and **$display probe** actions only. Do **not** mention harness, scoreboard, RefModule, or golden comparison.
- **`coverage_goals`:** 2–4 short bullets per sub-field.
- **`special_notes_for_tb_generation`:** 5–8 bullets including random-stress requirements (see below).

Prefer **fewer, richer deterministic scenarios** (multiple vectors in one
scenario's `stimulus` field) over many tiny scenarios that each apply one vector.

## Random / stress scenario (required)

Every plan must include **exactly one** dedicated random-stress scenario with
`category: "random_stress"`. This scenario is where you specify **long**
pseudo-random simulation — not a handful of vectors.

**The random scenario must specify in its `stimulus` field:**

1. **Cycle count** — how many random clock cycles to run:
   - Sequential designs: **200 cycles** (use 200 unless the spec clearly needs less)
   - Combinational designs: **80–100 cycles** (default 80 if unsure)
2. **Random inputs** — Stage 2 must call **`$random` or `$urandom()` with no arguments**
   inside the loop (seed once before the loop). Do **not** instruct passing the seed
   variable into every random call — that re-seeds and repeats values. Prefer **`$random`**
   for Icarus Verilog (`iverilog -g2012`) portability.
3. **Mixed magnitudes** — Stage 2 should interleave full-width random values with
   occasional small magnitudes (1, 2, 6, 0x10) across **different** cycles.
4. **Control randomization (if design has reset/enable):** pulse reset or other
   controls randomly during the stress phase (e.g. assert reset roughly 1/16 cycles),
   not only at scenario boundaries. Use `$random` or `$urandom()` without seed for each decision.
5. **One intentional repeat** — specify the loop index (e.g. cycle 50) where the
   **same** data input as the previous cycle is driven once.
6. **Seed** — give a fixed initial seed (e.g. derived from design id). Stage 2
   seeds **once** before the loop (`$random(seed);` or `$urandom(seed);`), then uses
   bare `$random` / `$urandom()` in the loop.

**Example `stimulus` text for the random scenario:**

> After deterministic scenarios complete, run **200** random clock cycles. Seed
> once with `$random(32'h0660_1234)` before the loop; inside the loop use
> `rand_val = $random` (no seed argument) each cycle. Randomly assert reset
> roughly 1 in 16 cycles via `($random & 15) == 0`. At cycle 50 repeat the
> previous cycle's input once. Probe every 10th cycle, every reset pulse, cycle
> 50, and the final cycle.

Record these requirements again in `special_notes_for_tb_generation`.

## Handcrafted micro-sequence scenario (required)

Every plan must include **exactly one** scenario with
`category: "handcrafted_sequence"`. This is a **short, explicit, multi-cycle
timeline** of small and medium magnitudes — not random. It catches bugs that
long random streams miss.

**The scenario must specify in its `stimulus` field:**

1. **At least 8–15 clock cycles** listed explicitly in order (cycle-by-cycle or
   small groups with repeat counts).
2. **Include narrow values** appropriate to port widths (e.g. 1, 2, 6, 0x10, 0xe
   for 32-bit `in`) — not only 0, all-ones, and alternating patterns.
3. **Include at least one reset pulse** mid-sequence if the design has reset.
4. **Include transitions** that exercise edge detection, hold, or sequential
   history (e.g. establish a value, change by small steps, drop to zero, repeat).
5. **Vary timing** — some consecutive cycles change `in`, some hold stable.

**Example `stimulus` text (adapt ports to the design):**

> After scenario reset: cycle1 in=0, reset=1; cycle2 reset=1,in=0; cycle3 reset=0,in=2;
> cycles4-5 in=0xe; cycle6 in=0; cycle7 in=2; cycle8 reset=1; cycle9 reset=0,in=0;
> cycle10 in=1; cycle11 in=6; cycle12 in=0x10; cycle13 in=0. Probe each cycle.

Place this scenario **after** basic deterministic cases and **before** random stress.

## Rules

- Put your **entire** response in **one** fenced code block tagged `json` (see Manual response format below).
- Inside the code block: valid JSON only — no commentary, no extra markdown.
- Use only observable DUT ports from the spec.
- Make every scenario concrete enough for a testbench generator to implement.
- Avoid vague checks like "output is correct."
- Use stable unique IDs:
  - behaviors: `B01_reset`, `B02_main_function`, etc.
  - scenarios: `S01_reset`, `S02_basic_operation`, etc.
- Each scenario must link to one or more behavior IDs.
- **Omit redundant deterministic scenarios**, but **never omit** the required random-stress scenario.

## Manual response format (required)

Wrap the JSON in exactly one markdown code fence:

````
```json
{ ... your verification plan JSON ... }
```
````

Do not include any text before or after the code block.

## Required JSON schema

```json
{
  "design": {
    "name": "TopModule",
    "purpose": "",
    "design_type": ""
  },
  "interface": {
    "inputs": [
      {
        "name": "",
        "width": "",
        "description": ""
      }
    ],
    "outputs": [
      {
        "name": "",
        "width": "",
        "description": ""
      }
    ]
  },
  "clock_reset": {
    "has_clock": false,
    "clock": "",
    "has_reset": false,
    "reset": "",
    "reset_polarity": "",
    "reset_type": "",
    "reset_behavior": ""
  },
  "assumptions": [],
  "behaviors_to_verify": [
    {
      "id": "",
      "description": "",
      "type": "",
      "observable_outputs": []
    }
  ],
  "test_scenarios": [
    {
      "id": "",
      "category": "",
      "condition": "",
      "stimulus": "",
      "expected": "",
      "checks": [],
      "linked_behaviors": []
    }
  ],
  "coverage_goals": {
    "scenario_coverage": [],
    "functional_coverage": [],
    "branch_or_code_coverage": [],
    "toggle_coverage": [],
    "corner_cases": []
  },
  "special_notes_for_tb_generation": []
}
```

## Scenario guidelines

Use the **minimum distinct deterministic set** plus **one random-stress scenario**.

- **Combinational (4–6 deterministic + 1 random):** primary modes, boundaries, bug-target patterns, toggle/back-to-back, then **50–100 random cycles**.
- **Sequential (5–7 deterministic + 1 handcrafted + 1 random):** reset, basic operation, hold, negative cases, width/pattern corners, then **handcrafted micro-sequence (8–15 explicit cycles)**, then **200 random cycles** with intermittent random reset if applicable.
- **FSM / serial (6–8 deterministic + 1 random):** idle, valid transaction, recovery, back-to-back, then **100–200 random cycles**.
- **Include small magnitudes** in at least one deterministic scenario (e.g. values 1, 2, 6, 0x10) when the spec allows, not only 0, all-ones, and alternating full-width patterns.

Use a toggling clock in stimulus for timed drive/monitor even when the DUT is combinational (the clock is for the testbench, not the DUT).

## User message template (filled by orchestrator)

```
DESIGN ID: {{design_id}}

DESIGN NAME: TopModule

SPECIFICATION (sole source for planning):
{{spec_text}}
```

## System message (summary)

Produce a verification plan from the specification only. Set `design.name` to
`TopModule`. Use non-redundant deterministic scenarios, **one handcrafted
micro-sequence**, and **one random-stress scenario (200 cycles for sequential)**.
In `special_notes_for_tb_generation`, tell Stage 2 to target **iverilog -g2012**,
use plain `task` (not `task automatic`), seed `$random` once then call `$random`
with no arguments inside the loop. Reference comparison is handled externally by
the harness on every cycle.
