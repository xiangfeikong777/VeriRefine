"""Parse simulation.log into sim_summary.json and compact sim_digest.* artifacts."""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

_MISMATCH_FULL_RE = re.compile(
    r"^MISMATCH time=(\d+) scenario=\s*(\S+) step=(\d+) label=\s*(.+?)\s+reset=(\d+) "
    r"in=([0-9a-fA-Fx]+) prev_in=([0-9a-fA-Fx]+) "
    r"expected_ref=([0-9a-fA-Fx]+) actual_dut=([0-9a-fA-Fx]+)"
)
_MISMATCH_LEGACY_RE = re.compile(
    r"^MISMATCH time=(\d+) expected_ref=([0-9a-fA-Fx]+) actual_dut=([0-9a-fA-Fx]+)"
)
_MISMATCHES_SAMPLES_RE = re.compile(
    r"^Mismatches:\s*(\d+)\s+in\s+(\d+)\s+samples"
)
_FIRST_MISMATCH_HINT_RE = re.compile(
    r"First mismatch occurred at time\s+(\d+)"
)
_SCENARIO_DONE_RE = re.compile(r"^SCENARIO_DONE:(\S+)")

DEFAULT_MAX_MISMATCH_SAMPLES = 20


def _parse_mismatch_line(line: str) -> dict[str, str] | None:
    m = _MISMATCH_FULL_RE.match(line)
    if m:
        t, scenario, step, label, reset, inp, prev_in, exp, act = m.groups()
        return {
            "time": t,
            "scenario": scenario,
            "step": step,
            "label": label,
            "reset": reset,
            "in": inp,
            "prev_in": prev_in,
            "expected_ref": exp,
            "actual_dut": act,
        }
    m = _MISMATCH_LEGACY_RE.match(line)
    if m:
        t, exp, act = m.groups()
        return {
            "time": t,
            "scenario": "",
            "step": "",
            "label": "",
            "reset": "",
            "in": "",
            "prev_in": "",
            "expected_ref": exp,
            "actual_dut": act,
        }
    return None


def parse_simulation_log(log_path: Path) -> dict[str, Any]:
    text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.is_file() else ""
    mismatches: list[dict[str, str]] = []
    scenarios_completed: list[str] = []
    mismatch_count: int | None = None
    sample_count: int | None = None
    first_mismatch_time: int | None = None
    internal_pass: bool | None = None
    test_pass: bool | None = None
    timeout = "TIMEOUT" in text

    for line in text.splitlines():
        line = line.strip()
        # The fixed-period monitor (period_properties.py) prints its verdict with a
        # scope suffix; without these it falls back to mismatch counting.
        if line in ("INTERNAL_TB_PASS", "INTERNAL_TB_PASS scope=period_properties"):
            internal_pass = True
        elif line in ("INTERNAL_TB_FAIL", "INTERNAL_TB_FAIL scope=period_properties"):
            internal_pass = False
        elif line == "TEST_PASS":
            test_pass = True
        elif line == "TEST_FAIL":
            test_pass = False

        m_done = _SCENARIO_DONE_RE.match(line)
        if m_done:
            scenarios_completed.append(m_done.group(1))

        rec = _parse_mismatch_line(line)
        if rec:
            mismatches.append(rec)
            if first_mismatch_time is None:
                first_mismatch_time = int(rec["time"])

        m2 = _MISMATCHES_SAMPLES_RE.match(line)
        if m2:
            mismatch_count = int(m2.group(1))
            sample_count = int(m2.group(2))

        m3 = _FIRST_MISMATCH_HINT_RE.search(line)
        if m3 and first_mismatch_time is None:
            first_mismatch_time = int(m3.group(1))

    if mismatch_count is None:
        mismatch_count = len(mismatches)

    if internal_pass is None and not timeout:
        if mismatch_count == 0 and len(mismatches) == 0:
            internal_pass = True
        elif mismatch_count > 0 or len(mismatches) > 0:
            internal_pass = False

    return {
        "simulation_log_present": log_path.is_file(),
        "internal_tb_pass": internal_pass,
        "test_pass": test_pass,
        "timeout": timeout,
        "mismatches": mismatch_count,
        "samples": sample_count,
        "first_mismatch_time": first_mismatch_time,
        "mismatch_lines": len(mismatches),
        "mismatch_records": mismatches,
        "scenarios_completed": scenarios_completed,
    }


def build_sim_digest(
    parsed: dict[str, Any],
    *,
    max_mismatch_samples: int = DEFAULT_MAX_MISMATCH_SAMPLES,
) -> dict[str, Any]:
    """Compact simulation summary for LLM / feedback agents."""
    records: list[dict[str, str]] = parsed.get("mismatch_records") or []
    scenarios_completed: list[str] = parsed.get("scenarios_completed") or []

    failed_scenarios = sorted(
        {r["scenario"] for r in records if r.get("scenario")},
        key=lambda s: (s.split("_")[0], s),
    )

    pattern_counts = Counter(
        (r.get("scenario") or "?", r.get("label") or "?") for r in records
    )
    mismatch_patterns = [
        {
            "scenario": scenario,
            "label": label,
            "count": count,
        }
        for (scenario, label), count in pattern_counts.most_common()
    ]

    samples = records[:max_mismatch_samples]
    omitted = max(0, len(records) - len(samples))

    digest: dict[str, Any] = {
        "internal_tb_pass": parsed.get("internal_tb_pass"),
        "mismatches": parsed.get("mismatches"),
        "samples": parsed.get("samples"),
        "first_mismatch_time": parsed.get("first_mismatch_time"),
        "timeout": parsed.get("timeout", False),
        "scenarios_completed": scenarios_completed,
        "failed_scenarios": failed_scenarios,
        "mismatch_pattern_count": len(mismatch_patterns),
        "mismatch_patterns": mismatch_patterns,
        "mismatch_sample_count": len(samples),
        "mismatch_samples": samples,
    }
    if omitted:
        digest["mismatch_samples_omitted"] = omitted
    return digest


def format_sim_digest_text(digest: dict[str, Any]) -> str:
    """Short human/LLM-readable digest (typically under 40 lines)."""
    lines: list[str] = []
    passed = digest.get("internal_tb_pass")
    verdict = "PASS" if passed else ("FAIL" if passed is False else "UNKNOWN")
    lines.append(f"Internal TB: {verdict}")
    lines.append(
        f"Mismatches: {digest.get('mismatches')}/{digest.get('samples')} samples"
    )
    if digest.get("first_mismatch_time") is not None:
        lines.append(f"First mismatch at time {digest['first_mismatch_time']}")
    if digest.get("timeout"):
        lines.append("WARNING: simulation timeout detected")

    completed = digest.get("scenarios_completed") or []
    if completed:
        lines.append(f"Scenarios completed ({len(completed)}): {', '.join(completed)}")

    failed = digest.get("failed_scenarios") or []
    if failed:
        lines.append(f"Failed scenarios ({len(failed)}): {', '.join(failed)}")

    patterns = digest.get("mismatch_patterns") or []
    if patterns:
        lines.append("")
        lines.append("Mismatch patterns (scenario + label → count):")
        for p in patterns[:15]:
            lines.append(f"  {p['scenario']} / {p['label']}: {p['count']}")
        extra = len(patterns) - 15
        if extra > 0:
            lines.append(f"  ... and {extra} more pattern(s)")

    samples = digest.get("mismatch_samples") or []
    if samples:
        lines.append("")
        lines.append(f"First {len(samples)} mismatch sample(s):")
        for s in samples:
            scenario = s.get("scenario") or "?"
            label = s.get("label") or "?"
            lines.append(
                f"  t={s.get('time')} {scenario} step={s.get('step')} "
                f"label={label} reset={s.get('reset')} "
                f"in={s.get('in')} prev_in={s.get('prev_in')} "
                f"ref={s.get('expected_ref')} dut={s.get('actual_dut')}"
            )
        omitted = digest.get("mismatch_samples_omitted")
        if omitted:
            lines.append(f"  ... {omitted} additional mismatch(es) omitted")

    return "\n".join(lines) + "\n"


def write_sim_digest(
    digest: dict[str, Any],
    *,
    json_path: Path,
    text_path: Path | None = None,
) -> None:
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(digest, indent=2) + "\n", encoding="utf-8")
    if text_path is not None:
        text_path.write_text(format_sim_digest_text(digest), encoding="utf-8")
