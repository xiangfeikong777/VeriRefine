### Rule C6 — Valid/ready handshake
This rule applies ONLY when the module has BOTH a valid OUTPUT and a dedicated
ready INPUT port (e.g., res_valid + res_ready, rx_valid + rx_ready).
Designs with only a valid/done output and NO ready input are NOT subject to this rule.

When BOTH valid and ready ports exist:
  - The VALID signal is CLEARED when BOTH valid AND ready are high simultaneously.
  - Use the dedicated READY input (res_ready, rx_ready, …) to clear valid — never
    use an "operation start" signal (opn_valid, i_en, …) as a substitute for ready.

  CORRECT: if (res_valid && res_ready) res_valid <= 0;
  WRONG:   if (res_valid && opn_valid) res_valid <= 0;   // opn_valid ≠ res_ready

  NOT applicable: designs where the completion signal is a 1-cycle pulse with no
                  corresponding ready/acknowledge input. Only apply this rule when the
                  spec explicitly describes a valid/ready handshake pair.
