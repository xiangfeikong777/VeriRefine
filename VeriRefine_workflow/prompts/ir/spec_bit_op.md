## Per-Index Vector Operations (parametric commands)

When the spec requires applying the **same operation to every element of a vector**,
use a PARAMETRIC command — a guarded command carrying `index_var`, `range_from`,
and `range_to` — instead of a single scalar command.

### When to use a parametric command

Use a parametric command whenever the action must repeat over an index range and
the pattern cannot be collapsed into a single closed-form expression:

| Pattern | Typical spec wording |
|---|---|
| Bit / element permutation | "reverse the bit ordering", "rotate by N positions" |
| Neighbour-based logic | "each output bit is a function of adjacent input bits" |
| Element-wise initialisation | "all memory locations are cleared on reset" |
| Parametric bit extraction | "output bit i is input bit perm[i]" |
| Sliding-window / convolution | "each output element is the XOR/AND of a window of inputs" |

### Format

A parametric command sits in the same `guarded_commands` array as scalar
commands; the presence of `index_var`/`range_from`/`range_to` is what makes
it iterate.

```json
"guarded_commands": [
  {
      "index_var":   "i",
      "range_from":  0,
      "range_to":    "WIDTH-1",
      "condition": "true",
      "action": "out[i] = in[(WIDTH-1)-i]",
      "spec_citation": "<verbatim sentence from spec>"
    }
]
```

### Rules

1. **`range_from` and `range_to` are both INCLUSIVE.**
   The loop covers `i = range_from, range_from+1, …, range_to`.

2. **`index_var` must not collide with any declared IR signal name.**
   Use short single-letter names (`i`, `j`, `k`).

3. **`condition`/`action` follow the same format as regular commands.**
   The action references `index_var` and may use arithmetic on it.
   - Combinational: use blocking `=`  →  action `"out[i] = in[(WIDTH-1)-i]"`
   - Sequential:    use non-blocking `<=` →  action `"mem[i] <= 0"`

4. **Never truncate** the action — write the complete expression.

5. **spec_citation** must be a verbatim quote from the spec, exactly as for
   regular commands.

---

### CRITICAL — Full-vector assignments always go in a scalar command

Any operation that writes the **entire signal at once** (load from another signal,
synchronous reset to a constant, clear to zero) MUST be a scalar command
— never a parametric loop.

**Why:** a parametric command over `[range_from : range_to]` only covers indices
in that range. Placing a load or reset inside a parametric command silently leaves
every index outside that range undriven.

```
WRONG — load split into a loop, misses indices outside [1:N-2]:
  { "index_var": "i", "range_from": 1, "range_to": "N-2",
    "condition": "load", "action": "q[i] <= data[i]", ... }

CORRECT — load as one scalar command, covers the full vector:
  { "condition": "load", "action": "q <= data", ... },
  { "index_var": "i", "range_from": 1, "range_to": "N-2",
    "condition": "!load", "action": "q[i] <= <update_expr>", ... }
```

The same rule applies to reset (`rst : q <= 0`) and any other full-vector write.

---

### CRITICAL — Every index must be explicitly covered

If a parametric command does **not** span the full signal range `[0 : WIDTH-1]`,
you MUST add scalar commands for every uncovered index — typically the
boundary indices at each end of the range.

**Why:** the RTL generator cannot infer correct boundary behaviour from context.
If a boundary index has no command covering it, the RTL generator
will invent logic that may be wrong.

Checklist before finalising any parametric command:
- What is the full index range of this signal? `[0 : WIDTH-1]`
- What range does the parametric command cover? `[range_from : range_to]`
- Are indices `[0 : range_from-1]` and `[range_to+1 : WIDTH-1]` covered by
  scalar commands? If not, add them.

```
Example: signal q has WIDTH bits, the parametric command covers interior [1 : WIDTH-2].
  Uncovered: index 0       → add scalar command for q[0]
  Uncovered: index WIDTH-1 → add scalar command for q[WIDTH-1]
```

Boundary values are derived from the spec (e.g., "assume out-of-range neighbours
are 0" means use 0 as the missing neighbour value in the boundary formula).

---

### CRITICAL — Verify truth-table GCA expressions row by row

When the spec provides an **explicit truth table** for a function of N input bits,
verify your GCA expression before writing it:

1. List all 2^N input combinations.
2. From the spec's truth table, mark which combinations produce output = 1.
3. Your GCA must be a disjunction (OR) of **exactly those combinations** — one
   term per output-1 row, no more, no fewer.
4. Check every term: does this term fire for exactly the rows where output = 1?

```
Generic 3-input truth table (inputs: x2, x1, x0):
  x2 x1 x0 → out
   1  1  1 → 0   ← NOT in OR list
   1  1  0 → 1   ← include
   1  0  1 → 1   ← include
   1  0  0 → 0   ← NOT in OR list  (common error: mistakenly included)
   0  1  1 → 1   ← include
   0  1  0 → 1   ← include
   0  0  1 → 1   ← include
   0  0  0 → 0   ← NOT in OR list

Correct GCA has exactly 5 OR-terms, one per output-1 row.
Adding (1,0,0) as a 6th term is a silent logic error — the expression still
compiles and passes schema/audit, but produces wrong outputs.
```

This verification step applies to any neighbour-based, explicit truth-table,
or K-map design with any number of inputs.

### Examples

**Bit-order permutation (combinational)**
```json
"guarded_commands": [{
  "index_var": "i",
  "range_from": 0,
  "range_to": "WIDTH-1",
  "condition": "true",
  "action": "out[i] = in[(WIDTH-1)-i]",
  "spec_citation": "<exact spec sentence>"
}]
```

**Neighbour-based combinational logic (interior only)**
```json
"guarded_commands": [
  { "condition": "true", "action": "out[0] = <boundary expr>",   "spec_citation": "..." },
  { "condition": "true", "action": "out[WIDTH-1] = <boundary expr>", "spec_citation": "..." },
  {
    "index_var": "i",
    "range_from": 1,
    "range_to": "WIDTH-2",
    "condition": "true",
    "action": "out[i] = <f(in[i-1], in[i], in[i+1])>",
    "spec_citation": "<exact spec sentence>"
  }
]
```

**Sequential element initialisation on reset**
```json
"guarded_commands": [{
  "index_var": "i",
  "range_from": 0,
  "range_to": "DEPTH-1",
  "condition": "rst",
  "action": "mem[i] <= 0",
  "spec_citation": "<exact spec sentence>"
}]
```
