"""The API key tab's save, which checks the key with InternetData first.

The entitlement answers 401 for a key that is not one and names the plan behind one that is, without spending
a lookup, so a wrong key is refused on the form, in the API's own words, before any search depends on it.
"""

import import_declare_test  # noqa: F401  (puts the add-on's lib on the path)

from splunk import admin
from splunktaucclib.rest_handler.admin_external import AdminExternalHandler

from internetdata_api import Api, ApiError
from internetdata_conf import APP, REALM, proxy_url

# What the form sends for an encrypted field the user left as it was.
UNCHANGED = "******"


class AccountHandler(AdminExternalHandler):
    def handleCreate(self, confInfo):
        self._check()
        AdminExternalHandler.handleCreate(self, confInfo)

    def handleEdit(self, confInfo):
        self._check()
        AdminExternalHandler.handleEdit(self, confInfo)

    def _check(self):
        # The settings endpoint saves every tab; only the API key tab's save has a key to check.
        if self.callerArgs.id != "account":
            return
        key = (self.payload.get("api_key") or "").strip()
        if not key or key == UNCHANGED:
            return
        try:
            # Twice at most: Splunk's web interface waits 30 seconds for this save, and then never shows why it failed.
            Api(key, "setup", timeout=10, proxy=self._proxy(), retries=1).entitlement()
        except ApiError as err:
            if err.status == 0:
                raise admin.ArgValidationException(err.message + " Check the Proxy tab if Splunk needs one.")
            if err.status >= 500:
                raise admin.ArgValidationException("InternetData couldn't check this key just now: " + err.message
                                                   + " Save it again in a minute.")
            raise admin.ArgValidationException("InternetData refused this key: " + err.message)

    def _proxy(self):
        from solnlib import conf_manager

        try:
            manager = conf_manager.ConfManager(self.getSessionKey(), APP, realm=REALM)
            return proxy_url(manager.get_conf(APP + "_settings").get("proxy") or {})
        except Exception:  # noqa: BLE001  (no proxy saved yet is no proxy)
            return None
