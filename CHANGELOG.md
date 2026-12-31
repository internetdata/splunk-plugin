# Changelog

What each release changed for you, newest first. Each line is a commit's summary, linked to its full description and diff.

## 1.0.5 - 2026-12-31

### Fixes

- `internetdata` answers where no other part of the search names the address field, as in `index=auth | internetdata src_ip | stats count by src_ip_country` ([`f7b49ec`](https://github.com/internetdata/splunk-plugin/commit/f7b49ecf03f7e7946ae0da74b43e936d78b4b99b))
- One event without a usable address no longer takes the answers off the others searched with it ([`f7b49ec`](https://github.com/internetdata/splunk-plugin/commit/f7b49ecf03f7e7946ae0da74b43e936d78b4b99b))
- A new API key's searches no longer get what the old key's lookups left in the cache ([`f7b49ec`](https://github.com/internetdata/splunk-plugin/commit/f7b49ecf03f7e7946ae0da74b43e936d78b4b99b))
- `internetdatalookup` keeps every field when an address, an AS and a domain are looked up together, and an AS's own type is `asn_type`, so `type` always says what was looked up ([`f7b49ec`](https://github.com/internetdata/splunk-plugin/commit/f7b49ecf03f7e7946ae0da74b43e936d78b4b99b))
- Write a list in `fields=` in quotes, as in `fields="country,asn_name"`: Splunk ends an unquoted one at its first comma ([`f7b49ec`](https://github.com/internetdata/splunk-plugin/commit/f7b49ecf03f7e7946ae0da74b43e936d78b4b99b))

## 1.0.4 - 2026-12-20

### Fixes

- Quote the value in the Look up dashboard's search ([`acf5db2`](https://github.com/internetdata/splunk-plugin/commit/acf5db268afe0e0adde7ba45e5e2ce818c255bf5))

## 1.0.3 - 2026-12-16

### Fixes

- Center the Look up map on the address, and fit long names in the tiles ([`71a1232`](https://github.com/internetdata/splunk-plugin/commit/71a12323b048a64659a05946331a93e2f00f3f04))

## 1.0.2 - 2026-12-16

### Fixes

- Name the release notes and privacy policy by URL, so Splunkbase takes the package ([`ffdcec6`](https://github.com/internetdata/splunk-plugin/commit/ffdcec6ebd1eac17a9c35cb63a24c277e6d68b15))

## 1.0.1 - 2026-12-16

### Fixes

- Retry server errors and throttles, and stop at a spent quota ([`8e89fe9`](https://github.com/internetdata/splunk-plugin/commit/8e89fe9dd6e1e412e481e125e92f5868dc5061c1))
- Share one lookup among concurrent searches, and read only what they ask ([`a16d211`](https://github.com/internetdata/splunk-plugin/commit/a16d211b7391af4d8950a8d9a2331c5770dd55e0))
- Leave Python's bytecode out of the package ([`5884d0b`](https://github.com/internetdata/splunk-plugin/commit/5884d0b9568e73b3f8dcb808e70555e1e72f76fc))

## 1.0.0 - 2026-12-15

### Features

- Look up IP addresses, ASNs and domains from any Splunk search ([`c4dfc13`](https://github.com/internetdata/splunk-plugin/commit/c4dfc13a26668adc5a68dd3541b6a212e74eeb36))
