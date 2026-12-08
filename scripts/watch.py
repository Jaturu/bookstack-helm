#!/usr/bin/env python3
"""Move the image recipe to BookStack's newest release, with fresh build pins.

Edits image/VERSION, image/bookstack.yaml and compose/ in place and writes the
pull request text. Nothing changes while the newest release is the current one,
unless --pins asks for the newest build packages alone.
"""

from __future__ import annotations

import argparse
import io
import re
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

SOURCE = "https://source.bookstackapp.com/bookstack.git"
WOLFI = "https://packages.wolfi.dev/os"
ARCHES = ("x86_64", "aarch64")
# BookStack's own test matrix names the PHP versions a release supports.
PHP_TESTS = ".forgejo/workflows/test-php.yml"


def numbers(version: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", version))


def newest_release(ls_remote: str) -> tuple[str, str]:
    """The newest release tag in `git ls-remote --tags` output and its commit."""
    tags: dict[str, str] = {}
    for line in ls_remote.splitlines():
        sha, ref = line.split("\t")
        name = ref.removeprefix("refs/tags/")
        peeled = name.endswith("^{}")
        name = name.removesuffix("^{}")
        if re.fullmatch(r"v\d+\.\d+(\.\d+)?", name) and (peeled or name not in tags):
            tags[name] = sha
    tag = max(tags, key=numbers)
    return tag, tags[tag]


def parse_index(text: str) -> dict[str, set[str]]:
    """Every version of every package in an APKINDEX."""
    versions: dict[str, set[str]] = {}
    for block in text.split("\n\n"):
        fields = dict(line.split(":", 1) for line in block.splitlines() if ":" in line)
        if "P" in fields and "V" in fields:
            versions.setdefault(fields["P"], set()).add(fields["V"])
    return versions


def newest_package(name: str, indexes: list[dict[str, set[str]]]) -> str | None:
    """The newest version that every architecture has."""
    common = set.intersection(*(index.get(name, set()) for index in indexes))
    return max(common, key=numbers, default=None)


def newest_php(matrix: str, indexes: list[dict[str, set[str]]]) -> str:
    """The newest PHP BookStack tests with that Wolfi has on every architecture."""
    line = re.search(r"^\s*php: \[(.*)\]", matrix, re.M)
    if not line:
        raise ValueError(f"no PHP versions in {PHP_TESTS}")
    tested = re.findall(r"\d+\.\d+", line.group(1))
    return max((v for v in tested if newest_package(f"php-{v}", indexes)), key=numbers)


def replace_one(pattern: str, value: str, text: str) -> str:
    new, count = re.subn(pattern, lambda m: m.group(1) + value, text, flags=re.M)
    if count != 1:
        raise ValueError(f"expected one match for {pattern!r}, found {count}")
    return new


def update_pins(recipe: str, php: str, indexes: list[dict[str, set[str]]]) -> str:
    def bump(match: re.Match) -> str:
        return f"{match.group(1)}={newest_package(match.group(2), indexes) or match.group(3)}"

    recipe = re.sub(r"^(      - ([a-z0-9-]+))=(\d\S*)$", bump, recipe, flags=re.M)
    build = newest_package(f"php-{php}", indexes)
    if not build:
        raise ValueError(f"Wolfi has no php-{php}")
    recipe = replace_one(r'^(  php: )"[^"]+"', f'"{php}"', recipe)
    return replace_one(r"^(  php-build: )\S+", build, recipe)


def git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


def fetch_index(arch: str) -> dict[str, set[str]]:
    with urllib.request.urlopen(f"{WOLFI}/{arch}/APKINDEX.tar.gz", timeout=120) as response:
        data = response.read()
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        return parse_index(tar.extractfile("APKINDEX").read().decode())


def summary(old: str, new: str, commit: str, old_php: str, php: str) -> str:
    if new == old:
        return "# Newest Wolfi build packages\n\nUpdates the packages the apk is built with.\n"
    lines = [
        f"# BookStack {new}",
        "",
        f"Moves the image from {old} to {new}, commit `{commit}`, and updates the pinned "
        "build packages. Merging this publishes the image.",
        "",
        "Before merging, read the [release notes](https://www.bookstackapp.com/blog/) for "
        "changed requirements.",
        "",
        "The chart keeps deploying its own version until `appVersion` is changed.",
    ]
    if php != old_php:
        lines += [
            "",
            f"PHP moves from {old_php} to {php}. `docs/image.md` and the comparison images in "
            "`rescan.yaml` still name the old version.",
        ]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pins", action="store_true", help="Update the build packages without a new release.")
    parser.add_argument("--summary", type=Path, required=True)
    args = parser.parse_args(argv)

    version_file, recipe_file = Path("image/VERSION"), Path("image/bookstack.yaml")
    old = version_file.read_text().strip()
    recipe = recipe_file.read_text()
    old_php = re.search(r'^  php: "([^"]+)"', recipe, re.M).group(1)
    new, commit, php = old, "", old_php
    tag, sha = newest_release(git("ls-remote", "--tags", SOURCE))
    if numbers(tag) > numbers(old):
        new, commit = tag, sha
    elif not args.pins:
        print(f"{old} is the newest release")
        return 0

    indexes = [fetch_index(arch) for arch in ARCHES]
    if new != old:
        with tempfile.TemporaryDirectory() as tmp:
            git("clone", "-q", "--bare", "--depth", "1", "--branch", new, SOURCE, tmp)
            php = newest_php(git("-C", tmp, "show", f"{commit}:{PHP_TESTS}"), indexes)
        recipe = replace_one(r"^(  commit: )[0-9a-f]{40}$", commit, recipe)
        version_file.write_text(new + "\n")
        for path in (Path("compose/docker-compose.yaml"), Path("compose/.env.example")):
            path.write_text(path.read_text().replace(f"bookstack:{old}", f"bookstack:{new}"))
    recipe_file.write_text(update_pins(recipe, php, indexes))
    args.summary.write_text(summary(old, new, commit, old_php, php))
    return 0


if __name__ == "__main__":
    sys.exit(main())
