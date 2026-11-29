"""Shared by the tests that need a tool missing from PATH."""
import os
from pathlib import Path


def path_without(tool: str, path: str, shadow_root: Path) -> str:
    """PATH with `tool` unresolvable but everything else still found.

    Dropping each directory that holds `tool` is not enough where the toolchain
    lives in /usr/bin next to bash, sed and the rest (Arch's swift-bin): such a
    directory is replaced by a shadow one that links all of its entries but `tool`.
    """
    out = []
    for i, d in enumerate(p for p in path.split(os.pathsep) if p):
        src = Path(d)
        if not (src / tool).exists():
            out.append(d)
            continue
        shadow = shadow_root / f"path-without-{tool}-{i}"
        shadow.mkdir(parents=True, exist_ok=True)
        for entry in src.iterdir():
            if entry.name != tool and not (shadow / entry.name).exists():
                (shadow / entry.name).symlink_to(entry)
        out.append(str(shadow))
    return os.pathsep.join(out)
