"""An answer as the Splunk fields the commands add: python -m unittest discover -s tests"""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "package", "bin"))

from internetdata_fields import CORE, flatten, pick  # noqa: E402

ANSWER = {
    "ip": "146.70.116.130",
    "is_vpn": True,
    "is_tor": False,
    "is_resproxy": False,
    "is_dcproxy": True,
    "vpn": {"provider": "nordvpn", "provider_name": "NordVPN", "confidence": 0.9},
    "location": {"country": "AT", "city": "Vienna", "latitude": 48.2},
    "asn": {"asn": 9009, "name": "M247 Europe SRL", "type": "hosting"},
    "hosted_domains": [{"domain": "example.com"}],
    "user_agent": None,
    "cap_reached": False,
}


class FieldsTest(unittest.TestCase):
    def test_a_location_keeps_its_names_and_every_other_object_its_prefix(self):
        fields = flatten(ANSWER)
        self.assertEqual(fields["country"], "AT")
        self.assertEqual(fields["city"], "Vienna")
        self.assertEqual(fields["vpn_provider_name"], "NordVPN")
        self.assertEqual(fields["asn_name"], "M247 Europe SRL")

    def test_the_as_number_is_asn(self):
        fields = flatten(ANSWER)
        self.assertEqual(fields["asn"], 9009)
        self.assertNotIn("asn_asn", fields)

    def test_true_and_false_are_strings_splunk_compares(self):
        fields = flatten(ANSWER)
        self.assertEqual(fields["is_vpn"], "true")
        self.assertEqual(fields["is_tor"], "false")

    def test_is_proxy_is_true_when_any_kind_of_proxy_is(self):
        self.assertEqual(flatten(ANSWER)["is_proxy"], "true")
        self.assertEqual(flatten({"is_resproxy": False, "is_dcproxy": False})["is_proxy"], "false")
        self.assertNotIn("is_proxy", flatten({"ip": "8.8.8.8"}))

    def test_a_list_of_objects_is_its_json_and_cap_reached_is_left_out(self):
        fields = flatten(ANSWER)
        self.assertEqual(json.loads(fields["hosted_domains"]), [{"domain": "example.com"}])
        self.assertNotIn("cap_reached", fields)
        self.assertIsNone(fields["user_agent"])

    def test_core_all_and_named(self):
        fields = flatten(ANSWER)
        self.assertEqual(list(pick(fields, "core")), list(CORE))
        self.assertIs(pick(fields, "all"), fields)
        self.assertEqual(pick(fields, "country, asn_name"), {"country": "AT", "asn_name": "M247 Europe SRL"})

    def test_an_as_or_domain_core_is_its_whole_answer(self):
        fields = flatten({"asn": 15169, "name": "Google LLC", "country": "US"})
        self.assertIs(pick(fields, "core", "asn"), fields)


if __name__ == "__main__":
    unittest.main()
