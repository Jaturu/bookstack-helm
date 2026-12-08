import json
import shutil
from pathlib import Path

import pytest

from scripts.render_release_report import PlatformSummary, summarize_platform
from scripts.rescan_status import (
    _load_grype,
    badge,
    issues,
    main,
    readme_table,
    render_status,
    runtime,
    tags_table,
    verdict,
)

# --- The verdict: the one line someone reads before deciding to run it --------


def _summary(slug="linux-amd64", **overrides):
    defaults = {
        "slug": slug,
        "digest": "sha256:aaa",
        "sbom": {"total": 3, "by_type": {"library": 3}},
        "grype": {
            "by_severity": {},
            "suppressed": [],
            "findings": [],
            "scanned": "2026-08-05 10:28 UTC",
            "db_built": "2026-08-05 07:04 UTC",
        },
        "trivy": {"by_severity": {}, "findings": [], "scanned": ""},
    }
    defaults.update(overrides)
    return PlatformSummary(**defaults)


def _findings(by_severity, fixable=None, prefix="CVE-G"):
    """Synthesize grouped findings matching the counts.

    Every finding has a fix unless ``fixable`` says how many per severity do.
    IDs depend only on prefix, severity and position, so two calls with the
    same prefix describe the same vulnerabilities.
    """
    out = []
    for severity, count in by_severity.items():
        with_fix = count if fixable is None else fixable.get(severity, 0)
        for i in range(count):
            out.append(
                {
                    "id": f"{prefix}-{severity}-{i}",
                    "severity": severity,
                    "packages": [f"pkg-{severity.lower()}-{i} 1.0"],
                    "fix": "1.1" if i < with_fix else "",
                }
            )
    return out


def _finding(vuln_id, severity, fix="", package="pkg 1.0"):
    return {"id": vuln_id, "severity": severity, "packages": [package], "fix": fix}


def _trivy(by_severity=None, fixable=None, findings=None, prefix="CVE-T"):
    by_severity = by_severity or {}
    return {
        "by_severity": by_severity,
        "findings": findings if findings is not None else _findings(by_severity, fixable, prefix),
        "scanned": "",
    }


def _grype(by_severity, findings=None, suppressed=None, fixable=None, prefix="CVE-G"):
    return {
        "by_severity": by_severity,
        "findings": findings if findings is not None else _findings(by_severity, fixable, prefix),
        "suppressed": suppressed or [],
        "scanned": "2026-08-05 10:28 UTC",
        "db_built": "2026-08-05 07:04 UTC",
    }


def test_verdict_is_clean_when_nothing_is_found():
    assert verdict([_summary()]) == "No findings."


def test_verdict_separates_low_severity_from_actionable():
    """Medium findings with no fix are the steady state here. Calling that
    'action needed' would train the reader to ignore the line."""
    out = verdict([_summary(grype=_grype({"Medium": 8, "Low": 1}))])
    assert "No High or Critical" in out
    assert "9" in out


def test_verdict_calls_out_high_severity():
    out = verdict([_summary(grype=_grype({"High": 2, "Medium": 1}))])
    assert out.startswith("Action needed")
    assert "2" in out


def test_verdict_counts_critical_as_actionable():
    assert verdict([_summary(grype=_grype({"Critical": 1}))]).startswith("Action needed")


def test_verdict_totals_distinct_vulnerabilities_across_platforms():
    out = verdict(
        [
            _summary("linux-amd64", grype=_grype({"High": 1}, prefix="CVE-A")),
            _summary("linux-arm64", grype=_grype({"High": 1}, prefix="CVE-B")),
        ]
    )
    assert out.startswith("Action needed: 2 ")


def test_verdict_includes_trivy_findings():
    """Either scanner finding something high is enough to act on."""
    summary = _summary(trivy=_trivy({"High": 1}))
    assert verdict([summary]).startswith("Action needed")


def test_verdict_ignores_suppressed_findings():
    """A suppression is a decision already taken. Counting it as actionable
    would make the page permanently red."""
    suppressed = [
        {
            "id": "CVE-1",
            "severity": "High",
            "package": "python",
            "version": "3.13.14",
            "rules": ["CVE-1"],
            "reason": "unreachable. Tracked in #5",
            "fix": "3.15.0",
        }
    ]
    assert verdict([_summary(grype=_grype({}, suppressed=suppressed))]) == "No findings."


# --- Rendering ----------------------------------------------------------------


def test_render_status_names_the_release_and_when_it_was_checked():
    out = render_status(
        image="docker.io/jaturu/omada-release-watch",
        tag="v1.0.0-4",
        index_digest="sha256:index",
        summaries=[_summary()],
    )
    assert "v1.0.0-4" in out
    assert "docker.io/jaturu/omada-release-watch" in out
    assert "2026-08-05 10:28 UTC" in out
    assert "sha256:index" in out


def test_render_status_leads_with_the_verdict():
    out = render_status(
        image="img", tag="v1", index_digest="sha256:i",
        summaries=[_summary(grype=_grype({"High": 1}))],
    )
    head = "\n".join(out.splitlines()[:8])
    assert "Action needed" in head


def test_render_status_says_it_is_generated_and_not_signed():
    out = render_status(
        image="img", tag="v1", index_digest="sha256:i", summaries=[_summary()]
    )
    assert "not signed" in out


def test_render_status_shows_a_fix_becoming_available_for_a_suppression():
    """The reason a suppression is allowed is that no fix exists on our line.
    When one appears the page has to show it, which is what #5 asks for."""
    suppressed = [
        {
            "id": "CVE-2026-15308",
            "severity": "High",
            "package": "python",
            "version": "3.13.14",
            "rules": ["CVE-2026-15308"],
            "reason": "no 3.13 backport available. Tracked in #5",
            "fix": "3.13.15",
        }
    ]
    out = render_status(
        image="img", tag="v1", index_digest="sha256:i",
        summaries=[_summary(grype=_grype({}, suppressed=suppressed))],
    )
    assert "3.13.15" in out
    assert "CVE-2026-15308" in out


def test_render_status_escapes_scanner_text():
    out = render_status(
        image="img", tag="v1", index_digest="sha256:i",
        summaries=[
            _summary(
                grype=_grype(
                    {"High": 1},
                    findings=[
                        {
                            "id": "CVE-1",
                            "severity": "High",
                            "packages": ["evil | <img src=x>"],
                            "fix": "",
                        }
                    ],
                )
            )
        ],
    )
    assert "<img" not in out


def test_render_status_is_stable_for_identical_input():
    """The workflow commits only when the file changes, so equal scans must
    produce byte-identical output or it would commit every day."""
    args = dict(
        image="img", tag="v1", index_digest="sha256:i", summaries=[_summary()]
    )
    assert render_status(**args) == render_status(**args)


# --- End to end against a real re-scan ----------------------------------------


@pytest.fixture
def report_dir():
    return Path(__file__).parent / "fixtures" / "reports"


def test_main_renders_from_real_reports(report_dir, tmp_path):
    out = tmp_path / "status.md"
    rc = main(
        [
            "--image", "docker.io/jaturu/omada-release-watch",
            "--tag", "v1.0.0-4",
            "--index-digest", "sha256:index",
            "--reports-dir", str(report_dir),
            "--platform", "linux-amd64=sha256:amd",
            "--expect-platforms", "1",
            "--output", str(out),
        ]
    )
    assert rc == 0
    body = out.read_text()
    assert "No High or Critical" in body
    assert "CVE-2026-11940" in body


def test_main_refuses_a_missing_platform(report_dir, tmp_path):
    with pytest.raises(SystemExit) as excinfo:
        main(
            [
                "--image", "img",
                "--tag", "v1",
                "--index-digest", "sha256:i",
                "--reports-dir", str(report_dir),
                "--platform", "linux-amd64=sha256:amd",
                "--expect-platforms", "2",
                "--output", str(tmp_path / "s.md"),
            ]
        )
    assert excinfo.value.code != 0


def test_summarize_platform_still_reads_the_fixture(report_dir):
    summary = summarize_platform(
        slug="linux-amd64",
        digest="sha256:amd",
        sbom=json.loads((report_dir / "sbom.cyclonedx.linux-amd64.json").read_text()),
        grype=json.loads((report_dir / "grype-report.linux-amd64.json").read_text()),
        trivy=json.loads((report_dir / "trivy-report.linux-amd64.json").read_text()),
    )
    # Every suppression carries a fix version today, all on the 3.15 line.
    assert all(s["fix"] for s in summary.grype["suppressed"])


# --- The badge: the counts as a shields.io endpoint for the README ------------


def test_badge_is_green_when_nothing_is_found():
    out = badge([_summary()])
    assert out == {
        "schemaVersion": 1,
        "label": "vulnerabilities",
        "message": "0 critical, 0 high, 0 medium, 0 low",
        "color": "brightgreen",
    }


def test_badge_takes_its_color_from_the_worst_severity():
    colors = {"Critical": "red", "High": "orange", "Medium": "yellow", "Low": "yellowgreen"}
    for severity, color in colors.items():
        assert badge([_summary(grype=_grype({severity: 2, "Low": 1}))])["color"] == color


def test_badge_lists_every_severity():
    out = badge([_summary(grype=_grype({"High": 2, "Medium": 1}))])
    assert out["message"] == "0 critical, 2 high, 1 medium, 0 low"


def test_main_writes_the_badge_beside_the_page(report_dir, tmp_path):
    out = tmp_path / "status.md"
    badge_path = tmp_path / "status.json"
    rc = main(
        [
            "--image", "docker.io/jaturu/omada-release-watch",
            "--tag", "v1.0.0-4",
            "--index-digest", "sha256:index",
            "--reports-dir", str(report_dir),
            "--platform", "linux-amd64=sha256:amd",
            "--expect-platforms", "1",
            "--output", str(out),
            "--badge", str(badge_path),
        ]
    )
    assert rc == 0
    data = json.loads(badge_path.read_text())
    assert data["schemaVersion"] == 1
    assert data["message"].startswith("0 critical, 0 high, ")


# --- Fixability: unfixed findings are recorded, not actionable ---------------
#
# On a Debian base, High and Critical findings that Debian has marked won't-fix
# or not yet fixed are the steady state: there is nothing to upgrade to. Only a
# finding with a fix available is something to act on.


def _fixable(by_severity, fixable):
    return _grype(by_severity, fixable=fixable)


def test_verdict_does_not_act_on_unfixed_high_findings():
    out = verdict([_summary(grype=_fixable({"High": 3, "Critical": 1, "Medium": 2}, {}))])
    assert not out.startswith("Action needed")
    assert out.startswith("No fixable High or Critical findings.")
    assert "4 High or Critical" in out
    assert "no fix yet" in out
    assert "2 lower-severity" in out


def test_verdict_acts_on_a_fixable_high_finding_only():
    out = verdict([_summary(grype=_fixable({"High": 3}, {"High": 1}))])
    assert out.startswith("Action needed: 1 High or Critical finding(s) with a fix available")


def test_verdict_counts_fixable_trivy_findings():
    summary = _summary(trivy=_trivy({"Critical": 2}, {"Critical": 1}))
    assert verdict([summary]).startswith("Action needed: 1 ")


def test_issues_cover_only_fixable_high_and_critical():
    grype = _fixable({"Critical": 1, "High": 3, "Medium": 2}, {"High": 2, "Medium": 2})
    titles = [i["title"] for i in issues([_summary(grype=grype)], "v1")]
    assert titles == ["CVE-G-High-0 in pkg-high-0", "CVE-G-High-1 in pkg-high-1"]


def test_issue_title_stays_short_and_has_no_version():
    item = _finding("CVE-1", "High", fix="2")
    item["packages"] = [f"php84-{n} 8.4.1" for n in "abcde"]
    out = issues([_summary(grype=_grype({}, findings=[item]))], "v1")
    assert out[0]["title"] == "CVE-1 in php84-a, php84-b, php84-c and 2 more"
    assert "`php84-e 8.4.1`" in out[0]["body"]


def test_a_ghsa_alias_is_reported_under_its_cve(tmp_path):
    path = tmp_path / "grype.json"
    match = {"vulnerability": {"id": "GHSA-1"}, "relatedVulnerabilities": [{"id": "CVE-1"}]}
    unrelated = {"vulnerability": {"id": "GHSA-2"}, "relatedVulnerabilities": []}
    path.write_text(json.dumps({"matches": [match, unrelated]}))
    ids = [m["vulnerability"]["id"] for m in _load_grype(path)["matches"]]
    assert ids == ["CVE-1", "GHSA-2"]


# --- The README table ---------------------------------------------------------


def test_table_bolds_the_least_vulnerable_row_even_when_it_is_not_ours():
    out = readme_table([("ours", (0, 1, 0, 0)), ("stock", (0, 0, 9, 9))], "2026-08-05 10:28 UTC")
    assert "| `ours` | 0 | 1 | 0 | 0 |" in out
    assert "| **`stock`** | **0** | **0** | **9** | **9** |" in out
    assert "2026-08-05" in out


def _sbom(php, php_version, base, base_version):
    return {
        "components": [
            {"type": "library", "name": f"{php}-fpm", "version": "0"},
            {"type": "library", "name": php, "version": php_version},
            {"type": "library", "name": "phpoption/phpoption", "version": "1.10.0"},
            {"type": "operating-system", "name": base, "version": base_version},
        ]
    }


def test_runtime_reads_wolfi_and_alpine_package_names():
    assert runtime(_sbom("php-8.6", "8.6.0-r0", "wolfi", "20230201")) == ("8.6.0", "Wolfi")
    assert runtime(_sbom("php84", "8.4.27-r0", "alpine", "3.24.4")) == ("8.4.27", "Alpine 3.24.4")


def test_tags_table_marks_only_the_first_release_latest():
    out = tags_table(
        [
            ("v26.12-1", "2026-12-09", _sbom("php-8.6", "8.6.0-r0", "wolfi", "1")),
            ("v26.09.3-2", "2026-11-15", _sbom("php84", "8.4.27-r0", "alpine", "3.24.4")),
        ]
    ).splitlines()
    assert out[2] == "| v26.12 | `v26.12`, `latest` | `v26.12-1` | 8.6.0 | Wolfi | 2026-12-09 |"
    assert out[3] == "| v26.09.3 | `v26.09.3` | `v26.09.3-2` | 8.4.27 | Alpine 3.24.4 | 2026-11-15 |"


def test_main_rewrites_only_the_marked_readme_blocks(report_dir, tmp_path):
    readme = tmp_path / "README.md"
    readme.write_text(
        "before\n<!-- image-tags:start -->\nold\n<!-- image-tags:end -->\nbetween\n"
        "<!-- security-table:start -->\nold\n<!-- security-table:end -->\nafter\n"
    )
    reports = tmp_path / "reports"
    shutil.copytree(report_dir, reports)
    for tag in ("v2-1", "v1-3"):
        shutil.copy(reports / "sbom.cyclonedx.linux-amd64.json", reports / f"{tag}.sbom.json")
        shutil.copy(reports / "grype-report.linux-amd64.json", reports / f"{tag}.grype.json")
    (reports / "releases.txt").write_text("v2-1 2026-12-09\nv1-3 2026-11-15\n")
    main(
        [
            "--image", "img", "--tag", "v2-1", "--index-digest", "sha256:i",
            "--reports-dir", str(reports), "--platform", "linux-amd64=sha256:amd",
            "--output", str(tmp_path / "s.md"), "--readme", str(readme),
            "--releases", str(reports / "releases.txt"),
            "--reference", f"stock:1={reports / 'grype-report.linux-amd64.json'}",
        ]
    )
    text = readme.read_text()
    assert text.startswith("before\n") and "\nbetween\n" in text and text.endswith("after\n")
    assert "old" not in text
    assert "`img:v2-1`" in text and "`img:v1-3`" in text and "`stock:1`" in text


# --- Counting: each vulnerability once ---------------------------------------
#
# Two scanners on two platforms report most CVEs four times. The verdict and
# badge count each vulnerability ID once, so the number means something.


def test_same_cve_from_both_scanners_counts_once():
    summary = _summary(
        grype=_grype({}, findings=[_finding("CVE-1", "High")]),
        trivy=_trivy(findings=[_finding("CVE-1", "High")]),
    )
    out = verdict([summary])
    assert "1 High or Critical" in out


def test_same_cve_on_every_platform_counts_once():
    def one():
        return _summary(
            grype=_grype({}, findings=[_finding("CVE-1", "High")]),
            trivy=_trivy(findings=[_finding("CVE-1", "High")]),
        )

    summaries = [one(), one()]
    summaries[1].slug = "linux-arm64"
    assert badge(summaries)["message"] == "0 critical, 1 high, 0 medium, 0 low"


def test_scanners_disagreeing_on_severity_take_the_higher():
    summary = _summary(
        grype=_grype({}, findings=[_finding("CVE-1", "Medium")]),
        trivy=_trivy(findings=[_finding("CVE-1", "High")]),
    )
    assert "1 High or Critical" in verdict([summary])


def test_badge_counts_grype_only_like_the_table():
    summary = _summary(
        grype=_grype({}, findings=[_finding("CVE-1", "Medium")]),
        trivy=_trivy(findings=[_finding("CVE-2", "High", fix="2")]),
    )
    assert badge([summary])["message"] == "0 critical, 0 high, 1 medium, 0 low"
    assert len(issues([summary], "v1")) == 1


def test_a_fix_from_either_scanner_makes_it_fixable():
    summary = _summary(
        grype=_grype({}, findings=[_finding("CVE-1", "High")]),
        trivy=_trivy(findings=[_finding("CVE-1", "High", fix="1.2")]),
    )
    assert verdict([summary]).startswith("Action needed: 1 ")


def test_lower_severity_count_is_distinct_too():
    summary = _summary(
        grype=_grype({}, findings=[_finding("CVE-1", "Medium"), _finding("CVE-2", "Low")]),
        trivy=_trivy(findings=[_finding("CVE-1", "Medium")]),
    )
    assert "2 lower-severity" in verdict([summary])


def test_platform_table_lists_each_cve_once():
    summary = _summary(
        grype=_grype({}, findings=[_finding("CVE-1", "Medium", package="libfoo 1.0")]),
        trivy=_trivy(findings=[_finding("CVE-1", "High", package="libfoo 1.0")]),
    )
    out = render_status(image="img", tag="v1", index_digest="sha256:i", summaries=[summary])
    rows = [line for line in out.splitlines() if line.startswith("| CVE-1 ")]
    assert rows == ["| CVE-1 | High | libfoo 1.0 | No fix available |"]
