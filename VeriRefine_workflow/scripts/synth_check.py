#!/usr/bin/env python3
"""synth_check.py — Synthesizability of functionally correct designs (Table 2), no LLM.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path


def passed_designs(run: Path) -> list[str]:
    rows = json.loads((run / "results.json").read_text())["results"]
    out = []
    for r in rows:
        ok = r.get("bench_pass", r.get("sim_pass", False))
        name = r.get("module_name") or r.get("name")
        if ok and name:
            out.append(name)
    return sorted(out)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-dir", required=True, help="out-dir of any runner (has results.json and rtl/)")
    ap.add_argument("--yosys", default="yosys")
    ap.add_argument("--timeout", type=int, default=300)
    args = ap.parse_args()

    if shutil.which(args.yosys) is None:
        print(f"ERROR: '{args.yosys}' not found on PATH. Install Yosys (paper: 0.59+110).", file=sys.stderr)
        return 2
    run = Path(args.run_dir).resolve()
    out = run / "yosys_check"
    out.mkdir(exist_ok=True)

    names = passed_designs(run)
    failed = []
    for name in names:
        rtl = run / "rtl" / f"{name}.v"
        ys = out / f"yosys_{name}.ys"
        ys.write_text(f'read_verilog -sv "{rtl}"\nhierarchy -auto-top\nsynth\n')
        log = out / f"yosys_{name}.log"
        try:
            cp = subprocess.run([args.yosys, "-q", "-l", str(log), "-s", str(ys)],
                                capture_output=True, text=True, timeout=args.timeout)
            ok = cp.returncode == 0
        except subprocess.TimeoutExpired:
            ok = False
        if not ok:
            failed.append(name)

    n = len(names)
    print(f"Synthesizable: {n - len(failed)}/{n} functionally correct designs"
          + (f"  ({100 * (n - len(failed)) / n:.1f}%)" if n else ""))
    for name in failed:
        print(f"  synthesis FAIL  {name}   (log: {out / f'yosys_{name}.log'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
