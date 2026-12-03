#!/usr/bin/env python3
"""Structural checks: the skill guard's skill-tree checks, plus this repo's own: the guard
pin, agent model pins, plugin manifest, CHANGELOG parity and de-vendors pins.

Usage: validate.py [ROOT]   (exit 1 on any finding)
"""
from __future__ import annotations

import hashlib
import json
import re
import tomllib
from pathlib import Path

import skill_guard
from skill_guard import check_doc, fields, frontmatter_block

# scripts/skill_guard.py is vendored byte for byte from ZrobDev/devops-pipeline at this commit.
# Bump both together, following "Guard bumps" in AGENTS.md; never edit the file here.
GUARD_COMMIT = "a9b6184829871c272287e079f2f74d952234ab3c"
GUARD_SHA256 = "d2d0498db4d8f0ec17ec369be9cae78397aaf8c80fc87f62eadc84b1d3b733ce"
SHA = re.compile(r"^[0-9a-f]{40}$")
REPO = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
MODELS = {"haiku", "sonnet", "opus", "fable", "inherit"}


def guard_pin_errors(root: Path) -> list[str]:
    f = root / "scripts" / "skill_guard.py"
    if not f.exists():
        return ["scripts/skill_guard.py: missing (vendored from devops-pipeline)"]
    digest = hashlib.sha256(f.read_bytes()).hexdigest()
    if digest != GUARD_SHA256:
        return [f"scripts/skill_guard.py: sha256 {digest[:12]} != pin {GUARD_SHA256[:12]}; "
                f"fix it in devops-pipeline and bump the pin, never edit the copy"]
    return []


def validate(root: Path) -> list[str]:
    errs = guard_pin_errors(root) + skill_guard.check_skills(root)

    for f in sorted((root / "agents").glob("*.md")):
        rel = f"agents/{f.name}"
        errs += check_doc(f, f.stem, rel)
        model = fields(frontmatter_block(f.read_text()) or "").get("model")
        if model not in MODELS:
            errs.append(f"{rel}: model {model!r} not pinned to one of {sorted(MODELS)}")

    try:
        mkt = json.loads((root / ".claude-plugin" / "marketplace.json").read_text())
        plugins = mkt["plugins"]
        assert mkt["name"] and mkt["owner"]["name"] and len(plugins) == 1
        plugin = plugins[0]
        if plugin.get("source") != "./":
            errs.append("marketplace.json: plugin source must be './' (one tree serves both channels)")
        heading = re.search(r"^## \[(\d+\.\d+\.\d+)\]", (root / "CHANGELOG.md").read_text(), re.M)
        if not heading or heading.group(1) != plugin.get("version"):
            errs.append(f"marketplace.json version {plugin.get('version')!r} != latest CHANGELOG release")
    except (OSError, KeyError, AssertionError, json.JSONDecodeError) as e:
        errs.append(f"marketplace.json: {type(e).__name__}: {e}")

    vt = root / "skills" / "de-vendors" / "vendors.toml"
    if vt.exists():
        for key, v in tomllib.loads(vt.read_text()).get("vendor", {}).items():
            where = f"vendors.toml [{key}]"
            if not REPO.match(v.get("repo", "")):
                errs.append(f"{where}: bad repo")
            if not SHA.match(v.get("sha", "")):
                errs.append(f"{where}: sha must be a full 40-char commit")
            if not v.get("license"):
                errs.append(f"{where}: license missing (use 'NONE' if the repo has none)")
            if not v.get("roots"):
                errs.append(f"{where}: roots missing")
    return errs


def _selftest() -> None:
    assert SHA.match(GUARD_COMMIT) and re.fullmatch(r"[0-9a-f]{64}", GUARD_SHA256)


if __name__ == "__main__":
    _selftest()
    skill_guard.cli("validate", validate)
