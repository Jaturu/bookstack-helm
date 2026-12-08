#!/usr/bin/env bash
# Contract tests for the BookStack image and its -dev variant: the things the
# chart relies on. Needs: docker, and the images built (make image).
#
#   tests/image-test.sh                                   # tests bookstack:local and bookstack:local-dev
#   IMAGE=ghcr.io/jaturu/bookstack:v26.12 tests/image-test.sh
set -euo pipefail

cd "$(dirname "$0")/.."
IMAGE=${IMAGE:-bookstack:local}
VERSION=$(make -s version)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
echo 'upload_max_filesize = 77M' > "$tmp/zz.ini"
chmod -R a+rX "$tmp"
failed=0

for variant in minimal dev; do
  ref=$IMAGE
  [ "$variant" = minimal ] || ref=$IMAGE-dev
  echo "Testing $ref"
  # Run like the chart does: non-root, read-only root filesystem, writable /tmp.
  docker run --rm --read-only --tmpfs /tmp --cap-drop ALL \
    -e EXPECT_VERSION="$VERSION" -e VARIANT="$variant" \
    -v "$tmp/zz.ini:/etc/bookstack/php.d/zz.ini:ro" \
    -v "$PWD/tests/image-test.php:/image-test.php:ro" \
    "$ref" php /image-test.php || failed=1
done

[ $failed -eq 0 ] && echo "IMAGE TESTS PASSED" || echo "IMAGE TESTS FAILED"
exit $failed
