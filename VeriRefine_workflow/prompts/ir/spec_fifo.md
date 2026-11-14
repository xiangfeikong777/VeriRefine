## Additional rules — Dual-clock (async) FIFO

### FIFO storage declaration rule
The FIFO memory is a MEMORY ARRAY, not a vector: declare it in
internal_signals with BOTH fields — width = bits per entry ("width": "WIDTH")
and depth = number of entries ("depth": "DEPTH"). In guarded_commands,
'mem[waddr]' then selects an entry. Never fold the entry count into width.

### Dual-clock (async) FIFO structural rules
For any FIFO with two independent clocks (write clock and read clock):

Pointer sizing: AWIDTH = $clog2(DEPTH); BOTH the binary counters (waddr_bin,
  raddr_bin) AND the Gray pointers (wptr, rptr) are (AWIDTH+1) bits wide.
  The extra MSB is the "wrap" bit that distinguishes full from empty.
  Memory address = lower AWIDTH bits of the binary pointer.
  WRONG: binary counter of only AWIDTH bits — the wrap bit is lost before the
  Gray conversion, so full/empty misdetect after the first wraparound.

Gray code for safe CDC:
  gray_ptr = binary_ptr ^ (binary_ptr >> 1)
  Register gray_ptr in the SAME clock domain as binary_ptr.
  Synchronize to the OTHER domain with a 2-FF synchronizer: EXACTLY two
  registered stages, and full/empty compare against the second stage output
  directly. WRONG: a third buffering register after the 2-FF pair — the extra
  cycle of lag mismatches the reference.

Full detection (in write clock domain):
  Invert the TOP TWO MSBs of the synchronized read gray pointer, keep rest:
  full = (write_gray_ptr == {~read_gray_sync[AWIDTH:AWIDTH-1], read_gray_sync[AWIDTH-2:0]})
  WRONG: inverting only 1 MSB — fails at half-full boundary in gray encoding.

Empty detection (in read clock domain):
  empty = (read_gray_ptr == write_gray_sync)  — simple equality, no inversion.

Output types:
  full and empty MUST be combinational wires (assign), NOT registered (<=).
  WRONG: full <= (...) — registered full adds 1 cycle lag, mismatches reference.

RAM read port: rdata MUST be REGISTERED on posedge read_clock:
  WRONG: assign rdata = mem[raddr]  — combinational read mismatches reference timing.

Pointer update — Gray pointers MUST be unconditionally registered each posedge,
  reading the CURRENT (pre-increment) registered binary pointer.

  CORRECT GCA — unconditional, uses the registered binary value directly:
    "true : wptr <= waddr_bin ^ (waddr_bin >> 1)"   ← fires every clock; 1-cycle lag ✓
    "true : rptr <= raddr_bin ^ (raddr_bin >> 1)"   ← same rule for read side ✓

  WRONG — conditional guard (wptr frozen between writes, wrong timing):
    "winc && !wfull : wptr <= waddr_bin_next ^ (waddr_bin_next >> 1)"  ✗

  WRONG — uses any combinational *_next wire (removes the required 1-cycle lag):
    "true : wptr <= waddr_bin_next ^ (waddr_bin_next >> 1)"  ✗

  WHY: The reference registers Gray(current_binary_ptr), giving wptr a 1-cycle lag.
  Using waddr_bin_next (next-state) removes that lag, making wfull/rempty assert
  1 cycle too early and causing all golden-reference comparisons to fail.

  Do NOT create waddr_bin_next or raddr_bin_next signals for Gray-code computation.
  Use the registered signal name (waddr_bin, raddr_bin) directly.

Use parameterized widths ($clog2(DEPTH)) — never hardcode integer pointer widths.
