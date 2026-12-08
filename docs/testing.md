# Testing

Layers from fastest to most complete. Each catches a different class of
mistake.

| Layer | Command | Needs | Checks |
|-------|---------|-------|--------|
| Template unit tests | `make test-unit` | helm, helm-unittest plugin | Rendering logic: validation guards, derived limits, DB wiring, mounts, env, probes, security contexts, routes |
| Schema validation | `make test-schema` | helm, kubeconform | Rendered manifests are valid Kubernetes / Gateway API objects, across several values scenarios |
| File lint | `make lint-files` | shellcheck | Test, scan and image build scripts |
| Report scripts | `make test-scripts` | python3, pytest, ruff | The release report and security status renderers |
| Image contract | `make test-image` | docker | The image and its `-dev` variant provide what the chart relies on, and the Compose example works |
| Vulnerability report | `make scan` | docker, syft, grype, trivy | Fixable findings in the local image. Never fails on one |
| Install test | `make test-install` | docker, kind, kubectl, helm | A real install works end to end on a throwaway cluster |
| Upgrade test | `make test-upgrade` | as above | The latest **published** chart and image upgrade cleanly to this checkout |

`make test` runs lint + unit + schema (seconds, no cluster). `make test-all`
runs everything except `scan`.

## Tool setup

```console
# helm-unittest (Helm 4 requires --verify=false for unsigned plugins)
helm plugin install https://github.com/helm-unittest/helm-unittest --version v1.0.3 --verify=false
# Helm 3:
helm plugin install https://github.com/helm-unittest/helm-unittest --version v1.0.3

brew install kubeconform kind shellcheck syft grype trivy

# Report-script tooling, hash-pinned
python3 -m venv .venv && .venv/bin/pip install --require-hashes -r requirements-dev.txt
```

## Template unit tests

Suites live in [`charts/bookstack/tests/`](../charts/bookstack/tests) and are
excluded from the packaged chart by `.helmignore`.

| Suite | Covers |
|-------|--------|
| `validation_test.yaml` | Every render-time guard fails with its message; valid input renders |
| `deployment_test.yaml` | Images and digests, init container order, storage seeding, mounts, env, ports, probes, security contexts |
| `configmaps_test.yaml` | App env (built-in vs external DB, S3, `bookstack.env`), derived PHP and nginx limits, nginx hardening |
| `secrets_test.yaml` | Generated secrets, APP_KEY format, **reuse of existing values on upgrade** (simulated cluster), existingSecret handling |
| `mariadb_test.yaml` | StatefulSet, Service, config, retention, security |
| `networking_test.yaml` | Service, PVC, HTTPRoute, Ingress |
| `test-connection_test.yaml` | The `helm test` hook pod |

Run one suite with `helm unittest -f 'tests/secrets_test.yaml' charts/bookstack`.

When you change a template, add or update the test that covers it. When you
fix a bug, add a test that fails without the fix.

## Schema validation

[`tests/schema.sh`](../tests/schema.sh) renders the chart once per file in
[`tests/values/`](../tests/values) and validates the output with
`kubeconform -strict`, using the Kubernetes schemas plus the Gateway API CRD
schemas.

| Scenario | Exercises |
|----------|-----------|
| `default.yaml` | Minimal install |
| `full.yaml` | HTTPRoute + Ingress, S3 attachments, extra env, PHP ini, scheduling |
| `external-db.yaml` | External database, existing Secrets and PVC, migrations off |
| `s3-ephemeral.yaml` | All uploads on S3, no persistence |

Add a scenario file when you add a feature that changes which objects render.
`KUBE_VERSION=1.33.0 tests/schema.sh` pins the schema version.

## Image contract

[`tests/image-test.sh`](../tests/image-test.sh) runs the image the way the
chart does (non-root, read-only root filesystem). The image has no shell, so the
checks inside it are a PHP script, [`tests/image-test.php`](../tests/image-test.php).
They cover uid/gid 33, the BookStack version against `image/VERSION`, required PHP
extensions, php-fpm config (loopback listener, ping endpoint), Laravel boot,
`/etc/bookstack/php.d` overrides for CLI and fpm, ownership of writable and
read-only paths, the `storage/` skeleton the chart seeds, the trims (build-only
paths, AWS SDK), and that no build tools remain. The minimal image must have no
shell or package manager, and `-dev` must have both.

[`tests/compose-test.sh`](../tests/compose-test.sh) starts the example in
[`compose/`](../compose) with the local image. It checks `/status`, static assets,
the nginx rules, the first sign-in, and that PHP logs no warnings.

## Install test

[`tests/install.sh`](../tests/install.sh) uses a temporary kubeconfig, so it
never touches your current kubectl context. It:

1. creates a kind cluster (`bookstack-test`) that pulls the image named by
   `appVersion`. If that version is not published yet, it builds the image and
   loads it instead;
2. installs into a namespace that **enforces the `restricted` Pod Security
   Standard**, so any security-context regression fails the install;
3. runs `helm test`, the hook pod in
   [`templates/test-connection.yaml`](../charts/bookstack/templates/test-connection.yaml),
   which checks `/status` (database, cache, session), the login page, static
   assets from nginx, and the hardening rules (other `.php` paths 404,
   dotfiles denied);
4. upgrades with a config change and checks that `APP_KEY` and the database
   password are unchanged and the pod rolled;
5. runs `helm test` again;
6. uninstalls and checks the Secrets and PVCs were kept.

On failure it prints pod status, events and logs for every container.
`KEEP_CLUSTER=1` keeps the cluster for inspection; `LOCAL_IMAGE=1`
uses the image from `make image` even when that version is published.

### Upgrade test

`FROM_PUBLISHED=1` (`make test-upgrade`) installs the latest chart from
`oci://ghcr.io/jaturu/charts/bookstack` with its published image, runs
`helm test`, then upgrades to this checkout's chart and the image it names, checking the same things as the fresh install. It catches what hurts most
in production: renamed Secrets or PVCs, values or templates that no longer
accept an existing release, and migrations that fail on real data.
`PUBLISHED_VERSION=0.1.0` pins the starting version.

`helm test` also works against any real release:

```console
helm test wiki -n bookstack --logs
```

## CI

[`.github/workflows/ci.yaml`](../.github/workflows/ci.yaml) runs on every pull
request and push to `main`:

| Job | Runs |
|-----|------|
| `lint` | shellcheck, ruff, report-script tests |
| `chart` | lint, unit tests, schema validation, chart README check, Trivy secret/misconfig scan of the tree (renders the chart); on pull requests also `ct lint` (Chart.yaml schema, yamllint, **chart version bump required** when the chart changed) |
| `image (amd64)`, `image (arm64)` | Native build, image contract tests, the Compose example, an offline rebuild of the apk, then a report of fixable findings from Grype and Trivy that never blocks |

[`.github/workflows/install.yaml`](../.github/workflows/install.yaml) runs
`tests/install.sh` on kind, as two parallel jobs: a fresh install, and an
upgrade from the latest published release. It runs on pull requests and pushes
to `main` that touch `charts/` or the test itself, weekly on Mondays,
and by hand.

All actions are pinned by commit SHA with the version in a comment; Dependabot
updates both weekly. `ct.yaml` and `charts/bookstack/ci/default-values.yaml`
configure [chart-testing](https://github.com/helm/chart-testing).
