# image/VERSION is the BookStack release the image is built from. The chart's
# appVersion names the published image it deploys.
# Recipes use ">" instead of tabs (paste-safe); requires GNU make 3.82+.
.RECIPEPREFIX = >

CHART       := charts/bookstack
VERSION     := $(shell cat image/VERSION)
IMAGE       ?= ghcr.io/jaturu/bookstack
LOCAL_TAG   ?= bookstack:local

.PHONY: version image lint docs docs-check scan \
        test test-unit test-schema test-scripts lint-files \
        test-image test-install test-upgrade test-all

version:            ## Print the BookStack version the image is built from
> @echo $(VERSION)

image:              ## Build the image and its -dev variant as $(LOCAL_TAG) and $(IMAGE):$(VERSION)
> image/build.sh load $(LOCAL_TAG) $(IMAGE):$(VERSION)

lint:               ## helm lint with the one required value
> helm lint $(CHART) --set bookstack.appUrl=https://wiki.example.com

docs:               ## Regenerate the chart README from values.yaml
> helm-docs --chart-search-root charts

docs-check: docs    ## Fail if the committed chart README is out of date
> git diff --exit-code -- $(CHART)/README.md

# ---------------------------------------------------------------- tests

test: lint test-unit test-schema   ## Fast checks: no image, no cluster

test-unit:          ## Template unit tests (helm-unittest plugin)
> helm unittest $(CHART)

test-schema:        ## Validate rendered scenarios with kubeconform
> tests/schema.sh

test-image: image   ## Build the image, run its contract tests and the Compose example
> IMAGE=$(LOCAL_TAG) tests/image-test.sh
> IMAGE=$(LOCAL_TAG) tests/compose-test.sh

test-install:       ## End-to-end install on a throwaway kind cluster
> tests/install.sh

test-upgrade:       ## Install the latest published release, upgrade to this checkout
> FROM_PUBLISHED=1 tests/install.sh

test-scripts:       ## Release-report script tests + ruff (pip install -r requirements-dev.txt)
> python3 -m pytest -q
> ruff check scripts tests/scripts

lint-files:         ## shellcheck the test, scan and image build scripts
> shellcheck -S warning tests/*.sh scripts/*.sh image/*.sh

scan: image         ## Vulnerability report, locally: fixable High+ findings (Grype + Trivy)
> grype --config .grype-ignore.yaml --only-fixed $(LOCAL_TAG)
> syft -q $(LOCAL_TAG) -o cyclonedx-json=sbom.cyclonedx.json
> trivy sbom --severity HIGH,CRITICAL --ignore-unfixed sbom.cyclonedx.json

test-all: test lint-files test-scripts test-image test-install test-upgrade   ## Everything
