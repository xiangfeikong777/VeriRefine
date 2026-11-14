"""Build the two ITB generation prompts (verification plan, self-checking stimulus)."""

from __future__ import annotations

import json

from paths import PROMPTS_ROOT, STIMULUS_MODULE

USER_MESSAGE_SECTION = "## User message template"
SYSTEM_MESSAGE_SECTION = "## System message (summary)"

def _load_template(name: str) -> str:
    path = PROMPTS_ROOT / name
    if not path.is_file():
        raise FileNotFoundError(f"Prompt template not found: {path}")
    return path.read_text(encoding="utf-8")


def _extract_instruction_sections(template: str, template_name: str) -> tuple[str, str]:
    if USER_MESSAGE_SECTION not in template:
        raise ValueError(f"{template_name} must contain '{USER_MESSAGE_SECTION}'")
    system_summary = ""
    body = template
    if SYSTEM_MESSAGE_SECTION in body:
        body, system_part = body.split(SYSTEM_MESSAGE_SECTION, 1)
        system_summary = system_part.strip()
    instructions = body.split(USER_MESSAGE_SECTION, 1)[0].strip()
    return instructions, system_summary


def _assemble_prompt(
    *,
    header_lines: list[str],
    instructions: str,
    payload_heading: str,
    payload_body: str,
    system_summary: str = "",
) -> str:
    parts = [
        *header_lines,
        "",
        "---",
        "",
        instructions,
        "",
        "---",
        "",
        payload_heading,
        "",
        payload_body.rstrip(),
    ]
    if system_summary:
        parts.extend(["", "---", "", system_summary])
    return "\n".join(parts) + "\n"


def _verification_mode_block() -> str:
    return (
        "VERIFICATION MODE: self_check (no RefModule)\n"
        "No golden reference RTL is available for this design. Stage 2 must generate "
        f"{STIMULUS_MODULE} with stimulus, expected-value checks, MISMATCH reporting, and "
        "INTERNAL_TB_PASS / INTERNAL_TB_FAIL banners.\n"
    )


def build_plan_prompt(
    *,
    design_id: str,
    spec_text: str,
) -> str:
    template = _load_template("plan_prompt.md")
    instructions, system_summary = _extract_instruction_sections(template, "plan_prompt.md")
    # Every plan declares whether a strictly specification-supported fixed-period
    # contract exists.  Empty periods route to generic acceptance; a complete
    # property-authority contract routes automatically to the period monitor.
    instructions += "\n" + _load_template("plan_prompt_properties.md")

    user_payload = (
        f"{_verification_mode_block()}\n"
        f"DESIGN ID: {design_id}\n\n"
        f"DESIGN NAME: TopModule\n\n"
        f"SPECIFICATION:\n"
        f"{spec_text.strip()}\n\n"
    )

    header_lines = [
        "=== Stage 1: Verification Plan (API) ===",
        f"Design: {design_id}",
    ]

    return _assemble_prompt(
        header_lines=header_lines,
        instructions=instructions,
        payload_heading="DESIGN INPUTS",
        payload_body=user_payload,
        system_summary=system_summary,
    )


def build_stimulus_prompt(
    *,
    design_id: str,
    spec_text: str,
    verification_plan_text: str,
) -> str:
    try:
        plan = json.loads(verification_plan_text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"llm/plan.json is not valid JSON: {exc}") from exc

    from period_properties import property_mode
    property_stim = property_mode(plan)
    template_name = "stimulus_prompt_self_check.md"
    if property_stim:
        template_name = "stimulus_prompt_properties.md"
    template = _load_template(template_name)
    instructions, system_summary = _extract_instruction_sections(template, template_name)
    instructions += "\nUse $random with no argument or an integer seed variable initialized once before stimulus loops. Never pass a literal seed or reset the seed for each sample.\n"

    if not property_stim:
        instructions += (
            "\nSequential self-checking: derive a reference-state transition from the specification, "
            "independently of DUT outputs. State explicitly whether each check observes pre-edge "
            "or post-edge state; update the model exactly once per accepted clock event and sample "
            "after DUT updates settle. Count active edges from the last effective reset edge, "
            "excluding that reset edge. Reset release is not an extra hold cycle unless specified. "
            "Use the model's expected value consistently across normal, boundary and wraparound "
            "scenarios; independently cross-check any literal expectation against the model at "
            "that same sample. Never change expectations to match observed DUT values.\n"
        )

    user_payload = (
        f"{_verification_mode_block()}\n"
        "VERIFICATION PLAN (JSON):\n"
        f"{verification_plan_text.strip()}\n\n"
        "SPECIFICATION:\n"
        f"{spec_text.strip()}\n"
    )

    header_lines = [
        "=== Stage 2: Stimulus (API) ===",
        f"Design: {design_id}",
        f"Expected output: module {STIMULUS_MODULE}",
    ]

    return _assemble_prompt(
        header_lines=header_lines,
        instructions=instructions,
        payload_heading="STAGE INPUTS",
        payload_body=user_payload,
        system_summary=system_summary,
    )
