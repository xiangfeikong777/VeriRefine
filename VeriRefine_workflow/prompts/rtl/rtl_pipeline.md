### Rule C4 — Pipeline enable timing
If the design is pipelined, the output enable signal (valid_out, done,
out_en, etc.) must be delayed by EXACTLY the same number of clock cycles
as the data path from input to output.

Count pipeline stages explicitly:
  Stage 1: input registers
  Stage 2: first level computation (partial products, partial sums, …)
  Stage N: final output register

Then use a shift register of that EXACT depth N for the enable signal:
  reg [N-1:0] en_pipe;
  assign output_en = en_pipe[N-1];
  en_pipe <= {en_pipe[N-2:0], input_en};   // shift left each cycle

Example for a 3-stage pipeline (N=3):
  reg [2:0] en_out_reg;                 // 3-bit, NOT 2-bit
  assign en_out = en_out_reg[2];        // bit 2, NOT bit 1
  en_out_reg <= {en_out_reg[1:0], en_in};

### Rule C8 — Dependent pipeline stages require separate always blocks
For any pipelined design where stage K+1 uses the carry, overflow bit, or computed
value from stage K, stages K and K+1 MUST be in SEPARATE always @(posedge clk) blocks.

With non-blocking assignment (<=), reading a register that is ALSO being updated
in the SAME always block reads the OLD (stale) value — not the newly computed value.

  WRONG — both stages in one always block (carry is stale):
    always @(posedge clk) begin
      sum0 <= a_in[7:0] + b_in[7:0];             // written this cycle
      sum1 <= a_r[15:8] + b_r[15:8] + sum0[8];   // reads OLD sum0[8]!
    end

  CORRECT — each dependent stage in its own always block:
    always @(posedge clk) begin sum0 <= a_in[7:0] + b_in[7:0]; end
    always @(posedge clk) begin sum1 <= a_r[15:8] + b_r[15:8] + sum0[8]; end
    // sum0[8] here is the REGISTERED value from the previous cycle — correct!

Rule: count the number of dependent stages N. Write N separate always blocks.

## Pipelined adder final-stage rule
For pipelined carry-ripple adders:
The FINAL partial sum (sum_K) and the output result assembly MUST be in the SAME
always block. If they are in separate always blocks both triggered by en_pipe[K-1],
the result reads the OLD (stale) sum_K from the previous pipeline pass.

  WRONG — separate always blocks (result reads stale sum_K)
  (example: 32-bit operands added in four 8-bit chunks, final chunk = stage 4):
    always @(posedge clk) begin  // block A
      if (en_pipe[3]) sum3 <= a_r2[31:24] + b_r2[31:24] + sum2[8];
    end
    always @(posedge clk) begin  // block B — reads OLD sum3!
      if (en_pipe[3]) result <= {sum3[8], sum3[7:0], sum2[7:0], sum1[7:0], sum0[7:0]};
    end

  CORRECT — same always block, using the arithmetic expression inline:
    always @(posedge clk or negedge rst_n) begin
      if (!rst_n) begin sum3 <= 0; result <= 0; out_en <= 0; end
      else if (en_pipe[3]) begin
        sum3   <= {1'b0, a_r2[31:24]} + {1'b0, b_r2[31:24]} + sum2[8];
        result <= {{1'b0, a_r2[31:24]} + {1'b0, b_r2[31:24]} + sum2[8],
                   sum2[7:0], sum1[7:0], sum0[7:0]};
        out_en <= 1'b1;
      end else out_en <= 1'b0;
    end

The arithmetic expression is written twice (once for sum3, once inline in result).
This is correct and necessary — do NOT read the sum3 register in the result assignment.
