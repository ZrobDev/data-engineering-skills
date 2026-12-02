#!/usr/bin/env python3
"""Content lint: the skill guard's lint over this repo (rules: scripts/skill_guard.py).

Each finding is `<path>: [<rule id>] <message>`. Policy is read from this checkout's
scripts/ (guard-profile.toml, url-allowlist.txt, lint-exempt.txt), never from ROOT.

Usage: lint_content.py [ROOT]   (exit 1 on any finding)
"""
import skill_guard

if __name__ == "__main__":
    skill_guard.cli("lint_content", skill_guard.lint)
