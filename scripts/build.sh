#!/bin/bash
# Builds the add-on with Splunk's UCC framework into output/internetdata and packages it as
# internetdata-<version>.tar.gz, the file Splunkbase takes, in a container so nothing installs on the host.
#
#   scripts/build.sh

set -euo pipefail

cd "$(dirname "$0")/.."
UCC=splunk-add-on-ucc-framework==6.6.1
version="$(jq -r .meta.version globalConfig.json)"
rm -rf output internetdata-*.tar.gz
docker run --rm --memory 4g --cpus 4 -e PIP_DISABLE_PIP_VERSION_CHECK=1 -e PYTHONDONTWRITEBYTECODE=1 \
    -v "$PWD:/w" -w /w python:3.12-slim sh -ec "
        pip install -q --root-user-action=ignore ${UCC} > /dev/null
        ucc-gen build --ta-version ${version} > /tmp/build.log 2>&1 || { cat /tmp/build.log; exit 1; }
        find output -name __pycache__ -prune -exec rm -rf {} +
        ucc-gen package --path output/internetdata > /dev/null
        chown -R $(id -u):$(id -g) output internetdata-${version}.tar.gz"
echo "built internetdata-${version}.tar.gz"
