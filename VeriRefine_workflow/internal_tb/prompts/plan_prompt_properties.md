## Executable acceptance contract (self_check mode)


Add `"acceptance": {"periods": []}` to every plan. For a specification that
explicitly requires a fixed integer frequency division, include one record:
`{"signal": "<output>", "ratio": 5, "parameter": "<divisor parameter or null>",
"spec_citation": "<exact excerpt supporting the division requirement>"}`.
The value 5 is only an example: derive the ratio from the specification and
chosen fixed parameter configuration. Do not infer frequency division from a
module name, a toggle operation, or a duty-cycle requirement. Fractional,
variable, gated, or unspecified ratios are unsupported: leave periods empty
and document why in assumptions. Record unspecified reset timing/values and
startup phase as assumptions, not specification requirements.
This is automatic batch routing, not a request to force period mode. For ordinary
combinational, arithmetic, FSM, register, FIFO, serializer or other input-driven
outputs without a fixed free-running period, keep `periods` empty. Never invent a
period merely to populate the field.
For supported division, include an uninterrupted scenario lasting at least
six output periods after reset. A full period spans consecutive rising edges;
toggling once every N input cycles gives a period of 2N, not N.

## Authority of self-check expectations

In self_check mode, add `check_authority`, an array of records containing
`output`, `property`, `check_kind` (exact_waveform or property),
`spec_citations` (verbatim excerpts), and `unresolved_assumptions`.
Separate specified frequency ratio from unspecified phase, initial polarity,
duty cycle, reset value and startup latency. Do not promote an assumption to a
mandatory expected value. Use exact_waveform only when the cited requirements
determine the checked timing and values. Otherwise specify independently
measurable properties and record which aspects remain unverified. If the spec
is contradictory, preserve that conflict explicitly; do not silently choose
one interpretation or use a benchmark name to supply missing behavior.

For fixed-period property checks, the runner supplies a tested monitor. Stage 2
must generate stimulus only and must not reconstruct a waveform oracle. Set a
period contract's `check_kind` to property when phase or waveform details are
not determined. Include at least eight output periods without reset and a
separate reset/restart scenario. Other requested properties remain explicitly
unverified until an appropriate checker is supported. Never claim complete
functional coverage from frequency measurements alone.

