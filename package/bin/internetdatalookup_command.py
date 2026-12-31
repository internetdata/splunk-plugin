"""| internetdatalookup <ip|AS|domain> [...] [fields=all|core|<names>]

One event per value, with every field of InternetData's answer: an address (8.8.8.8), an AS (AS15169 or 15169)
or a domain (example.com), told apart by their form. The answer's JSON is the event's text. The Look up
dashboard runs it; a search can too.
"""

import import_declare_test  # noqa: F401  (puts the add-on's lib on the path)

import ipaddress
import json
import re
import sys
import time

from splunklib.binding import HTTPError
from splunklib.searchcommands import Configuration, GeneratingCommand, Option, dispatch

from internetdata_command import CAPPED, ENDPOINT, _reason
from internetdata_fields import flatten, pick

AS_NUMBER = re.compile(r"^(?:AS)?\d+$", re.IGNORECASE)


@Configuration(type="reporting")
class InternetDataLookupCommand(GeneratingCommand):
    """Looks up each address, AS or domain given and answers it as one event."""

    fields = Option(doc="all (the default), core, or a comma-separated list of answer fields", default="all")

    def generate(self):
        values = [v.strip() for v in self.fieldnames if v.strip()]
        if not values:
            raise ValueError("Give an address, an AS or a domain, as in: | internetdatalookup 8.8.8.8")
        body = {"ips": [], "asns": [], "domains": []}
        kinds = {}
        for value in values:
            kind = _kind(value)
            kinds[value] = kind
            body[kind + "s"].append(value)
        try:
            response = self.service.post(ENDPOINT, body=json.dumps(body), headers=[("Content-Type", "application/json")])
            answer = json.loads(response.body.read())
        except HTTPError as err:
            raise RuntimeError(_reason(err)) from None
        if answer.get("capped"):
            self.write_warning(CAPPED)
        results = answer.get("results") or {}
        errors = answer.get("errors") or {}
        now = time.time()
        records = []
        for value in values:
            if value in results:
                record = {"_time": now, "query": value, "type": kinds[value],
                          "_raw": json.dumps(results[value], separators=(",", ":"))}
                found = flatten(results[value])
                # `type` says what was looked up, so an AS's own is `asn_type`, as in an address's answer.
                if "type" in found:
                    found[kinds[value] + "_type"] = found.pop("type")
                record.update(pick(found, self.fields, kinds[value]), type=kinds[value])
                records.append(record)
            elif value in errors:
                self.write_warning("{}: {}".format(value, errors[value].get("error")))
        # splunklib takes the columns from the first record alone, and an AS and a domain have fields of their own.
        columns = dict.fromkeys(field for record in records for field in record)
        for record in records:
            yield {field: record.get(field) for field in columns}


def _kind(value):
    try:
        ipaddress.ip_address(value)
        return "ip"
    except ValueError:
        pass
    return "asn" if AS_NUMBER.match(value) else "domain"


dispatch(InternetDataLookupCommand, sys.argv, sys.stdin, sys.stdout, __name__)
