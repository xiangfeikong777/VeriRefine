"""Extract structured LLM outputs from fenced markdown responses."""

from __future__ import annotations

import json
import re

from stimulus_lint import detect_truncation


class ResponseExtractError(ValueError):
    pass


_FENCE_RE = re.compile(
    r"```(?:json|systemverilog|verilog|sv)?\s*\n(.*?)```",
    re.DOTALL | re.IGNORECASE,
)


def _strip_leading_fence(text: str) -> str:
    """Drop a leaked opening markdown fence when the closing fence is missing."""
    out = text.strip()
    out = re.sub(r"^```(?:json|systemverilog|verilog|sv)?\s*\n?", "", out, flags=re.I)
    out = re.sub(r"\n?```\s*$", "", out)
    return out.strip()


def extract_fenced_block(text: str, *, expect: str) -> str:
    blocks = [m.group(1).strip() for m in _FENCE_RE.finditer(text)]
    if not blocks:
        stripped = _strip_leading_fence(text)
        if expect == "json" and stripped.startswith("{"):
            return stripped
        if expect == "systemverilog" and "module " in stripped:
            return stripped
        raise ResponseExtractError(
            f"No ```{expect}``` code fence found in LLM response."
        )

    if expect == "json":
        for block in blocks:
            try:
                json.loads(block)
                return block
            except json.JSONDecodeError:
                continue
        raise ResponseExtractError("No valid JSON object found in fenced blocks.")

    for block in blocks:
        if re.search(r"\bmodule\s+\w+", block):
            return block
    raise ResponseExtractError("No SystemVerilog module found in fenced blocks.")


def extract_json_plan(text: str) -> str:
    body = extract_fenced_block(text, expect="json")
    json.loads(body)  # validate
    return body + ("\n" if not body.endswith("\n") else "")


def extract_stimulus_sv(text: str, *, module_name: str = "itb_stimulus") -> str:
    body = extract_fenced_block(text, expect="systemverilog")
    if not re.search(rf"\bmodule\s+{re.escape(module_name)}\b", body):
        raise ResponseExtractError(f"Expected module {module_name} in stimulus output.")
    if not re.search(r"\bendmodule\b", body) and not detect_truncation(body):
        body = body.rstrip() + "\nendmodule"
    return body + ("\n" if not body.endswith("\n") else "")
