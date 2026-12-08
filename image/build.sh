#!/usr/bin/env bash
# Builds the image on Wolfi: a melange apk per architecture, then apko images,
# minimal and -dev. Usage, from the repository root:
#   image/build.sh apk <x86_64|aarch64>        apk, a throwaway key and SHA256SUMS.<arch> in $OUT
#   image/build.sh publish <arch,...> <repo>   lock files, SBOMs, both pushed to <repo>, digests in $OUT
#   image/build.sh load <tag>...               all for this machine, loaded as each <tag> and <tag>-dev
# INPUTS=<dir> makes apk build offline from a release's inputs archive.
set -euo pipefail

# image/rebuild.sh reads APKO from here too.
MELANGE=cgr.dev/chainguard/melange@sha256:5bfe28fbe3770bdf4c9a953f670f6afa08fbb07f1597a70c255b765e97a60299
APKO=cgr.dev/chainguard/apko@sha256:627d5cb31ef831748e2ae3528a0d7760276f823a6efc4f31b3a4cb87223fee73
OUT="${OUT:-image/out}"
VERSION="$(tr -d '[:space:]' < image/VERSION)"

melange() { docker run --rm --privileged ${INPUTS:+--network none} -v "$PWD/$OUT":/work -w /work "$MELANGE" "$@"; }
apko() { docker run --rm --network host -v "$PWD/$OUT":/work -w /work "$APKO" "$@"; }

# Points the recipe and the build's git and Composer at the inputs archive.
offline() {
    local arch="$1" name version
    rm -rf "${OUT:?}/repo"
    mkdir -p "$OUT/repo/$arch"
    while read -r name version; do
        cp "$INPUTS/apks/$arch/$name-$version.apk" "$OUT/repo/$arch/"
    done < "$INPUTS/build-packages.$arch.txt"
    (cd "$OUT" && ls "repo/$arch"/*.apk) | tr '\n' '\0' | xargs -0 docker run --rm -v "$PWD/$OUT":/work -w /work \
        "$MELANGE" index --arch "$arch" --signing-key "melange-$arch.rsa" -o "repo/$arch/APKINDEX.tar.gz"
    sed -i -e "s#https://packages.wolfi.dev/os/wolfi-signing.rsa.pub#/work/melange-$arch.rsa.pub#" \
        -e 's#- https://packages.wolfi.dev/os$#- /work/repo#' "$OUT/bookstack.yaml"
    tar -xzf "$INPUTS/composer.tar.gz" -C "$OUT/$CACHE"
    tar -xzf "$INPUTS/bookstack.git.tar.gz" -C "$OUT/$CACHE"
    printf '[safe]\n\tdirectory = *\n[url "file:///var/cache/melange/bookstack.git"]\n\tinsteadOf = %s\n' \
        https://source.bookstackapp.com/bookstack.git > "$OUT/$CACHE/gitconfig"
    printf 'GIT_CONFIG_GLOBAL=/var/cache/melange/gitconfig\nCOMPOSER_DISABLE_NETWORK=1\n' > "$OUT/build.env"
}

# The data hash covers every file in the apk. The signature differs in each build.
sums() {
    local arch="$1" apk name
    apk="$OUT/packages/$arch/bookstack-${VERSION#v}-r0.apk"
    name="bookstack-${VERSION#v}-r0.$arch.apk"
    {
        echo "$(sha256sum < "$apk" | cut -d' ' -f1)  $name"
        echo "$(tar -xzOf "$apk" .PKGINFO 2>/dev/null | sed -n 's/^datahash = //p')  $name:data"
    } | tee "$OUT/SHA256SUMS.$arch"
}

apk() {
    local arch="$1"
    # A fresh cache each time, so it ends up with exactly what this build downloaded.
    mkdir -p "$OUT/packages" "$OUT/src"
    CACHE="$(cd "$OUT" && mktemp -d cache.XXXXXX)"
    cp -R image/php "$OUT/src/"
    [ -f "$OUT/melange-$arch.rsa" ] || melange keygen "melange-$arch.rsa"
    sed "s#^  version: .*#  version: \"${VERSION#v}\"#" image/bookstack.yaml > "$OUT/bookstack.yaml"
    : > "$OUT/build.env"
    [ -z "${INPUTS:-}" ] || offline "$arch"
    melange build bookstack.yaml --arch "$arch" --source-dir src --signing-key "melange-$arch.rsa" \
        --out-dir packages --cache-dir "/work/$CACHE" --env-file build.env 2>&1 | tee "$OUT/build-$arch.log"
    [ -n "${INPUTS:-}" ] || tar -C "$OUT/$CACHE" -czf "$OUT/composer.tar.gz" composer
    sums "$arch"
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
    *) sed -n '2,8p' "$0" >&2; exit 2 ;;
esac
