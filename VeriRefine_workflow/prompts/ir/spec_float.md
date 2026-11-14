## Additional rules — IEEE 754 floating-point multiplication

### IEEE 754 single-precision floating-point multiplication algorithm

For floating-point multiplier designs where mantissas are stored as 24-bit registers
with the implicit leading 1 at bit 23 (value in [2²³, 2²⁴-1]):

Product bit layout after multiplication:
  product = a_mantissa × b_mantissa  (both inputs ≥ 2²³, so product ≥ 2⁴⁶)
  - product[47]=1: product in [2⁴⁷, 2⁴⁸), leading 1 at bit 47
  - product[47]=0: product in [2⁴⁶, 2⁴⁷), leading 1 at bit 46 (always 1 for normal inputs)

CRITICAL — mantissa and rounding bit extraction (each case has different bit positions):

  Case product[47]=1 (leading 1 is at bit 47):
    z_mantissa <= product[47:24]   ← 24 bits; z_mantissa[23]=product[47]=1 (implicit 1)
    guard_bit  <= product[23]
    round_bit  <= product[22]
    sticky     <= |product[21:0]
    z_exponent  = a_exponent + b_exponent - 126

  Case product[47]=0 (leading 1 is at bit 46):
    z_mantissa <= product[46:23]   ← 24 bits; z_mantissa[23]=product[46]=1 (implicit 1)
    guard_bit  <= product[22]
    round_bit  <= product[21]
    sticky     <= |product[20:0]
    z_exponent  = a_exponent + b_exponent - 127

WRONG (off-by-one — common error — do NOT write these):
  product[47]=1 case: z_mantissa <= product[46:23]  ← bit23=product[46], fraction product[45:23] — WRONG
  product[47]=0 case: z_mantissa <= product[45:22]  ← bit23=product[45], fraction product[44:22] — WRONG

WHY the off-by-one is fatal: z_mantissa[22:0] (the 23-bit IEEE 754 fraction field) is assembled
into the output. The wrong slice drops the implicit leading 1 from z_mantissa[23] and shifts
every fraction bit one position low, producing a completely incorrect result.

Output assembly: z = {z_sign, z_exponent[7:0], z_mantissa[22:0]}
  Only z_mantissa[22:0] is used — z_mantissa[23] (the implicit leading 1) is discarded.
  The output exponent field is z_exponent[7:0], so z_exponent must be stored in a wide enough
  register (e.g. 10 bits) to allow overflow and underflow detection before truncation.

### Cyclic counter rule for multi-cycle float designs
For multi-cycle designs (floating-point units, serial algorithms) that use a counter
to sequence stages, the counter MUST cycle back to 0 after the final step:
- GCA: "counter == FINAL_STEP : counter <= 0"  (not "counter < FINAL_STEP : counter + 1")
- This allows the module to accept and process new inputs continuously.
- CRITICAL — counter=0 is IDLE (no computation). Input must be captured at counter=1.
  Count ALL processing phases: input capture, special-case handling, normalization,
  main computation, rounding, output assembly — each gets its own counter value.
  Counter width = ceil(log2(FINAL_STEP+1)) bits.
