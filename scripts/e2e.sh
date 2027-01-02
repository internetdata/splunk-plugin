#!/bin/bash
# Runs the built add-on inside Splunk's own image: saves INTERNETDATA_KEY through the API key tab's endpoint (a
# wrong key first, which must be refused), then runs each command and the status endpoint as a search and checks
# what they answer. One throwaway Splunk per version, which accepts Splunk's General Terms and license for that
# instance alone.
#
#   INTERNETDATA_KEY=... [INTERNETDATA_PAID_KEY=...] scripts/e2e.sh [<splunk version>...]   (10.2.10 by default)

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
    trap "docker rm -f ${name} > /dev/null 2>&1 || true" RETURN EXIT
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
    expect "$name" "$password" \
        '| makeresults | eval ip=split(",not-an-address,8.8.8.8,1.1.1.1", ",") | mvexpand ip | internetdata ip | stats count(ip_country) as answered' \
        '.answered == "2"'
    expect "$name" "$password" '| makeresults | eval ip="8.8.8.8" | internetdata ip fields="country,asn_name" | table ip_country ip_asn_name' \
        '.ip_country == "US" and (.ip_asn_name | length > 0)'

    # Indexed events, whose fields Splunk extracts only when a search names them. The first has no address.
    local event
    for event in 'user=ann action=none' 'user=bob src_ip=8.8.8.8' 'user=eve src_ip=1.1.1.1'; do
        docker exec "$name" curl -sk -u "admin:${password}" --data-binary "$event" \
            'https://127.0.0.1:8089/services/receivers/simple?index=main&sourcetype=internetdata_e2e' > /dev/null
        sleep 1
    done
    local indexed='search index=main sourcetype=internetdata_e2e'
    for _ in $(seq 20); do
        search "$name" "$password" "${indexed} | stats count" | grep -q '"count":"3"' && break
        sleep 1
    done
    expect "$name" "$password" "${indexed} | internetdata src_ip | stats count by src_ip_country | stats sum(count) as events" \
        '.events == "2"'
    expect "$name" "$password" "${indexed} | internetdata src_ip | stats count(src_ip_asn) as answered values(user) as users" \
        '.answered == "2" and (.users | length == 3)'

    # A second key, of a plan that answers more, must not be given what the first one's lookups left in the cache.
    if [ -n "${INTERNETDATA_PAID_KEY:-}" ]; then
        expect "$name" "$password" '| makeresults | eval ip="8.8.8.8" | internetdata ip | fillnull value=none ip_is_hosting | table ip_is_hosting' \
            '.ip_is_hosting == "none"'
        printf '%s' "$INTERNETDATA_PAID_KEY" | settings "$name" "$password" | grep -q '"account"' ||
            { echo "the second key was not saved" >&2; return 1; }
        expect "$name" "$password" '| makeresults | eval ip="8.8.8.8" | internetdata ip | table ip_is_hosting' '.ip_is_hosting == "true"'
    fi
    shares_lookups "$name" "$password"
    expect "$name" "$password" '| internetdatalookup AS15169 example.com 8.8.4.4 | table query type asn asn_type name domain has_mx country' \
        '(.type == "asn" and .name != null) or (.type == "domain" and .has_mx == "true") or (.type == "ip" and .country == "US")'
    expect "$name" "$password" '| internetdatalookup AS15169 fields="name,type" | table type name' '.type == "asn" and .name != null'
    answers_after_restart "$name" "$password"
}

# splunkd answers searches some seconds before its KV store, the add-on's cache, is up. Each search made meanwhile
# is for an address not looked up before, and has to be answered.
function answers_after_restart() {
    local name="$1" password="$2" store='' n=0
    docker exec -u splunk "$name" /opt/splunk/bin/splunk restart splunkd > /dev/null 2>&1 &
    # Until the old one is gone, it says its KV store is ready and drops the search.
    for _ in $(seq 60); do
        docker exec "$name" curl -sk -m 5 -o /dev/null https://127.0.0.1:8089/ || break
        sleep 0.5
    done
    for _ in $(seq 240); do
        store="$(docker exec "$name" curl -sk -m 5 -u "admin:${password}" \
            'https://127.0.0.1:8089/services/kvstore/status?output_mode=json' |
            jq -r '.entry[0].content.current.status' 2>/dev/null || true)"
        if [ -n "$store" ] && [ "$store" != null ]; then
            n=$((n + 1))
            expect "$name" "$password" "| makeresults | eval ip=\"9.9.8.${n}\" | internetdata ip | table ip_country" \
                '.ip_country != null' || { echo "asked while the KV store was ${store}" >&2; return 1; }
            [ "$store" = ready ] && break
        fi
        sleep 0.5
    done
    wait
    [ "$store" = ready ] || { echo "the KV store never came back" >&2; return 1; }
}

# Four searches at once for the same twelve addresses look each up once between them, and leave no claim behind.
function shares_lookups() {
    local name="$1" password="$2" log=/opt/splunk/var/log/splunk/internetdata_internetdata_lookup.log before out n
    local wanted='| makeresults count=12 | streamstats count | eval ip="9.9.9.".count | internetdata ip | stats count(ip_country) as answered'
    before="$(docker exec -u splunk "$name" sh -c "cat ${log}* | grep -c 'looked up'")"
    out="$(for n in 1 2 3 4; do search "$name" "$password" "$wanted" & done; wait)"
    [ "$(grep -c '"answered":"12"' <<< "$out")" = 4 ] || { echo "four searches at once weren't all answered: ${out}" >&2; return 1; }
    docker exec -u splunk "$name" sh -c "cat ${log}*" | grep 'looked up' | tail -n "+$((before + 1))" |
        sed -E 's/.*items=([0-9]+).*/\1/' | awk '{ spent += $1 } END { if (spent != 12) { print "12 addresses cost " spent " lookups"; exit 1 } }' >&2
    [ "$(docker exec -u splunk "$name" ls /opt/splunk/var/run/internetdata)" = turn.lock ] ||
        { echo "claims were left behind, or never made" >&2; return 1; }
    echo "ok: four searches at once share their lookups"
}

function settings() {
    docker exec -i "$1" sh -c "curl -sk -u 'admin:$2' --data-urlencode api_key@- \
        https://127.0.0.1:8089/servicesNS/nobody/internetdata/internetdata_settings/account?output_mode=json"
}

function search() {
    docker exec "$1" curl -sk -u "admin:$2" --data-urlencode "search=$3" -d output_mode=json -d earliest_time=-5m \
        https://127.0.0.1:8089/servicesNS/admin/internetdata/search/jobs/export
}

# Every result of the search must pass the jq test, and there must be at least one.
function expect() {
    local name="$1" password="$2" search="$3" test="$4" out
    out="$(search "$name" "$password" "$search")"
    local results
    results="$(jq -c 'select(.result) | .result' <<< "$out")"
    [ -n "$results" ] || { echo "no results for: ${search}"$'\n'"${out}" >&2; return 1; }
    jq -e -s "all(.[]; ${test})" <<< "$results" > /dev/null ||
        { echo "unexpected results for: ${search}"$'\n'"${results}" >&2; return 1; }
    echo "ok: ${search:0:80}"
}

main
