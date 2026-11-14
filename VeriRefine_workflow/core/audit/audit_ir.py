"""audit_ir.py — Audits an RTLLM signal-level IR JSON against its source
design_description.txt.
"""

import json
import re
import sys
from pathlib import Path

_HERE     = Path(__file__).parent.parent  # core/
_PIPELINE = _HERE.parent  # VeriRefine_workflow/
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_PIPELINE))

from ._audit_common import (
    load_json, load_text, normalize_ws,
    all_ir_signals, iter_citations, ParsedSpec,
    layer1_soundness, layer2_completeness,
)
from ._audit_layer3 import layer3_consistency
from ._audit_layer4 import layer4_fsm_integrity
from ._audit_rtl_rules import layer5_rtl_rules


# --- Metrics builder ---

def build_metrics(ir: dict, spec: ParsedSpec) -> dict:
    ir_signal_names = set(all_ir_signals(ir).keys())
    fsm_states = spec.fsm_state_candidates()
    sentences = spec.sentences()

    _m_parts = []
    for _key in ("input_signals", "output_signals", "internal_signals"):
        for _sig in ir.get(_key, []):
            for _cmd in _sig.get("guarded_commands", []):
                _m_parts.append(_cmd.get("condition", ""))
                _m_parts.append(_cmd.get("action", ""))
    all_gca_text = " ".join(_m_parts)
    covered_states = {s for s in fsm_states
                      if re.search(rf"\b{re.escape(s)}\b", all_gca_text)}

    all_citation_text = normalize_ws(" ".join(c for _, _, _, c in iter_citations(ir)))
    cited_count = sum(
        1 for s in sentences
        if normalize_ws(s) in all_citation_text
        or any(normalize_ws(c) in normalize_ws(s)
               for _, _, _, c in iter_citations(ir))
    )
    score = cited_count / len(sentences) if sentences else 1.0

    total_cmds = sum(
        len(sig.get("guarded_commands", []))
        for key in ("input_signals", "output_signals", "internal_signals")
        for sig in ir.get(key, [])
    )

    state_param_count = sum(
        1 for p in ir.get("parameters", [])
        if isinstance(p, dict) and p.get("localparam") is True
    )

    return {
        "signals_in_spec": len(spec.all_port_names),
        "signals_in_ir": len(ir_signal_names),
        "input_signals_count": len(ir.get("input_signals", [])),
        "output_signals_count": len(ir.get("output_signals", [])),
        "internal_signals_count": len(ir.get("internal_signals", [])),
        "fsm_states_detected": len(fsm_states),
        "fsm_states_covered": len(covered_states),
        "fsm_states_list": sorted(fsm_states),
        "sentences_total": len(sentences),
        "sentences_cited": cited_count,
        "coverage_score": round(score, 4),
        "total_gca_commands": total_cmds,
        "total_citations": sum(1 for _ in iter_citations(ir)),
        "state_param_count": state_param_count,
    }

# --- Main audit entry point ---

def audit(
    ir_path: str,
    spec_path: str,
    output_path: str | None = None,
    expected_module_name: str | None = None,
) -> dict:
    """Run all audit layers and return a structured report dict."""
    ir = load_json(ir_path)
    spec = ParsedSpec(load_text(spec_path))
    # The audit anchors to the SPECIFICATION ONLY; no benchmark reference model or
    # testbench is consulted.

    l1 = layer1_soundness(ir, spec)
    l2_violations, l2_warnings = layer2_completeness(ir, spec)
    l3 = layer3_consistency(
        ir,
        spec,
        expected_module_name=expected_module_name,
    )
    l4 = layer4_fsm_integrity(ir, spec)
    l5 = layer5_rtl_rules(ir)

    all_errors   = [v for v in l1 + l2_violations + l3 + l4 + l5 if v["severity"] == "error"]
    all_warnings = [v for v in l2_warnings + l3 + l5             if v["severity"] == "warning"]

    report = {
        "module": ir.get("module_name", "unknown"),
        "ir_path": str(ir_path),
        "spec_path": str(spec_path),
        "passed": len(all_errors) == 0,
        "violations": all_errors,
        "warnings": all_warnings,
        "metrics": build_metrics(ir, spec),
    }

    if output_path:
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2)

    return report
