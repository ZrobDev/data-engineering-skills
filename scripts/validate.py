#!/usr/bin/env python3
"""Structural checks: skill/agent frontmatter, plugin manifest, CHANGELOG parity, vendor pins.

Usage: validate.py [ROOT]   (exit 1 on any finding)
"""
from __future__ import annotations

import json
import re
import sys
import tomllib
from pathlib import Path

FRONTMATTER = re.compile(r"\A---\n(?:(.*?)\n)?---\n", re.S)  # an empty block is valid
NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
SHA = re.compile(r"^[0-9a-f]{40}$")
REPO = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
MODELS = {"haiku", "sonnet", "opus", "fable", "inherit"}


def frontmatter(path: Path) -> str | None:
    m = FRONTMATTER.match(path.read_text())
    return (m.group(1) or "") if m else None


def raw_fields(block: str) -> dict[str, str]:
    """Top-level key -> its raw value, with indented continuation lines folded in (YAML folds
    them into plain, quoted and block scalars alike). Block indicators `|`/`>` are dropped."""
    out: dict[str, str] = {}
    key = None
    for line in block.splitlines():
        if not line.strip() or line.startswith("#"):  # blank and column-0 comment lines don't end a scalar
            # shortcut: it is not counted either, so a |- value reads up to 1 char short per
            # blank line against the 1024 cap.
            continue
        if line[:1].isspace():
            if key:
                out[key] = (out[key] + " " + line.strip()).strip()
            continue
        if ":" not in line:
            key = None
            continue
        k, _, v = line.partition(":")
        key = k.strip()
        out[key] = v.strip()
    return {k: re.sub(r"^[|>][-+0-9]*\s*", "", v) for k, v in out.items()}


def fields(block: str) -> dict[str, str]:
    return {k: v[1:v.rindex(v[0])] if v[:1] in ("'", '"') and v[0] in v[1:] else v
            for k, v in raw_fields(block).items()}


def scalar_errors(block: str, rel: str) -> list[str]:
    """Hand checks for the YAML mistakes that make a loader drop a skill: a plain (unquoted)
    value containing ': ' or ' #', and a quoted value whose closing quote is missing.
    skills.sh drops such a skill silently."""
    out = []
    starts = {k.strip(): v.strip()[:1] for k, _, v in
              (ln.partition(":") for ln in block.splitlines() if ln[:1] not in (" ", "\t") and ":" in ln)}
    for k, v in raw_fields(block).items():
        first = starts.get(k, "")
        if first in ("'", '"'):
            if first not in v[1:]:  # the close may be followed by a "# comment"
                out.append(f"{rel}: '{k}' opens a {first}-quoted value that never closes")
            continue
        if first in ("|", ">", "[", "{", ""):
            continue
        if ": " in v or v.endswith(":") or " #" in v:
            out.append(f"{rel}: '{k}' is a plain YAML scalar containing ': ' or ' #'; quote the value")
    return out


def check_doc(path: Path, expected: str, rel: str) -> list[str]:
    block = frontmatter(path)
    if block is None:
        return [f"{rel}: missing frontmatter"]
    fm = fields(block)
    out = scalar_errors(block, rel)
    if fm.get("name") != expected:
        out.append(f"{rel}: name {fm.get('name')!r} != {expected!r}")
    if not NAME.match(expected):
        out.append(f"{rel}: name {expected!r} is not kebab-case")
    desc = fm.get("description", "")
    if not desc:
        out.append(f"{rel}: empty description")
    elif len(desc) > 1024:
        out.append(f"{rel}: description {len(desc)} chars > 1024")
    return out


def validate(root: Path) -> list[str]:
    errs: list[str] = []
    skills = sorted(d for d in (root / "skills").iterdir() if d.is_dir())
    if not skills:
        errs.append("skills/: no skills")
    for d in skills:
        f = d / "SKILL.md"
        if not f.exists():
            errs.append(f"skills/{d.name}: no SKILL.md")
            continue
        errs += check_doc(f, d.name, f"skills/{d.name}/SKILL.md")
        if len(f.read_text().splitlines()) > 150:
            errs.append(f"skills/{d.name}/SKILL.md: over 150 lines; move detail to references/")
        if not (d / "references" / "gotchas.md").exists():
            errs.append(f"skills/{d.name}: missing references/gotchas.md (feedback loop target)")

    for f in sorted((root / "agents").glob("*.md")):
        rel = f"agents/{f.name}"
        errs += check_doc(f, f.stem, rel)
        model = fields(frontmatter(f) or "").get("model")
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
    assert fields("name: x\ndescription: >\n  folded\n  text\n")["description"] == "folded text"
    assert fields('description: "a: b"')["description"] == "a: b"
    assert scalar_errors("description: a: b", "f") and not scalar_errors('description: "a: b"', "f")
    assert scalar_errors("description: 'open", "f")
    assert fields("description: short\n  more")["description"] == "short more"


if __name__ == "__main__":
    _selftest()
    root = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent)
    found = validate(root)
    for e in found:
        print(e)
    print(f"validate: {len(found)} finding(s)", file=sys.stderr)
    sys.exit(1 if found else 0)
