"""Run Icarus Verilog (iverilog + vvp) for a prepared itb/<id>/sim/ folder."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from paths import (
    DUT_FILENAME,
    HARNESS_SV,
    SIM_VVP,
    STIMULUS_SV,
    sim_dir,
)


def _which(cmd: str) -> str | None:
    return shutil.which(cmd)


def normalize_iverilog_flag_args(iverilog_flags: str | None) -> list[str]:
    """Ensure SystemVerilog mode is enabled for ITB (logic/string/final in harness)."""
    raw = (iverilog_flags or "-g2012").strip()
    parts = [p for p in raw.split() if p]
    has_sv = any(
        p.startswith("-g2005") or p.startswith("-g2009") or p == "-g2012"
        for p in parts
    )
    if not has_sv:
        parts = ["-g2012", *parts]
    return parts


def run_iverilog_sim(
    run_dir: Path,
    *,
    iverilog_flags: str = "-g2012",
    top_module: str = "tb",
    timeout_seconds: int = 120,
) -> dict[str, object]:
    sim = sim_dir(run_dir)
    if not sim.is_dir():
        raise FileNotFoundError(f"Simulation folder not found: {sim}")

    dut_path = sim / DUT_FILENAME
    if not dut_path.is_file():
        raise FileNotFoundError(f"Missing DUT: {dut_path}")

    iverilog = _which("iverilog")
    vvp = _which("vvp")
    if not iverilog or not vvp:
        raise RuntimeError(
            "iverilog and vvp must be on PATH (install Icarus Verilog; use WSL on Windows)."
        )

    # Specification-only ITB: DUT + stimulus + harness.
    compile_order = [DUT_FILENAME, STIMULUS_SV, HARNESS_SV]
    compile_sources = [name for name in compile_order if (sim / name).is_file()]
    if HARNESS_SV not in compile_sources:
        raise FileNotFoundError(f"Missing {HARNESS_SV} in {sim}")

    vvp_path = sim / SIM_VVP
    compile_log = sim / "compile.log"
    sim_log = sim / "simulation.log"
    exit_path = sim / "simulation.exitcode"

    compile_cmd = [
        iverilog,
        *normalize_iverilog_flag_args(iverilog_flags),
        "-o",
        SIM_VVP,
        "-s",
        top_module,
        *compile_sources,
    ]
    with compile_log.open("w", encoding="utf-8") as clog:
        clog.write("# ITB compile command (cwd = sim/):\n")
        clog.write("#   " + " ".join(compile_cmd) + "\n\n")
        compile_result = subprocess.run(
            compile_cmd,
            cwd=sim,
            stdout=clog,
            stderr=subprocess.STDOUT,
            check=False,
        )

    compile_ok = compile_result.returncode == 0 and vvp_path.is_file()
    exit_code: int | None = None
    if compile_ok:
        sim_cmd = [vvp, SIM_VVP]
        with sim_log.open("w", encoding="utf-8") as slog:
            sim_result = subprocess.run(
                sim_cmd,
                cwd=sim,
                stdout=slog,
                stderr=subprocess.STDOUT,
                timeout=timeout_seconds,
                check=False,
            )
        exit_code = sim_result.returncode
        exit_path.write_text(f"{exit_code}\n", encoding="utf-8")
    else:
        sim_log.write_text("Simulation skipped: compile failed.\n", encoding="utf-8")
        exit_path.write_text("1\n", encoding="utf-8")

    return {
        "compile_success": compile_ok,
        "compile_returncode": compile_result.returncode,
        "exit_code": exit_code,
        "simulation_log": sim_log,
        "compile_log": compile_log,
        "compile_command": compile_cmd,
    }
