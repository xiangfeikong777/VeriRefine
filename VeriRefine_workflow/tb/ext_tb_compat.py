"""ext_tb_compat.py — External testbench compatibility preprocessor for iverilog."""

from __future__ import annotations

import os
import json
import hashlib
import difflib
import re
import tempfile
from pathlib import Path


# --- Patch 1 — inline array initialisation ---

def _fix_array_init(src: str) -> str:
    """reg [W:0] name [0:N] = {v0, v1, ...}; → reg [W:0] name [0:N]; initial begin name[0]
    = v0; ... end
    """
    # Support only static, literal lists.
    pat = re.compile(
        r"^([ \t]*)(reg\s+\[[^\]\n]+\]\s+(\w+)\s+\[\s*(\d+)\s*:\s*(\d+)\s*\])"
        r"\s*=\s*\{([^{};]+)\}\s*;", re.MULTILINE)
    literal = re.compile(r"(?:\d+|'[01xXzZ]|(?:\d+)?'[sS]?[bBoOdDhH][0-9a-fA-F_xXzZ?]+)")
    def repl(m):
        indent, decl, name, left, right, body = m.groups()
        values = [v.strip() for v in body.split(',')]
        lo, hi = int(left), int(right)
        if len(values) != abs(hi-lo)+1 or not all(literal.fullmatch(v) for v in values):
            return m.group(0)
        step = 1 if hi >= lo else -1
        lines = [indent+decl+';', indent+'initial begin']
        lines += [f'{indent}    {name}[{i}] = {v};' for i,v in zip(range(lo,hi+step,step),values)]
        return '\n'.join(lines+[indent+'end'])

    return pat.sub(repl, src)


# --- Patch 2 — finish-check scheduling race ---

def _find_block_end(lines: list[str], start: int) -> int:
    """Return the index of the 'end' line that closes the Verilog block whose opening
    'begin' is on line *start*. Strips string literals and // comments before counting
    begin/end tokens.
    """
    depth = 0
    for idx in range(start, len(lines)):
        clean = re.sub(r'"[^"]*"', '', lines[idx])
        clean = re.sub(r'//.*',    '', clean)
        for tok in re.findall(r'\b(begin|end)\b', clean):
            if tok == 'begin':
                depth += 1
            else:
                depth -= 1
                if depth == 0:
                    return idx
    return len(lines) - 1


def _is_finish_only(body_lines: list[str]) -> bool:
    """Return True if all meaningful lines in *body_lines* form a single if-statement that
    contains $finish and nothing else.
    """
    non_empty = [
        l for l in body_lines
        if l.strip() and not l.strip().startswith('//')
    ]
    if not non_empty:
        return False
    return (
        '$finish' in '\n'.join(non_empty)
        and re.match(r'\s*if\s*\(', non_empty[0])
        and all(
            re.match(
                r'\s*(if\s*\(|end\b|\$display|\$finish|\$write|\$monitor)', l
            )
            for l in non_empty
        )
    )


def _fix_finish_race(src: str) -> str:
    """Merge standalone always@(posedge clk) finish-check blocks into the top of the
    immediately preceding always@(posedge clk) block.
    """
    always_re = re.compile(
        r'^\s*always\s+@\s*\(\s*posedge\s+\w+\s*\)\s+begin\s*$'
    )

    for _ in range(10):  # at most 10 passes (safety)
        lines   = src.split('\n')
        blocks  = [
            (i, _find_block_end(lines, i))
            for i, line in enumerate(lines)
            if always_re.match(line)
        ]

        merged = False
        for idx in range(1, len(blocks)):
            bs, be = blocks[idx]
            body   = lines[bs + 1 : be]

            if not _is_finish_only(body):
                continue

            # Found a standalone finish block — merge into previous always block
            prev_bs, _ = blocks[idx - 1]

            # Determine indentation from the previous block's begin line
            base_indent  = re.match(r'^([ \t]*)', lines[prev_bs]).group(1)
            body_indent  = base_indent + '    '

            non_empty    = [l for l in body
                            if l.strip() and not l.strip().startswith('//')]
            insert_lines = [body_indent + l.lstrip() for l in non_empty]
            insert_lines.append('')  # blank separator

            # Rebuild source: remove the finish block, insert at top of prev block
            new_lines = (
                lines[: prev_bs + 1]  # up to (and including) prev 'begin'
                + insert_lines  # injected finish-check
                + lines[prev_bs + 1 : bs]  # rest of prev block + gap lines
                + lines[be + 1 :]  # skip the removed finish block
            )
            src    = '\n'.join(new_lines)
            merged = True
            break  # restart scan on modified source

        if not merged:
            break

    return src


# --- Patch 3 — self-contained testbench (DUT module defined inside testbench) ---

def _strip_dut_definition(src: str, dut_module: str) -> str:
    """Some testbenches define the DUT module themselves as a reference model (e.g. LFSR).
    When compiled together with the generated .v file, iverilog sees two definitions of
    the same module and the result is undefined.
    """
    if not dut_module:
        return src

    mod_re = re.compile(
        rf'^\s*module\s+{re.escape(dut_module)}\s*[\(#;]',
        re.MULTILINE,
    )
    m = mod_re.search(src)
    if not m:
        return src

    start = m.start()
    depth = 0
    for tok in re.finditer(r'\b(module|endmodule)\b', src[start:]):
        depth += 1 if tok.group() == 'module' else -1
        if depth == 0:
            end = start + tok.end()
            return src[:start].rstrip('\n') + '\n' + src[end:].lstrip('\n')
    return src


# --- Patch 4 — remove $dumpfile / $dumpvars calls ---

def _strip_dumpvars(src: str) -> str:
    """Remove $dumpfile(...) and $dumpvars(...) system task calls."""
    src = re.sub(r'\$dumpfile\s*\([^)]*\)\s*;', '', src)
    src = re.sub(r'\$dumpvars\s*\([^)]*\)\s*;', '', src)
    return src


# --- Public API ---

def preprocess_testbench(tb_path: Path, dut_module: str = "", *, artifact_dir: Path | None = None, allow_scheduling_changes: bool = False) -> Path | None:
    """Apply iverilog compatibility patches to *tb_path*."""
    src     = tb_path.read_text(encoding='utf-8')
    patched = _fix_array_init(src)
    if allow_scheduling_changes:
        patched = _fix_finish_race(patched)
    patched = _strip_dut_definition(patched, dut_module)
    patched = _strip_dumpvars(patched)

    if artifact_dir is not None:
        artifact_dir.mkdir(parents=True, exist_ok=True)
        effective = artifact_dir/'testbench_compatible.v'
        effective.write_text(patched, encoding='utf-8')
        (artifact_dir/'testbench.diff').write_text(''.join(difflib.unified_diff(src.splitlines(True), patched.splitlines(True), fromfile=str(tb_path), tofile=effective.name)))
        (artifact_dir/'adaptation.json').write_text(json.dumps({
            'original':str(tb_path.resolve()),'original_sha256':hashlib.sha256(src.encode()).hexdigest(),
            'effective_sha256':hashlib.sha256(patched.encode()).hexdigest(),
            'modified':patched!=src,'scheduling_changes_enabled':allow_scheduling_changes,
            'policy':'literal_array_initialization; existing DUT-definition/waveform removal; scheduling changes disabled by default',
            'scope':'Evaluation compatibility; not an RTL repair'},indent=2)+'\n')
        return effective
    if patched == src:
        return None

    fd, tmp_str = tempfile.mkstemp(suffix='_compat.v')
    os.close(fd)
    tmp_path = Path(tmp_str)
    tmp_path.write_text(patched, encoding='utf-8')
    return tmp_path
