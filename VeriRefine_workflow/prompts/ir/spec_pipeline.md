## Additional rules — Pipelined designs

### Shift-add pipelined multiplier partial product bit-width rule

For an N-bit × N-bit shift-add multiplier (output width = 2N bits):
Each bit k of the multiplier (k = 0 … N-1) contributes one partial product:

  temp[k] = input_b[k] ? {(N-k) leading zeros, input_a, k trailing zeros} : 0

  Total width = (N-k) + N + k = 2N bits ✓

General pattern for all k from 0 to N-1:
  temp[0]:   input_b[0] ? {N'b0,   input_a              } : 2N'b0   ← input_a × 2⁰
  temp[1]:   input_b[1] ? {(N-1)'b0, input_a, 1'b0      } : 2N'b0   ← input_a × 2¹
  ...
  temp[k]:   input_b[k] ? {(N-k)'b0, input_a, k'b0      } : 2N'b0   ← input_a × 2ᵏ
  ...
  temp[N-1]: input_b[N-1] ? {1'b0, input_a, (N-1)'b0    } : 2N'b0   ← input_a × 2^(N-1)

CRITICAL — the MSB partial product (k = N-1) requires EXACTLY ONE leading guard zero:
  WRONG:   temp[N-1] = input_b[N-1] ? {input_a, N'b0}           : 2N'b0
           ← shifts left by N instead of N-1, doubling the MSB contribution
  CORRECT: temp[N-1] = input_b[N-1] ? {1'b0, input_a, (N-1)'b0} : 2N'b0

WHY: the leading zero holds the overflow bit for the MSB partial product.
Dropping it adds one extra trailing zero, turning a ×2^(N-1) into a ×2^N shift.
This affects ~50% of inputs (whenever input_b[N-1]=1), causing ~50% simulation failure.

Pattern: leading zero count = N-k. For k=N-1, that is 1, NOT 0.
  Common mistake: seeing N leading zeros in temp[0] and trailing count growing by 1
  each step, the LLM may write 0 leading zeros + N trailing zeros for temp[N-1] —
  one trailing zero too many, one leading zero too few.

  Signal names (input_a, input_b, temp) must match the exact port names in the spec.

> This rule applies to any N-bit shift-add multiplier regardless of bit width or signal naming.

---

### Pipeline enable rule

For pipelined designs, the enable/valid output delay MUST equal the number of
sequential pipeline stages in the data path:
- Count each always-block stage that the data passes through.
- Represent enable as a shift register of that exact width (K bits for K stages):
  GCA: "true : en_pipe <= {en_pipe[K-2:0], input_en}"
       "true : output_en = en_pipe[K-1]"

- CRITICAL — same-stage stale value trap (SEQUENTIAL outputs only):
  This rule applies ONLY when the output is logic_style: "sequential" (registered).
  A combinational output (logic_style: "combinational") that reads a registered
  intermediate is ALWAYS CORRECT — do NOT apply this rule to combinational outputs.
  For sequential outputs: if a registered output is assembled FROM another register
  that is ALSO being computed in the SAME clock cycle, the output reads the STALE
  value of that intermediate.
  FIX: every intermediate that feeds another must be in a STRICTLY EARLIER stage.

### Pipeline stage index assignment — dependency-walk algorithm

For ANY pipelined design with multiple registered stages, derive en_pipe indices
mechanically using the steps below. Do NOT assign indices by intuition or guess.

Step 1 — List every registered signal (logic_style = "sequential").

Step 2 — Build a dependency map: signal B depends on signal A if A appears
  in B's guarded-command actions (i.e. B reads A's value to compute its own).

Step 3 — Assign stage depth by topological order:
  • Signal depends only on raw input ports → depth = 1
  • Otherwise: depth = max(depth of all registered signals it reads) + 1

Step 4 — Map depth to en_pipe index:
  en_pipe index of signal S = depth(S) − 1
  GCA guard must be: "en_pipe[depth(S)−1] : S <= …"

Step 5 — Verify before finalising GCAs:
  • No two signals with a direct registered dependency share the same depth.
  • The result / output_en signal has the highest depth.
  • en_pipe shift-register width = max depth across all signals.

CRITICAL — same-depth trap: if B reads A and both are assigned the same depth,
B reads the STALE (pre-update) value of A at that clock edge. The depth rule in
Step 3 prevents this by forcing depth(B) > depth(A) whenever B depends on A.

> This algorithm generalises to any pipeline topology — carry-ripple adders,
> multi-stage multipliers, serial dividers, or any design where registered
> signals feed other registered signals through a dependency chain.

### Stage ordering rule for pipelined carry-ripple adders

For an N-bit pipelined adder divided into K stages of width W = N/K bits each:
  Stage k computes: partial_sum_k <= slice_k(a_reg) + slice_k(b_reg) + carry_from(k-1)
  Each stage also pipelines the remaining input slices forward for later stages.
  carry_out of stage k = partial_sum_k[W]  (MSB of the (W+1)-bit extended sum)

  CRITICAL: each partial_sum must be in its OWN clock stage.
  NEVER compute two adjacent sums in the same stage — sum_{k+1} uses carry from sum_k,
  which is the stale pre-update value if both are in the same cycle.
  Final carry = carry of the LAST stage only. Do NOT OR carries across stages.

  Final result = {carry_last, sum_K[W-1:0], ..., sum_1[W-1:0], sum_0[W-1:0]}
  Enable delay = K stages (use K-bit shift register en_pipe, output = en_pipe[K-1]).

  CRITICAL — result and output_en MUST be REGISTERED together in the last stage:
  If result is a combinational wire reading the last partial sum, and output_en is
  also combinational tied to en_pipe[K-1], then output_en asserts one cycle before
  the last sum is ready. The testbench reads result when it is still 0 → 100% failure.

  CORRECT structure for a K-stage pipelined adder:
  - Stage 1: triggered by input_en. Compute sum_0 from a[W-1:0] + b[W-1:0].
             Forward remaining slices a[N-1:W], b[N-1:W] as registered signals.
  - Stage 2…K-1: triggered by en_pipe[stage-2]. Compute sum_k from forwarded slice
                 + carry from previous stage.
  - Stage K: triggered by en_pipe[K-2]. Compute final sum. In the SAME always block:
      result    <= {carry_K, sum_K[W-1:0], …, sum_1[W-1:0], sum_0[W-1:0]}
      output_en <= 1'b1

  This ensures result and output_en are updated in the same NBA cycle and are
  simultaneously valid for the testbench to sample. ✓

  Do NOT add a "Stage 0" to only capture inputs with no computation — this shifts
  the last sum to en_pipe[K] which does not exist, causing output_en to assert one
  cycle before the final sum is ready.

  Signal names (result, output_en, en_pipe, a, b, sum_k) must match spec port names.

> This rule applies to any K-stage pipelined adder regardless of bit width, stage count, or signal naming.

### Input register stage — depth counting rule

If the spec requires dedicated input registers that latch raw inputs on the enable
signal, AND the first computation stage reads from those registered signals (not
from the raw inputs directly), then input capture IS a real pipeline stage.
Count it toward the pipeline depth.

  CRITICAL — input capture registers add latency even though they do no computation.
  Every always @(posedge clk) block in the data path adds exactly 1 cycle of delay,
  including blocks that only latch raw inputs. Count them all.

  WRONG reasoning (do NOT do this):
    "input capture doesn't count as a pipeline stage because it just stores inputs"
    → undercounts depth by 1 → en_pipe width too small → enable fires 1 cycle early → 100% failure

  CORRECT: list every always @(posedge clk) block from raw input to final output.
  en_pipe width = length of that list.

  Cycle trace — WITH input registers (depth = 3):
    Cycle 0: input_en=1, raw data at module ports
    Cycle 1: input_a_reg / input_b_reg updated  ← always block 1 (capture, no computation)
    Cycle 2: partial_sum_reg updated             ← always block 2 (computation)
    Cycle 3: output_reg updated, output valid    ← always block 3 (final assembly)
    → en_pipe width = 3, output_en = en_pipe[2]

  Cycle trace — WITHOUT input registers (depth = 2):
    Cycle 0: input_en=1, raw data at module ports
    Cycle 1: partial_sum_reg updated from raw inputs  ← always block 1 (computation)
    Cycle 2: output_reg updated, output valid         ← always block 2 (final assembly)
    → en_pipe width = 2, output_en = en_pipe[1]

  Signal names (input_a_reg, partial_sum_reg, output_reg, etc.) must match the
  spec exactly. Do NOT invent register names absent from the spec.

### Enable-gated pipeline output rule

When the spec says "output is driven from an internal register when output_en is
active, otherwise 0", the output port is a COMBINATIONAL mux — not a register.

  Model as: logic_style: "combinational", data_type: "wire"
  GCA: "output_en : data_out = data_reg"
       "!output_en : data_out = 0"

  NEVER model this as sequential just because data_reg is registered — the output
  port itself is a wire that reads data_reg combinationally through a mux.

  Signal names (data_out, output_en, data_reg) must match the exact port and
  internal signal names from the spec.
