# RTL few-shot example — Sequential with async reset + internal regs (triad_sum)

## IR (abridged)
{
  "module_name": "triad_sum",
  "input_signals": [
    {"specs": {"signal_name": "clk",          "direction": "input", "data_type": "wire", "width": 1}, ...},
    {"specs": {"signal_name": "rst_n",        "direction": "input", "data_type": "wire", "width": 1}, ...},
    {"specs": {"signal_name": "sample_in",    "direction": "input", "data_type": "wire", "width": 6}, ...},
    {"specs": {"signal_name": "sample_valid", "direction": "input", "data_type": "wire", "width": 1}, ...}
  ],
  "output_signals": [
    {
      "specs": {"signal_name": "sum_ready", "direction": "output", "data_type": "reg", "width": 1},
      "hardware_type": {"logic_style": "sequential",
                        "clock_domain": {"clock": "clk", "edge": "rising"},
                        "reset_behavior": {"reset_signal": "rst_n", "reset_value": 0, "type": "asynchronous"}},
      "guarded_commands": [
        {"condition": "!rst_n", "action": "sum_ready <= 0"},
        {"condition": "sample_valid && cnt == 2'b10", "action": "sum_ready <= 1"},
        {"condition": "true", "action": "sum_ready <= 0"}
      ]
    },
    {
      "specs": {"signal_name": "sum_out", "direction": "output", "data_type": "reg", "width": 8},
      "hardware_type": {"logic_style": "sequential",
                        "clock_domain": {"clock": "clk", "edge": "rising"},
                        "reset_behavior": {"reset_signal": "rst_n", "reset_value": 0, "type": "asynchronous"}},
      "guarded_commands": [
        {"condition": "!rst_n", "action": "sum_out <= 0"},
        {"condition": "sample_valid && cnt == 2'b10", "action": "sum_out <= acc + sample_in"}
      ]
    }
  ],
  "internal_signals": [
    {
      "specs": {"signal_name": "cnt", "direction": "internal", "data_type": "reg", "width": 2},
      "hardware_type": {"logic_style": "sequential",
                        "clock_domain": {"clock": "clk", "edge": "rising"},
                        "reset_behavior": {"reset_signal": "rst_n", "reset_value": 0, "type": "asynchronous"}},
      "guarded_commands": [
        {"condition": "!rst_n", "action": "cnt <= 0"},
        {"condition": "sample_valid && cnt != 2'b10", "action": "cnt <= cnt + 1"},
        {"condition": "sample_valid && cnt == 2'b10", "action": "cnt <= 0"}
      ]
    },
    {
      "specs": {"signal_name": "acc", "direction": "internal", "data_type": "reg", "width": 8},
      "hardware_type": {"logic_style": "sequential",
                        "clock_domain": {"clock": "clk", "edge": "rising"},
                        "reset_behavior": {"reset_signal": "rst_n", "reset_value": 0, "type": "asynchronous"}},
      "guarded_commands": [
        {"condition": "!rst_n", "action": "acc <= 0"},
        {"condition": "sample_valid && cnt != 2'b10", "action": "acc <= acc + sample_in"},
        {"condition": "sample_valid && cnt == 2'b10", "action": "acc <= 0"}
      ]
    }
  ]
}

## Verilog
`timescale 1ns/1ns
module triad_sum(
    input             clk,
    input             rst_n,
    input      [5:0]  sample_in,
    input             sample_valid,
    output reg        sum_ready,
    output reg [7:0]  sum_out
);
    reg [1:0] cnt;
    reg [7:0] acc;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            cnt       <= 2'b00;
            acc       <= 8'd0;
            sum_out   <= 8'd0;
            sum_ready <= 1'b0;
        end else begin
            sum_ready <= 1'b0;
            if (sample_valid) begin
                if (cnt == 2'b10) begin
                    sum_out   <= acc + sample_in;
                    sum_ready <= 1'b1;
                    acc       <= 8'd0;
                    cnt       <= 2'b00;
                end else begin
                    acc <= acc + sample_in;
                    cnt <= cnt + 1'b1;
                end
            end
        end
    end
endmodule
