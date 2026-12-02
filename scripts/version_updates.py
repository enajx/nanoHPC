#!/usr/bin/env python3
"""Find new releases of the programs nanoHPC downloads at a pinned version, and change the pins.

Run weekly by .github/workflows/version-updates.yml, which then runs the unit tests and opens a pull request.
The pins are in src/nanohpc/deploy.py: a version and, for each CPU type, the SHA-256 the maker publishes.
Which releases are taken:
- Grafana: the newest in the pinned minor line (13.2.x), security releases (13.2.8+security-01) included.
- Prometheus, Alertmanager, node_exporter, Node.js, uv, certbot: the newest in the pinned major line.
A newer release outside the line is not taken; it is listed as held back in the commit message.
Versions in the tests that follow a pin (a line that names the program and holds its old version) change too.

Usage: scripts/version_updates.py --repo DIR --message FILE
"""

import argparse
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.request import Request, urlopen

DEPLOY = "src/nanohpc/deploy.py"


@dataclass(frozen=True)
class Program:
    """A downloaded program: where its pin starts in deploy.py, where its releases are listed, which line it
    follows, its download address ({version}, {arch}: the pin's CPU type names), and how its checksums are
    published ("file": <download>.sha256, "list": a list next to the download, "none": no checksum pinned)."""

    name: str
    anchor: str
    releases: str
    line: str
    url: str
    checksums: str
    test_word: str


PROGRAMS = (
    Program(
        "Prometheus",
        '"prometheus":',
        "github:prometheus/prometheus",
        "major",
        "https://github.com/prometheus/prometheus/releases/download/v{version}/prometheus-{version}.linux-{arch}.tar.gz",
        "list:sha256sums.txt",
        "prometheus",
    ),
    Program(
        "node_exporter",
        '"node_exporter":',
        "github:prometheus/node_exporter",
        "major",
        "https://github.com/prometheus/node_exporter/releases/download/v{version}/node_exporter-{version}.linux-{arch}.tar.gz",
        "list:sha256sums.txt",
        "node_exporter",
    ),
    Program(
        "Alertmanager",
        '"alertmanager":',
        "github:prometheus/alertmanager",
        "major",
        "https://github.com/prometheus/alertmanager/releases/download/v{version}/alertmanager-{version}.linux-{arch}.tar.gz",
        "list:sha256sums.txt",
        "alertmanager",
    ),
    Program(
        "Grafana",
        '"grafana":',
        "github:grafana/grafana",
        "minor",
        "https://dl.grafana.com/oss/release/grafana-{version}.linux-{arch}.tar.gz",
        "file",
        "grafana",
    ),
    Program(
        "Node.js",
        "NODE: dict[str, Any] =",
        "nodejs",
        "major",
        "https://nodejs.org/dist/v{version}/node-v{version}-linux-{arch}.tar.xz",
        "list:SHASUMS256.txt",
        "node",
    ),
    Program(
        "uv",
        "UV: dict[str, Any] =",
        "github:astral-sh/uv",
        "major",
        "https://github.com/astral-sh/uv/releases/download/{version}/uv-{arch}-unknown-linux-gnu.tar.gz",
        "file",
        "uv",
    ),
    Program("certbot", "CERTBOT: dict[str, Any] =", "pypi:certbot", "major", "", "none", "certbot"),
)

VERSION = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:\+security-(\d+))?$")
CHECKSUM = re.compile(r'"(\w+)":\s*"([0-9a-f]{64})"')


def parse(version: str) -> tuple[int, int, int, int] | None:
    """A stable release as numbers to compare, or None for a pre-release or another form."""
    match = VERSION.match(version)
    return None if match is None else (int(match[1]), int(match[2]), int(match[3]), int(match[4] or 0))


def choose(pinned: str, releases: list[str], line: str) -> tuple[str | None, str | None]:
    """The newest release to take in the pinned line, and the newest one outside it, each only when newer."""
    current = parse(pinned)
    if current is None:
        raise RuntimeError(f"the pinned version {pinned} is not a stable release number")
    width = {"minor": 2, "major": 1}[line]
    newer = sorted(
        (numbers, release) for release in releases if (numbers := parse(release)) is not None and numbers > current
    )
    inside = [release for numbers, release in newer if numbers[:width] == current[:width]]
    outside = [release for numbers, release in newer if numbers[:width] != current[:width]]
    return (inside[-1] if inside else None), (outside[-1] if outside else None)


def pin_pattern(program: Program) -> re.Pattern[str]:
    """The program's pin in deploy.py: its version, then (when pinned) its checksums per CPU type."""
    return re.compile(
        re.escape(program.anchor) + r'\s*\{\s*"version":\s*"(?P<version>[^"]+)"(?:,\s*"sha256":\s*\{(?P<sums>[^}]*)\})?'
    )


def read_pin(repo: Path, program: Program) -> tuple[str, dict[str, str]]:
    """The pinned version and the checksum per CPU type ({} for a program without checksums)."""
    found = pin_pattern(program).findall((repo / DEPLOY).read_text())
    if len(found) != 1:
        raise RuntimeError(f"{program.name}: its pin ({program.anchor}) is not found once in {DEPLOY}")
    version, sums = found[0]
    return version, dict(CHECKSUM.findall(sums))


def apply(repo: Path, program: Program, version: str, checksums: dict[str, str]) -> None:
    """Change the program's pin to the new version and checksums, and its old version in the tests."""
    old, old_sums = read_pin(repo, program)
    path = repo / DEPLOY
    text = path.read_text()
    match = pin_pattern(program).search(text)
    assert match is not None
    start, end = match.span()
    block = match[0].replace(f'"version": "{old}"', f'"version": "{version}"', 1)
    for arch, digest in old_sums.items():
        block = block.replace(f'"{arch}": "{digest}"', f'"{arch}": "{checksums[arch]}"', 1)
    path.write_text(text[:start] + block + text[end:])
    old_version = re.compile(rf"(?<![\w.]){re.escape(old)}(?![\w.])")
    for test in sorted((repo / "tests").rglob("*.py")):
        lines = test.read_text().splitlines(keepends=True)
        changed = [old_version.sub(version, line) if program.test_word in line.lower() else line for line in lines]
        if changed != lines:
            test.write_text("".join(changed))


def fetch(url: str) -> bytes:
    """Download a page; GitHub's API gets the job's token when there is one."""
    headers = {"User-Agent": "nanohpc-version-updates"}
    if url.startswith("https://api.github.com/") and os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"
    with urlopen(Request(url, headers=headers), timeout=120) as response:
        return response.read()


def releases(program: Program) -> list[str]:
    """The program's published releases (drafts and pre-releases left out; parse() drops the other forms)."""
    if program.releases == "nodejs":
        return [entry["version"].lstrip("v") for entry in json.loads(fetch("https://nodejs.org/dist/index.json"))]
    if program.releases.startswith("pypi:"):
        found = json.loads(fetch(f"https://pypi.org/pypi/{program.releases.removeprefix('pypi:')}/json"))
        return [
            version for version, files in found["releases"].items() if files and not all(f["yanked"] for f in files)
        ]
    repository = program.releases.removeprefix("github:")
    found = json.loads(fetch(f"https://api.github.com/repos/{repository}/releases?per_page=100"))
    return [entry["tag_name"].lstrip("v") for entry in found if not entry["draft"] and not entry["prerelease"]]


def published_checksum(program: Program, version: str, arch: str) -> str:
    """The SHA-256 the maker publishes for the download for one CPU type."""
    url = program.url.format(version=version, arch=arch)
    if program.checksums == "file":
        return fetch(f"{url}.sha256").decode().split()[0]
    folder, name = url.rsplit("/", 1)
    sums = f"{folder}/{program.checksums.removeprefix('list:')}"
    for line in fetch(sums).decode().splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].lstrip("*") == name:
            return parts[0]
    raise RuntimeError(f"no checksum for {name} in {sums}")


def message(updated: list[str], held: list[str]) -> str:
    """The commit message and pull request text: a one-liner and one bullet per change."""
    bullets = [f"- {line}" for line in updated] + [f"- held back (outside the pinned line): {line}" for line in held]
    return "\n".join(["Update the downloaded programs", "", *bullets]) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--message", required=True, type=Path)
    arguments = parser.parse_args()
    updated: list[str] = []
    held: list[str] = []
    # A release page that does not answer stops the job (and so fails the workflow): no pin changes half-checked.
    for program in PROGRAMS:
        pinned, sums = read_pin(arguments.repo, program)
        newest, beyond = choose(pinned, releases(program), program.line)
        if beyond is not None:
            held.append(f"{program.name} {beyond} (pinned {pinned})")
        if newest is None:
            print(f"{program.name} {pinned}: up to date", flush=True)
            continue
        checksums = {arch: published_checksum(program, newest, arch) for arch in sums}
        apply(arguments.repo, program, newest, checksums)
        updated.append(f"{program.name} {pinned} -> {newest}")
        print(f"{program.name} {pinned} -> {newest}", flush=True)
    arguments.message.write_text(message(updated, held))
    print(message(updated, held))


if __name__ == "__main__":
    main()
