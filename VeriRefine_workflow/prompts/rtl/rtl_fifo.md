### Rule C17 — Async FIFO: full and empty must be combinational
wfull and rempty MUST be declared as wire and driven with assign — NOT registered (<=).
Registering them adds a 1-cycle lag that shifts every full/empty transition one cycle
from the reference model, causing ALL golden-reference comparisons to fail.

  WRONG: always @(posedge wclk) wfull <= (wptr == {...});   // 1-cycle lag
  CORRECT: assign wfull = (wptr == {~rptr_syn[AWIDTH:AWIDTH-1], rptr_syn[AWIDTH-2:0]});

### Rule C18 — Async FIFO: rdata must be registered
The read data output MUST be registered on posedge rclk:

  WRONG: assign rdata = mem[raddr];              // combinational — timing mismatch
  CORRECT: always @(posedge rclk) rdata <= mem[raddr_bin[AWIDTH-1:0]];

### Rule C19 — Async FIFO: Gray pointer from CURRENT binary (not next-state)
Gray pointers MUST be computed unconditionally from the REGISTERED binary pointer.
Never create a *_next combinational wire for this purpose.

  WRONG — uses next-state binary (removes the required 1-cycle lag):
    wire waddr_bin_next = waddr_bin + (winc && !wfull);
    always @(posedge wclk) wptr <= waddr_bin_next ^ (waddr_bin_next >> 1);

  CORRECT — unconditional, from current registered binary:
    always @(posedge wclk) wptr <= waddr_bin ^ (waddr_bin >> 1);

WHY: The reference model registers Gray(current_bin), giving wptr a 1-cycle lag.
  Using a next-state wire removes that lag, making wfull assert 1 cycle early.

### Rule C20 — Async FIFO: full detection inverts TOP TWO MSBs
When comparing write Gray pointer to synchronized read Gray pointer for full detection,
invert the TWO most-significant bits of the read pointer — not just one.

  CORRECT:
    assign wfull = (wptr == {~rptr_syn[AWIDTH:AWIDTH-1], rptr_syn[AWIDTH-2:0]});

  WRONG (only 1 MSB inverted — fails at half-full boundary):
    assign wfull = (wptr == {~rptr_syn[AWIDTH], rptr_syn[AWIDTH-1:0]});

Empty detection needs NO inversion — simple equality:
  assign rempty = (rptr == wptr_syn);

Parameterized widths: ALWAYS use $clog2(DEPTH) for AWIDTH; pointers are AWIDTH+1 bits.
  NEVER hardcode pointer widths.
