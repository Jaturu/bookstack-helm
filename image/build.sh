#!/usr/bin/env bash
# Builds the image on Wolfi: a melange apk per architecture, then apko images,
# minimal and -dev. Usage, from the repository root:
#   image/build.sh apk <x86_64|aarch64>        apk and a throwaway key in image/out
#   image/build.sh publish <arch,...> <repo>   lock files, SBOMs, both pushed to <repo>, digests in image/out
#   image/build.sh load <tag>...               all for this machine, loaded as each <tag> and <tag>-dev
set -euo pipefail

MELANGE=cgr.dev/chainguard/melange@sha256:5bfe28fbe3770bdf4c9a953f670f6afa08fbb07f1597a70c255b765e97a60299
APKO=cgr.dev/chainguard/apko@sha256:627d5cb31ef831748e2ae3528a0d7760276f823a6efc4f31b3a4cb87223fee73
OUT=image/out
VERSION="$(tr -d '[:space:]' < image/VERSION)"

melange() { docker run --rm --privileged -v "$PWD/$OUT":/work -w /work "$MELANGE" "$@"; }
apko() { docker run --rm --network host -v "$PWD/$OUT":/work -w /work "$APKO" "$@"; }

apk() {
    local arch="$1"
    mkdir -p "$OUT/packages" "$OUT/src"
    cp -R image/php "$OUT/src/"
    [ -f "$OUT/melange-$arch.rsa" ] || melange keygen "melange-$arch.rsa"
    sed "s#^  version: .*#  version: \"${VERSION#v}\"#" image/bookstack.yaml > "$OUT/bookstack.yaml"
    melange build bookstack.yaml --arch "$arch" --source-dir src \
        --signing-key "melange-$arch.rsa" --out-dir packages
}

# <name>.apko.yaml and its lock file, for bookstack or bookstack-dev.
lock() {
    local name="$1" archs="$2" keys dev=""
    [ "$name" = bookstack ] || dev=$'    - apk-tools\n    - busybox\n    - wolfi-keys'
    keys="$(cd "$OUT" && printf '    - /work/%s\n' melange-*.rsa.pub)"
    awk -v keys="$keys" -v dev="$dev" -v version="$VERSION" \
        -v revision="$(git rev-parse HEAD 2>/dev/null || echo unknown)" \
        '/@KEYS@/ { print keys; next }
         /@DEV@/ { if (dev != "") print dev; next }
         { gsub(/@VERSION@/, version); gsub(/@REVISION@/, revision); print }' \
        image/bookstack.apko.yaml > "$OUT/$name.apko.yaml"
    mkdir -p "$OUT/sbom-$name"
    apko lock "$name.apko.yaml" --arch "$archs" --output "$name.lock.json"
}

case "${1:-}" in
    apk) apk "${2:?arch}" ;;
    publish)
        for name in bookstack bookstack-dev; do
            lock "$name" "${2:?arch list}"
            # stdout is the index reference, the per-arch images come first.
            apko publish --lockfile "$name.lock.json" --arch "$2" --sbom-path "sbom-$name" \
                "$name.apko.yaml" "${3:?registry repo}:$name" | sed -n 's/.*@//p' | tail -n1 > "$OUT/$name.digest"
            [ -s "$OUT/$name.digest" ] || { echo "build.sh: no index digest for $name" >&2; exit 1; }
        done ;;
    load)
        shift
        arch="$(uname -m)"
        case "$arch" in x86_64) platform=amd64 ;; aarch64) platform=arm64 ;;
            *) echo "build.sh: unsupported architecture $arch" >&2; exit 1 ;; esac
        apk "$arch"
        for name in bookstack bookstack-dev; do
            lock "$name" "$arch"
            apko build --lockfile "$name.lock.json" --arch "$arch" --sbom-path "sbom-$name" \
                "$name.apko.yaml" "$name:local" "$name.tar"
            docker load -q -i "$OUT/$name.tar"
            for tag in "$@"; do docker tag "$name:local-$platform" "$tag${name#bookstack}"; done
        done ;;
    *) sed -n '2,7p' "$0" >&2; exit 2 ;;
esac
