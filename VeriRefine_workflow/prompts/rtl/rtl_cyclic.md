### Rule C7 — Cyclic counters for multi-cycle designs
When a design uses a counter to sequence a multi-cycle operation, the counter MUST
wrap back to 0 after the last step so the module can accept new inputs continuously:

  CORRECT:
    if (counter == MAX_STEP) counter <= 0;
    else                     counter <= counter + 1;

  WRONG:
    if (counter < MAX_STEP) counter <= counter + 1;  // counter stalls at MAX_STEP

  CRITICAL — counter=0 is IDLE, never capture input there:
  Input registers (mantissa, exponent, dividend, etc.) MUST be captured at counter=1,
  NOT counter=0. When the counter wraps from MAX_STEP back to 0, counter=0 is a
  safe gap before counter=1 captures the next input. If you capture at counter=0,
  the new input immediately overwrites the pipeline state the instant the counter wraps,
  producing undefined (X) output on the current computation.
  CORRECT: if (counter == 1) { capture inputs }
  WRONG:   if (counter == 0) { capture inputs }  ← fires immediately after every wrap
