# Few-shot examples — FSM designs
# Example A: Moore FSM — output depends only on current state (lamp_ctrl)
# Example B: Mealy FSM — output depends on current state + input (coin_vend)
#
# FSM pattern (no special sections — plain signals + parameters):
#   1. Every state is declared in "parameters" with "localparam": true and an
#      EXPLICIT integer encoding value (binary: 0,1,2,...; one-hot: 1,2,4,8,...).
#   2. The state register is an ordinary internal sequential signal; each of its
#      guarded commands is ONE transition. Cover every state for every input value.
#   3. reset_behavior.reset_value is the reset state's NAME (a declared parameter).
#   4. Outputs are combinational decodes of the state (Moore) or of
#      state + input (Mealy).

# Example A: Moore FSM (lamp_ctrl)

## Spec
Please act as a professional Verilog designer.

Implement a module of a lamp controller that cycles through three brightness levels on button presses.

Module name:
    lamp_ctrl

Input ports:
    clk: Clock.
    rst_n: Active-low reset.
    btn: 1-bit input signal; a 1 advances the controller to the next brightness level.

Output ports:
    level: 2-bit output signal giving the current brightness level.

Internal logic:
    The controller has three states:
    OFF: The lamp is off and level is 0.
    LOW: The lamp is at low brightness and level is 1.
    HIGH: The lamp is at high brightness and level is 2.

Implementation:
    -FSM Design: when btn is 1 at a rising clock edge the controller advances OFF -> LOW -> HIGH -> OFF; when btn is 0 it stays in the current state.

    -Output: The level output depends only on the current state.

    -Reset: while rst_n is low the controller returns to the OFF state.

## IR
{
  "module_name": "lamp_ctrl",
  "parameters": [
    { "name": "OFF",  "default": 0, "localparam": true },
    { "name": "LOW",  "default": 1, "localparam": true },
    { "name": "HIGH", "default": 2, "localparam": true }
  ],
  "input_signals": [
    { "specs": {"signal_name": "clk",   "direction": "input", "data_type": "wire", "width": 1} },
    { "specs": {"signal_name": "rst_n", "direction": "input", "data_type": "wire", "width": 1} },
    { "specs": {"signal_name": "btn",   "direction": "input", "data_type": "wire", "width": 1} }
  ],
  "output_signals": [
    {
      "specs": {"signal_name": "level", "direction": "output", "data_type": "wire", "width": 2},
      "hardware_type": {"logic_style": "combinational", "clock_domain": null, "reset_behavior": null},
      "guarded_commands": [
        {
          "condition": "state == LOW",
          "action": "level = 1",
          "spec_citation": "LOW: The lamp is at low brightness and level is 1."
        },
        {
          "condition": "state == HIGH",
          "action": "level = 2",
          "spec_citation": "HIGH: The lamp is at high brightness and level is 2."
        },
        {
          "condition": "true",
          "action": "level = 0",
          "spec_citation": "OFF: The lamp is off and level is 0."
        }
      ]
    }
  ],
  "internal_signals": [
    {
      "specs": {"signal_name": "state", "direction": "internal", "data_type": "reg", "width": 2},
      "hardware_type": {
        "logic_style": "sequential",
        "clock_domain": {"clock": "clk", "edge": "rising"},
        "reset_behavior": {"reset_signal": "rst_n", "reset_value": "OFF", "type": "synchronous"}
      },
      "guarded_commands": [
        {"condition": "!rst_n",                    "action": "state <= OFF",  "spec_citation": "-Reset: while rst_n is low the controller returns to the OFF state."},
        {"condition": "state == OFF && btn == 1",  "action": "state <= LOW",  "spec_citation": "when btn is 1 at a rising clock edge the controller advances OFF -> LOW -> HIGH -> OFF; when btn is 0 it stays in the current state."},
        {"condition": "state == OFF && btn == 0",  "action": "state <= OFF",  "spec_citation": "when btn is 1 at a rising clock edge the controller advances OFF -> LOW -> HIGH -> OFF; when btn is 0 it stays in the current state."},
        {"condition": "state == LOW && btn == 1",  "action": "state <= HIGH", "spec_citation": "when btn is 1 at a rising clock edge the controller advances OFF -> LOW -> HIGH -> OFF; when btn is 0 it stays in the current state."},
        {"condition": "state == LOW && btn == 0",  "action": "state <= LOW",  "spec_citation": "when btn is 1 at a rising clock edge the controller advances OFF -> LOW -> HIGH -> OFF; when btn is 0 it stays in the current state."},
        {"condition": "state == HIGH && btn == 1", "action": "state <= OFF",  "spec_citation": "when btn is 1 at a rising clock edge the controller advances OFF -> LOW -> HIGH -> OFF; when btn is 0 it stays in the current state."},
        {"condition": "state == HIGH && btn == 0", "action": "state <= HIGH", "spec_citation": "when btn is 1 at a rising clock edge the controller advances OFF -> LOW -> HIGH -> OFF; when btn is 0 it stays in the current state."}
      ]
    }
  ]
}

# Example B: Mealy FSM — output guard uses TRANSITION CONDITION (state + input)
# Key difference from Moore: output is asserted WHILE IN the penultimate state
# AND seeing the triggering input, NOT after arriving in the accepting state.
# Spec cue: the output must accompany the triggering input, not follow it.

## Spec (abridged Mealy example)
Implement a Mealy FSM for a vending gate that opens after two coins.
Output open_gate is 1 simultaneously with the second coin.

Module name: coin_vend
Input ports:
    clk: Clock signal.
    rst: Synchronous reset, active high.
    coin: 1-bit input; 1 for one cycle when a coin is inserted.
Output ports:
    open_gate: 1 exactly when the second coin arrives; 0 otherwise.

## IR
{
  "module_name": "coin_vend",
  "parameters": [
    { "name": "EMPTY", "default": 0, "localparam": true },
    { "name": "ONE",   "default": 1, "localparam": true }
  ],
  "input_signals": [
    { "specs": {"signal_name": "clk",  "direction": "input", "data_type": "wire", "width": 1} },
    { "specs": {"signal_name": "rst",  "direction": "input", "data_type": "wire", "width": 1} },
    { "specs": {"signal_name": "coin", "direction": "input", "data_type": "wire", "width": 1} }
  ],
  "output_signals": [
    {
      "specs": {"signal_name": "open_gate", "direction": "output", "data_type": "wire", "width": 1},
      "hardware_type": {"logic_style": "combinational", "clock_domain": null, "reset_behavior": null},
      "guarded_commands": [
        {
          "condition": "state == ONE && coin == 1",
          "action": "open_gate = 1",
          "spec_citation": "Output open_gate is 1 simultaneously with the second coin."
        },
        {
          "condition": "true",
          "action": "open_gate = 0",
          "spec_citation": "Output open_gate is 1 simultaneously with the second coin."
        }
      ]
    }
  ],
  "internal_signals": [
    {
      "specs": {"signal_name": "state", "direction": "internal", "data_type": "reg", "width": 1},
      "hardware_type": {
        "logic_style": "sequential",
        "clock_domain": {"clock": "clk", "edge": "rising"},
        "reset_behavior": {"reset_signal": "rst", "reset_value": "EMPTY", "type": "synchronous"}
      },
      "guarded_commands": [
        {"condition": "rst",                          "action": "state <= EMPTY", "spec_citation": "Synchronous reset, active high."},
        {"condition": "state == EMPTY && coin == 1",  "action": "state <= ONE",   "spec_citation": "Implement a Mealy FSM for a vending gate that opens after two coins."},
        {"condition": "state == EMPTY && coin == 0",  "action": "state <= EMPTY", "spec_citation": "Implement a Mealy FSM for a vending gate that opens after two coins."},
        {"condition": "state == ONE && coin == 1",    "action": "state <= EMPTY", "spec_citation": "Output open_gate is 1 simultaneously with the second coin."},
        {"condition": "state == ONE && coin == 0",    "action": "state <= ONE",   "spec_citation": "Implement a Mealy FSM for a vending gate that opens after two coins."}
      ]
    }
  ]
}
