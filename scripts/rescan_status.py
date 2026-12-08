#!/usr/bin/env python3
"""Render the living security status of the current release.

The release report published with a version is a snapshot and never changes.
This page is rewritten on a schedule by re-scanning the SBOM already attached
to the published image, so it answers whether the current release is safe to
run today rather than what was known when it was built.

It also writes the README tables, which list the newest build of recent
BookStack versions and compare them with stock PHP images, and the issues to file for High and Critical findings with a fix.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from scripts.render_release_report import (
    SEVERITY_ORDER,
    PlatformSummary,
    cell,
    summarize_platform,
)

# A finding at or above this level is worth a reader's attention. Everything
# below is the steady state and would make the verdict meaningless.
ACTIONABLE = ("Critical", "High")

COLUMNS = ("Critical", "High", "Medium", "Low")
SECURITY_TABLE = "security-table"
TAGS_TABLE = "image-tags"


def _rank(severity: str) -> int:
    try:
        return SEVERITY_ORDER.index(severity)
    except ValueError:
        return len(SEVERITY_ORDER)


def _merge(findings: list[dict]) -> list[dict]:
    """One entry per vulnerability ID, however many reports name it.

    Two scanners on two platforms report most CVEs four times. Where the
    reports disagree, the entry takes the higher severity and any fix one of
    them knows.
    """
    merged: dict[str, dict] = {}
    for item in findings:
        entry = merged.get(item["id"])
        if entry is None:
            merged[item["id"]] = {
                "id": item["id"],
                "severity": item["severity"],
                "packages": list(item["packages"]),
                "fix": item["fix"],
            }
            continue
        if _rank(item["severity"]) < _rank(entry["severity"]):
            entry["severity"] = item["severity"]
        for package in item["packages"]:
            if package not in entry["packages"]:
                entry["packages"].append(package)
        if item["fix"] and not entry["fix"]:
            entry["fix"] = item["fix"]
    for entry in merged.values():
        entry["packages"].sort()
    return sorted(merged.values(), key=lambda e: (_rank(e["severity"]), e["id"]))


def _distinct(summaries: list[PlatformSummary]) -> list[dict]:
    return _merge(
        [
            item
            for summary in summaries
            for scanner in (summary.grype, summary.trivy)
            for item in scanner["findings"]
        ]
    )


def _counts(summaries: list[PlatformSummary]) -> tuple[int, int, int]:
    """Distinct vulnerabilities: (fixable High+, unfixed High+, everything).

    On a Debian base, findings Debian has marked won't-fix or not yet fixed
    are the steady state: nothing can be upgraded, so they are recorded but
    not actionable. Only a fix available to move to is.
    """
    distinct = _distinct(summaries)
    high = [e for e in distinct if e["severity"] in ACTIONABLE]
    fixable = sum(1 for e in high if e["fix"])
    return fixable, len(high) - fixable, len(distinct)


def verdict(summaries: list[PlatformSummary]) -> str:
    """One line stating whether anything needs doing.

    Suppressed findings are excluded because they are decisions already
    recorded, not open work.
    """
    actionable, unfixed, everything = _counts(summaries)
    if actionable:
        return (
            f"Action needed: {actionable} High or Critical finding(s) with a "
            "fix available against the current release."
        )
    if unfixed:
        lower = everything - unfixed
        tail = f", and {lower} lower-severity finding(s)" if lower else ""
        return (
            f"No fixable High or Critical findings. {unfixed} High or Critical "
            f"finding(s) have no fix yet{tail}, recorded below."
        )
    if everything:
        return (
            f"No High or Critical findings. {everything} lower-severity "
            "finding(s) recorded below."
        )
    return "No findings."


def scanned_at(summaries: list[PlatformSummary]) -> str:
    return next(
        (
            s.grype.get("scanned") or s.trivy.get("scanned")
            for s in summaries
            if s.grype.get("scanned") or s.trivy.get("scanned")
        ),
        "",
    )


def severity_counts(findings: list[dict]) -> tuple[int, ...]:
    return tuple(sum(1 for f in findings if f["severity"] == c) for c in COLUMNS)


def badge(summaries: list[PlatformSummary]) -> dict:
    """Grype's counts over all platforms in the shields.io endpoint schema.

    Grype only, so the badge agrees with the README table beside it.
    """
    counts = severity_counts(_merge([f for s in summaries for f in s.grype["findings"]]))
    colors = ("red", "orange", "yellow", "yellowgreen")
    color = next((c for c, n in zip(colors, counts, strict=True) if n), "brightgreen")
    message = ", ".join(f"{n} {c.lower()}" for n, c in zip(counts, COLUMNS, strict=True))
    return {"schemaVersion": 1, "label": "vulnerabilities", "message": message, "color": color}


def grype_counts(doc: dict) -> tuple[int, ...]:
    """Counts from one raw Grype report, each vulnerability once."""
    seen: dict[str, str] = {}
    for match in doc.get("matches") or []:
        vuln = match["vulnerability"]
        severity = vuln.get("severity") or "Unknown"
        if _rank(severity) < _rank(seen.get(vuln["id"], "")):
            seen[vuln["id"]] = severity
    return severity_counts([{"severity": s} for s in seen.values()])


def readme_table(rows: list[tuple[str, tuple[int, ...]]], checked: str) -> str:
    """The comparison table. The least vulnerable row, worst severity first, is bold."""
    best = min(counts for _, counts in rows)
    out = ["| Image | " + " | ".join(COLUMNS) + " |", "|---|" + "---|" * len(COLUMNS)]
    for name, counts in rows:
        cells = [f"`{cell(name)}`", *map(str, counts)]
        if counts == best:
            cells = [f"**{c}**" for c in cells]
        out.append("| " + " | ".join(cells) + " |")
    out += [
        "",
        f"Known vulnerabilities for linux/amd64 found by Grype on {checked[:10]}. Each one counts "
        "once. The rows with a BookStack version are whole images including the application. The "
        "others are stock PHP images with no application in them. Re-scanned weekly and after every release. "
        "[Full findings](docs/security-status.md) from Grype and Trivy.",
    ]
    return "\n".join(out)


def runtime(sbom: dict) -> tuple[str, str]:
    """The PHP version and the base distribution, from a release's SBOM."""
    php = base = "unknown"
    for item in sbom.get("components") or []:
        name, version = item.get("name", ""), item.get("version", "")
        if item.get("type") == "operating-system":
            # Wolfi has no releases, so its version says nothing.
            base = "Wolfi" if name == "wolfi" else f"{name.capitalize()} {version}"
        elif re.fullmatch(r"php-?[0-9.]+", name):
            php = version.split("-r")[0]
    return php, base


def tags_table(releases: list[tuple[str, str, dict]]) -> str:
    """One row per release (tag, date, SBOM), newest first. latest is the first."""
    out = [
        "| BookStack | Moving tags | Newest fixed tag | PHP | Base | Built |",
        "|---|---|---|---|---|---|",
    ]
    for n, (tag, date, sbom) in enumerate(releases):
        version = tag.rpartition("-")[0]
        moving = f"`{version}`" + (", `latest`" if n == 0 else "")
        php, base = runtime(sbom)
        out.append(f"| {version} | {moving} | `{tag}` | {cell(php)} | {cell(base)} | {date} |")
    return "\n".join(out)


def replace_block(text: str, name: str, block: str) -> str:
    opening, closing = f"<!-- {name}:start -->", f"<!-- {name}:end -->"
    start, end = text.find(opening), text.find(closing)
    if start < 0 or end < start:
        raise ValueError(f"README markers for {name} not found")
    return text[: start + len(opening)] + "\n" + block + "\n" + text[end:]


def issues(summaries: list[PlatformSummary], tag: str) -> list[dict]:
    """High and Critical findings with a fix. The workflow matches open issues
    on the title, so it never carries a version."""
    out = []
    for item in _distinct(summaries):
        if item["severity"] not in ACTIONABLE or not item["fix"]:
            continue
        names = sorted({p.split(" ", 1)[0] for p in item["packages"]})
        shown = ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
        body = (
            f"The re-scan of release `{tag}` found {item['id']} ({item['severity']}) in "
            f"{', '.join(f'`{p}`' for p in item['packages'])}. Fixed in {item['fix']}.\n\n"
            "For a Wolfi package, run the image workflow on main. A PHP library "
            "bundled with the application needs a newer application release.\n\n"
            "This issue closes itself once a re-scan no longer finds it."
        )
        out.append({"title": f"{item['id']} in {shown}", "body": body})
    return out


def render_status(
    image: str,
    tag: str,
    index_digest: str,
    summaries: list[PlatformSummary],
) -> str:
    checked = scanned_at(summaries)
    database = next((s.grype.get("db_built") for s in summaries if s.grype.get("db_built")), "")

    out: list[str] = []
    out.append("# Security status")
    out.append("")
    out.append(verdict(summaries))
    out.append("")
    out.append(f"Release `{tag}`, published as `{image}:{tag}` and `{image}:latest`.")
    out.append(f"Manifest list `{index_digest}`.")
    if checked:
        line = f"Re-scanned {checked}"
        if database:
            line += f" against a vulnerability database built {database}"
        out.append(f"{line}.")
    out.append("")
    out.append(
        "This page is regenerated on a schedule from the CycloneDX SBOM "
        "attached to the published image, so it reflects what the scanners "
        "know now rather than what they knew at build time. It is generated "
        "output and is not signed. The per-release pages under Releases are "
        "the build-time snapshots and do not change. Counts are of distinct "
        "vulnerabilities: one reported by both scanners, or on several "
        "platforms, is counted once, at the higher severity either scanner gives."
    )

    for summary in summaries:
        out.append("")
        out.append(f"## {summary.slug}")
        out.append("")
        out.append(f"Image digest: `{summary.digest}`")
        out.append("")

        findings = _merge(summary.grype["findings"] + summary.trivy["findings"])
        if not findings:
            out.append("No findings.")
        else:
            out.append("| CVE | Severity | Packages | Fixed in |")
            out.append("|---|---|---|---|")
            for item in findings:
                packages = ", ".join(cell(p) for p in item["packages"])
                fix = cell(item["fix"]) if item["fix"] else "No fix available"
                out.append(
                    f"| {cell(item['id'])} | {cell(item['severity'])} "
                    f"| {packages} | {fix} |"
                )

        if summary.grype["suppressed"]:
            out.append("")
            out.append(
                "Suppressed by `.grype-ignore.yaml`. A fix version appearing "
                "on a line this image can actually move to retires the "
                "suppression; the reason column names the tracking issue."
            )
            out.append("")
            out.append("| CVE | Severity | Package | Fixed in | Reason |")
            out.append("|---|---|---|---|---|")
            for item in summary.grype["suppressed"]:
                package = item["package"]
                if item["version"]:
                    package = f"{package} {item['version']}"
                fix = cell(item["fix"]) if item["fix"] else "No fix available"
                reason = cell(item["reason"]) if item["reason"] else "No reason recorded"
                out.append(
                    f"| {cell(item['id'])} | {cell(item['severity'])} "
                    f"| {cell(package)} | {fix} | {reason} |"
                )

    out.append("")
    return "\n".join(out)


def _load(path: Path) -> dict:
    return json.loads(path.read_text())


def _load_grype(path: Path) -> dict:
    """Grype names PHP libraries' findings by GHSA ID and Trivy by CVE ID. Use
    the CVE when there is exactly one, so the two merge into one finding."""
    doc = _load(path)
    for match in doc.get("matches") or []:
        cves = {
            related["id"]
            for related in match.get("relatedVulnerabilities") or []
            if related["id"].startswith("CVE-")
        }
        if match["vulnerability"]["id"].startswith("GHSA-") and len(cves) == 1:
            match["vulnerability"]["id"] = cves.pop()
    return doc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--index-digest", required=True)
    parser.add_argument("--reports-dir", required=True, type=Path)
    parser.add_argument(
        "--platform", action="append", required=True, metavar="SLUG=DIGEST"
    )
    parser.add_argument("--expect-platforms", type=int)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--badge", type=Path, help="Also write the counts as a shields.io endpoint JSON file.")
    parser.add_argument("--readme", type=Path, help="Rewrite the tables in this README. Needs --releases.")
    parser.add_argument(
        "--releases", type=Path,
        help="Lines of TAG DATE, newest first, with TAG.sbom.json and TAG.grype.json in the reports dir.",
    )
    parser.add_argument(
        "--reference", action="append", default=[], metavar="NAME=GRYPE_JSON",
        help="A stock image's Grype report, for the comparison table.",
    )
    parser.add_argument("--issues", type=Path, help="Write the issues to file as JSON.")
    args = parser.parse_args(argv)
    if args.readme and not args.releases:
        parser.error("--readme needs --releases")

    summaries = []
    for entry in args.platform:
        slug, _, digest = entry.partition("=")
        if not slug or not digest:
            parser.error(f"expected SLUG=DIGEST, got {entry!r}")
        summaries.append(
            summarize_platform(
                slug=slug,
                digest=digest,
                sbom=_load(args.reports_dir / f"sbom.cyclonedx.{slug}.json"),
                grype=_load_grype(args.reports_dir / f"grype-report.{slug}.json"),
                trivy=_load(args.reports_dir / f"trivy-report.{slug}.json"),
            )
        )

    if args.expect_platforms is not None and len(summaries) != args.expect_platforms:
        parser.error(
            f"expected {args.expect_platforms} platforms, rendered "
            f"{len(summaries)}: {[s.slug for s in summaries]}"
        )

    body = render_status(args.image, args.tag, args.index_digest, summaries)
    if args.output:
        args.output.write_text(body)
    else:
        sys.stdout.write(body)
    if args.badge:
        args.badge.write_text(json.dumps(badge(summaries), indent=2) + "\n")
    if args.readme:
        releases, rows = [], []
        for line in args.releases.read_text().splitlines():
            tag, date = line.split()
            releases.append((tag, date, _load(args.reports_dir / f"{tag}.sbom.json")))
            grype = _load_grype(args.reports_dir / f"{tag}.grype.json")
            rows.append((f"{args.image}:{tag}", grype_counts(grype)))
        for entry in args.reference:
            name, _, path = entry.partition("=")
            rows.append((name, grype_counts(_load_grype(Path(path)))))
        text = replace_block(args.readme.read_text(), TAGS_TABLE, tags_table(releases))
        table = readme_table(rows, scanned_at(summaries))
        args.readme.write_text(replace_block(text, SECURITY_TABLE, table))
    if args.issues:
        args.issues.write_text(json.dumps(issues(summaries, args.tag), indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
