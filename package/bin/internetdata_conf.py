"""The add-on's settings, from its UCC configuration: the API key, the Lookups tab, the proxy and the log level.

The key and the proxy's password are stored encrypted in Splunk's password store, which only splunkd itself
reads for a search: the REST endpoints that hold them run with its credentials.
"""

import urllib.parse

from solnlib import conf_manager

APP = "internetdata"
REALM = "__REST_CREDENTIAL__#{0}#configs/conf-{0}_settings".format(APP)


class NotConfigured(Exception):
    pass


def settings(token, server):
    """The key, the lookup settings, the proxy and the log level, the key and proxy password decrypted."""
    url = urllib.parse.urlparse(server)
    manager = conf_manager.ConfManager(token, APP, realm=REALM, scheme=url.scheme, host=url.hostname,
                                       port=url.port)
    try:
        conf = manager.get_conf(APP + "_settings")
        stanzas = conf.get_all(only_current_app=True)
    except conf_manager.ConfManagerException:
        stanzas = {}
    account = stanzas.get("account") or {}
    if not account.get("api_key"):
        raise NotConfigured("InternetData has no API key yet: add one under Apps > InternetData > Configuration.")
    lookups = stanzas.get("lookups") or {}
    return {
        "api_key": account["api_key"],
        "cache_hours": float(lookups.get("cache_hours") or 24),
        "timeout": float(lookups.get("timeout") or 10),
        "proxy": proxy_url(stanzas.get("proxy") or {}),
        "loglevel": (stanzas.get("logging") or {}).get("loglevel") or "INFO",
        "version": _version(manager),
    }


def proxy_url(proxy):
    if str(proxy.get("proxy_enabled", "0")).lower() not in ("1", "true") or not proxy.get("proxy_url"):
        return None
    auth = ""
    if proxy.get("proxy_username"):
        auth = urllib.parse.quote(proxy["proxy_username"], safe="")
        if proxy.get("proxy_password"):
            auth += ":" + urllib.parse.quote(proxy["proxy_password"], safe="")
        auth += "@"
    port = ":" + str(proxy["proxy_port"]) if proxy.get("proxy_port") else ""
    return "http://" + auth + proxy["proxy_url"] + port


def _version(manager):
    try:
        return manager.get_conf("app").get("launcher").get("version") or "0"
    except Exception:  # noqa: BLE001  (a missing stanza must not stop a lookup)
        return "0"
