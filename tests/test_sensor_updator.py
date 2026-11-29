import importlib.util
import os
import sys
import types
import unittest
from unittest.mock import Mock, patch
from pathlib import Path


# sensor_updator imports const from the application directory. Keep this
# regression test dependency-free by supplying only the constants it needs.
const_stub = types.ModuleType("const")
const_stub.SUPERVISOR_URL = "http://supervisor/core"
const_stub.API_PATH = "/api/states/"

# The compact runtime used for the project does not bundle requests. A tiny
# requests-compatible test double lets the tests exercise the updater's call
# contract without installing dependencies or making network requests.
requests_stub = types.ModuleType("requests")
requests_stub.post = Mock()
requests_stub.get = Mock()
requests_stub.HTTPError = type("HTTPError", (Exception,), {})

module_path = Path(__file__).parents[1] / "scripts" / "sensor_updator.py"
spec = importlib.util.spec_from_file_location("sensor_updator_under_test", module_path)
sensor_updator = importlib.util.module_from_spec(spec)
assert spec.loader is not None
with patch.dict(sys.modules, {"const": const_stub, "requests": requests_stub}):
    spec.loader.exec_module(sensor_updator)


class SensorUpdatorRegressionTests(unittest.TestCase):
    def setUp(self):
        self.env_patch = patch.dict(os.environ, {
            "HASS_URL": "http://ha.example.test/",
            "HASS_TOKEN": "test-token",
            "PUSH_TYPE": "None",
        })
        self.env_patch.start()
        self.updater = sensor_updator.SensorUpdator()
        os.environ.pop("HA_REQUEST_TIMEOUT", None)

    def tearDown(self):
        os.environ.pop("HA_REQUEST_TIMEOUT", None)
        os.environ.pop("SUPERVISOR_TOKEN", None)
        self.env_patch.stop()

    @patch.object(sensor_updator.requests, "post")
    def test_success_uses_json_content_type_and_timeout(self, post):
        response = Mock(status_code=200, content=b"ok")
        post.return_value = response

        self.updater.update("sensor.gas", "2024-04", 42, "m3", month=True)

        post.assert_called_once()
        kwargs = post.call_args.kwargs
        self.assertEqual(kwargs["headers"]["Content-Type"], "application/json")
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer test-token")
        self.assertEqual(kwargs["timeout"], 30.0)
        self.assertEqual(kwargs["json"]["state"], 42)
        self.assertEqual(kwargs["json"]["attributes"]["present_date"], "2024-04")

    @patch.object(sensor_updator.requests, "post")
    def test_configured_timeout_is_forwarded(self, post):
        post.return_value = Mock(status_code=200, content=b"ok")
        os.environ["HA_REQUEST_TIMEOUT"] = "7.5"

        self.updater.update("sensor.gas", None, 126.5, "CNY")

        self.assertEqual(post.call_args.kwargs["timeout"], 7.5)

    @patch.object(sensor_updator.requests, "post")
    def test_non_2xx_response_raises_and_does_not_report_success(self, post):
        post.return_value = Mock(status_code=401, content=b"unauthorized")

        with self.assertRaises(sensor_updator.requests.HTTPError):
            self.updater.update("sensor.gas", None, 126.5, "CNY")

    @patch.object(sensor_updator.requests, "post")
    def test_invalid_timeout_falls_back_to_default(self, post):
        post.return_value = Mock(status_code=200, content=b"ok")
        os.environ["HA_REQUEST_TIMEOUT"] = "not-a-number"

        self.updater.update("sensor.gas", None, 126.5, "CNY")

        self.assertEqual(post.call_args.kwargs["timeout"], 30.0)

    @patch.object(sensor_updator.requests, "post")
    def test_send_url_uses_supervisor_token_for_internal_url(self, post):
        post.return_value = Mock(status_code=200)
        os.environ["HASS_URL"] = "http://supervisor/core/"
        os.environ["SUPERVISOR_TOKEN"] = "supervisor-token"
        updater = sensor_updator.SensorUpdator()

        updater.send_url("sensor.gas", {"state": 42})

        self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer supervisor-token")

    @patch.object(sensor_updator.requests, "get")
    def test_get_sensor_state_uses_configured_timeout_and_supervisor_token(self, get):
        get.return_value = Mock(status_code=200, json=lambda: {"state": "ok"})
        os.environ["HASS_URL"] = "http://supervisor/core"
        os.environ["SUPERVISOR_TOKEN"] = "supervisor-token"
        os.environ["HA_REQUEST_TIMEOUT"] = "4.25"
        updater = sensor_updator.SensorUpdator()

        self.assertEqual(updater.get_sensor_state("sensor.gas"), {"state": "ok"})
        kwargs = get.call_args.kwargs
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer supervisor-token")
        self.assertEqual(kwargs["timeout"], 4.25)

    @patch.object(sensor_updator.requests, "post")
    def test_send_url_fails_clearly_when_token_missing(self, post):
        os.environ["HASS_URL"] = "http://supervisor/core"
        os.environ.pop("SUPERVISOR_TOKEN", None)
        updater = sensor_updator.SensorUpdator()

        with self.assertRaisesRegex(RuntimeError, "token"):
            updater.send_url("sensor.gas", {"state": 42})
        post.assert_not_called()

    def test_find_entity_suffix_collisions_ignores_duplicate_copies(self):
        collisions = sensor_updator.find_entity_suffix_collisions([
            "1234567891001", "9876543211001", "9876543211001", "1234567893002", ""
        ])
        self.assertEqual(collisions, {"1001": ("1234567891001", "9876543211001")})

    def test_republish_rejects_suffix_collision_before_push(self):
        # Keep this test compatible with Python versions where unittest does
        # not provide tmp_path: use a uniquely named temporary file instead.
        import tempfile
        import json
        from datetime import datetime

        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as handle:
            cache_file = handle.name
            timestamp = datetime.now().isoformat()
            json.dump({
                "1234567891001": {"timestamp": timestamp},
                "9876543211001": {"timestamp": timestamp},
            }, handle)
        try:
            updater = sensor_updator.SensorUpdator()
            updater._get_cache_file = Mock(return_value=cache_file)
            updater.update_one_userid = Mock()
            self.assertFalse(updater.republish())
            updater.update_one_userid.assert_not_called()
        finally:
            os.unlink(cache_file)


if __name__ == "__main__":
    unittest.main()
