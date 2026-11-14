# Few-shot example — Sequential design with asynchronous reset (triad_sum)

## Spec
Please act as a professional verilog designer.

Implement a module that sums a serial stream of 6-bit samples. sample_valid goes high before the first sample arrives. After every 3rd valid sample, sum_out presents the sum of those 3 samples and sum_ready pulses high for exactly one cycle.

Module name:
    triad_sum
Input ports:
    clk: Clock.
    rst_n: asynchronous active-low reset.
    sample_in[5:0]: input sample, 6 bits wide.
    sample_valid: high while sample_in carries a valid sample.
Output ports:
    sum_ready: pulses high when a 3-sample sum is presented.
    sum_out[7:0]: accumulated sum, 8 bits wide.

Implementation:
When sample_valid is 1, sample_in carries a valid sample. Add up three valid samples and present the total on sum_out.
Nothing is presented while fewer than three samples have arrived. Together with sum_out, sum_ready pulses high for one cycle.
sum_ready is high only in the cycle where sum_out presents a 3-sample total; at all other times it stays 0.

## IR
{
  "module_name": "triad_sum",
  "input_signals": [
    { "specs": {"signal_name": "clk",          "direction": "input", "data_type": "wire", "width": 1} },
    { "specs": {"signal_name": "rst_n",        "direction": "input", "data_type": "wire", "width": 1} },
    { "specs": {"signal_name": "sample_in",    "direction": "input", "data_type": "wire", "width": 6} },
    { "specs": {"signal_name": "sample_valid", "direction": "input", "data_type": "wire", "width": 1} }
  ],
  "output_signals": [
    {
      "specs": {"signal_name": "sum_ready", "direction": "output", "data_type": "reg", "width": 1},
      "hardware_type": {
        "logic_style": "sequential",
        "clock_domain": {"clock": "clk", "edge": "rising"},
        "reset_behavior": {"reset_signal": "rst_n", "reset_value": 0, "type": "asynchronous"}
      },
      "guarded_commands": [
        {
            "condition": "!rst_n",
            "action": "sum_ready <= 0",
            "spec_citation": "rst_n: asynchronous active-low reset."
          },
          {
            "condition": "sample_valid && cnt == 2'b10",
            "action": "sum_ready <= 1",
            "spec_citation": "Together with sum_out, sum_ready pulses high for one cycle."
          },
          {
            "condition": "true",
            "action": "sum_ready <= 0",
            "spec_citation": "sum_ready is high only in the cycle where sum_out presents a 3-sample total; at all other times it stays 0."
          }
      ]
    },
    {
      "specs": {"signal_name": "sum_out", "direction": "output", "data_type": "reg", "width": 8},
      "hardware_type": {
        "logic_style": "sequential",
        "clock_domain": {"clock": "clk", "edge": "rising"},
        "reset_behavior": {"reset_signal": "rst_n", "reset_value": 0, "type": "asynchronous"}
      },
      "guarded_commands": [
        {
            "condition": "!rst_n",
            "action": "sum_out <= 0",
            "spec_citation": "rst_n: asynchronous active-low reset."
          },
          {
            "condition": "sample_valid && cnt == 2'b10",
            "action": "sum_out <= acc + sample_in",
            "spec_citation": "Add up three valid samples and present the total on sum_out."
          }
      ]
    }
  ],
  "internal_signals": [
    {
      "specs": {"signal_name": "cnt", "direction": "internal", "data_type": "reg", "width": 2},
      "hardware_type": {
        "logic_style": "sequential",
        "clock_domain": {"clock": "clk", "edge": "rising"},
        "reset_behavior": {"reset_signal": "rst_n", "reset_value": 0, "type": "asynchronous"}
      },
      "guarded_commands": [
        {
            "condition": "!rst_n",
            "action": "cnt <= 0",
            "spec_citation": "rst_n: asynchronous active-low reset."
          },
          {
            "condition": "sample_valid && cnt != 2'b10",
            "action": "cnt <= cnt + 1",
            "spec_citation": "After every 3rd valid sample, sum_out presents the sum of those 3 samples and sum_ready pulses high for exactly one cycle."
          },
          {
            "condition": "sample_valid && cnt == 2'b10",
            "action": "cnt <= 0",
            "spec_citation": "After every 3rd valid sample, sum_out presents the sum of those 3 samples and sum_ready pulses high for exactly one cycle."
          }
      ]
    },
    {
      "specs": {"signal_name": "acc", "direction": "internal", "data_type": "reg", "width": 8},
      "hardware_type": {
        "logic_style": "sequential",
        "clock_domain": {"clock": "clk", "edge": "rising"},
        "reset_behavior": {"reset_signal": "rst_n", "reset_value": 0, "type": "asynchronous"}
      },
      "guarded_commands": [
        {
            "condition": "!rst_n",
            "action": "acc <= 0",
            "spec_citation": "rst_n: asynchronous active-low reset."
          },
          {
            "condition": "sample_valid && cnt != 2'b10",
            "action": "acc <= acc + sample_in",
            "spec_citation": "Add up three valid samples and present the total on sum_out."
          },
          {
            "condition": "sample_valid && cnt == 2'b10",
            "action": "acc <= 0",
            "spec_citation": "After every 3rd valid sample, sum_out presents the sum of those 3 samples and sum_ready pulses high for exactly one cycle."
          }
      ]
    }
  ],
  "boundary_conditions": [
    {
      "signal_name": "cnt",
      "limit_value": 2,
      "behavior": "When cnt == 2'b10 and sample_valid is high: sum_out and sum_ready are updated, acc is reset to 0, cnt wraps back to 0."
    }
  ]
}
