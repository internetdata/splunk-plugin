"""InternetData's API for the add-on: addresses, ASNs and domains, many at a time, and the key's entitlement.

The standard library alone, since Splunk 9 runs its apps on Python 3.9: a batch of up to 1,000 items a call, or,
on a key whose plan has no batch, single lookups a few at a time. Every request names the add-on first in its
User-Agent, so the API's usage counts its lookups. A server error or a failed connection is sent again
twice, but for a batch that may have been answered already, which would be charged again. A 429 with Retry-After
(a burst, over within a minute) is waited out within a bound that starts again at each answer or failure; a 429
without it is a spent quota, never sent again.
"""

import email.utils
import hashlib
import http.client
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
# A batch of 1,000 takes the API longer than one address does. Connecting takes no longer.
BATCH_TIMEOUT = 60.0
# How many batches in a row may fail on the API's side before the rest aren't tried.
FAILED_BATCHES = 3
# What an `Api` is given to check a key on the Configuration page: Splunk's web interface waits 30 seconds for the
# answer, and after that never shows why it failed. So it's asked once, with `timeout` to connect and again to answer.
CHECK = {"timeout": 10.0, "retries": 0, "throttle_budget": 0.0}


class ApiError(Exception):
    """A refusal or a failure, in the API's own words where it gave some."""

    def __init__(self, status, message, retry_after=None, sent=True):
        super().__init__(message)
        self.status = status
        self.message = message
        self.retry_after = retry_after
        # False where the request never reached the API whole, so it can't have been charged.
        self.sent = sent


class Api:
    def __init__(self, key, version, timeout=10.0, proxy=None, base=API, throttle_budget=THROTTLE_BUDGET,
                 retries=RETRIES):
        self._key = key
        self._agent = "internetdata-splunk/" + version
        self._timeout = timeout
        self._base = base.rstrip("/")
        # An empty mapping turns off the environment's proxies too, so only the one configured is used.
        proxies = {"http": proxy, "https": proxy} if proxy else {}
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler(proxies), *_connecting_within(timeout))
        self._batch = True
        self._retries = retries
        self._budget = throttle_budget
        self._deadline = time.monotonic() + throttle_budget

    def entitlement(self):
        """What the key is, the plan behind it and its usage, without spending a lookup."""
        return self._call("GET", "/api/v1/entitlement")

    def lookup(self, ips=(), asns=(), domains=(), keep=None):
        """Each item's answer and error, keyed by the string asked for. A wrong key raises. A spent quota, an API that
        can't be reached and several failures in a row stop the lookup, and each item not yet answered carries the
        last one as its error. `keep` is called with the (kind, value, answer) of each chunk as it is done: a long
        lookup takes minutes, and what it has paid for by then must outlive it."""
        items = [("ip", i) for i in ips] + [("asn", a) for a in asns] + [("domain", d) for d in domains]
        results = {}
        errors = {}
        failed = 0
        try:
            for start in range(0, len(items), BATCH_MAX):
                chunk = items[start:start + BATCH_MAX]
                try:
                    failed = self._chunk_lookup(chunk, results, errors, failed)
                finally:
                    if keep:
                        keep([(kind, value, results[value]) for kind, value in chunk if value in results])
        except ApiError as err:
            if err.status in (401, 403):
                raise
            for _, value in items:
                if value not in results and value not in errors:
                    errors[value] = err
        return results, errors

    def _chunk_lookup(self, chunk, results, errors, failed):
        """Looks one chunk up after `failed` batches in a row that failed, and answers how many that is now."""
        if self._batch and len(chunk) > 1:
            try:
                self._batch_lookup(chunk, results, errors)
                return 0
            except ApiError as err:
                if _its_own(err):
                    if failed + 1 >= FAILED_BATCHES:
                        raise
                    errors.update((value, err) for _, value in chunk)
                    return failed + 1
                # A key whose plan has no batch answers 402: every item is then looked up on its own.
                if err.status != 402:
                    raise
                self._batch = False
        self._single_lookups(chunk, results, errors)
        return failed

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
        counting = threading.Lock()
        in_a_row = 0
        workers = min(WORKERS, len(chunk))

        def one(pair):
            nonlocal in_a_row
            kind, value = pair
            if stopping.is_set():
                return value, None, None
            path = {"ip": "/", "asn": "/asn/", "domain": "/domain/"}[kind] + urllib.parse.quote(value, safe="")
            try:
                answer = self._call("GET", path)
                with counting:
                    in_a_row = 0
                return value, answer, None
            except ApiError as err:
                # A wrong key, a 429 or an API out of reach ends the lookup. A failure of the API's is the item's own
                # until more come in a row than there are workers, since those fail side by side. Any other 4xx always is.
                if err.status in (401, 403, 429) or not err.sent:
                    stopped.append(err)
                    stopping.set()
                    return value, None, None
                with counting:
                    in_a_row = in_a_row + 1 if _its_own(err) else 0
                    if in_a_row > workers:
                        stopped.append(err)
                        stopping.set()
                return value, None, err

        with ThreadPoolExecutor(max_workers=workers) as pool:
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
                answer = self._send(method, path, body)
                self._deadline = time.monotonic() + self._budget
                return answer
            except ApiError as err:
                if err.status != 429:
                    self._deadline = time.monotonic() + self._budget
                if err.status == 429 and err.retry_after is not None:
                    wait = max(err.retry_after, 0.25)
                    if time.monotonic() + wait > self._deadline:
                        raise
                elif (err.status == 0 or err.status >= 500) and failures < self._retries and not _charged(method, err):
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
            timeout = self._timeout if method == "GET" else max(self._timeout, BATCH_TIMEOUT)
            with self._opener.open(request, timeout=timeout) as response:
                return json.loads(response.read().decode())
        except urllib.error.HTTPError as err:
            raise ApiError(err.code, _message(err), _retry_after(err)) from None
        except urllib.error.URLError as err:
            # urllib wraps what fails up to the request's last byte, and nothing after it.
            raise ApiError(0, "InternetData's API couldn't be reached: {}".format(err.reason), sent=False) from None
        except (http.client.HTTPException, OSError, ValueError) as err:
            raise ApiError(0, "InternetData's API didn't answer: {}".format(err or type(err).__name__)) from None


def _charged(method, err):
    """Whether a failed batch may have been looked up, and so charged: any that left whole, but for a 503, which the
    API answers before it starts. A single lookup is worth the second try."""
    return method == "POST" and err.sent and err.status != 503


def _its_own(err):
    """Whether the API was reached and failed on this request, which says nothing yet of the next one."""
    return err.sent and (err.status == 0 or err.status >= 500)


def _connecting_within(seconds):
    """urllib's two handlers, for connections that give up after `seconds` and then wait for an answer as long as the
    request says."""

    def patient(connection):
        class Connection(connection):
            def connect(self):
                wait, self.timeout = self.timeout, seconds
                try:
                    super().connect()
                finally:
                    self.timeout = wait
                self.sock.settimeout(wait)

        return Connection

    class Http(urllib.request.HTTPHandler):
        def http_open(self, req):
            return self.do_open(patient(http.client.HTTPConnection), req)

    class Https(urllib.request.HTTPSHandler):
        def https_open(self, req):
            return self.do_open(patient(http.client.HTTPSConnection), req, context=self._context)

    return Http(), Https()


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
