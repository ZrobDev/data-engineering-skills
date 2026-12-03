# Changelog

All notable changes to this project are documented here. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions: [SemVer](https://semver.org/).

## [Unreleased]

### Changed
- The lint and the skill-tree checks now come from the skill guard, vendored from
  ZrobDev/devops-pipeline as `scripts/skill_guard.py` and pinned by sha256 in `validate.py`.
  `scripts/guard-profile.toml` lists the guard rules switched off here (none). The guard's
  break-the-guard tests moved with it; `tests/test_guards.py` keeps this repo's profile, pin
  and local checks.

### Added
- Lint: flag home-directory paths (`/home/<user>/`, `/Users/<user>/`, `~/<dir>`); `~/.<tool>/` passes.
- Lint: rule ids on every finding, and `scripts/lint-exempt.txt` exemptions that fail when stale.

### Fixed
- Lint: a `.claude/settings.local.json` outside a git checkout is a finding; only git can
  show it is the untracked per-user file (guard bumped to devops-pipeline a9b6184).
- Lint: an exemption waives one finding, not every finding of its rule in that file.
- Lint: lines of `=` separators are not wrapped base64; a non-UTF-8 file name is a finding,
  not a crash; a skipped dir in a tree with no `.git` is a finding, not skipped unseen.
- Validate: a `name` or `description` whose value starts on the next line is checked.
- Lint bypasses: symlinks, `allowed-tools`/`tools` written as a YAML list (indented or not), quoted
  frontmatter keys, a download piped to `/bin/sh`, base64 wrapped over several lines, and tracked
  files inside skipped dirs.
- Lint: `Bash(:*)` and `Bash(**)` count as wildcards, and frontmatter with a BOM, CRLF line
  endings or a closing `---` at end of file is read; a block that never closes is a finding.
- Lint and validate: a column-0 `#` comment no longer ends the key above it, a duplicate
  frontmatter key is a finding, and an empty frontmatter block is valid.
- Lint reports a stale exemption only when it checks its own tree, not a fork's.
- Lint finds Bash grants by search, so a `)` in a comment after `allowed-tools: Bash` (indented
  line or inline) no longer hides it, and comment-only lines are skipped at any indent.
- Lint reads the URL allowlist and exemptions from its own checkout, so main's lint run on a
  fork PR's tree applies main's lists, not the PR's.
- Validate: multi-line and folded descriptions are measured against the 1024 cap, and an
  unterminated quoted value is reported.

## [0.1.0] - 2026-11-09

### Added
- Skills: `sql-tuning`, `data-cleaning`, `etl-pipelines`, `data-modeling`, `lakehouse`, `de-vendors`, `de-orchestrate`.
- Agents: `de-scout` (haiku), `de-builder` (sonnet), `de-reviewer` (sonnet).
- `de-vendors` puller with 9 pinned vendor repos, a scan before install, and a per-project lock.
- CI: content lint, structure validation, guard tests, Cisco skill-scanner, gitleaks, zizmor.
