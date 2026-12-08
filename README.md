# bookstack-wolfi

[![CI](https://github.com/Jaturu/bookstack-wolfi/actions/workflows/ci.yaml/badge.svg)](https://github.com/Jaturu/bookstack-wolfi/actions/workflows/ci.yaml)
[![Vulnerabilities](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/Jaturu/bookstack-wolfi/main/docs/security-status.json)](docs/security-status.md)
[![Rescanned](https://img.shields.io/github/last-commit/Jaturu/bookstack-wolfi/main?path=docs%2Fsecurity-status.md&label=rescanned)](docs/security-status.md)
[![Signed](https://img.shields.io/badge/signed-cosign%20keyless-blue)](docs/supply-chain.md#verifying-a-release-by-hand)

A minimal container image for [BookStack](https://www.bookstackapp.com/) on
[Wolfi](https://wolfi.dev), and a Helm chart that runs it on Kubernetes. The image
is built for amd64 and arm64. It runs as a non-root user on a read-only root
filesystem and has no shell or package manager.

| Component | Source | Published as |
|-----------|--------|--------------|
| Image (php-fpm) | [`image/`](image) | `ghcr.io/jaturu/bookstack` |
| Helm chart | [`charts/bookstack`](charts/bookstack) | `oci://ghcr.io/jaturu/charts/bookstack` and the Helm repository `https://jaturu.github.io/bookstack-wolfi` |

## Image tags

<!-- image-tags:start -->
| BookStack | Moving tags | Newest fixed tag | PHP | Base | Built |
|---|---|---|---|---|---|
| v26.12 | `v26.12`, `latest` | `v26.12-1` | 8.6.0 | Wolfi | 2026-12-08 |
| v26.09.3 | `v26.09.3` | `v26.09.3-2` | 8.4.27 | Alpine 3.24.4 | 2026-11-15 |
<!-- image-tags:end -->

A fixed tag never moves. A moving tag follows each rebuild of that BookStack
version. From v26.12 on, every tag has a `-dev` variant that adds BusyBox and apk
for debugging, such as `v26.12-dev`.

## Security

Every release is signed with cosign (keyless) and published with SBOMs, scan
reports and provenance. [Supply chain](docs/supply-chain.md) has the commands to
verify one.

Releases are reproducible. Each one is rebuilt offline before it is published, and
[Rebuilding a release](docs/rebuilding.md) shows how to repeat that yourself.

<!-- security-table:start -->
| Image | Critical | High | Medium | Low |
|---|---|---|---|---|
| **`ghcr.io/jaturu/bookstack:v26.12-1`** | **0** | **0** | **0** | **0** |
| `ghcr.io/jaturu/bookstack:v26.09.3-2` | 5 | 23 | 28 | 4 |
| `php:8.6-fpm-alpine` | 0 | 4 | 3 | 0 |
| `php:8.6-fpm` | 9 | 55 | 49 | 10 |
| **`cgr.dev/chainguard/php:latest-fpm`** | **0** | **0** | **0** | **0** |

Known vulnerabilities for linux/amd64 found by Grype on 2026-12-08. Each one counts once. The rows with a BookStack version are whole images including the application. The others are stock PHP images with no application in them. Re-scanned weekly and after every release. [Full findings](docs/security-status.md) from Grype and Trivy.
<!-- security-table:end -->

## Run it with Docker Compose

[`compose/`](compose) runs BookStack, nginx and MariaDB on one host. It needs
Docker Engine 28 and Compose 2.35 or newer.

```console
git clone https://github.com/Jaturu/bookstack-wolfi
cd bookstack-wolfi/compose
cp .env.example .env      # set APP_KEY and DB_PASSWORD, the file says how
docker compose up -d
```

Open `http://localhost:8080` and sign in as `admin@admin.com` / `password`.
Change both immediately.

There is no shell in the container, so run BookStack's commands directly:

```console
docker compose exec bookstack php artisan list bookstack
```

## Run it on Kubernetes

```console
helm install wiki oci://ghcr.io/jaturu/charts/bookstack \
  --namespace bookstack --create-namespace \
  --set bookstack.appUrl=https://wiki.example.com
```

Then expose it with an HTTPRoute or Ingress (see [Exposure](docs/exposure.md)).
For a production install, follow [Installing](docs/installing.md).

Each chart version deploys the BookStack version it was tested with. Images from
v26.12 on need chart 0.2.0 or later.

## Documentation

Image:

- [Image](docs/image.md): contents, configuration, how it is built and versioned
- [Supply chain](docs/supply-chain.md): release pipeline, tags, signatures, SBOMs and verification
- [Rebuilding a release](docs/rebuilding.md): build it again and compare hashes and digests
- [Security status](docs/security-status.md): findings against the current release, re-scanned weekly

Chart:

- [Chart README and values reference](charts/bookstack/README.md)
- [Installing](docs/installing.md): a production install behind a gateway, from namespace to first login
- [Architecture](docs/architecture.md): pod layout, volumes, security model, probes
- [Storage](docs/storage.md): upload storage modes, S3, upload size limit
- [Database](docs/database.md): built-in or external database, secrets, backup and restore
- [Exposure](docs/exposure.md): HTTPRoute, Ingress, TLS, trusted proxies
- [Email](docs/email.md): SMTP settings, the password Secret, testing
- [Upgrading](docs/upgrading.md): BookStack and MariaDB upgrades, uninstalling

## Development

`image/VERSION` is the BookStack version the image is built from. `appVersion` in
`charts/bookstack/Chart.yaml` is the published image the chart deploys. The image
is released first and the chart follows.

```console
make test-image   # build the image, run its contract tests and the Compose example
make test         # chart lint, template unit tests, schema validation
make test-install # end-to-end install on a throwaway kind cluster
make test-upgrade # install the latest published release, upgrade to this checkout
make scan         # vulnerability report, locally
make docs         # regenerate charts/bookstack/README.md (needs helm-docs)
```

[Testing](docs/testing.md) describes each layer. On `main`, `image.yaml` releases
the image when `image/` changes and `chart.yaml` releases the chart when its
`version` is bumped. `watch.yaml` opens a pull request for each new BookStack
release. `rescan.yaml` updates the tables above every week and after
each image release.

`charts/bookstack/README.md` is generated. Edit `README.md.gotmpl` or the
`# --` comments in `values.yaml`, then run `make docs`.

## License

The chart, image recipes and configuration in this repository are released under
the [MIT License](LICENSE). BookStack itself is a separate project, also
MIT-licensed. This repository is not affiliated with or endorsed by the
BookStack project.
