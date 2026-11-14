### Rule C11 — Cascaded counter wrap-to-zero at maximum
When boundary_conditions specifies that a counter wraps to 0 when it reaches its
maximum value, the RTL MUST check the highest-order stage before incrementing it.
If the highest-order stage is already at its per-stage maximum, reset the entire
counter (all stages) to 0 instead of incrementing.

  WRONG — unconditional increment; highest stage overflows past its max:
    if (all_lower_stages_at_max) begin
        lower_stages <= 0;
        top_stage <= top_stage + 1;   // no check — top_stage silently overflows
    end

  CORRECT — check top stage before incrementing:
    if (all_lower_stages_at_max) begin
        if (top_stage == TOP_STAGE_MAX)
            entire_counter <= 0;              // full wrap: reset all stages to 0
        else begin
            lower_stages <= 0;
            top_stage    <= top_stage + 1;    // normal carry propagation
        end
    end

  TOP_STAGE_MAX is derived from the boundary_conditions limit value and the counter
  stage structure (the maximum value each individual stage can hold before it resets).
  Apply to any cascaded counter regardless of radix, stage count, or stage width.

  This rule OVERRIDES a GCA that only says "top_stage <= top_stage + 1" without
  a bounds check — the boundary_conditions wrap specification takes precedence.

  N-TIER CHAINS — apply this bounds check to EVERY intermediate stage, not
  just the outermost one. A multi-digit counter (BCD clock: seconds → minutes
  → hours; a packed multi-digit counter; any cascade of more than 2 stages)
  has boundary_conditions entries for EACH stage, and EACH stage needs its
  own "at max → reset to 0, else → increment" pair — the special/outer wrap
  (e.g. a 24-hour full rollover) does NOT substitute for an inner stage's
  ordinary modulo-cap. Missing an inner stage's cap lets that stage count
  past its valid range (e.g. a BCD tens-digit reaching 4'd10 instead of
  wrapping to 0) — the bit pattern is still a legal N-bit integer, so
  nothing catches it until the reference model diverges after enough cycles.

    WRONG — outer stage correctly capped, an INTERMEDIATE stage is not
    (hour tens-digit "ls_hr" only handles the full 24h wrap, not its own
    0-9 digit wrap at the 09→10 / 19→20 transitions):
      if (ms_hr==2 && ls_hr==3 && <minute/second at max>)
          ls_hr <= 0;                              // only the 24h case
      else if (<minute/second at max> && !(ms_hr==2 && ls_hr==3))
          ls_hr <= ls_hr + 1;                       // no ls_hr==9 check — overflows to 10

    CORRECT — the intermediate stage gets its OWN modulo-cap, checked before
    the general increment, IN ADDITION TO the special outer-wrap case:
      if (ms_hr==2 && ls_hr==3 && <minute/second at max>)
          ls_hr <= 0;                              // special: full 24h wrap
      else if (ls_hr==9 && <minute/second at max> && !(ms_hr==2 && ls_hr==3))
          ls_hr <= 0;                               // ordinary: this digit's own wrap
      else if (<minute/second at max> && ls_hr!=9 && !(ms_hr==2 && ls_hr==3))
          ls_hr <= ls_hr + 1;                        // ordinary: increment

  A clean way to avoid this class of bug entirely: for a packed multi-digit
  counter, prefer ONE priority-ordered if/else-if chain per digit that tests
  progressively fewer lower digits at max (see rtl_for_loop.md / rtl_core.md
  Rule 13 array-order priority) — each arm's guard is "all digits below me
  are at max AND I am at max" (reset me, carry up) down to "all digits below
  me are at max AND I am not" (increment me only) down to "not all digits
  below me are at max" (hold). This structure makes it mechanical to give
  every single digit its own cap instead of hand-deriving each stage's
  guard independently, which is where an inner stage is most likely to be
  silently dropped.

### Rule C9 — Boundary register update
When a data register (counter, waveform, accumulator) reaches its min or max limit
AND a state/direction register must also change, NEVER update both in the same branch.
Use if/else so the boundary cycle only changes the state — the data register updates
resume from the boundary value in the NEXT cycle under the new state.

  WRONG — both update simultaneously (data overflows):
    if (state == 0) begin
      wave <= wave + 1;          // when wave==31: wave becomes 32 (overflow to 0!)
      if (wave == 31) state <= 1;
    end

  CORRECT — state change gates the data update:
    if (state == 0) begin
      if (wave == 31) state <= 1;          // boundary: only state changes
      else            wave <= wave + 1;    // normal: only data changes
    end else begin
      if (wave == 0) state <= 0;           // boundary: only state changes
      else           wave <= wave - 1;     // normal: only data changes
    end

This rule applies to: triangle/sawtooth waveform generators, up/down counters,
ping-pong buffers, any register that reverses direction at a limit.

### Rule C10 — Completion signal persistence
A completion/valid signal (dout_valid, done, data_out, *_valid) that fires when a
multi-cycle operation finishes MUST stay asserted until the next operation begins —
NOT be cleared every clock cycle — unless the IR explicitly marks it as a 1-cycle pulse.

  WRONG — cleared unconditionally every cycle (polling loops miss the pulse):
    always @(posedge clk) begin
      dout_valid <= 0;             // clears every cycle
      if (cnt == 7) begin
        dout_valid <= 1;           // only high for exactly 1 cycle
      end
    end

  CORRECT — stays high until next transaction's first bit:
    always @(posedge clk) begin
      if (din_valid && cnt == 7) begin
        dout_valid <= 1;           // assert on completion
        cnt <= 0;
      end else if (din_valid && dout_valid) begin
        dout_valid <= 0;           // clear when next packet's first bit arrives
        cnt <= cnt + 1;
      end else if (din_valid) begin
        cnt <= cnt + 1;
      end
    end

Check the IR boundary_conditions field — if it documents persistence behavior, follow
it exactly. If absent, default to persistence (stay high) rather than 1-cycle pulse.

FREEZE RULE for serial/packet designs: once dout_valid is asserted (byte complete),
the shift register and counter MUST stop accepting new bits until the next packet gap.
Gate ALL shift and counter increment operations with `!dout_valid`:

  CORRECT:
    if (din_valid && !dout_valid) begin   // freeze when byte is done
        dout_parallel <= {dout_parallel[6:0], din_serial};
        if (cnt == 7) begin
            dout_valid <= 1'b1;
            cnt        <= 4'd0;
        end else begin
            cnt <= cnt + 1'b1;
        end
    end else if (!din_valid) begin
        dout_valid <= 1'b0;               // clear between packets
    end

  WRONG (no freeze — extra clock corrupts the completed byte):
    if (din_valid) begin                  // keeps shifting even when done!
        dout_parallel <= {dout_parallel[6:0], din_serial};
        if (cnt == 7) ...
    end

For serial-to-parallel designs: follow the IR boundary_conditions exactly.
  - If the IR marks dout_valid as persistent → implement persistence (stay high until
    next packet's first bit clears it).
  - If the IR marks dout_valid as a 1-cycle pulse → implement a 1-cycle pulse.
  - If boundary_conditions is absent → default to persistence (stay high), consistent
    with the FREEZE RULE above.

The IR is the authoritative contract between the spec-parsing stage and the RTL stage.
Do NOT override what the IR encodes based on signal name heuristics alone.

  Persistence pattern for serial-to-parallel (when IR specifies persistence):
    if (din_valid && cnt == 7) begin
        dout_valid    <= 1'b1;   // assert on completion
        cnt           <= 4'd0;
        dout_parallel <= {dout_parallel[6:0], din_serial};
    end else if (din_valid && dout_valid) begin
        dout_valid <= 1'b0;      // clear when next packet's first bit arrives
        cnt        <= cnt + 1'b1;
        dout_parallel <= {dout_parallel[6:0], din_serial};
    end else if (din_valid) begin
        cnt           <= cnt + 1'b1;
        dout_parallel <= {dout_parallel[6:0], din_serial};
    end
