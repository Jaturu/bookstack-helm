#!/usr/bin/env bash
# Rebuilds a release and compares it with what was published. See docs/rebuilding.md.
# Run it from the repository root, at the release's git tag:
#   image/rebuild.sh source <SHA256SUMS>    the apk for this machine, from source
#   image/rebuild.sh offline <inputs dir>   the same without network, from the inputs archive
#   image/rebuild.sh image <inputs dir>     both images without network, from the inputs archive
set -euo pipefail

[ $# = 2 ] || { sed -n '2,7p' "$0" >&2; exit 2; }
mode="$1" from="$(realpath "$2")"
mkdir -p image/out
OUT="$(mktemp -d image/out/rebuild.XXXXXX)"
export OUT

same() { # what, published, rebuilt
    if [ -n "$2" ] && [ "$2" = "$3" ]; then echo "MATCH $1 $3"; return; fi
    echo "DIFFERENT $1: published ${2:-nothing}, rebuilt $3" >&2
    return 1
}

apk() {
    local arch entry published
    case "$(uname -m)" in x86_64|amd64) arch=x86_64 ;; aarch64|arm64) arch=aarch64 ;;
        *) echo "rebuild.sh: unsupported architecture $(uname -m)" >&2; exit 1 ;; esac
    image/build.sh apk "$arch"
    entry="$(awk '$2 ~ /:data$/ {print $2}' "$OUT/SHA256SUMS.$arch")"
    published="$(awk -v e="$entry" '$2 == e {print $1}' "$1")"
    same "$entry" "$published" "$(awk -v e="$entry" '$2 == e {print $1}' "$OUT/SHA256SUMS.$arch")"
}

# The published apks and lock files, with Wolfi's packages read from the archive.
# index.json is the image index, so its sha256 is the image's digest.
image() {
    local apko name key failed=0
    apko="$(sed -n 's/^APKO=//p' image/build.sh)"
    cp -R "$from/image/." "$from/apks" "$OUT/"
    # apko reads Wolfi's key from its cache when it is offline.
    key="$OUT/cache/https%3A%2F%2Fpackages.wolfi.dev%2F/os/wolfi-signing.rsa.pub"
    mkdir -p "$key" && cp "$from/image/wolfi-signing.rsa.pub" "$key/key.etag"
    for name in bookstack bookstack-dev; do
        jq '.contents.packages |= map(if .url | startswith("https:")
            then .url = "/work/apks/\(.architecture)/\(.url | split("/") | last)" else . end)' \
            "$from/image/$name.lock.json" > "$OUT/$name.lock.json"
        mkdir "$OUT/oci-$name"
        docker run --rm --network none -v "$PWD/$OUT":/work -w /work "$apko" build --offline --cache-dir cache \
            --sbom=false --lockfile "$name.lock.json" "$name.apko.yaml" "$name:rebuild" "oci-$name"
        same "$name" "$(cat "$from/image/$name.digest")" \
            "sha256:$(sha256sum < "$OUT/oci-$name/index.json" | cut -d' ' -f1)" || failed=1
    done
    return "$failed"
}

case "$mode" in
    source) apk "$from" ;;
    offline|image)
        (cd "$from" && sha256sum -c --quiet SHA256SUMS)
        if [ "$mode" = image ]; then image; else INPUTS="$from" apk "$from/image/SHA256SUMS"; fi ;;
    *) sed -n '2,7p' "$0" >&2; exit 2 ;;
esac
