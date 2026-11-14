# Clock-source rules (injected when the module generates a clock)

This module **produces** a clock instead of consuming one: a clock appears
among its outputs and no clock appears among its inputs. Its timing is stated
as a time period, not as a number of input-clock cycles.

## The signal is free-running, not edge-triggered

A clock source has no edge to be triggered by — driving it from its own output
edge is circular and produces a signal that never starts. Model the generated
clock with `periodic_delay` instead of `clock_domain`:

```json
"hardware_type": {
  "logic_style": "sequential",
  "clock_domain": null,
  "reset_behavior": null,
  "initialization": {
    "value": 0,
    "spec_citation": "<the sentence stating the starting value>"
  },
  "periodic_delay": {
    "delay": "PERIOD/2",
    "spec_citation": "<the sentence stating the period>"
  }
}
```

Rules for these two fields:

- `clock_domain` and `reset_behavior` MUST both be `null` when `periodic_delay`
  is present. A free-running signal has neither a clock nor a reset.
- `periodic_delay.delay` is the interval between two consecutive
  re-evaluations, expressed in the spec's own terms. A signal that **toggles
  every half period** has `delay = "PERIOD/2"`, not `"PERIOD"` — one full cycle
  is two toggles.
- `delay` may name a parameter or be an expression over parameters; declare
  any parameter it uses in `parameters` with its spec-stated default.
- `initialization.value` is the power-on value. A clock source needs one: with
  no reset and no initial value the signal starts at x, and inverting x stays x
  forever, so the output never toggles.
- The single guarded command performs the toggle:
  `{"condition": "true", "action": "<clk> = ~<clk>"}`.

## What this section does NOT cover

If the module takes a clock **in** and produces a slower or gated clock out —
a frequency divider, a clock enable, a square-wave generator with a frequency
input — it is an ordinary edge-triggered sequential design. Use
`clock_domain` with the input clock and count its edges; `periodic_delay`
is wrong there, because the output's timing is derived from the input clock
rather than from absolute time.
