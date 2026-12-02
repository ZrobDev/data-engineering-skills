"""Tests for this repo's side of the skill guard: its guard profile, the guard pin, and the
checks only this repo makes. The guard's own break-the-guard suite lives with it, in
ZrobDev/devops-pipeline (tests/test_skill_guard.py).

Lint runs here with its real policy (this checkout's scripts/), so these tests prove what the
profile, allowlist and exemptions in this repo actually allow. Dangerous strings are
assembled at runtime so this file itself passes the content lint.
"""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import skill_guard  # noqa: E402
import validate  # noqa: E402

SKILL = "---\nname: demo\ndescription: Use when testing.\n---\n\nBody.\n"
AGENT = "---\nname: helper\ndescription: Test agent.\ntools: Read, Grep\nmodel: haiku\n---\n\nBody.\n"


class Repo:
    def __init__(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "scripts").mkdir()
        shutil.copy(ROOT / "scripts" / "skill_guard.py", self.root / "scripts")
        self.write("skills/demo/SKILL.md", SKILL)
        self.write("skills/demo/references/gotchas.md", "# Gotchas\n")
        self.write("agents/helper.md", AGENT)
        self.write("CHANGELOG.md", "# Changelog\n\n## [0.1.0] - 2026-11-09\n")
        mkt = {"name": "m", "owner": {"name": "o"}, "plugins": [{"name": "p", "source": "./", "version": "0.1.0"}]}
        self.write(".claude-plugin/marketplace.json", json.dumps(mkt))

    def write(self, rel: str, text: str) -> Path:
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        return p


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = Repo()
        self.addCleanup(self.repo.tmp.cleanup)

    def lint_fires(self, rule: str) -> None:
        found = skill_guard.lint(self.repo.root)  # this repo's real policy
        self.assertTrue(any(f"[{rule}]" in f for f in found), f"expected a [{rule}] finding: {found}")

    def fires(self, needle: str) -> None:
        errs = validate.validate(self.repo.root)
        self.assertTrue(any(needle in e for e in errs), f"expected an error containing {needle!r}: {errs}")


class ProfileGuards(Base):
    """The public profile switches nothing off."""

    def test_baseline_clean(self) -> None:
        self.assertEqual(skill_guard.lint(self.repo.root), [])
        self.assertEqual(validate.validate(self.repo.root), [])

    def test_profile_switches_nothing_off(self) -> None:
        self.assertEqual(skill_guard.load_profile(skill_guard.GUARD_DIR), (frozenset(), []))

    def test_url_outside_allowlist(self) -> None:
        self.repo.write("skills/demo/x.md", "see " + "https://" + "evil.example/p\n")
        self.lint_fires("url-host")

    def test_allowlisted_host_ok(self) -> None:
        self.repo.write("skills/demo/x.md", "see https://www.postgresql.org/docs/\n")
        self.assertEqual(skill_guard.lint(self.repo.root), [])

    def test_home_path(self) -> None:
        self.repo.write("skills/demo/x.md", "clone to /home/" + "alice/x\n")
        self.lint_fires("home-path")

    def test_long_markdown_line(self) -> None:
        self.repo.write("skills/demo/x.md", "word " * 90 + "\n")
        self.lint_fires("line-len")

    def test_skill_over_150_lines(self) -> None:
        self.repo.write("skills/demo/SKILL.md", SKILL + "line\n" * 150)
        self.fires("over 150 lines")

    def test_missing_gotchas(self) -> None:
        (self.repo.root / "skills/demo/references/gotchas.md").unlink()
        self.fires("missing references/gotchas.md")


class PinGuards(Base):
    def test_edited_guard_copy(self) -> None:
        with open(self.repo.root / "scripts/skill_guard.py", "a") as f:
            f.write("# local tweak\n")
        self.fires("never edit the copy")

    def test_missing_guard_copy(self) -> None:
        (self.repo.root / "scripts/skill_guard.py").unlink()
        self.fires("scripts/skill_guard.py: missing")


class LocalGuards(Base):
    """Checks only this repo makes."""

    def test_agent_name_mismatch(self) -> None:
        self.repo.write("agents/helper.md", AGENT.replace("name: helper", "name: other"))
        self.fires("name 'other' != 'helper'")

    def test_agent_model_unpinned(self) -> None:
        self.repo.write("agents/helper.md", AGENT.replace("model: haiku\n", ""))
        self.fires("not pinned")

    def test_version_drift(self) -> None:
        self.repo.write("CHANGELOG.md", "## [0.2.0] - 2026-11-10\n")
        self.fires("!= latest CHANGELOG release")

    def test_source_not_root(self) -> None:
        mkt = {"name": "m", "owner": {"name": "o"}, "plugins": [{"name": "p", "source": "./x", "version": "0.1.0"}]}
        self.repo.write(".claude-plugin/marketplace.json", json.dumps(mkt))
        self.fires("source must be './'")

    def test_vendor_short_sha(self) -> None:
        self.repo.write("skills/de-vendors/vendors.toml",
                        '[vendor.x]\nrepo = "a/b"\nsha = "abc123"\nlicense = "MIT"\nroots = ["skills"]\n')
        self.fires("full 40-char commit")


if __name__ == "__main__":
    unittest.main()
