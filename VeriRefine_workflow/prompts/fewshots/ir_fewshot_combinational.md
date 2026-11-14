# Few-shot example — Combinational design (range_flag)

## Spec
Please act as a professional Verilog designer.

Implement a module that classifies a 5-bit level reading into one of three bands.

Module name:
    range_flag
Input ports:
    level [4:0]: 5-bit input value to classify.
Output ports:
    below_min: 1-bit flag for the low band.
    in_range: 1-bit flag for the operating band.
    above_max: 1-bit flag for the high band.

Implementation:
The level input is mapped onto three bands by two fixed thresholds, using combinational logic.
- below_min goes high when level < 10, in_range goes high when level is between 10 and 20 inclusive, and above_max goes high when level > 20.

Output Encoding: exactly one of the three flags is high for every input value.

## IR
{
  "module_name": "range_flag",
  "input_signals": [
    { "specs": {"signal_name": "level", "direction": "input", "data_type": "wire", "width": 5} }
  ],
  "output_signals": [
    {
      "specs": {"signal_name": "below_min", "direction": "output", "data_type": "wire", "width": 1},
      "hardware_type": {"logic_style": "combinational", "clock_domain": null, "reset_behavior": null},
      "guarded_commands": [
        {
            "condition": "level < 10",
            "action": "below_min = 1",
            "spec_citation": "below_min goes high when level < 10, in_range goes high when level is between 10 and 20 inclusive, and above_max goes high when level > 20."
          },
          {
            "condition": "!(level < 10)",
            "action": "below_min = 0",
            "spec_citation": "Output Encoding: exactly one of the three flags is high for every input value."
          }
      ]
    },
    {
      "specs": {"signal_name": "in_range", "direction": "output", "data_type": "wire", "width": 1},
      "hardware_type": {"logic_style": "combinational", "clock_domain": null, "reset_behavior": null},
      "guarded_commands": [
        {
            "condition": "level >= 10 && level <= 20",
            "action": "in_range = 1",
            "spec_citation": "below_min goes high when level < 10, in_range goes high when level is between 10 and 20 inclusive, and above_max goes high when level > 20."
          },
          {
            "condition": "!(level >= 10 && level <= 20)",
            "action": "in_range = 0",
            "spec_citation": "Output Encoding: exactly one of the three flags is high for every input value."
          }
      ]
    },
    {
      "specs": {"signal_name": "above_max", "direction": "output", "data_type": "wire", "width": 1},
      "hardware_type": {"logic_style": "combinational", "clock_domain": null, "reset_behavior": null},
      "guarded_commands": [
        {
            "condition": "level > 20",
            "action": "above_max = 1",
            "spec_citation": "below_min goes high when level < 10, in_range goes high when level is between 10 and 20 inclusive, and above_max goes high when level > 20."
          },
          {
            "condition": "!(level > 20)",
            "action": "above_max = 0",
            "spec_citation": "Output Encoding: exactly one of the three flags is high for every input value."
          }
      ]
    }
  ],
  "internal_signals": []
}
