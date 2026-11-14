## Additional rules — Frequency divider designs

### Clock divider parameter default
Follow the parameter default rule in the base spec: an explicit default or a
worked example in the spec wins; otherwise use the smallest valid value for
the divider type (even divider → 2, odd divider → 3). Never invent a value.

### Fractional frequency divider (double-edge OR technique)

For designs that divide the input clock by a half-integer ratio (e.g., 2.5x = 5/2) using
a posedge-driven signal ORed with a negedge-driven phase-shifted signal:

Let N = the spec's counter-period parameter (N = 2 × the division ratio;
e.g., 5 for 2.5x division). Use the parameter name the spec declares.
The counter counts 0 … N-1, wrapping on posedge clk.

CORRECT algorithm — both intermediate signals are SINGLE-CYCLE PULSES (not latches):

  clk_div_p (posedge clk, resets on negedge rst_n):
    cnt == 0       : clk_div_p <= 1
    cnt == N/2+1   : clk_div_p <= 1   ← e.g., cnt==3 for N=5
    else           : clk_div_p <= 0   ← CRITICAL: explicit 0 every non-trigger cycle

  clk_div_n (negedge clk, resets on negedge rst_n):
    cnt == 1       : clk_div_n <= 1   ← cnt==1, NOT cnt==0 (see WHY below)
    cnt == N/2+1   : clk_div_n <= 1   ← same second trigger as clk_div_p
    else           : clk_div_n <= 0   ← CRITICAL: explicit 0 every non-trigger cycle

  clk_div = clk_div_p | clk_div_n    (combinational assign)

WHY cnt==1 for clk_div_n (not cnt==0):
  clk_div_p goes HIGH on the posedge where counter reads 0 (e.g., t=10).
  The NEXT negedge (t=15) occurs AFTER cnt has already been updated to 1.
  So "half a period delayed from clk_div_p at cnt==0" means clk_div_n triggers
  at cnt==1 on the negedge — not cnt==0.
  Using cnt==0 for clk_div_n makes it update simultaneously with clk_div_p
  (same counter value, different clock edge), giving the WRONG phase offset.

WHY explicit else: 0 is mandatory (no set/clear pairs):
  A set/clear pattern (e.g., high at cnt==0, low at cnt==2) keeps the signal
  HIGH for 2 full cycles (cnt=0,1). The OR output then stays HIGH too long,
  mismatching the required waveform. With else:0, each signal fires for exactly
  ONE cycle, and the OR of the two pulses creates the correct high/low periods.

WRONG (common LLM error — do NOT generate this):
  clk_div_p: set 1 at cnt==0, set 0 at cnt==2, set 1 at cnt==3, set 0 at cnt==4 (holds elsewhere)
  clk_div_n: SAME cnt values as clk_div_p (wrong phase; should use cnt==1 for first trigger)

### Odd integer frequency divider (double-edge OR technique)

For designs that divide the input clock by an ODD integer N (e.g., 5x, 7x; use the divisor parameter name the spec declares) with 50% duty
cycle using two counters and posedge/negedge OR:

CORRECT algorithm — use a COMPARATOR (cnt < N/2), not set/clear or pulse:

  clk_div1 (posedge clk, separate counter cnt1 wrapping 0…N-1):
    cnt1 < N/2  : clk_div1 <= 1   ← HIGH for first floor(N/2) counts
    else              : clk_div1 <= 0   ← LOW for remaining ceil(N/2) counts

  clk_div2 (negedge clk, separate counter cnt2 wrapping 0…N-1):
    cnt2 < N/2  : clk_div2 <= 1   ← SAME condition as clk_div1
    else              : clk_div2 <= 0

  clk_div = clk_div1 | clk_div2    (combinational assign)

WHY the same condition for both: clk_div2's counter is half a period behind clk_div1's
  because it is clocked on negedge. The half-period shift is already built into the
  different clock edges — no cnt offset needed between the two signals.

WHY comparator not set/clear: set/clear patterns (e.g., HIGH at cnt==0, LOW at cnt==N/2)
  cause ambiguity when the LLM must decide whether the midpoint sets HIGH or LOW.
  The comparator `cnt < N/2` has only one correct interpretation.

Example for N=5 (N/2 = 2 by integer division):
  clk_div1: HIGH at cnt=0,1  (2 cycles);  LOW at cnt=2,3,4  (3 cycles)
  clk_div2: same pattern, half period shifted via negedge clock
  OR output: HIGH for 25ns, LOW for 25ns → 50ns period (5×10ns) ✓

WRONG — set/clear at midpoint (LLM non-determinism produces 1 or 0 at cnt==N/2):
  clk_div1: cnt==0 → 1, cnt==N/2 → 1 (WRONG: stays HIGH then glitches)
  clk_div1: cnt==0 → 1, cnt==N/2 → 0 (accidentally correct but fragile)

WRONG — pulse pattern (fires exactly 1 cycle then drops):
  clk_div1: cnt==0 → 1, else → 0   (too narrow; OR output has timing gap)
