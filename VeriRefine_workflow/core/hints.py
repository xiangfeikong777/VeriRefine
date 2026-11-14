"""hints.py — merging of repair hints across debug-loop iterations."""

from __future__ import annotations


def merge_hints(new: list[str] | None, proven: list[str] | None = None) -> list[str]:
    
    new_list = list(new or [])
    sticky: list[str] = []
    for h in (proven or []):
        if h not in new_list and h not in sticky:
            sticky.append(h)
    return sticky + new_list
