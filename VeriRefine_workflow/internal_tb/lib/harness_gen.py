"""Generate harness.sv for the specification-only (self-checking) ITB."""

from __future__ import annotations

import json
import re
from pathlib import Path

from paths import STIMULUS_MODULE, STIMULUS_SV


# Simulated-time limit.
HARNESS_TIMEOUT_UNITS = 10_000_000


def _plan_ports(plan_path: Path) -> tuple[list[str], list[str]]:
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    iface = plan.get("interface", {})
    inputs = [str(p["name"]) for p in iface.get("inputs", []) if p.get("name")]
    outputs = [str(p["name"]) for p in iface.get("outputs", []) if p.get("name")]
    inputs = [n for n in inputs if n.lower() != "clk"]
    return inputs, outputs


def _input_net(name: str) -> str:
    """Harness net for a DUT input."""
    return "clk" if name.lower() == "clk" else name


def _dut_instance_from_plan(plan_path: Path, out_renames: dict[str, str]) -> list[str]:
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    iface = plan.get("interface", {})
    lines = ["  TopModule dut1 ("]
    conns: list[str] = []
    for section in ("inputs", "outputs"):
        for p in iface.get(section, []):
            name = str(p.get("name", "")).strip()
            if not name:
                continue
            net = out_renames.get(name, name) if section == "outputs" else _input_net(name)
            conns.append(f"    .{name}({net})")
    lines.append(",\n".join(conns))
    lines.append("  );")
    return lines


def _stimulus_instance(
    dut_inputs: list[str],
    dut_outputs: list[str],
    out_renames: dict[str, str],
    *,
    include_clk: bool = True,
    stim_names: dict[str, str] | None = None,
) -> list[str]:
    stim_names = stim_names or {}
    lines = [f"  {STIMULUS_MODULE} stim1 ("]
    conns: list[str] = []
    if include_clk:
        conns.append("    .clk(clk)")
    for n in dut_inputs:
        conns.append(f"    .{n}({n})")
    for o in dut_outputs:
        net = out_renames.get(o, o)
        conns.append(f"    .{stim_names.get(o, o)}({net})")
    lines.append(",\n".join(conns))
    lines.append("  );")
    return lines


_PORT_DECL_RE = re.compile(
    r"\b(input|output)\b\s*(?:reg|wire)?\s*(?:signed\s*)?(?:\[\s*(\d+)\s*:\s*(\d+)\s*\])?\s*"
    r"([A-Za-z_]\w*(?:\s*,\s*(?!input\b|output\b)[A-Za-z_]\w*)*)"
)


def _stimulus_ports(plan_path: Path) -> dict[str, tuple[str, str]]:
    """{name: (direction, msb)} declared by the stimulus module next to the plan."""
    stim = plan_path.parent / STIMULUS_SV
    if not stim.is_file():
        return {}
    text = re.sub(r"/\*.*?\*/|//[^\n]*", " ", stim.read_text(encoding="utf-8"), flags=re.S)
    m = re.search(rf"\bmodule\s+{STIMULUS_MODULE}\b(.*?)\bendmodule\b", text, flags=re.S)
    if not m:
        return {}
    body = re.sub(r"\b(task|function)\b.*?\bend\1\b", "", m.group(1), flags=re.S)
    ports: dict[str, tuple[str, str]] = {}
    for d in _PORT_DECL_RE.finditer(body):
        msb = str(int(d.group(2)) - int(d.group(3))) if d.group(2) else "0"
        for name in re.split(r"\s*,\s*", d.group(4).strip()):
            ports.setdefault(name, (d.group(1), msb))
    return ports


def _infer_width(plan_path: Path, port_name: str) -> str:
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    for section in ("inputs", "outputs"):
        for p in plan.get("interface", {}).get(section, []):
            if p.get("name") == port_name:
                width = str(p.get("width", "1")).strip()
                if width.isdigit():
                    n = int(width)
                    return str(max(0, n - 1))
                m = re.match(r"\[(\d+):(\d+)\]", width)
                if m:
                    return m.group(1)
                if width == "1":
                    return "0"
                # Symbolic width ("N", "[N-1:0]"): the stimulus module that drives or
                # reads this net declares the concrete width.
                return _stimulus_ports(plan_path).get(port_name, ("", "0"))[1]
    return "0"


def _wire_declarations(
    plan_path: Path,
    dut_inputs: list[str],
    dut_outputs: list[str],
) -> list[str]:
    wire_lines: list[str] = []
    for n in dut_inputs:
        hi = _infer_width(plan_path, n)
        if hi == "0":
            wire_lines.append(f"  wire {n};")
        else:
            wire_lines.append(f"  wire [{hi}:0] {n};")
    for o in dut_outputs:
        hi = _infer_width(plan_path, o)
        wire_lines.append(f"  wire [{hi}:0] {o};")
    return wire_lines


def _timeout_block(timeout_units: int = HARNESS_TIMEOUT_UNITS, *, dut_outputs: list[str] | None = None) -> list[str]:
    lines = [
        "  initial begin",
        f"    #{timeout_units};",
    ]
    if dut_outputs:
        for o in dut_outputs:
            lines.append(
                f'    if (errors_{o}) $display("Hint: Output \'%s\' has %0d mismatches. First mismatch occurred at time %0d.", "{o}", errors_{o}, errortime_{o});'
            )
            lines.append(
                f'    else $display("Hint: Output \'%s\' has no mismatches.", "{o}");'
            )
        lines.extend(
            [
                "    if (errors == 0) begin",
                '      $display("INTERNAL_TB_PASS");',
                '      $display("TEST_PASS");',
                "    end else begin",
                '      $display("INTERNAL_TB_FAIL");',
                '      $display("TEST_FAIL");',
                "    end",
                '    $display("Hint: Total mismatched samples is %1d out of %1d samples", errors, clocks);',
                '    $display("Simulation finished at %0d ps", $time);',
                '    $display("Mismatches: %1d in %1d samples", errors, clocks);',
            ]
        )
    lines.extend(
        [
            '    $display("TIMEOUT");',
            '    $display("TEST_FAIL");',
            "    $finish;",
            "  end",
            "",
        ]
    )
    return lines


def generate_self_check_harness(
    *,
    plan_path: Path,
    timeout_units: int = HARNESS_TIMEOUT_UNITS,
) -> str:
    """Self-check harness: the stimulus performs all checks (no RefModule)."""
    dut_inputs, dut_outputs = _plan_ports(plan_path)
    if not dut_outputs:
        raise ValueError("Plan has no DUT outputs")

    out_renames = {o: o for o in dut_outputs}
    stim_names: dict[str, str] = {}
    wires = _wire_declarations(plan_path, dut_inputs, dut_outputs)
    if "clk" in dut_outputs:
        # A DUT that generates a clock output named clk collides with the harness clock.
        plan_names = set(dut_inputs) | set(dut_outputs)
        spare = [n for n, (d, _) in _stimulus_ports(plan_path).items()
                 if d == "input" and n != "clk" and n not in plan_names]
        if len(spare) != 1:
            raise ValueError(
                "DUT output 'clk' collides with the harness clock and the stimulus "
                f"has no single spare input to receive it (found {spare})"
            )
        out_renames["clk"] = "clk_dut"
        stim_names["clk"] = spare[0]
        wires = [w.replace(" clk;", " clk_dut;") if w.endswith(" clk;") else w for w in wires]
    stim_inst = _stimulus_instance(dut_inputs, dut_outputs, out_renames, stim_names=stim_names)
    dut_inst = _dut_instance_from_plan(plan_path, out_renames)

    lines = [
        "// Auto-generated self-check harness (no RefModule).",
        "// Generated by VeriRefine_workflow/runners/verirefine.py",
        "// Target: iverilog -g2012",
        "",
        "module tb();",
        "",
        "  reg clk;",
        *wires,
        "",
        "  initial begin",
        "    clk = 1'b0;",
        "    forever #5 clk = ~clk;",
        "  end",
        "",
        *stim_inst,
        *dut_inst,
        "",
        *_timeout_block(timeout_units),
        "endmodule",
        "",
    ]
    return "\n".join(lines)
