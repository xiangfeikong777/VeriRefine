### Rule C16 — Stack pointer: avoid circular logic in full/empty detection
For stack (LIFO) designs, FULL and EMPTY MUST be combinational wires derived from
the CURRENT (registered) stack pointer — never from a next-state wire that itself
depends on FULL or EMPTY.

  WRONG — circular logic (deadlock when ptr=1):
    wire ptr_next = (!FULL && push) ? ptr - 1 : ptr;
    assign FULL  = (ptr_next == 0);   // FULL feeds ptr_next feeds FULL → deadlock
    if (push && !FULL) ptr <= ptr - 1;

  CORRECT — FULL/EMPTY from current ptr; gate operations on ptr directly:
    assign FULL  = (stack_ptr == 0);
    assign EMPTY = (stack_ptr == DEPTH);
    always @(posedge clk) begin
      if (push && stack_ptr != 0)    stack_ptr <= stack_ptr - 1;
      if (pop  && stack_ptr != DEPTH) stack_ptr <= stack_ptr + 1;
    end

WHY ptr_next is unsafe: when stack_ptr==1, ptr_next==0 → FULL==1 → push is blocked
  even before the pointer reaches 0, so the last stack slot is never written.

Pointer initialization: stack_ptr resets to DEPTH (stack empty), not 0 (stack full).
  PUSH decrements the pointer (toward 0); POP increments it (toward DEPTH).
  FULL = (stack_ptr == 0); EMPTY = (stack_ptr == DEPTH).
