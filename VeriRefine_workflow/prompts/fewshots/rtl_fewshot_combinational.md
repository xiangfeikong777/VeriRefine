# RTL few-shot example — Combinational (range_flag)

## IR (abridged)
{
  "module_name": "range_flag",
  "input_signals": [
    {"specs": {"signal_name": "level", "direction": "input", "data_type": "wire", "width": 5}, ...}
  ],
  "output_signals": [
    {
      "specs": {"signal_name": "below_min", "direction": "output", "data_type": "wire", "width": 1},
      "hardware_type": {"logic_style": "combinational", "clock_domain": null, "reset_behavior": null},
      "guarded_commands": [
        {"condition": "level < 10", "action": "below_min = 1"},
        {"condition": "!(level < 10)", "action": "below_min = 0"}
      ]
    },
    {
      "specs": {"signal_name": "in_range", "direction": "output", "data_type": "wire", "width": 1},
      "hardware_type": {"logic_style": "combinational", "clock_domain": null, "reset_behavior": null},
      "guarded_commands": [
        {"condition": "level >= 10 && level <= 20", "action": "in_range = 1"},
        {"condition": "!(level >= 10 && level <= 20)", "action": "in_range = 0"}
      ]
    },
    {
      "specs": {"signal_name": "above_max", "direction": "output", "data_type": "wire", "width": 1},
      "hardware_type": {"logic_style": "combinational", "clock_domain": null, "reset_behavior": null},
      "guarded_commands": [
        {"condition": "level > 20", "action": "above_max = 1"},
        {"condition": "!(level > 20)", "action": "above_max = 0"}
      ]
    }
  ],
  "internal_signals": []
}

## Verilog
`timescale 1ns/1ns
module range_flag(
    input  [4:0] level,
    output       below_min,
    output       in_range,
    output       above_max
);
    assign below_min = (level < 10);
    assign in_range  = (level >= 10) && (level <= 20);
    assign above_max = (level > 20);
endmodule
