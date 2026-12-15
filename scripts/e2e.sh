#!/bin/bash
# Runs the built add-on inside Splunk's own image: saves INTERNETDATA_KEY through the API key tab's endpoint (a
# wrong key first, which must be refused), then runs each command and the status endpoint as a search and checks
# what they answer. One throwaway Splunk per version, which accepts Splunk's General Terms and license for that
# instance alone.
#
#   INTERNETDATA_KEY=... scripts/e2e.sh [<splunk version>...]   (10.2.10 by default)

set -euo pipefail

cd "$(dirname "$0")/.."
: "${INTERNETDATA_KEY:?set INTERNETDATA_KEY to a key with the Lookups scope}"
package="$(ls internetdata-*.tar.gz 2>/dev/null | head -1)"
[ -n "$package" ] || { echo "no package: run scripts/build.sh first" >&2; exit 1; }
versions=("${@:-10.2.10}")

function main() {
    for version in "${versions[@]}"; do
        echo "==> Splunk ${version}"
        run_in "$version"
    done
    echo "e2e: ok"
}

function run_in() {
    local version="$1" name="internetdata-e2e-$$" password
    password="E2e-$(od -An -tx1 -N8 /dev/urandom | tr -d ' \n')"
    trap "docker rm -f ${name} > /dev/null 2>&1 || true" RETURN
    docker run -d --name "$name" --memory 6g --cpus 4 -e SPLUNK_START_ARGS=--accept-license \
        -e SPLUNK_GENERAL_TERMS=--accept-sgt-current-at-splunk-com -e SPLUNK_PASSWORD="$password" \
        -e SPLUNK_APPS_URL=/tmp/app.tar.gz -v "$PWD/${package}:/tmp/app.tar.gz:ro" \
        "splunk/splunk:${version}" > /dev/null
    for _ in $(seq 90); do
        state="$(docker inspect -f '{{.State.Health.Status}}' "$name" 2>/dev/null || echo gone)"
        [ "$state" = healthy ] && break
        [ "$state" = gone ] && { echo "Splunk ${version} exited" >&2; return 1; }
        sleep 5
    done
    [ "$state" = healthy ] || { echo "Splunk ${version} never became healthy" >&2; return 1; }

    local refused
    refused="$(printf 'not-a-key-0000' | settings "$name" "$password")"
    grep -q "refused this key" <<< "$refused" || { echo "a wrong key was not refused: ${refused}" >&2; return 1; }
    printf '%s' "$INTERNETDATA_KEY" | settings "$name" "$password" | grep -q '"account"' ||
        { echo "the key was not saved" >&2; return 1; }

    expect "$name" "$password" '| rest /services/internetdata/status splunk_server=local | table configured plan' \
        '.configured == "1" and (.plan | length > 0)'
    expect "$name" "$password" \
        '| makeresults count=2 | streamstats count | eval src_ip=if(count=1, "8.8.8.8", "1.1.1.1") | internetdata src_ip | table src_ip src_ip_country src_ip_asn' \
        '(.src_ip == "8.8.8.8" and .src_ip_asn == "15169") or (.src_ip == "1.1.1.1" and .src_ip_asn == "13335")'
    expect "$name" "$password" '| internetdatalookup AS15169 example.com 8.8.4.4 | table query type asn name domain' \
        '(.type == "asn" and .name != null) or (.type == "domain" and .domain == "example.com") or (.type == "ip" and .asn == "15169")'
}

function settings() {
    docker exec -i "$1" sh -c "curl -sk -u 'admin:$2' --data-urlencode api_key@- \
        https://127.0.0.1:8089/servicesNS/nobody/internetdata/internetdata_settings/account?output_mode=json"
}

# Every result of the search must pass the jq test, and there must be at least one.
function expect() {
    local name="$1" password="$2" search="$3" test="$4" out
    out="$(docker exec "$name" curl -sk -u "admin:${password}" --data-urlencode "search=${search}" \
        -d output_mode=json -d earliest_time=-1m https://127.0.0.1:8089/servicesNS/admin/internetdata/search/jobs/export)"
    local results
    results="$(jq -c 'select(.result) | .result' <<< "$out")"
    [ -n "$results" ] || { echo "no results for: ${search}"$'\n'"${out}" >&2; return 1; }
    jq -e -s "all(.[]; ${test})" <<< "$results" > /dev/null ||
        { echo "unexpected results for: ${search}"$'\n'"${results}" >&2; return 1; }
    echo "ok: ${search:0:80}"
}

main
