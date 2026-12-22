"""Versioned prompt files: prompts/<extractor>/<version>/system.md and user.md.

A new prompt is a new version folder (the old one stays), and every evaluation result records
the version and a hash of the text, so a result can always be traced to the exact prompt.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Prompt:
    family: str
    version: str
    system: str
    user: str

    @property
    def sha256(self) -> str:
        return hashlib.sha256(f"{self.system}\n---\n{self.user}".encode()).hexdigest()[:12]


def load_prompt(prompts_dir: Path, family: str, version: str) -> Prompt:
    folder = prompts_dir / family / version
    if not folder.is_dir():
        known = (
            sorted(p.name for p in (prompts_dir / family).glob("v*"))
            if (prompts_dir / family).is_dir()
            else []
        )
        raise FileNotFoundError(f"No prompt {family}/{version}. Known versions: {known}")
    return Prompt(
        family=family,
        version=version,
        system=(folder / "system.md").read_text(encoding="utf-8").strip(),
        user=(folder / "user.md").read_text(encoding="utf-8").strip(),
    )
