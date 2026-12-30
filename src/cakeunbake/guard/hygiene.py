"""Repository hygiene: what a tree and its commits may never hold.

Rules, each with a finding id:

- hygiene.rom: no ROM, disc image, disc file or dump is tracked, by file name or by the magic bytes of the file.
- hygiene.game-binary: no executable, library or object file is tracked, and no binary file over 1 MiB.
- hygiene.private-host: no private host name, private address or absolute host path in a text file.
- hygiene.binary: this framework itself tracks no binary file but a small PNG under `docs/assets/`.
- hygiene.banned-word: one banned word is never written in any tracked text file.
- hygiene.internal-ruling: the word for an internal decision, in any case, is never followed by digits in a tracked
  text file or in a commit message. No waiver exists, and no configuration turns the rule off.
- hygiene.ai-trailer: no commit carries an AI attribution trailer.
- hygiene.commit-format: each commit is one `type(scope): subject` line of at most 100 characters, with no body.
- hygiene.author: a commit being written has one human author and committer.

The rules over the bytes of a file stand in `cakeunbake.guard.gamebytes`.

Commits are read from `origin/main..HEAD`, else `main..HEAD`, else the last commit alone.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

from cakeunbake.guard.finding import Finding
from cakeunbake.guard.gamebytes import content_findings

ROM_SUFFIXES = frozenset(
    {
        ".z64", ".n64", ".v64", ".iso", ".bin", ".cue", ".chd", ".nes", ".sfc", ".smc", ".gba", ".gbc", ".gb",
        ".nds", ".3ds", ".cia", ".xci", ".nsp", ".wbfs", ".gcm", ".rvz", ".cso", ".ecm", ".mdf", ".nrg",
        ".irx", ".img", ".pak", ".msc", ".vag", ".adp", ".pss", ".ico", ".tm2", ".tim", ".dat",
    }
)  # fmt: skip
BINARY_SUFFIXES = frozenset(
    {
        ".exe", ".dll", ".so", ".dylib", ".apk", ".elf", ".o", ".obj", ".a", ".lib", ".sym", ".lnk",
        ".zip", ".7z", ".gz", ".xz", ".tar",
    }
)  # fmt: skip
TEXT_BINARY_EXCEPTIONS = frozenset({"COPYING.LIB"})
N64_MAGIC = frozenset({bytes.fromhex("80371240"), bytes.fromhex("37804012"), bytes.fromhex("40123780")})
OTHER_MAGIC = (b"NES\x1a", b"\x7fELF", b"MZ")
# The executable, configuration and archive names at the top of a PlayStation 2 disc.
DISC_NAME = re.compile(
    r"^(SL[EU]S_\d+\.\d+|SC[EU]S_\d+\.\d+|SLPM_\d+\.\d+|SYSTEM\.CNF|ZDATA\d*\.?|IOP\.IMG)$", re.I
)
SECTOR_SYNC = b"\0" + b"\xff" * 10 + b"\0"  # the first bytes of a raw CD sector
LARGE_BINARY = 1024 * 1024
SNIFF = 0x8006

PRIVATE_HOST = re.compile(
    r"\b[\w-]+[.](?:internal|lan|home[.]arpa|corp)(?![\w-])"
    r"|\b10\.\d{1,3}\.\d{1,3}\.\d{1,3}\b"
    r"|\b192\.168\.\d{1,3}\.\d{1,3}\b"
    r"|\b172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}\b"
)
_ROOTS = "|".join(("home", "mnt", "Users", "opt", "srv"))
HOST_PATH = re.compile(rf"(?:^|[^A-Za-z0-9_.-])/(?:{_ROOTS})/|[A-Za-z]:\\Users\\")
_AI_PARTS = (("cla", "ude"), ("cod", "ex"), ("copi", "lot"), ("gem", "ini"), ("anthro", "pic"), ("open", "ai"))
_AI = "|".join("".join(p) for p in _AI_PARTS)
AI_TRAILER = re.compile(rf"^(?:co-authored-by:.*(?:{_AI})|generated (?:with|by)\b.*)", re.I | re.M)
BANNED_WORD = re.compile(r"\b" + "".join(("exca", "vat")) + r"\w*", re.I)
INTERNAL_RULING = re.compile("ruling" + r"[\s#:.-]{0,3}\d+", re.I)
RULING_MESSAGE = "an internal ruling number is never written, state the rule in words"
COMMIT_FORMAT = re.compile(r"^[a-z]+\([^\s()]+\)!?: \S.*$")
COMMIT_MAX = 100
SCISSORS = "# ------------------------ >8 ------------------------"
ATTRIBUTION = re.compile(
    r"^\s*(co-authored-by|co-committed-by|also-by|authored-by|generated-by|assisted-by|" + "cla" + r"ude-session)\s*:",
    re.I | re.M,
)
AI_CREDIT = re.compile(rf"{_AI}|generated with|chat" + "gpt", re.I)
NOT_ONE_HUMAN = re.compile(rf"{_AI}|[,;&]", re.I)
SECOND_SENTENCE = re.compile(r"\.\s+[A-Za-z0-9]")
AUTHOR_IDENTS = ("GIT_AUTHOR_IDENT", "GIT_COMMITTER_IDENT")
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
README_IMAGE = 65536


def git(root: Path, *args: str) -> str | None:
    """The output of a git command in a tree, or None when git fails or the tree is no repository."""
    try:
        command = ["git", "-c", f"safe.directory={root.resolve()}", "-C", str(root), *args]
        done = subprocess.run(command, capture_output=True, check=False, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.decode(errors="replace") if done.returncode == 0 else None


def is_repository(root: Path) -> bool:
    """True when `root` is the top folder of a git repository, not a folder inside one."""
    top = git(root, "rev-parse", "--show-toplevel")
    return top is not None and Path(top.strip()).resolve() == root.resolve()


def tracked_files(root: Path) -> list[Path]:
    """The files git tracks, or every file outside `.git` when the tree is no repository."""
    listed = git(root, "ls-files", "-z", "--cached") if is_repository(root) else None
    if listed is not None:
        return [root / p for p in listed.split("\0") if p and (root / p).is_file()]
    return sorted(p for p in root.rglob("*") if p.is_file() and ".git" not in p.relative_to(root).parts)


def _rel(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def _head(path: Path) -> bytes:
    with path.open("rb") as handle:
        return handle.read(SNIFF)


def file_findings(root: Path, files: list[Path]) -> list[Finding]:
    """The rom, binary, game byte and private host rules over a list of files."""
    out: list[Finding] = []
    for path in files:
        rel = _rel(root, path)
        suffix = path.suffix.lower()
        head = _head(path)
        size = path.stat().st_size
        binary = b"\0" in head
        out += content_findings(rel, path.read_bytes())
        if suffix in ROM_SUFFIXES or DISC_NAME.match(path.name):
            out.append(Finding("hygiene.rom", rel, "a ROM, a disc image or a dump is never tracked"))
        elif (
            head[:4] in N64_MAGIC
            or head.startswith(SECTOR_SYNC)
            or head.startswith(b"NES\x1a")
            or (len(head) >= SNIFF and head[0x8001:0x8006] == b"CD001")
        ):
            out.append(Finding("hygiene.rom", rel, "the first bytes are a game image, not source"))
        elif (suffix in BINARY_SUFFIXES and (binary or path.name.upper() not in TEXT_BINARY_EXCEPTIONS)) or (
            binary and head.startswith(OTHER_MAGIC[1:])
        ):
            out.append(Finding("hygiene.game-binary", rel, "an executable, a library or an archive is never tracked"))
        elif binary and size > LARGE_BINARY:
            out.append(Finding("hygiene.game-binary", rel, f"a binary of {size} bytes is over the 1 MiB bound"))
        if binary or size > LARGE_BINARY:
            continue
        text = path.read_text(errors="replace")
        for pattern, what in ((PRIVATE_HOST, "a private host name or address"), (HOST_PATH, "an absolute host path")):
            hit = pattern.search(text)
            if hit and not _self_description(rel):
                line = text.count("\n", 0, hit.start()) + 1
                out.append(Finding("hygiene.private-host", f"{rel}:{line}", f"{what} is tracked"))
        ruling = INTERNAL_RULING.search(text)
        if ruling:
            line = text.count("\n", 0, ruling.start()) + 1
            out.append(Finding("hygiene.internal-ruling", f"{rel}:{line}", RULING_MESSAGE))
        word = BANNED_WORD.search(text)
        if word:
            line = text.count("\n", 0, word.start()) + 1
            out.append(Finding("hygiene.banned-word", f"{rel}:{line}", "the word is never written, name the action"))
    return out


def _self_description(rel: str) -> bool:
    """The guard source and the hygiene script name the patterns they refuse, so they are not read for them."""
    return rel in ("bin/hygiene", "src/cakeunbake/guard/hygiene.py")


def commit_range(root: Path) -> list[str]:
    """The git arguments that list the commits to read."""
    for base in ("origin/main", "main"):
        if git(root, "rev-parse", "--verify", "--quiet", f"{base}^{{commit}}") is not None:
            return [f"{base}..HEAD"]
    return ["-n", "1", "HEAD"]


def message_findings(sha: str, message: str) -> list[Finding]:
    """The commit rules over one commit message."""
    out: list[Finding] = []
    lines = message.strip("\n").splitlines()
    subject = lines[0] if lines else ""
    short = sha[:10]
    if not COMMIT_FORMAT.match(subject) or len(subject) > COMMIT_MAX:
        out.append(Finding("hygiene.commit-format", short, f"not type(scope): subject within {COMMIT_MAX} characters"))
    if any(line.strip() for line in lines[1:]):
        out.append(Finding("hygiene.commit-format", short, "a commit is one subject line with no body"))
    if INTERNAL_RULING.search(message):
        out.append(Finding("hygiene.internal-ruling", short, RULING_MESSAGE))
    if AI_TRAILER.search(message):
        out.append(Finding("hygiene.ai-trailer", short, "an AI attribution trailer is never written"))
    return out


def commit_findings(root: Path) -> list[Finding]:
    """The commit rules over every commit in the range. A tree with no repository has none to read."""
    if not is_repository(root):
        return []
    listed = git(root, "rev-list", "--no-merges", *commit_range(root))
    if listed is None:
        return []
    out: list[Finding] = []
    for sha in listed.split():
        message = git(root, "show", "-s", "--format=%B", sha)
        out += message_findings(sha, message or "")
    return out


def written_message(message: str) -> str:
    """The message a commit keeps from the editor: nothing from the scissors on, and no comment line."""
    lines = message.split("\n")
    if SCISSORS in lines:
        lines = lines[: lines.index(SCISSORS)]
    return "\n".join(line for line in lines if not line.startswith("#"))


def hook_findings(root: Path, message: str) -> list[Finding]:
    """The rules a commit must hold before git writes it, which the commit-msg hook of a repository runs.

    @param root the repository folder
    @param message the message file as git hands it to the hook
    @return one finding per broken rule
    """
    text = written_message(message)
    out = message_findings("message", text)
    subject = text.strip("\n").split("\n", 1)[0]
    if SECOND_SENTENCE.search(subject):
        out.append(Finding("hygiene.commit-format", "message", "a subject is one short sentence"))
    if ATTRIBUTION.search(text) or AI_CREDIT.search(text):
        out.append(Finding("hygiene.ai-trailer", "message", "an attribution trailer or AI credit is never written"))
    for ident in AUTHOR_IDENTS:
        found = git(root, "var", ident)
        person = "" if found is None else found.rsplit(">", 1)[0]
        if not person or NOT_ONE_HUMAN.search(person):
            out.append(Finding("hygiene.author", "message", f"{ident} names no single human: {person!r}"))
    return out


def check(root: Path) -> list[Finding]:
    """Check a tree and its commits.

    @param root the repository folder
    @return one finding per broken rule, empty when every rule holds
    """
    files = tracked_files(root)
    findings = file_findings(root, files)
    findings += commit_findings(root)
    return findings


def _readme_image(rel: str, data: bytes) -> bool:
    """True for the one binary this repository tracks: a real PNG of at most 64 KiB under docs/assets/."""
    return (
        rel.startswith("docs/assets/") and rel.endswith(".png") and data[:8] == PNG_MAGIC and len(data) <= README_IMAGE
    )


def binary_findings(root: Path, files: list[Path]) -> list[Finding]:
    """Every file that is no UTF-8 text and no image of the README."""
    out: list[Finding] = []
    for path in files:
        rel, data = _rel(root, path), path.read_bytes()
        try:
            text = "\0" not in data.decode()
        except UnicodeDecodeError:
            text = False
        if not text and not _readme_image(rel, data):
            out.append(Finding("hygiene.binary", rel, "binary content is never tracked"))
    return out


def main() -> int:
    """Check the hygiene of the repository in the current folder, which this framework runs on itself."""
    root = Path.cwd()
    findings = check(root) + binary_findings(root, tracked_files(root))
    lines = [finding.text() for finding in findings] + [f"hygiene: {len(findings)} findings"]
    sys.stdout.write("\n".join(lines) + "\n")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
