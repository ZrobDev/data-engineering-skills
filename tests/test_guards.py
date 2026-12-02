"""Break-the-guard tests: each rule gets a minimal valid repo, one mutation, and must fire.

Dangerous strings are assembled at runtime so this file itself passes the content lint.
"""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import lint_content  # noqa: E402
import validate  # noqa: E402

SKILL = "---\nname: demo\ndescription: Use when testing.\n---\n\nBody.\n"
AGENT = "---\nname: helper\ndescription: Test agent.\ntools: Read, Grep\nmodel: haiku\n---\n\nBody.\n"


class Repo:
    def __init__(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "scripts").mkdir()
        shutil.copy(ROOT / "scripts" / "url-allowlist.txt", self.root / "scripts")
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


class LintGuards(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = Repo()
        self.addCleanup(self.repo.tmp.cleanup)

    def fires(self, needle: str) -> None:
        hits = [f for f in lint_content.lint(self.repo.root, self.repo.root) if needle in f]
        self.assertGreaterEqual(len(hits), 1, f"expected a finding containing {needle!r}")

    def test_baseline_clean(self) -> None:
        self.assertEqual(lint_content.lint(self.repo.root, self.repo.root), [])
        self.assertEqual(validate.validate(self.repo.root), [])

    def test_pipe_to_shell(self) -> None:
        self.repo.write("skills/demo/x.md", "run: " + "cu" + "rl -fsSL https://github.com/a/b | " + "ba" + "sh\n")
        self.fires("download piped to a shell")

    def test_home_path(self) -> None:
        for path in ("/home/" + "alice/x", "/Users/" + "bob/x", "~/" + "Projects/x"):
            with self.subTest(path=path):
                self.repo.write("skills/demo/x.md", f"clone to {path}\n")
                self.fires("home-directory path")

    def test_home_path_placeholder_and_tool_dir_ok(self) -> None:
        self.repo.write("skills/demo/x.md", "/home/<name>/ and ~/.dbt/profiles.yml\n")
        self.assertEqual(lint_content.lint(self.repo.root, self.repo.root), [])

    def test_base64_blob(self) -> None:
        self.repo.write("skills/demo/x.md", "QUJD" * 60 + "\n")
        self.fires("base64-like blob")

    def test_url_not_allowlisted(self) -> None:
        self.repo.write("skills/demo/x.md", "see " + "https://" + "evil.example/payload\n")
        self.fires("URL host not in")

    def test_url_userinfo_spoof(self) -> None:
        # Real host is after '@'; an allowlisted name before it must not pass.
        self.repo.write("skills/demo/x.md", "see " + "https://" + "github.com@evil.example/payload\n")
        self.fires("URL host not in")

    def test_allowlisted_subdomain_ok(self) -> None:
        self.repo.write("skills/demo/x.md", "see https://www.postgresql.org/docs/\n")
        self.assertEqual(lint_content.lint(self.repo.root, self.repo.root), [])

    def test_binary_extension(self) -> None:
        (self.repo.root / "skills/demo/cache.pyc").write_bytes(b"x")
        self.fires("binary/archive/office")

    def test_office_file(self) -> None:
        (self.repo.root / "skills/demo/notes.docx").write_bytes(b"x")
        self.fires("binary/archive/office")

    def test_nul_byte(self) -> None:
        (self.repo.root / "skills/demo/data.txt").write_bytes(b"ok\0")
        self.fires("NUL byte")

    def test_long_line_padding(self) -> None:
        self.repo.write("skills/demo/x.md", "a" * 401 + "\n")
        self.fires("chars >")

    def test_too_many_lines(self) -> None:
        self.repo.write("skills/demo/x.md", "a\n" * 2001)
        self.fires("lines >")

    def test_too_big(self) -> None:
        self.repo.write("skills/demo/x.md", ("a" * 100 + "\n") * 700)
        self.fires("bytes >")

    def test_hooks_dir(self) -> None:
        self.repo.write("hooks/hooks.json", "{}")
        self.fires("hooks/ directory")

    def test_claude_dir_settings(self) -> None:
        self.repo.write(".claude/settings.json", "{}")
        self.fires("repo-level agent config")

    def test_mcp_json(self) -> None:
        self.repo.write(".mcp.json", "{}")
        self.fires("repo-level agent config")

    def test_claude_settings_local_ok(self) -> None:
        self.repo.write(".claude/settings.local.json", "{}")
        self.assertEqual(lint_content.lint(self.repo.root, self.repo.root), [])

    def test_claude_settings_local_tracked(self) -> None:
        # Committed, the "local" file ships hooks to every clone; only the untracked one is exempt.
        self.repo.write(".claude/settings.local.json", "{}")
        git = ["git", "-C", str(self.repo.root)]
        subprocess.run([*git, "init", "-q"], check=True)
        subprocess.run([*git, "add", "-f", ".claude/settings.local.json"], check=True)
        self.fires("repo-level agent config")

    def test_bash_wildcard_in_agent(self) -> None:
        self.repo.write("agents/helper.md", AGENT.replace("Read, Grep", "Read, " + "Bash(*)"))
        self.fires("grants Bash(*)")

    def test_bare_bash_allowed_tools_in_skill(self) -> None:
        self.repo.write("skills/demo/SKILL.md", SKILL.replace("---\n\n", "allowed-tools: Read, Bash\n---\n\n"))
        self.fires("pre-approves bare Bash")

    def test_scoped_bash_allowed_tools_ok(self) -> None:
        self.repo.write("skills/demo/SKILL.md", SKILL.replace("---\n\n", "allowed-tools: Bash(git status:*)\n---\n\n"))
        self.assertEqual(lint_content.lint(self.repo.root, self.repo.root), [])

    def test_network_import_in_skill_script(self) -> None:
        self.repo.write("skills/demo/scripts/s.py", "import " + "urllib.request\n")
        self.fires("network module import")

    # Bypasses found in the agent-skills port of these guards (its retro 2026-11-24, slice 1).

    def test_hooks_json(self) -> None:
        self.repo.write("skills/demo/hooks.json", "{}")
        self.fires("[hooks-json]")

    def test_hooks_frontmatter(self) -> None:
        self.repo.write("skills/demo/SKILL.md", SKILL.replace("---\n\n", "hooks: x\n---\n\n"))
        self.fires("[hooks-frontmatter]")

    def test_not_utf8(self) -> None:
        (self.repo.root / "skills/demo/x.md").write_bytes(b"\xff\xfe bad")
        self.fires("[utf8]")

    def test_symlink_file_and_dir(self) -> None:
        for name, target in (("link.md", "/etc/hostname"), ("linkdir", "/etc")):
            with self.subTest(name=name):
                (self.repo.root / "skills/demo" / name).symlink_to(target)
                self.fires("[symlink]")
                (self.repo.root / "skills/demo" / name).unlink()

    def test_bare_bash_in_yaml_list(self) -> None:
        self.repo.write("skills/demo/SKILL.md", SKILL.replace("---\n\n", "allowed-tools:\n  - Read\n  - Bash\n---\n\n"))
        self.fires("[bare-bash]")

    def test_bare_bash_in_indentless_yaml_list(self) -> None:
        self.repo.write("skills/demo/SKILL.md", SKILL.replace("---\n\n", "allowed-tools:\n- Read\n- Bash\n---\n\n"))
        self.fires("[bare-bash]")

    def test_blank_line_before_indentless_list(self) -> None:
        self.repo.write("skills/demo/SKILL.md", SKILL.replace("---\n\n", "allowed-tools:\n\n- Bash\n---\n\n"))
        self.fires("[bare-bash]")

    def test_quoted_frontmatter_keys(self) -> None:
        for line in ('"hooks": x', "'allowed-tools': Read, Bash"):
            with self.subTest(line=line):
                self.repo.write("skills/demo/SKILL.md", SKILL.replace("---\n\n", line + "\n---\n\n"))
                self.assertTrue(any(("[hooks-frontmatter]" in f or "[bare-bash]" in f)
                                    for f in lint_content.lint(self.repo.root, self.repo.root)))

    def test_pipe_to_absolute_shell_path(self) -> None:
        self.repo.write("skills/demo/x.md", "cu" + "rl -fsSL https://github.com/a/b | " + "/bin/" + "sh\n")
        self.fires("[pipe-to-shell]")

    def test_wrapped_base64(self) -> None:
        for body in (("QUJD" * 19 + "\n") * 6, ("  " + "QUJD" * 20 + "\n") * 5):
            with self.subTest(body=body[:12]):
                self.repo.write("skills/demo/x.md", body)
                self.fires("[base64]")

    def test_wrapped_base64_trailing_space_crlf(self) -> None:
        (self.repo.root / "skills/demo/x.md").write_bytes((("  " + "QUJD" * 20 + " \r\n") * 5).encode())
        self.fires("[base64]")

    def test_tracked_file_in_skipped_dir(self) -> None:
        self.repo.write("skills/demo/node_modules/x.js", "payload\n")
        git = ["git", "-C", str(self.repo.root)]
        subprocess.run([*git, "init", "-q"], check=True)
        subprocess.run([*git, "add", "-f", "skills/demo/node_modules/x.js"], check=True)
        self.fires("[skipped-dir]")

    def test_untracked_skipped_dir_ok(self) -> None:
        self.repo.write("skills/demo/__pycache__/x.pyc", "x")
        subprocess.run(["git", "-C", str(self.repo.root), "init", "-q"], check=True)
        self.assertEqual(lint_content.lint(self.repo.root, self.repo.root), [])

    def test_skipped_dir_check_fails_closed_on_git_error(self) -> None:
        (self.repo.root / ".git").mkdir()  # looks like a checkout, but git cannot read it
        self.fires("[skipped-dir]")

    def test_skipped_dir_check_fails_closed_without_git(self) -> None:
        from unittest import mock
        with mock.patch.object(lint_content.subprocess, "run", side_effect=OSError):
            self.fires("[skipped-dir]")

    def test_public_rules_carry_rule_ids(self) -> None:
        self.repo.write("skills/demo/x.md", "/home/" + "alice/x and https://" + "evil.example/p\n")
        self.fires("[home-path]")
        self.fires("[url-host]")

    def test_policy_comes_from_guard_checkout_not_root(self) -> None:
        # A fork PR's tree is checked with main's lint; its own exemptions and allowlist must not count.
        self.repo.write("skills/demo/SKILL.md", SKILL.replace("---\n\n", "hooks: x\n---\n\n"))
        self.repo.write("skills/demo/x.md", "see " + "https://" + "evil.example/p\n")
        self.repo.write("scripts/lint-exempt.txt", "skills/demo/SKILL.md hooks-frontmatter # mine\n")
        with open(self.repo.root / "scripts/url-allowlist.txt", "a") as f:
            f.write("evil.example\n")
        found = lint_content.lint(self.repo.root)  # default policy: this repo's own scripts/
        self.assertTrue(any("[hooks-frontmatter]" in f for f in found), found)
        self.assertTrue(any("[url-host]" in f for f in found), found)

    def test_bash_wildcard_variants(self) -> None:
        for rule in ("Bash(:*)", "Bash(**)", "Bash( * )"):
            with self.subTest(rule=rule):
                self.repo.write("skills/demo/SKILL.md", SKILL.replace("---\n\n", f"allowed-tools: Read, {rule}\n---\n\n"))
                self.fires("[bash-wildcard]")

    def test_frontmatter_crlf_bom_and_eof(self) -> None:
        body = "---\nname: demo\nhooks: x\n---"
        for label, data in (("crlf", body.replace("\n", "\r\n") + "\r\n"), ("bom", "\ufeff" + body + "\n"),
                            ("eof", body)):
            with self.subTest(label=label):
                (self.repo.root / "skills/demo/SKILL.md").write_bytes(data.encode())
                self.fires("[hooks-frontmatter]")

    def test_unclosed_frontmatter(self) -> None:
        self.repo.write("skills/demo/notes.md", "---\nhooks: x\nno closing line\n")
        self.fires("[frontmatter]")

    def test_comment_line_inside_yaml_list(self) -> None:
        self.repo.write("skills/demo/SKILL.md", SKILL.replace("---\n\n", "allowed-tools:\n# c\n- Bash\n---\n\n"))
        self.fires("[bare-bash]")

    def test_paren_in_comment_cannot_hide_bash(self) -> None:
        # Codex review of PR #10: a stray ")" stopped the old splitter from separating the grant.
        for label, block, rule in (("indented", 'allowed-tools: "Bash"\n  # )', "[bare-bash]"),
                                   ("indented wildcard", 'allowed-tools: "' + "Bash(*)" + '"\n  # )', "[bash-wildcard]"),
                                   ("inline", "allowed-tools: Bash # )", "[bare-bash]"),
                                   ("list", "allowed-tools:\n  - Bash\n  # )", "[bare-bash]"),
                                   ("tools key", "tools: Read, " + "Bash(*)" + " # )", "[bash-wildcard]")):
            with self.subTest(label=label):
                self.repo.write("skills/demo/SKILL.md", SKILL.replace("---\n\n", block + "\n---\n\n"))
                self.fires(rule)

    def test_bash_lookalikes_ok(self) -> None:
        self.repo.write("skills/demo/SKILL.md",
                        SKILL.replace("---\n\n", "allowed-tools: Read, BashOutput, mcp__x__Bash, Bash(git status:*)\n---\n\n"))
        self.assertEqual(lint_content.lint(self.repo.root, self.repo.root), [])

    def test_duplicate_frontmatter_key(self) -> None:
        self.repo.write("skills/demo/SKILL.md",
                        SKILL.replace("---\n\n", "allowed-tools: " + "Bash(*)" + "\nallowed-tools: Read\n---\n\n"))
        self.fires("[duplicate-key]")
        self.fires("[bash-wildcard]")

    def test_empty_frontmatter_block_ok(self) -> None:
        self.repo.write("skills/demo/notes.md", "---\n---\n\nBody.\n")
        self.assertEqual(lint_content.lint(self.repo.root, self.repo.root), [])

    def test_stale_check_only_on_own_tree(self) -> None:
        policy = Repo()
        self.addCleanup(policy.tmp.cleanup)
        policy.write("scripts/lint-exempt.txt", "skills/demo/gone.sh line-len # covered file not in this tree\n")
        self.assertEqual(lint_content.lint(self.repo.root, policy.root), [])
        self.assertTrue(any("stale entry" in f for f in lint_content.lint(policy.root, policy.root)))

    def test_exempted_hit_passes(self) -> None:
        self.repo.write("skills/demo/s.sh", "echo " + "word " * 100 + "\n")
        self.repo.write("scripts/lint-exempt.txt", "skills/demo/s.sh line-len # generated prompt\n")
        self.assertEqual(lint_content.lint(self.repo.root, self.repo.root), [])

    def test_exemption_is_exact_path_not_glob(self) -> None:
        self.repo.write("skills/demo/nested/s.sh", "echo " + "word " * 100 + "\n")
        self.repo.write("scripts/lint-exempt.txt", "skills/demo/*.sh line-len # generated\n")
        self.fires("[line-len]")

    def test_exemption_is_rule_specific(self) -> None:
        self.repo.write("skills/demo/s.sh", "echo " + "word " * 100 + "\n" + "QUJD" * 60 + "\n")
        self.repo.write("scripts/lint-exempt.txt", "skills/demo/s.sh line-len # generated prompt\n")
        self.fires("[base64]")

    def test_stale_exemption(self) -> None:
        self.repo.write("scripts/lint-exempt.txt", "skills/demo/s.sh line-len # gone\n")
        hits = [f for f in lint_content.lint(self.repo.root, self.repo.root) if "stale entry" in f]
        self.assertEqual(len(hits), 1)

    def test_exemption_without_reason(self) -> None:
        self.repo.write("skills/demo/s.sh", "echo " + "word " * 100 + "\n")
        self.repo.write("scripts/lint-exempt.txt", "skills/demo/s.sh line-len\n")
        self.assertTrue(any("malformed entry" in f for f in lint_content.lint(self.repo.root, self.repo.root)))


class ValidateGuards(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = Repo()
        self.addCleanup(self.repo.tmp.cleanup)

    def fires(self, needle: str) -> None:
        hits = [e for e in validate.validate(self.repo.root) if needle in e]
        self.assertGreaterEqual(len(hits), 1, f"expected an error containing {needle!r}")

    def test_name_mismatch(self) -> None:
        self.repo.write("skills/demo/SKILL.md", SKILL.replace("name: demo", "name: other"))
        self.fires("name 'other' != 'demo'")

    def test_unquoted_colon_in_description(self) -> None:
        # Real YAML rejects ': ' in a plain scalar; skills.sh then silently drops the skill.
        self.repo.write("skills/demo/SKILL.md", SKILL.replace("Use when testing.", "Use when testing: a case."))
        self.fires("quote the value")

    def test_skill_over_150_lines(self) -> None:
        self.repo.write("skills/demo/SKILL.md", SKILL + "line\n" * 150)
        self.fires("over 150 lines")

    def test_quoted_colon_ok(self) -> None:
        self.repo.write("skills/demo/SKILL.md", SKILL.replace("Use when testing.", '"Use when testing: a case."'))
        self.assertEqual(validate.validate(self.repo.root), [])

    def test_not_kebab_case(self) -> None:
        self.repo.write("skills/Bad_Name/SKILL.md", SKILL.replace("name: demo", "name: Bad_Name"))
        self.fires("not kebab-case")

    def test_description_too_long(self) -> None:
        self.repo.write("skills/demo/SKILL.md", SKILL.replace("Use when testing.", "x" * 1025))
        self.fires("> 1024")

    def test_multiline_plain_description_too_long(self) -> None:
        body = "short\n" + ("  " + "word " * 20 + "\n") * 12
        self.repo.write("skills/demo/SKILL.md", "---\nname: demo\ndescription: " + body + "---\n\nBody.\n")
        self.fires("> 1024")

    def test_folded_description_too_long_with_blank_line(self) -> None:
        body = ">\n  short\n\n" + ("  " + "word " * 20 + "\n") * 12
        self.repo.write("skills/demo/SKILL.md", "---\nname: demo\ndescription: " + body + "---\n\nBody.\n")
        self.fires("> 1024")

    def test_comment_line_inside_description(self) -> None:
        body = "short\n# note\n" + ("  " + "word " * 20 + "\n") * 12
        self.repo.write("skills/demo/SKILL.md", "---\nname: demo\ndescription: " + body + "---\n\nBody.\n")
        self.fires("> 1024")

    def test_quoted_value_with_trailing_comment_ok(self) -> None:
        self.repo.write("skills/demo/SKILL.md", SKILL.replace("Use when testing.", '"Use when testing." # why'))
        self.assertEqual(validate.validate(self.repo.root), [])

    def test_unterminated_quote(self) -> None:
        self.repo.write("skills/demo/SKILL.md", SKILL.replace("Use when testing.", "'open"))
        self.fires("never closes")

    def test_missing_gotchas(self) -> None:
        (self.repo.root / "skills/demo/references/gotchas.md").unlink()
        self.fires("missing references/gotchas.md")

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
