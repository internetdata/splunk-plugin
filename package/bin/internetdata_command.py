"""| internetdata <field> [<field> ...] [fields=core|all|"<names>"] [prefix=<text>]

Looks up the address in each named field of every event and adds the answer's fields beside it, as
`<field>_country`, `<field>_is_vpn` and so on (`prefix` sets another). One request per chunk of events, each
address once, through the add-on's own endpoint, which holds the key and the cache. When the API can't answer,
the events pass through as they were and the search says why.
"""

import import_declare_test  # noqa: F401  (puts the add-on's lib on the path)

import json
import sys

from splunklib.binding import HTTPError
from splunklib.searchcommands import Configuration, Option, StreamingCommand, dispatch

from internetdata_fields import flatten, pick

ENDPOINT = "/services/internetdata/lookup"
CAPPED = ("Your organization's quota is used up, so these answers have the basics alone. Lookups answer in full "
          "again once the quota resets, or on a paid plan once the overage cap is raised in Billing.")


@Configuration(local=True)
class InternetDataCommand(StreamingCommand):
    """Looks up the addresses in the named fields and adds what InternetData answers about each."""

    fields = Option(doc="core (the default), all, or a comma-separated list of answer fields", default="core")
    prefix = Option(doc="what each added field starts with, the looked-up field's name and _ by default",
                    default=None)

    def prepare(self):
        # Splunk extracts only the fields a search names, so without this `| internetdata src_ip | stats count by
        # src_ip_country` gets events that have no src_ip.
        self.configuration.required_fields = list(self.fieldnames)

    def stream(self, records):
        if not self.fieldnames:
            raise ValueError("Name the field that holds the address, as in: | internetdata src_ip")
        records = list(records)
        addresses = []
        for record in records:
            for name in self.fieldnames:
                value = _first(record.get(name))
                if value:
                    addresses.append(value)
        answers = self._answers(addresses) if addresses else {}
        added = {}
        for record in records:
            for name in self.fieldnames:
                answer = answers.get(_first(record.get(name)))
                prefix = (name + "_") if self.prefix is None else self.prefix
                if answer is not None:
                    for field, value in pick(flatten(answer), self.fields).items():
                        record[prefix + field] = value
                        added[prefix + field] = None
        # splunklib takes a chunk's columns from its first record alone, so every record has to hold all of them.
        for record in records:
            for field in added:
                record.setdefault(field, None)
            yield record

    def _answers(self, addresses):
        try:
            response = self.service.post(ENDPOINT, body=json.dumps({"ips": addresses}),
                                         headers=[("Content-Type", "application/json")])
            body = json.loads(response.body.read())
        except HTTPError as err:
            self._warn_once("error", _reason(err))
            return {}
        if body.get("capped"):
            self._warn_once("capped", CAPPED)
        failed = body.get("errors") or {}
        if failed:
            first = next(iter(failed.items()))
            self._warn_once("errors", "InternetData couldn't look up {} of these addresses, such as {}: {}".format(
                len(failed), first[0], first[1].get("error")))
        return body.get("results") or {}

    def _warn_once(self, kind, text):
        said = self.__dict__.setdefault("_said", set())
        if kind not in said:
            said.add(kind)
            self.write_warning(text)


def _first(value):
    if isinstance(value, list):
        value = next((v for v in value if v), None)
    return value.strip() if isinstance(value, str) else value


def _reason(err):
    try:
        return json.loads(err.body).get("error") or str(err)
    except (ValueError, TypeError, AttributeError):
        return "InternetData's lookups failed: {}".format(err)


dispatch(InternetDataCommand, sys.argv, sys.stdin, sys.stdout, __name__)
