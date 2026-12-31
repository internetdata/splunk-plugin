"""InternetData's API for the add-on: addresses, ASNs and domains, many at a time, and the key's entitlement.

The standard library alone, since Splunk 9 runs its apps on Python 3.9: a batch of up to 1,000 items a call, or,
on a key whose plan has no batch, single lookups a few at a time. Every request names the add-on first in its
User-Agent, so the API's usage counts its lookups. A server error or a failed connection is sent again
twice, and a 429 with Retry-After (a burst, over within a minute) is waited out within a
bound; a 429 without it is a spent quota, never sent again.
"""

import email.utils
import hashlib
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

API = "https://api.internetdata.io"
BATCH_MAX = 1000
WORKERS = 8
RETRIES = 2
BACKOFF = 0.5
THROTTLE_BUDGET = 60.0


class ApiError(Exception):
    """A refusal or a failure, in the API's own words where it gave some."""

    def __init__(self, status, message, retry_after=None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.retry_after = retry_after


class Api:
    def __init__(self, key, version, timeout=10.0, proxy=None, base=API, throttle_budget=THROTTLE_BUDGET):
        self._key = key
        self._agent = "internetdata-splunk/" + version
        self._timeout = timeout
        self._base = base.rstrip("/")
        # An empty mapping turns off the environment's proxies too, so only the one configured is used.
        proxies = {"http": proxy, "https": proxy} if proxy else {}
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler(proxies))
        self._batch = True
        self._deadline = time.monotonic() + throttle_budget

    def entitlement(self):
        """What the key is, the plan behind it and its usage, without spending a lookup."""
        return self._call("GET", "/api/v1/entitlement")

    def lookup(self, ips=(), asns=(), domains=()):
        """Each item's answer and error, keyed by the string asked for. A wrong key raises; any other failure
        of a whole call stops the lookup, and each item not yet answered carries it as its error."""
        items = [("ip", i) for i in ips] + [("asn", a) for a in asns] + [("domain", d) for d in domains]
        results = {}
        errors = {}
        try:
            for start in range(0, len(items), BATCH_MAX):
                chunk = items[start:start + BATCH_MAX]
                if self._batch and len(chunk) > 1:
                    try:
                        self._batch_lookup(chunk, results, errors)
                        continue
                    except ApiError as err:
                        # A key whose plan has no batch answers 402: every item is then looked up on its own.
                        if err.status != 402:
                            raise
                        self._batch = False
                self._single_lookups(chunk, results, errors)
        except ApiError as err:
            if err.status in (401, 403):
                raise
            for _, value in items:
                if value not in results and value not in errors:
                    errors[value] = err
        return results, errors

    def _batch_lookup(self, chunk, results, errors):
        body = {"ips": [], "asns": [], "domains": []}
        for kind, value in chunk:
            body[kind + "s"].append(value)
        answer = self._call("POST", "/batch", {k: v for k, v in body.items() if v})
        results.update(answer.get("results") or {})
        for item, error in (answer.get("errors") or {}).items():
            errors[item] = ApiError(error.get("status", 0), error.get("error") or "The lookup failed.")

    def _single_lookups(self, chunk, results, errors):
        stopped = []
        stopping = threading.Event()

        def one(pair):
            kind, value = pair
            if stopping.is_set():
                return value, None, None
            path = {"ip": "/", "asn": "/asn/", "domain": "/domain/"}[kind] + urllib.parse.quote(value, safe="")
            try:
                return value, self._call("GET", path), None
            except ApiError as err:
                # Only a 4xx other than a wrong key or a 429 belongs to the item; the rest end the lookup.
                if err.status in (0, 401, 403, 429) or err.status >= 500:
                    stopped.append(err)
                    stopping.set()
                    return value, None, None
                return value, None, err

        with ThreadPoolExecutor(max_workers=min(WORKERS, len(chunk))) as pool:
            for value, answer, error in pool.map(one, chunk):
                if answer is not None:
                    results[value] = answer
                elif error is not None:
                    errors[value] = error
        if stopped:
            raise stopped[0]

    def _call(self, method, path, body=None):
        failures = 0
        while True:
            try:
                return self._send(method, path, body)
            except ApiError as err:
                if err.status == 429 and err.retry_after is not None:
                    wait = max(err.retry_after, 0.25)
                    if time.monotonic() + wait > self._deadline:
                        raise
                elif (err.status == 0 or err.status >= 500) and failures < RETRIES:
                    wait = BACKOFF * 2 ** failures
                    failures += 1
                else:
                    raise
                time.sleep(wait)

    def _send(self, method, path, body):
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self._base + path, data=data, method=method)
        request.add_header("Authorization", "Bearer " + self._key)
        request.add_header("User-Agent", self._agent)
        request.add_header("Accept", "application/json")
        if data is not None:
            request.add_header("Content-Type", "application/json")
        try:
            with self._opener.open(request, timeout=self._timeout) as response:
                return json.loads(response.read().decode())
        except urllib.error.HTTPError as err:
            raise ApiError(err.code, _message(err), _retry_after(err)) from None
        except (urllib.error.URLError, OSError, ValueError) as err:
            reason = getattr(err, "reason", err)
            raise ApiError(0, "InternetData's API couldn't be reached: {}".format(reason)) from None


def cache_key(api_key, kind, value):
    """Where one answer is cached. A plan decides what an answer holds, so another key never reads it: this names
    the API key by a part of its hash."""
    return ":".join((hashlib.sha256(api_key.encode()).hexdigest()[:16], kind, value))


def _message(err):
    try:
        text = json.loads(err.read().decode()).get("error")
    except (ValueError, AttributeError, OSError):
        text = None
    return text or "InternetData's API answered HTTP {}.".format(err.code)


def _retry_after(err):
    """A Retry-After's wait in seconds, from a number or a date; None when the response carried none."""
    value = err.headers.get("Retry-After") if err.headers else None
    if value is None:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        return max(0.0, email.utils.parsedate_to_datetime(value).timestamp() - time.time())
    except (TypeError, ValueError):
        return 1.0
