### Rule C11 — IEEE 754 mantissa bit-slice extraction
After mantissa multiplication (48-bit product = a_mantissa × b_mantissa), the bit
positions for z_mantissa, guard, round, and sticky depend on product[47]:

  product[47] = 1 (leading 1 at bit 47):
    z_mantissa <= product[47:24]    // 24 bits; z_mantissa[23] = 1 (implicit leading 1)
    guard_bit  <= product[23]
    round_bit  <= product[22]
    sticky     <= |product[21:0]
    z_exponent  = a_exponent + b_exponent - 126

  product[47] = 0 (leading 1 at bit 46):
    z_mantissa <= product[46:23]    // 24 bits; z_mantissa[23] = 1 (implicit leading 1)
    guard_bit  <= product[22]
    round_bit  <= product[21]
    sticky     <= |product[20:0]
    z_exponent  = a_exponent + b_exponent - 127

WRONG (off-by-one — common error — do NOT write these):
  product[47]=1 case: product[46:23]  ← z_mantissa[23]=product[46], fraction wrong
  product[47]=0 case: product[45:22]  ← z_mantissa[23]=product[45], fraction wrong

WHY the off-by-one is fatal: z_mantissa[22:0] forms the IEEE 754 fraction field.
The wrong slice shifts every fraction bit one position, producing completely wrong results.

### Rule C12 — IEEE 754 output assembly and exponent width
Output assembly: z = {z_sign, z_exponent[7:0], z_mantissa[22:0]}
  - Only z_mantissa[22:0] (23 bits) goes into the output — z_mantissa[23] is the
    implicit leading 1 and is discarded.
  - z_exponent MUST be declared wide enough (e.g., 10 bits) so overflow/underflow
    detection works BEFORE truncating to 8 bits for the output.

  WRONG: reg [7:0] z_exponent;  // overflow wraps silently inside the register
  CORRECT: reg [9:0] z_exponent; // detect >= 255 or <= 0 before slicing [7:0]

Special case ordering — check in this order before the normal computation GCAs:
  1. NaN:      a_exponent==255 && a_mantissa!=0  →  z = {1'b0, 8'hFF, 23'h400000}
  2. Infinity: a_exponent==255 && a_mantissa==0  →  z = {z_sign, 8'hFF, 23'h0}
  3. Zero:     a_exponent==0   (denormal)         →  z = {z_sign, 31'b0}
  (same checks for b)
