## Dual-clock design rules
6a. Signals from different clock domains → SEPARATE always blocks (never mix).
6b. Each clock domain has its own always block with its own clock and reset.
6c. CDC synchronizer flip-flops belong to the destination clock's always block.
