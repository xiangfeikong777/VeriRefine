### Rule C15 — Barrel shifter: shift vs. rotation inference
The IR's guarded commands are the authority for shift vs. rotation — follow
them exactly. When they are expressed abstractly, decide from the spec wording
in this priority order:
  - A worked example (input → expected output) is DECISIVE: a multi-1-bit input
    with a large shift amount discriminates the two (all-ones input: logical
    shift shrinks it, rotation preserves it).
  - Only ONE operation named: "rotate"/"cyclic"/"wrap around"/"circular" with no
    "shift" → CYCLIC ROTATION; "shift"/"fill with zeros"/"discard" with no rotate
    word → LOGICAL SHIFT.
  - BOTH a rotate word AND "shift" appear (contradictory, e.g. "shifts or
    rotates") and no worked example → LOGICAL SHIFT, unless the detailed
    operation section explicitly and consistently describes vacated bits
    wrapping to the other end. A lone "rotate"/"rotating" in a Function headline
    does NOT establish wrap-around; "shift by N positions" is the default.

LOGICAL RIGHT SHIFT — zero-fill from MSB at each stage:
  stage_out = ctrl[K] ? {S{1'b0}, stage_in[N-1:S]} : stage_in
  // Upper S bits are always 0

  CORRECT for N=8, stage shifting by 4:
    stage1 = ctrl[2] ? {4'b0000, in[7:4]}          : in
    stage2 = ctrl[1] ? {2'b00,   stage1[7:2]}       : stage1
    out    = ctrl[0] ? {1'b0,    stage2[7:1]}        : stage2

  WRONG (circular rotation — common LLM error when spec says "shift or rotate"):
    stage1 = ctrl[2] ? {in[3:0], in[7:4]}           : in   ← lower bits wrap to MSB

CYCLIC ROTATION — bits shifted out reappear on the other end:
  stage_out = ctrl[K] ? {stage_in[S-1:0], stage_in[N-1:S]} : stage_in

Fix the shift-vs-rotation decision BEFORE writing any always @(*) or assign statement.
