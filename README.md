# [<img src="https://s3.internetdata.io/internetdata-public/brand/mark.svg" alt="InternetData" height="28"/>](https://internetdata.io/?utm_source=readme&utm_medium=referral&utm_campaign=splunk-plugin) InternetData for Splunk

[![release](https://img.shields.io/github/v/release/internetdata/splunk-plugin)](CHANGELOG.md)
[![license](https://img.shields.io/github/license/internetdata/splunk-plugin)](LICENSE)

The official [InternetData](https://internetdata.io/?utm_source=readme&utm_medium=referral&utm_campaign=splunk-plugin) add-on for Splunk. It looks up the IP addresses, ASNs and domains in your events: where an address is, whose network and company it belongs to, and whether it's a VPN, proxy, Tor node, relay or hosting address.

## Getting Started

1. Install the add-on from [Splunkbase](https://splunkbase.splunk.com/app/10915): in Splunk, open Apps > Find More Apps, search for InternetData and click Install. Or download `internetdata-<version>.tar.gz` from the [latest release](https://github.com/internetdata/splunk-plugin/releases/latest) and install it with Apps > Manage Apps > Install app from file. No restart is needed.
2. Create an API key in the [InternetData console](https://app.internetdata.io/api/keys?utm_source=readme&utm_medium=referral&utm_campaign=splunk-plugin), with the Lookups scope.
3. Open Apps > InternetData > Configuration and save the key. It's checked as you save, and the Status line shows what it has used.

Then add the answer to any search by naming the field that holds the address:

```
index=web | internetdata clientip | table clientip clientip_country clientip_asn_name clientip_is_vpn
```

## Commands

`| internetdata <field> [<field> ...] [fields=core|all|"<names>"] [prefix=<text>]` looks up the address in each named field and adds the answer beside it, as `<field>_country`, `<field>_asn_name`, `<field>_is_vpn` and so on. `fields=core`, the default, adds location, network, company and the anonymity flags; `fields=all` adds every field of the answer; or name the ones you want, comma-separated and in quotes, since Splunk ends an unquoted list at its first comma. `prefix=` changes what the added fields start with.

`| internetdatalookup <value> [...]` answers each address, AS (`AS15169` or `15169`) or domain given as one event with every field, the answer's JSON as its text.

```
index=firewall | internetdata src_ip dest_ip fields="country,asn_name" | stats count by src_ip_country
| internetdata src_ip | where `internetdata_anonymous(src_ip_)`
| internetdatalookup 8.8.8.8 AS15169 example.com
```

A true or false is the string `"true"` or `"false"`, so compare it quoted: `where src_ip_is_vpn="true"`. The `internetdata_anonymous(prefix)` macro is true for a VPN, a proxy, Tor or a relay.

## In Splunk Web

- **Look up**, a dashboard for one address, AS or domain: where it is on a map, its network and company, and its anonymity signals.
- **Overview**: the key's plan by its own name, the share of its quota used and when it resets, and how many lookups the add-on made or answered from its cache.
- **Workflow actions**: in any event, open the menu of a field such as `src_ip`, `dest`, `clientip` or `ip` and pick *Look up in InternetData*.

## How it works

Each search sends its addresses, once each, to the add-on's own REST endpoint, which holds the key and asks InternetData, up to 1,000 at a time where the key allows it. Answers are kept in the KV store for 24 hours by default (Configuration > Lookups), so a repeat costs nothing. An answer is kept for the key it was looked up with, so a new key starts afresh. When InternetData can't answer, events pass through unchanged and the search shows why.

Searches never read the key, so users don't need the `list_storage_passwords` capability. Who may look up is the app's `internetdata_lookup` capability, which the user, power and admin roles have; remove it from a role to stop it. A proxy, if Splunk needs one, goes under Configuration > Proxy.

Runs on Splunk Enterprise 9.4 and 10.x and Splunk Cloud, on Python 3.9 and 3.13.

## Development

`scripts/build.sh` builds the add-on with Splunk's UCC framework into `internetdata-<version>.tar.gz`. `python -m unittest discover -s tests` runs the unit tests, and `INTERNETDATA_KEY=... scripts/e2e.sh [<splunk version>...]` installs the package in Splunk's own image and runs real searches. All of it runs in Docker.

## Other Integrations

There are official InternetData client libraries available for many languages including PHP, Python, Go, Java, and Ruby. See our GitHub at https://github.com/internetdata for more.

## About InternetData

Geolocation, anonymity, ownership, network, service and domain data for any IP address, AS or domain, by API or as databases you download.

[<picture><source media="(prefers-color-scheme: dark)" srcset="https://s3.internetdata.io/internetdata-public/brand/logo-dark.svg"><img src="https://s3.internetdata.io/internetdata-public/brand/logo.svg" alt="InternetData" height="40"/></picture>](https://internetdata.io/?utm_source=readme&utm_medium=referral&utm_campaign=splunk-plugin)

## License

This project is licensed under the [MIT License](LICENSE).
