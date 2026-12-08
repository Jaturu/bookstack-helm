#!/usr/bin/env bash
# Collects everything a build downloaded, so a release can be rebuilt after
# upstream moves on. Run after image/build.sh publish or load. Writes $OUT/inputs:
#   apks/<arch>/                 the Wolfi packages of the build and of the images
#   build-packages.<arch>.txt    which of them the apk was built with
#   bookstack.git.tar.gz         the BookStack release commit
#   composer.tar.gz              the PHP libraries, as Composer's cache
#   image/                       apks, public keys, apko configs, lock files, digests
set -euo pipefail

OUT="${OUT:-image/out}"
in="$OUT/inputs"
version="$(tr -d '[:space:]' < image/VERSION)"
rm -rf "$in" && mkdir -p "$in/image"

for log in "$OUT"/build-*.log; do
    arch="${log##*/build-}" arch="${arch%.log}"
    mkdir -p "$in/apks/$arch" "$in/image/packages/$arch"
    # melange logs every package it installs into the build environment.
    sed 's/\x1b\[[0-9;]*m//g' "$log" | sed -n 's/.* INFO installing \([^ ]*\) (\([^)]*\)).*/\1 \2/p' \
        | sort -u > "$in/build-packages.$arch.txt"
    [ -s "$in/build-packages.$arch.txt" ] || { echo "inputs.sh: no packages in $log" >&2; exit 1; }
    {
        sed "s#\(.*\) \(.*\)#https://packages.wolfi.dev/os/$arch/\1-\2.apk#" "$in/build-packages.$arch.txt"
        jq -r --arg a "$arch" '.contents.packages[] | select(.architecture == $a and (.url | startswith("https:"))) | .url' \
            "$OUT"/bookstack*.lock.json
    } | sort -u | xargs -P 8 -I{} sh -c 'curl -fsSL --connect-timeout 20 --retry 5 --retry-all-errors -o "$1/${2##*/}" "$2"' sh "$in/apks/$arch" {}
    cp "$OUT/packages/$arch"/{bookstack-*.apk,APKINDEX.tar.gz} "$in/image/packages/$arch/"
done
curl -fsSL --connect-timeout 20 --retry 5 --retry-all-errors -o "$in/image/wolfi-signing.rsa.pub" https://packages.wolfi.dev/os/wolfi-signing.rsa.pub

commit="$(sed -n 's/^  commit: //p' image/bookstack.yaml)"
git clone -q --bare --depth 1 --branch "$version" https://source.bookstackapp.com/bookstack.git "$in/bookstack.git"
git -C "$in/bookstack.git" cat-file -e "$commit^{commit}"
tar -C "$in" -czf "$in/bookstack.git.tar.gz" bookstack.git
rm -rf "$in/bookstack.git"

cp "$OUT/composer.tar.gz" "$in/"
cp "$OUT"/bookstack*.apko.yaml "$OUT"/bookstack*.lock.json "$OUT"/melange-*.rsa.pub "$in/image/"
cp "$OUT"/bookstack*.digest "$in/image/" 2>/dev/null || true
cat "$OUT"/SHA256SUMS.* > "$in/image/SHA256SUMS"
(cd "$in" && find . -type f ! -path ./SHA256SUMS -printf '%P\0' | sort -z | xargs -0 sha256sum > SHA256SUMS)
du -sh "$in"
