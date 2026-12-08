# The container image

`ghcr.io/jaturu/bookstack` is built from [`image/`](../image). It contains
BookStack and php-fpm, and nothing else. A web server in front serves the static
files and passes PHP requests to it. The [Compose example](../compose) and the
Helm chart both use `nginxinc/nginx-unprivileged`.

## Contents

| Item | Value |
|------|-------|
| Base | [Wolfi](https://github.com/wolfi-dev/os), assembled with apko |
| PHP | Wolfi's `php-8.6` and `php-8.6-fpm`, with one package per extension |
| BookStack | The release tag in [`image/VERSION`](../image/VERSION) |
| Runs as | uid/gid 33, the `www-data` ids of the earlier Debian-based images, so existing volumes stay writable |
| Listens | php-fpm FastCGI on `127.0.0.1:9000` only |
| App path | `/var/www/bookstack` |
| Command | `php-fpm --nodaemonize --force-stderr --fpm-config /etc/bookstack/php-fpm.conf` |

The image has no shell, web server, compiler, Git, Composer or package manager.
Run BookStack's commands directly, for example `php artisan migrate --force`.

The `-dev` variant is the same image with BusyBox and apk added. Use it to look
around in a container, not in production.

Earlier builds used other bases. `v26.09.2-1` and `-2` are Debian. `v26.09.2-3`
and the `v26.09.3` builds are Alpine with PHP 8.4. All of them run as uid 33 with
the application at the same path.

## Version

`image/VERSION` names the BookStack release. `image/build.sh` writes it into the
package recipe. The recipe also pins the commit that the release tag points to. A
build fails if the tag and the commit disagree, so a moved tag or a forgotten
commit update cannot produce an image.

The chart has its own setting. `appVersion` in `charts/bookstack/Chart.yaml` names
the published image it deploys, and `image.tag` defaults to it.

## How it is built

[`image/build.sh`](../image/build.sh) runs melange and apko from Chainguard's
images, both pinned by digest.

**melange** builds one `bookstack` apk per architecture from
[`bookstack.yaml`](../image/bookstack.yaml):

1. Installs the same PHP extensions as the runtime plus Composer and Git. A
   missing extension fails `composer install`.
2. Checks out the release tag from `source.bookstackapp.com` and compares it with
   the pinned commit.
3. Runs `composer install --no-dev --optimize-autoloader` with the versions in
   BookStack's `composer.lock`. The AWS SDK's supported cleanup hook keeps only
   the S3 client. That removes about 70 MB while `STORAGE_TYPE=s3` keeps working.
4. Removes paths not needed at runtime: `tests/`, `dev/`, `.forgejo/`,
   `.github/`, `resources/js`, `resources/sass`, `package*.json` and
   `phpunit.xml`. Compiled front-end assets are already in `public/dist`.
5. Adds the PHP configuration described below.

**apko** assembles the image from [`bookstack.apko.yaml`](../image/bookstack.apko.yaml):

1. Resolves every package to an exact version and checksum in a lock file.
2. Installs them, with the application **owned by root**. Only `storage/`,
   `bootstrap/cache/` and `public/uploads/` belong to uid 33.
3. Writes an SPDX SBOM per architecture.

The build packages are pinned, so a rebuild gives an apk with the same contents.
[Rebuilding a release](rebuilding.md) has the commands to check one.

## PHP configuration and load order

| Order | File | Set by |
|-------|------|--------|
| 1 | `/etc/php/php.ini` | Wolfi defaults |
| 2 | `/etc/php/conf.d/99-bookstack.ini` | Image: upload limits (50M), memory, opcache, `expose_php = Off` |
| 3 | `/etc/bookstack/php.d/*.ini` | **Chart**: upload limits from `bookstack.uploadLimitMB`, plus `php.extraIni` |

Wolfi's CLI and php-fpm share one `php.ini` and one `conf.d`.
`PHP_INI_SCAN_DIR=":/etc/bookstack/php.d"` appends directory 3 to the
built-in scan path. Later files win, so the chart's values override the
image's without depending on the PHP version in the path.

php-fpm uses a single, complete config,
[`image/php/php-fpm.conf`](../image/php/php-fpm.conf): one pool, loopback
listener, no `user` / `group` directives (it runs as the container user), no
pid file, logs to stderr, and `ping` / `status` endpoints for the chart's
probes.

opcache runs with `validate_timestamps = 0`. The code never changes inside a
running container, so PHP doesn't stat files on each request. A new image
means a new pod and a fresh cache.

## Building locally

```console
make version        # prints the BookStack version from image/VERSION
make image          # builds bookstack:local and ghcr.io/jaturu/bookstack:<version>, each with -dev
make test-image     # build, contract tests and the Compose example (see Testing)
```

The PHP version is `vars.php` in `bookstack.yaml`. It is the newest one that
BookStack's own CI tests the release against.

## Releasing a new BookStack version

The `watch` workflow looks for a new BookStack release every day and opens a pull
request. It updates `image/VERSION`, the pinned commit, the build packages, the PHP
version and the image tag in `compose/`.

1. Read the BookStack release notes, especially for changed requirements (PHP
   version, extensions). If extensions changed, adjust the lists in
   `image/bookstack.yaml`.
2. Merge the pull request. The `image` workflow publishes the image.
3. Then edit `appVersion` in `charts/bookstack/Chart.yaml`, bump the chart `version`,
   and run `make test test-install test-upgrade`. Merging that releases the chart.

To do the first part by hand, run `python3 -m scripts.watch --summary /dev/stdout`.
With `--pins` it updates the build packages without a new release.

The pinned packages only build the apk. The image always gets Wolfi's newest
packages, so a rebuild picks up security updates without changing the pins.

## Publishing and verification

Releases are built per architecture on native runners, scanned by Grype and
Trivy, signed keyless with cosign, and published with SBOMs, scan reports
and provenance. Tags, verification commands and the reasoning behind the
pipeline are in [Supply chain](supply-chain.md); whether the current release
has open findings is on the [security status](security-status.md) page.

## Using your own image

`image.repository` / `image.tag` can point at another image only if it keeps
this image's contract:

- application at `/var/www/bookstack`, with `public/` and `bootstrap/cache/`
  readable for the init container to copy;
- for charts before 0.2.0, a POSIX `sh` with `cp`, `find` and `mkdir`, for the
  `copy-assets` step;
- php-fpm in the foreground on `127.0.0.1:9000`, with `ping.path = /fpm-ping`;
- runs as a non-root uid that can write `storage/`, `bootstrap/cache/` and
  `public/uploads/` (adjust `podSecurityContext` if it isn't 33);
- PHP scans `/etc/bookstack/php.d` after its own configuration;
- `php artisan` available for the migrate init container.
