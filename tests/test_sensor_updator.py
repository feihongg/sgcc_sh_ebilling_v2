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


if __name__ == "__main__":
    unittest.main()
