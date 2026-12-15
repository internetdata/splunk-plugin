"""An answer as Splunk fields.

A location's fields keep their own names (`country`, `city`); every other object's fields are prefixed with its
name (`asn_name`, `vpn_provider_name`), so no two collide. A true or false is the string "true" or "false", as
Splunk compares it (`where is_vpn="true"`). A list of plain values is a multivalue field; a list of objects, and an
object nested deeper, is its JSON.
"""

import json

# What an address answers by default: where it is, whose network it is on, and whether it hides someone.
CORE = (
    "ip", "country", "country_name", "region", "city", "latitude", "longitude", "timezone",
    "asn", "asn_name", "asn_domain", "asn_type", "company_name", "company_type", "hostname",
    "is_vpn", "vpn_provider_name", "is_proxy", "is_tor", "is_relay", "is_hosting", "hosting_provider_name",
    "is_bot", "is_anycast", "is_bogon",
)
PROXIES = ("is_resproxy", "is_dcproxy", "is_mobproxy", "is_ispproxy", "is_pubproxy")


def flatten(answer):
    """Every field of one answer, cap_reached aside, with `is_proxy` true when any kind of proxy is."""
    fields = {}
    for name, value in answer.items():
        if name == "cap_reached":
            continue
        if isinstance(value, dict):
            prefix = "" if name == "location" else name + "_"
            for inner, inner_value in value.items():
                # The AS object's own number is `asn`, never `asn_asn`.
                fields[name if inner == name else prefix + inner] = _value(inner_value)
        else:
            fields[name] = _value(value)
    if any(p in answer for p in PROXIES):
        fields["is_proxy"] = _value(any(answer.get(p) is True for p in PROXIES))
    return fields


def pick(fields, wanted, kind="ip"):
    """The fields asked for: `core`, `all`, or a comma-separated list of names. An AS's and a domain's core is
    all of their answer, which is short."""
    if wanted == "all" or (wanted in ("", "core") and kind != "ip"):
        return fields
    names = CORE if wanted in ("", "core") else [n.strip() for n in wanted.split(",") if n.strip()]
    return {name: fields.get(name) for name in names}


def _value(value):
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        if all(not isinstance(v, (dict, list)) for v in value):
            return [_value(v) for v in value]
        return json.dumps(value, separators=(",", ":"))
    if isinstance(value, dict):
        return json.dumps(value, separators=(",", ":"))
    return value
