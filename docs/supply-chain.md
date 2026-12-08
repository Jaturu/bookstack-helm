# Supply chain

How the image and chart are built and published, what provenance material
ships with them, why the pipeline is shaped this way, and how to verify a
release by hand or from automation. The pipeline follows the same pattern as
[Jaturu/omada-release-watch](https://github.com/Jaturu/omada-release-watch).

## Overview

| Artifact | Published at |
|----------|--------------|
| Image | `ghcr.io/jaturu/bookstack`, multi-platform (`linux/amd64`, `linux/arm64`), from one lock file |
| Chart | `https://jaturu.github.io/bookstack-wolfi` (Helm repo) and `oci://ghcr.io/jaturu/charts/bookstack` |

Both are public; every command below works without an account.

Image tags:

| Tag | Meaning |
|-----|---------|
| `<version>-<build>`, e.g. `v26.12-1` | **Immutable** release. Never moved or overwritten |
| `<version>`, e.g. `v26.12` | Moves to each rebuild of that BookStack release (security updates). The chart's default |
| `latest` | The newest release |
| `sha-<commit>` | Staging tag written during a release, before signing. Not a release |

From v26.12 on, each of these also exists with `-dev` at the end.

Each image release carries:

| Material | Format | Where it lives |
|----------|--------|----------------|
| Signature | Sigstore bundle (keyless) | OCI referrer on the manifest and on each platform image |
| SBOM attestation | in-toto SPDX from apko, signed keyless | OCI referrer on each platform image |
| Provenance attestation | in-toto SLSA, GitHub | GitHub attestations API, and OCI referrer on the index |
| Lock files | apko JSON, every package with its checksum | GitHub Release assets `apko.lock.json` and `apko-dev.lock.json` |
| BookStack apks, public keys and `SHA256SUMS` | apk with GitHub provenance, see [Rebuilding a release](rebuilding.md) | GitHub Release assets |
| Inputs archive | everything the build downloaded, signed keyless | `ghcr.io/jaturu/bookstack-inputs:<version>-<build>` |
| SBOM and scan reports (not for `-dev`) | CycloneDX and raw Grype / Trivy JSON | OCI referrer on each platform image, and GitHub Release assets |

The OCI chart is signed the same way. Every image release also has a GitHub
Release, `image-<version>-<build>`, with a rendered summary of the scans.

## The pipeline

The image is released by [`image.yaml`](../.github/workflows/image.yaml), on a
merge to `main` that touches `image/` or `.grype-ignore.yaml`, or by hand on `main`
to pick up Wolfi security updates. Run by hand on a branch, it builds and scans and
pushes only the staging tags.

1. `apk` builds the `bookstack` package with melange on a native runner per
   architecture. Each job makes its own signing key, which only lets the next job
   trust the package.
2. `build-image` writes the apko lock files, assembles both platforms of the image
   and its `-dev` variant, and pushes each index by digest with a staging tag.

`rebuild` then takes everything the build downloaded, repeats the apk build without
network on a second runner per architecture, and assembles both images again. A
difference stops the release.

Per platform of the minimal image, in `scan`:

3. Generate a CycloneDX SBOM with Syft.
4. Scan that SBOM with Grype, applying `.grype-ignore.yaml`, and with Trivy.
5. On amd64 only, scan the source tree, including the rendered Helm chart, for
   secrets and misconfiguration with Trivy.
6. Attach the SBOM and both reports to that platform's image digest.

Once, in `publish`, for the image and its `-dev` variant:

7. Sign the index and every platform image with keyless cosign, then verify.
8. Attest apko's SPDX SBOM on each platform image.
9. Record a GitHub provenance attestation for each index.
10. Claim the build number as the git tag `image-<version>-<build>`.
11. Promote the digests to `<version>-<build>`, `<version>` and `latest`.
12. Publish the release report and the lock files as a GitHub Release.

Every scan, in CI, the release and the weekly re-scan, runs inside the
`ghcr.io/jaturu/scanners:slim` image, which carries Trivy, Grype, Syft and the
databases and is rebuilt nightly from its own repository. Each job pulls the
floating tag once, logs the tool versions, and runs every scan in that job
against the resolved digest through `scripts/scan.sh`, so nothing downloads a
database at run time. The slim variant leaves out the Trivy Java database,
which this image has no use for. Grype refuses a database older than five
days, so if the nightly build stops, CI, releases and the re-scan fail rather
than scan against stale data.

The chart is released by [`chart.yaml`](../.github/workflows/chart.yaml) on a merge
that touches `charts/`. It checks that the image named by `appVersion` is
published, then publishes a new chart version to the GitHub release, the `gh-pages`
index and the OCI registry, and signs the OCI chart. An already published chart
version is skipped, so only a `version` bump releases one.

## Why the pipeline is shaped this way

**Native runners instead of emulation.** Each platform's apk builds on a runner of
its own architecture (`ubuntu-24.04`, `ubuntu-24.04-arm`) rather than under
QEMU, so arm64 builds take as long as amd64.

**Scanning per platform.** The two platform images do not contain identical
packages. A scan of a multi-platform reference resolves to the scanner's own
architecture and silently ignores the other, so each platform is scanned in
its own job.

**Digest-scoped work before any release tag.** Promotion and release tags are
the irreversible parts. Signing depends on external services, so it happens
while only digests are in play; a signing failure leaves no release tag.

**Claiming the build number first.** The number is derived from git tags, so
the git tag is pushed before any registry tag. A later failure leaves a git
tag with no image, which is inert. Claiming it last would let a failure strand
a published image with no tag, after which every retry recomputes the same
number, hits the immutability check, and is refused. The immutability check
only treats a genuine not-found as free; a rate limit, 5xx, DNS failure or
expired credential stops the release.

**Signing recursively, attaching per platform.** Automated consumers resolve
an image reference to the platform digest, because that is what runs.
Signatures and attachments addressed only to the manifest list are invisible
to them. `cosign sign --recursive` covers the manifest and every platform
image, and attachments go on each platform image.

**Scanning the SBOM with Trivy.** `trivy image` skips language packages inside
files that an apk owns. BookStack and its PHP libraries are one apk, so an image
scan would miss every Laravel or Symfony advisory. Syft lists those libraries and
both scanners read its SBOM.

**Waiting before verification.** The registry does not serve a freshly written
referrer immediately. The verify step retries, bounded by a timeout.

**Findings never block a release.** A rebuild usually carries more fixes than the
image it replaces, so stopping it over a remaining finding would keep the older
image in use. The full reports keep every finding. Grype records suppressed ones
under `ignoredMatches` with the rule that hid them. The release report and
status page show them all.

**Reading Wolfi scan results.** Wolfi's security feed covers its own packages,
including PHP. The PHP libraries come from BookStack's `composer.lock`, and their
advisories come from the GitHub advisory database. A rebuild picks up Wolfi fixes.
A library fix needs a newer BookStack release.

**Issues for findings with a fix.** The re-scan opens a GitHub issue for each High
or Critical finding that has a fix and closes it once a re-scan no longer finds
it. Findings without a fix are listed on the status page. A fix known to either
scanner makes a vulnerability fixable.

The badge and the README table show Grype's counts. The page has both scanners'
findings and counts distinct vulnerabilities. Grype and Trivy on two
platforms name most CVEs four times; each is counted once, at the higher
severity the scanners give it, and each platform's table lists it once.

## Suppressing a finding

Add a rule to [`.grype-ignore.yaml`](../.grype-ignore.yaml) with a `reason`
that names the tracking issue. The rule and reason show up in every release
report and on the status page, so an accepted finding is visible rather than
hidden. Retire the rule when a fix reaches a version the image can move to.
Trivy does not read the Grype ignore file.

## Verifying a release by hand

Always work from digests; tags can move.

```console
crane digest ghcr.io/jaturu/bookstack:v26.09.2-1
crane digest --platform linux/amd64 ghcr.io/jaturu/bookstack:v26.09.2-1
```

Signature (works on the manifest digest and on a platform digest):

```console
COSIGN_EXPERIMENTAL=1 cosign verify \
  --certificate-identity-regexp 'https://github.com/Jaturu/bookstack-(wolfi|helm)/\.github/workflows/.*' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  ghcr.io/jaturu/bookstack@sha256:<digest>
```

`COSIGN_EXPERIMENTAL=1` makes cosign 3 look for the signature as an OCI
referrer; without it, a correctly signed image can report `no signatures found`.
There is no public key: verification checks the signing certificate against the
workflow identity and the GitHub OIDC issuer. Releases up to image v26.09.3 and
chart 0.1.5 were signed when this repository was named `bookstack-helm`, so the
pattern accepts both names.

GitHub provenance:

```console
gh attestation verify oci://ghcr.io/jaturu/bookstack:v26.09.2-1 --owner Jaturu
```

What is attached, and the SBOM and scan reports (on platform digests):

```console
cosign tree ghcr.io/jaturu/bookstack@sha256:<digest>
oras discover ghcr.io/jaturu/bookstack@sha256:<platform digest>
oras pull ghcr.io/jaturu/bookstack@sha256:<platform digest> -o ./out
```

| File | Contents |
|------|----------|
| `sbom.cyclonedx.<platform>.json` | CycloneDX SBOM |
| `grype-report.<platform>.json` | Grype findings, including `ignoredMatches` |
| `trivy-report.<platform>.json` | Trivy findings |

Provenance of the BookStack apk attached to a release:

```console
gh attestation verify bookstack-26.12-r0.x86_64.apk --repo Jaturu/bookstack-wolfi
```

apko SBOM attestation (on platform digests):

```console
cosign verify-attestation --type spdxjson \
  --certificate-identity-regexp 'https://github.com/Jaturu/bookstack-(wolfi|helm)/\.github/workflows/.*' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  ghcr.io/jaturu/bookstack@sha256:<platform digest>
```

OCI chart signature:

```console
COSIGN_EXPERIMENTAL=1 cosign verify ghcr.io/jaturu/charts/bookstack:0.1.0 \
  --certificate-identity-regexp 'https://github.com/Jaturu/bookstack-(wolfi|helm)/\.github/workflows/.*' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
```

## Is the current release safe to run today

[`security-status.md`](security-status.md) answers that. The `rescan` workflow
rewrites it every Monday, after each release and on demand. It pulls the
CycloneDX SBOM attached to each platform of `latest` and re-scans it with Grype
and Trivy using the same `.grype-ignore.yaml`. For the README
tables it also re-scans the newest build of up to two earlier BookStack versions
and scans the stock PHP images. Then it commits the page, the badge and the tables. The
file's git history records when each finding appeared or went away.

The GitHub Release pages are the opposite: snapshots of what was known at build
time, which never change. Neither those pages nor the ORAS attachments are
signed; the signature covers the image, and the reports are only as trustworthy
as the run that produced them.

## Verifying from automation

| Field | Value |
|-------|-------|
| Image certificate identity | `https://github.com/Jaturu/bookstack-wolfi/.github/workflows/image.yaml@refs/heads/main` |
| Chart certificate identity | `https://github.com/Jaturu/bookstack-wolfi/.github/workflows/chart.yaml@refs/heads/main` |
| Identity of images up to v26.09.3 and charts up to 0.1.5 | `https://github.com/Jaturu/bookstack-helm/.github/workflows/release.yaml@refs/heads/main` |
| Identity regexp | `https://github.com/Jaturu/bookstack-(wolfi\|helm)/\.github/workflows/.*` |
| OIDC issuer | `https://token.actions.githubusercontent.com` |

Resolve to the platform digest and verify that. In an admission controller
(Sigstore policy-controller, Kyverno), use the identity and issuer above; the
registry is public, and the controller must read OCI referrers rather than only
legacy `.sig` tags. To pin a deployment, set `image.digest` in the chart values.

## Constraints

Keyless signing writes to the public Rekor transparency log, so every release
has an independent public record of its digest and workflow identity.

Release tags `<version>-<build>` are immutable; `<version>` and `latest`
move by design. Freshly written referrers are not served immediately, so
anything verifying moments after a release should retry.
