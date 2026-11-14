### Rule C13 — Fractional frequency divider (posedge/negedge OR)
For fractional clock dividers (e.g., 3.5× = 7/2) using two signals OR'd together:

  clk_div_p (posedge clk):  set 1 at cnt==0 and cnt==N/2+1; else 0
  clk_div_n (negedge clk):  set 1 at cnt==1 and cnt==N/2+1; else 0  ← cnt==1, NOT cnt==0
  assign clk_div = clk_div_p | clk_div_n;

WRONG — clk_div_n triggers at cnt==0 (same counter value as clk_div_p):
  always @(negedge clk) if (cnt==0) clk_div_n <= 1; ...   // wrong phase

WHY cnt==1 for clk_div_n: at the posedge where cnt==0, clk_div_p goes high.
  The next negedge is half a period later, when the counter has already incremented to 1.
  Using cnt==0 on negedge gives zero phase offset, not the required half-period shift.

CRITICAL — explicit else:0 in EVERY branch (no set/clear pairs):
  WRONG:   if (cnt==0) clk_div_p <= 1; else if (cnt==3) clk_div_p <= 0; // holds high 3 cycles
  CORRECT: if (cnt==0 || cnt==N/2+1) clk_div_p <= 1; else clk_div_p <= 0; // 1-cycle pulse

### Rule C14 — Odd-integer frequency divider (posedge/negedge OR)
For odd-integer dividers (e.g., 5×) with 50% duty cycle using two counters:

  clk_div1 (posedge clk, counter cnt1 wrapping 0…N-1):
    if (cnt1 < NUM_DIV/2) clk_div1 <= 1; else clk_div1 <= 0;

  clk_div2 (negedge clk, counter cnt2 wrapping 0…N-1):
    if (cnt2 < NUM_DIV/2) clk_div2 <= 1; else clk_div2 <= 0;  // SAME condition

  assign clk_div = clk_div1 | clk_div2;

WRONG — set/clear at midpoint (ambiguous: LLM may set 1 or 0 at cnt==N/2):
  if (cnt1==0) clk_div1<=1; if (cnt1==NUM_DIV/2) clk_div1<=0;  // fragile

WHY same condition for both: cnt2 is already half a period behind cnt1 because it
  is clocked on negedge. No counter offset is needed between the two always blocks.
