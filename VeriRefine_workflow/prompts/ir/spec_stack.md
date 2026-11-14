## Additional rules — Stack / LIFO and valid/ready handshake

### Stack storage declaration rule
The stack memory is a MEMORY ARRAY, not a vector: declare it in
internal_signals with BOTH fields — width = bits per entry, depth = number of
entries (e.g. a 4-bit-wide, 4-entry stack → "width": 4, "depth": 4;
parameterized → "width": "WIDTH", "depth": "DEPTH"). In guarded_commands,
'stack_mem[SP]' then selects an entry. Never fold the entry count into width.

### Stack / LIFO pointer design rule
For any stack (LIFO) design with a pointer tracking the top of the stack:
- Initialize pointer to DEPTH (points past top = empty); PUSH decrements, POP increments.
- FULL = (pointer == 0);  EMPTY = (pointer == DEPTH) — as combinational wires (assign).

CRITICAL — circular logic trap: do NOT derive FULL/EMPTY from a "next-state" pointer
that itself depends on FULL/EMPTY:
  WRONG: wire ptr_next = (!FULL && PUSH) ? ptr-1 : ptr;
         assign FULL = (ptr_next == 0);      ← FULL feeds ptr_next feeds FULL → deadlock
         if (PUSH && !FULL) ...              ← when ptr=1, ptr_next=0→FULL=1→push blocked

CORRECT: use the CURRENT pointer for FULL/EMPTY and gate operations on the pointer
directly — never on the FULL/EMPTY output wires:
  assign FULL  = (stack_ptr == 0);
  assign EMPTY = (stack_ptr == DEPTH);
  if (PUSH && stack_ptr != 0) begin ... stack_ptr <= stack_ptr - 1; end
  if (POP  && stack_ptr != DEPTH) begin ... stack_ptr <= stack_ptr + 1; end

### Next-state combinational wire rule (pointer/counter → status flag)
This rule applies to designs where a status flag (full, empty, done) must reflect
the NEW pointer value in the same clock cycle, WITHOUT creating circular logic.

SAFE pattern — status flags as combinational wires from CURRENT register:
  assign FULL  = (SP == 0);       // immediate, no clock needed
  always @(posedge Clk) begin
    if (!RW && SP != 0) SP <= SP - 1;   // gate directly on SP, not FULL
  end

UNSAFE pattern — circular logic when SP_next includes the operation condition:
  wire SP_next = (!RW && !FULL) ? SP-1 : SP;  // SP_next depends on FULL
  assign FULL  = (SP_next == 0);               // FULL depends on SP_next
  if (!RW && !FULL) SP <= SP-1;                // write depends on FULL → DEADLOCK

Rule: if FULL/EMPTY are used as gate conditions inside the always block, they MUST
be based on CURRENT SP (not SP_next). Only use SP_next-based flags when the flag
is a pure output not fed back as a gate (e.g. a FIFO full flag that is only
an output and never gates the write logic).

### Valid/ready handshake rule
This rule applies ONLY when the spec declares BOTH a valid output AND a dedicated
ready input (any *_valid output paired with a *_ready input).
Designs with only a valid/done output and NO ready input are NOT covered by this
rule — their valid is a pulse or self-clearing signal controlled by internal state,
not by an external ready. Check the port list: if there is no ready/ack input port,
this rule does not apply.

When BOTH valid and ready ports are present:
- The valid signal MUST be cleared by the READY signal, not by an operation-start signal.
- GCA must be: "res_valid && res_ready : res_valid <= 0"  — NOT "res_valid && opn_valid : res_valid <= 0"
- The ready input port MUST appear in downstream_dependencies of the valid output.
- CRITICAL: using opn_valid to clear res_valid causes res_valid to be deasserted
  immediately when a new operation arrives, making the result invisible to the
  consumer and producing 'x' (undefined) outputs on the result wire. This is
  always wrong when a dedicated ready port exists.
