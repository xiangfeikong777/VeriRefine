## Translating parametric commands to Verilog

When a guarded command carries `index_var`/`range_from`/`range_to` (a
PARAMETRIC command), generate a loop construct for it instead of a scalar
if/else branch.

---

### Combinational parametric command → genvar + generate

Use `genvar` + `generate` for signals with `logic_style: "combinational"`.
`range_to` is **inclusive** — the loop condition is `i <= range_to`.

```verilog
genvar i;
generate
  for (i = <range_from>; i <= <range_to>; i = i + 1) begin : gen_<signal_name>
    assign <action>;   // from the command's action, with i substituted
  end
endgenerate
```

Example — bit-order permutation (`range_from=0`, `range_to=WIDTH-1`,
condition `"true"`, action `"out[i] = in[(WIDTH-1)-i]"`):

```verilog
genvar i;
generate
  for (i = 0; i <= WIDTH-1; i = i + 1) begin : gen_out
    assign out[i] = in[(WIDTH-1)-i];
  end
endgenerate
```

---

### Sequential parametric command → integer loop inside always block

Use an `integer` loop variable for signals with `logic_style: "sequential"`.
**Declare `integer i` at the module level (outside the `always` block), not
inside it.** Placing a declaration after any statement inside an `always` block
is a Verilog syntax error.

```verilog
integer i;   // module-level declaration — outside the always block

always @(posedge clk or <reset_edge> <reset_signal>) begin
  if (<reset_condition>) begin
    for (i = <range_from>; i <= <range_to>; i = i + 1)
      <reset_action>;          // non-blocking <=
  end else begin
    for (i = <range_from>; i <= <range_to>; i = i + 1)
      <normal_action>;         // non-blocking <=
  end
end
```

---

### Mixing parametric and scalar commands

When the signal's `guarded_commands` array has **both** scalar and
parametric entries:

- Emit scalar commands as ordinary `if/else` branches.
- Emit each parametric command as a separate `generate` block (combinational) or a
  `for` loop inside the same `always` block (sequential).
- Order: scalar boundary cases first, then the parametric loop — unless the spec
  implies a different priority.

Example — neighbour logic with boundary overrides:

```verilog
// scalar boundary commands
assign out[0]       = <boundary_expr_0>;
assign out[WIDTH-1] = <boundary_expr_last>;

// parametric command over interior range [1, WIDTH-2]
genvar i;
generate
  for (i = 1; i <= WIDTH-2; i = i + 1) begin : gen_interior
    assign out[i] = <f(in[i-1], in[i], in[i+1])>;
  end
endgenerate
```

---

### Nested parametric command → nested loops

A command carrying BOTH index trios (index_var/range_from/range_to and
index_var2/range2_from/range2_to) translates to two nested loops, outer
index first, both ranges inclusive:

  Combinational:
    genvar i, j;                         // or an always block with two
    generate                             // integer loop variables
      for (i = <range_from>; i <= <range_to>; i = i + 1) begin : gen_o
        for (j = <range2_from>; j <= <range2_to>; j = j + 1) begin : gen_i
          assign <action>;               // action references both i and j
        end
      end
    endgenerate

  Sequential (inside the signal's always block, integer i, j at module level):
    for (i = <range_from>; i <= <range_to>; i = i + 1)
      for (j = <range2_from>; j <= <range2_to>; j = j + 1)
        <action>;                        // non-blocking <=

Never emit the inner loop without the outer one, and never swap which
range belongs to which index.

### Reduction command → zero-init + accumulate loop

A signal whose guarded_commands pair a ZERO-INIT command with a
self-accumulating PARAMETRIC command ("acc = acc + <term>", any index
depth; the innermost index is the summed range) translates to ONE
always @(*) block: init first, then the loops, accumulation innermost.
Blocking assignments throughout — this is sequenced accumulation, not a
feedback loop.

  1-D (scalar accumulator, commands: "true : acc = 0" +
       parametric k-command "acc = acc + in[k]"):
    integer k;
    always @(*) begin
      acc = 0;
      for (k = <range_from>; k <= <range_to>; k = k + 1)
        acc = acc + <term(k)>;
    end

  2-D output + reduction (three index trios, init command over i/j):
    integer i, j, k;
    always @(*) begin
      for (i = ...; i <= ...; i = i + 1)
        for (j = ...; j <= ...; j = j + 1) begin
          acc[<layout(i,j)>] = 0;
          for (k = <range3_from>; k <= <range3_to>; k = k + 1)
            acc[<layout(i,j)>] = acc[<layout(i,j)>] + <term(i,j,k)>;
        end
    end

  The zero-init MUST execute before the accumulation for the same output
  element; never emit the accumulate loop without its init, and never use
  non-blocking (<=) in a combinational reduction.

### Rules

1. **`range_to` is inclusive** — always use `i <= range_to` (not `i < range_to`).
2. Use `genvar` (not `integer`) for combinational generate loops.
3. Use `integer` (not `genvar`) for sequential for loops inside `always` blocks.
4. The `generate` block label (`gen_<signal_name>`) must be unique in the module.
5. If the array has no scalar entries, emit only the generate/for loop — no scalar if/else.
6. The parametric command's `condition`:
   - `"true"` → unconditional; emit the action directly (no `if` wrapper needed).
   - Any other guard → wrap with `if (<guard>)` inside the loop body.

---

### Boundary Safety — Never Invent Logic for Uncovered Indices

If the parametric command covers only `range_from..range_to` and the signal width is
larger, indices **outside that range are not specified by the IR**.

**NEVER add assignments for uncovered indices.** Do not invent boundary
expressions (XOR of neighbours, OR, AND, or any other formula) that are not
present in the IR's guarded_commands. Invented boundary logic silently
produces wrong circuits that are impossible to debug.

**The `boundary_conditions` field is metadata only.** It describes design
intent (e.g. "treat q[-1] as 0") but does NOT tell you what Verilog to emit.
Do NOT use it as a cue to add `q[0] <= ...` or `q[N-1] <= ...` assignments.
The only source of truth for what to emit is the guarded_commands array.

**What to do instead:**
- If the IR has scalar commands covering the gap indices (e.g.
  condition `"!load"`, action `"q[0] <= <expr>"`), emit those as normal `if/else` branches
  before the loop.
- If there are **no** scalar commands for the gap indices, emit **only the
  loop** — do not add any assignments for the uncovered indices.
  The uncovered indices retain their previous value; that is the correct
  behaviour when the IR does not specify otherwise.
