"""Small Verilog parsing helpers used by ITB acceptance checks."""

from __future__ import annotations

import re

_LOCALPARAM_INT_RE = re.compile(
    r"\blocalparam\s+(?:integer\s+|int\s+)?(\w+)\s*=\s*(\d+)\s*;"
)


def parse_localparam_ints(verilog_text: str) -> dict[str, int]:
    """{name: value} for localparams assigned a plain integer literal."""
    return {n: int(v) for n, v in _LOCALPARAM_INT_RE.findall(verilog_text)}
