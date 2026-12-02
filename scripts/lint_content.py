#!/usr/bin/env python3
"""Content lint: everything in this repo must be small, plain, reviewable text.

Rules exist because of real 2026 skill-poisoning techniques: pipe-to-shell
"prerequisites", base64 payloads, precompiled .pyc, instructions hidden in Office
files, and padding that pushes content past a scanner's window.

Each finding carries a rule id: `<path>: [<rule>] <message>`.

Exemptions: scripts/lint-exempt.txt, one `<path> <rule> # reason` per line (an exact
repo-relative path, no globs). An entry that matches no finding is itself a finding,
so exemptions cannot go stale.

Policy (the URL allowlist and the exemptions) is read from this script's own checkout,
never from ROOT. In CI they are the same tree; when a maintainer runs main's lint on a
fork PR's tree, main's policy applies and the PR's own lists are ignored.

Usage: lint_content.py [ROOT]   (exit 1 on any finding)
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

MAX_BYTES = 64 * 1024
MAX_LINES = 2000
MAX_LINE_LEN = 400
SKIP_DIRS = {".git", ".venv", "__pycache__", ".pytest_cache", ".ruff_cache", "node_modules"}
BAD_EXT = {
    ".pyc", ".pyo", ".so", ".dll", ".dylib", ".exe", ".bin", ".o", ".a", ".class", ".jar", ".whl",
    ".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar",
    ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt", ".ods", ".odp", ".rtf", ".pdf",
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".svgz",
}
PIPE_TO_SHELL = re.compile(
    r"\b(?:curl|wget|iwr|irm)\b[^\n|]*\|\s*(?:sudo\s+)?(?:\S*/)?(?:ba|z|da|fi)?sh\b", re.I
)
BASE64_BLOB = re.compile(r"[A-Za-z0-9+/]{200,}={0,2}")
# shortcut: a payload wrapped at 60+ chars per line for 4+ lines; shorter wraps slip through,
# and the scanner's window is the backstop.
BASE64_WRAPPED = re.compile(r"(?:^[ \t]*[A-Za-z0-9+/=]{60,}[ \t]*\r?\n){4,}", re.M)
URL = re.compile(r"https?://[^\s<>()\[\]{}\"'`]+", re.I)
NET_IMPORT = re.compile(
    r"^\s*(?:import|from)\s+(?:urllib|http|socket|requests|httpx|aiohttp|ftplib|smtplib|telnetlib)\b", re.M
)
# A user's home directory names the machine and its owner; ~/.<tool>/ and <placeholders> pass.
HOME_PATH = re.compile(r"/home/[A-Za-z0-9._-]+/|/Users/[A-Za-z0-9._-]+/|~/[A-Za-z0-9_-]")
FRONTMATTER = re.compile(r"\A---\n(?:(.*?)\n)?---\n", re.S)  # an empty block is valid
EXEMPT_FILE = "scripts/lint-exempt.txt"
POLICY_ROOT = Path(__file__).resolve().parent.parent
# Every Bash grant, found by search rather than by splitting the value, so stray brackets or
# comments around it cannot merge it into a larger token. group(1) is its "(...)" rule, if any.
BASH_GRANT = re.compile(r"(?<![\w.-])Bash\b(\s*\([^()]*\))?")
# A rule whose pattern is only wildcards and colons, e.g. (*), (:*), (**).
BASH_WILDCARD = re.compile(r"\([:*]*\*[:*]*\)")

Finding = tuple[str, str, str]  # (path, rule, message)


def allowlist(policy: Path) -> set[str]:
    f = policy / "scripts" / "url-allowlist.txt"
    lines = f.read_text().splitlines() if f.exists() else []
    return {ln.strip().lower() for ln in lines if ln.strip() and not ln.startswith("#")}


def host_ok(host: str, allowed: set[str]) -> bool:
    host = host.lower().rstrip(".")
    return any(host == a or host.endswith("." + a) for a in allowed)


def tracked(root: Path, rel: str) -> bool:
    """True if git tracks rel under root. Outside a repo nothing is tracked; if git itself
    can't run, assume tracked so the guard fails closed."""
    try:
        r = subprocess.run(["git", "-C", str(root), "ls-files", "--error-unmatch", "--", rel],
                           capture_output=True)
    except OSError:
        return True
    return r.returncode == 0


def tool_findings(rel: str, text: str) -> list[Finding]:
    # A loader may accept a BOM, CRLF, or a closing --- at end of file; read them the same way.
    text = text.removeprefix("\ufeff").replace("\r\n", "\n")
    m = FRONTMATTER.match(text if text.endswith("\n") else text + "\n")
    if not m:
        if text.startswith("---\n"):
            return [(rel, "frontmatter", "starts with --- but the frontmatter block never closes")]
        return []
    out = []
    values: dict[str, str] = {}
    key = ""
    for line in (m.group(1) or "").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):  # blank and comment lines are skipped
            continue
        # an indented line, or an indentless "- item" (valid YAML), belongs to the key above
        if (line[:1].isspace() or line.startswith("- ")) and key:
            values[key] += ", " + line.strip().removeprefix("- ")
            continue
        key, _, val = line.partition(":")
        # shortcut: quoted keys are unquoted; YAML escapes and flow mappings are not decoded.
        # The scanner's behavioral pass is the backstop for those.
        key = key.strip().strip("'\"")
        if key in values:  # loaders differ on which duplicate wins, so check both and flag it
            out.append((rel, "duplicate-key", f"frontmatter key {key!r} appears more than once"))
            values[key] += ", " + val
        else:
            values[key] = val
    for key, val in values.items():
        if key == "hooks":
            out.append((rel, "hooks-frontmatter", "frontmatter declares hooks"))
        if key not in ("allowed-tools", "tools"):
            continue
        # shortcut: an unclosed or nested "(" reads as bare Bash, which fails closed.
        rules = [g.group(1) for g in BASH_GRANT.finditer(val)]
        if any(r and BASH_WILDCARD.fullmatch(re.sub(r"\s", "", r)) for r in rules):
            out.append((rel, "bash-wildcard", f"{key} grants Bash(*) or an equivalent wildcard"))
        if key == "allowed-tools" and any(r is None for r in rules):
            out.append((rel, "bare-bash", "allowed-tools pre-approves bare Bash; scope it, e.g. Bash(git status:*)"))
    return out


def tracked_in_skipped_dirs(root: Path) -> list[Finding]:
    """SKIP_DIRS is for local tool output. A tracked file inside one would skip every check."""
    try:
        r = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True)
    except OSError:  # no git: fail closed rather than skip the check
        return [(".", "skipped-dir", "git could not run; cannot prove skipped dirs hold no tracked files")]
    if r.returncode != 0:
        if (root / ".git").exists():  # a real checkout git can't read: fail closed
            return [(".", "skipped-dir", "git ls-files failed in a checkout; cannot prove skipped dirs are clean")]
        return []  # not a git checkout (unit-test temp dirs): nothing is tracked
    paths = [p for p in r.stdout.decode().split("\0") if p]
    return [(p, "skipped-dir", "tracked file inside a dir the lint skips") for p in paths
            if any(part in SKIP_DIRS for part in Path(p).parts)]


def scan(root: Path, allowed: set[str]) -> list[Finding]:
    findings: list[Finding] = tracked_in_skipped_dirs(root)
    for p in sorted(root.rglob("*")):
        rel_parts = p.relative_to(root).parts
        if any(part in SKIP_DIRS for part in rel_parts):
            continue
        rel = p.relative_to(root).as_posix()
        if p.is_symlink():  # is_dir()/read_bytes() would follow it to unreviewed content
            findings.append((rel, "symlink", "symlink (its target is outside review)"))
            continue
        if p.is_dir():
            if p.name == "hooks":
                findings.append((rel, "hooks-dir", "hooks/ directory (plugin hooks run code on install machines)"))
            continue
        if p.name == "hooks.json":
            findings.append((rel, "hooks-json", "hooks.json"))
        # Repo-level agent config runs hooks or injects instructions into any session opened in a
        # clone. An untracked settings.local.json is the gitignored per-user file, so a local run
        # must not fire; a tracked one ships to every clone like any other config.
        local = p.name == "settings.local.json" and not tracked(root, rel)
        if p.name == ".mcp.json" or (".claude" in rel_parts and not local):
            findings.append((rel, "agent-config", "repo-level agent config (.claude/ or .mcp.json)"))
        if p.suffix.lower() in BAD_EXT:
            findings.append((rel, "binary-ext", f"binary/archive/office file type {p.suffix}"))
            continue
        data = p.read_bytes()
        if len(data) > MAX_BYTES:
            findings.append((rel, "max-bytes", f"{len(data)} bytes > {MAX_BYTES}"))
        if b"\0" in data:
            findings.append((rel, "nul", "NUL byte (binary content)"))
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            findings.append((rel, "utf8", "not UTF-8 text"))
            continue
        lines = text.splitlines()
        if len(lines) > MAX_LINES:
            findings.append((rel, "max-lines", f"{len(lines)} lines > {MAX_LINES}"))
        for n, line in enumerate(lines, 1):
            if len(line) > MAX_LINE_LEN:
                findings.append((rel, "line-len", f"line {n}: {len(line)} chars > {MAX_LINE_LEN}"))
            if PIPE_TO_SHELL.search(line):
                findings.append((rel, "pipe-to-shell", f"line {n}: download piped to a shell"))
            if HOME_PATH.search(line):
                findings.append((rel, "home-path", f"line {n}: home-directory path (machine identifier)"))
            if BASE64_BLOB.search(line):
                findings.append((rel, "base64", f"line {n}: base64-like blob"))
            for url in URL.findall(line):
                try:
                    host = urlsplit(url).hostname or ""  # parsed, so user@host and :port can't spoof it
                except ValueError:
                    host = ""
                if not host_ok(host, allowed):
                    findings.append((rel, "url-host", f"line {n}: URL host not in scripts/url-allowlist.txt: {host}"))
        if BASE64_WRAPPED.search(text):
            findings.append((rel, "base64", "base64-like block wrapped over several lines"))
        if p.suffix == ".md":
            findings += tool_findings(rel, text)
        if p.suffix == ".py" and rel.startswith("skills/") and NET_IMPORT.search(text):
            findings.append((rel, "net-import", "network module import in a skill script"))
    return findings


def exemptions(policy: Path) -> list[tuple[str, str, str]]:
    """(path, rule, raw line) per entry; a malformed line is returned with rule '' so it fails."""
    f = policy / EXEMPT_FILE
    out = []
    for raw in (f.read_text().splitlines() if f.exists() else []):
        body = raw.split("#", 1)[0].split()
        if not body:
            continue
        has_reason = "#" in raw and raw.split("#", 1)[1].strip()
        out.append((body[0], body[1] if len(body) == 2 and has_reason else "", raw))
    return out


def lint(root: Path, policy: Path = POLICY_ROOT) -> list[str]:
    """Findings for the tree at root, under the allowlist and exemptions found at policy."""
    found = scan(root, allowlist(policy))
    out = []
    used: set[int] = set()
    entries = exemptions(policy)
    for path, rule, msg in found:
        hit = [i for i, (g, r, _) in enumerate(entries) if r == rule and path == g]
        if hit:
            used.update(hit)
        else:
            out.append(f"{path}: [{rule}] {msg}")
    own_tree = root.resolve() == policy.resolve()  # main's list on a fork's tree can't go stale there
    for i, (g, r, raw) in enumerate(entries):
        if not r:
            out.append(f"{EXEMPT_FILE}: malformed entry (need '<path> <rule> # reason'): {raw}")
        elif i not in used and own_tree:
            out.append(f"{EXEMPT_FILE}: stale entry matches no finding: {raw}")
    return out


def _selftest() -> None:
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "skills/x").mkdir(parents=True)
        (root / "skills/x/SKILL.md").write_text("---\nname: x\ndescription: d\n---\n\nBody.\n")
        assert lint(root, root) == [], lint(root, root)
        (root / "skills/x/s.sh").write_text("word " * 100 + "\n")
        assert any("[line-len]" in f for f in lint(root, root))
        (root / "scripts").mkdir()
        (root / EXEMPT_FILE).write_text("skills/x/s.sh line-len # generated\n")
        assert lint(root, root) == []
        (root / "skills/x/s.sh").unlink()
        assert any("stale entry" in f for f in lint(root, root))


if __name__ == "__main__":
    _selftest()
    root = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent)
    found = lint(root)
    for f in found:
        print(f)
    print(f"lint_content: {len(found)} finding(s)", file=sys.stderr)
    sys.exit(1 if found else 0)
