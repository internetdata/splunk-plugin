"""The add-on's REST endpoints, which hold the API key so no search has to.

POST /services/internetdata/lookup takes {"ips": [...], "asns": [...], "domains": [...]} and answers
{"results": {...}, "errors": {...}, "capped": bool}, each item keyed by the string sent. GET
/services/internetdata/status answers what the key is and what its plan has used. Both run as splunkd itself
(passSystemAuth), so a user needs only the app's internetdata_lookup capability, never the right to read stored
passwords. Answers are kept in the internetdata_cache KV store collection for the hours the Lookups tab sets.
"""

import os
import sys

# Splunk loads a persistent handler by file, with no bin/ on the path for its imports.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import import_declare_test  # noqa: E402,F401  (puts the add-on's lib on the path)

import contextlib  # noqa: E402
import json  # noqa: E402
import time  # noqa: E402
import urllib.parse  # noqa: E402

from solnlib import log
from splunk.persistconn.application import PersistentServerConnectionApplication
from splunklib import client
from splunklib.binding import HTTPError

from internetdata_api import Api, ApiError, cache_key
from internetdata_conf import APP, NotConfigured, settings as _settings
from internetdata_lock import Claims, run_dir

COLLECTION = "internetdata_cache"
PURGE_EVERY = 3600
# How long a search waits for addresses another is fetching before it fetches them itself, from when its own are in.
CLAIM_WAIT = 120

log.Logs.set_context(namespace=APP)
logger = log.Logs().get_logger("internetdata_lookup")


class LookupHandler(PersistentServerConnectionApplication):
    def __init__(self, command_line, command_arg):
        super().__init__()
        self._purged = 0
        self._claims = Claims(run_dir(APP))

    def handle(self, in_string):
        request = json.loads(in_string)
        token = request["system_authtoken"]
        server = request["server"]["rest_uri"]
        status = request["rest_path"].rstrip("/").endswith("/status")
        try:
            settings = _settings(token, server)
            logger.setLevel(settings["loglevel"])
            if status:
                return _reply(200, _entry(self._status(settings)))
            body = json.loads(request.get("payload") or "{}")
            return _reply(200, self._lookup(settings, token, server, body))
        except NotConfigured as err:
            # The status of a key not yet saved is an answer, not a failure: the Configuration page shows it.
            if status:
                return _reply(200, _entry({"configured": False, "error": str(err)}))
            return _reply(409, {"error": str(err)})
        except ApiError as err:
            logger.error("refused: status=%s message=%s", err.status, err.message)
            if status:
                return _reply(200, _entry({"configured": True, "error": err.message}))
            return _reply(502 if err.status in (0, 429) else 400, {"error": err.message, "status": err.status})

    def _status(self, settings):
        entitlement = _api(settings).entitlement()
        plan = entitlement.get("plan") or {}
        usage = entitlement.get("usage") or {}
        return {
            "configured": True,
            "plan": plan.get("name"),
            "used": usage.get("requests"),
            "quota": usage.get("quota"),
            "window_end": usage.get("window_end"),
        }

    def _lookup(self, settings, token, server, body):
        wanted = {
            "ip": _unique(body.get("ips")),
            "asn": _unique(body.get("asns")),
            "domain": _unique(body.get("domains")),
        }
        ttl = settings["cache_hours"] * 3600
        data = None
        cached = {}
        if ttl > 0:
            # With the store down nothing can be shared through it, so `data` stays None and the search fetches alone.
            with _store_may_be_down("read"):
                store = _collection(token, server)
                cached = self._cached(settings, store, wanted, ttl)
                data = store
        results = {}
        errors = {}
        capped = False
        missing = _missing(wanted, cached)
        if data is None:
            capped = bool(missing) and self._fetch(settings, data, missing, results, errors)
        else:
            patient = True
            while missing:
                missing, more, patient = self._share(settings, data, missing, ttl, patient, cached, results, errors)
                capped = capped or more
        logger.info("looked up items=%d cached=%d errors=%d capped=%s", len(results), len(cached), len(errors),
                    capped)
        results.update((value, answer) for (kind, value), answer in cached.items())
        if data is not None:
            self._purge(data, ttl)
        return {"results": results, "errors": errors, "capped": capped}

    def _share(self, settings, data, missing, ttl, patient, cached, results, errors):
        """Fetches what no other search on this host is fetching, then waits for the rest and reads it from the cache.
        Answers what is still missing, whether the quota is spent, and whether the other searches were done in time:
        when they weren't, the next round isn't `patient` and takes everything itself."""
        keys = {cache_key(settings["api_key"], kind, value): (kind, value)
                for kind, values in missing.items() for value in values}
        capped = False
        with self._claims.take(keys) as (mine, theirs):
            if not patient:
                mine, theirs = set(keys), set()
            ours = _by_kind(keys[key] for key in keys if key in mine)
            # Another search may have stored some between our first look and the claim.
            with _store_may_be_down("read"):
                cached.update(self._cached(settings, data, ours, ttl))
            ours = _missing(ours, cached)
            if ours:
                capped = self._fetch(settings, data, ours, results, errors)
        if not theirs:
            return {}, capped, True
        done = self._claims.wait(theirs, time.monotonic() + CLAIM_WAIT)
        left = _by_kind(keys[key] for key in keys if key in theirs)
        with _store_may_be_down("read"):
            cached.update(self._cached(settings, data, left, ttl))
        return _missing(left, cached), capped, done

    def _fetch(self, settings, data, missing, results, errors):
        """Looks up what the cache lacks and stores each answer; True when an answer reported a spent quota."""
        fetched, failed = _api(settings).lookup(missing.get("ip", ()), missing.get("asn", ()),
                                                missing.get("domain", ()))
        fresh = []
        capped = False
        for kind, values in missing.items():
            for value in values:
                if value in fetched:
                    answer = fetched[value]
                    results[value] = answer
                    if answer.get("cap_reached"):
                        capped = True
                    else:
                        fresh.append({"_key": cache_key(settings["api_key"], kind, value),
                                      "answer": json.dumps(answer), "fetched": time.time()})
                elif value in failed:
                    errors[value] = {"status": failed[value].status, "error": failed[value].message}
        if data is not None and fresh:
            with _store_may_be_down("saved to"):
                data.batch_save(*fresh)
        return capped

    def _cached(self, settings, data, wanted, ttl):
        items = {cache_key(settings["api_key"], kind, value): (kind, value)
                 for kind, values in wanted.items() for value in values}
        keys = list(items)
        if not keys:
            return {}
        found = {}
        oldest = time.time() - ttl
        for start in range(0, len(keys), 500):
            queries = [{"query": {"_key": k}} for k in keys[start:start + 500]]
            for rows in data.batch_find(*queries):
                for row in rows:
                    if row.get("fetched", 0) >= oldest:
                        found[items[row["_key"]]] = json.loads(row["answer"])
        return found

    def _purge(self, data, ttl):
        now = time.time()
        if now - self._purged < PURGE_EVERY:
            return
        self._purged = now
        with _store_may_be_down("purged"):
            data.delete(query=json.dumps({"fetched": {"$lt": now - ttl}}))


def _api(settings):
    return Api(settings["api_key"], settings["version"], settings["timeout"], settings["proxy"])


@contextlib.contextmanager
def _store_may_be_down(action):
    """Goes on without the cache while the KV store is down: it answers 503 for about half a minute after splunkd's
    endpoints are up, and a search then would otherwise lose its answers."""
    try:
        yield
    except HTTPError as err:
        if err.status != 503:
            raise
        logger.warning("the cache wasn't %s, the KV store is down: %s", action, err)


def _collection(token, server):
    url = urllib.parse.urlparse(server)
    service = client.connect(token=token, scheme=url.scheme, host=url.hostname, port=url.port,
                             owner="nobody", app=APP)
    return service.kvstore[COLLECTION].data


def _missing(wanted, cached):
    """What `wanted` asks for that `cached` lacks, by kind, with no empty kind."""
    left = {kind: [v for v in values if (kind, v) not in cached] for kind, values in wanted.items()}
    return {kind: values for kind, values in left.items() if values}


def _by_kind(items):
    wanted = {}
    for kind, value in items:
        wanted.setdefault(kind, []).append(value)
    return wanted


def _unique(values):
    """The values asked for, trimmed, each once, in the order first asked."""
    return list(dict.fromkeys(v for v in (str(x).strip() for x in values or []) if v))


def _entry(content):
    """A status as splunkd answers its own endpoints, the one shape `| rest` reads."""
    return {"entry": [{"name": "status", "content": content}]}


def _reply(status, payload):
    return {"status": status, "payload": json.dumps(payload), "headers": {"Content-Type": "application/json"}}
