"""离线测试。安装两个 SDK 后运行 python3 -m unittest -v。"""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import guard


INSTANCE = "i-test"
CONFIG = dict(ACCESS_KEY_ID="example", ACCESS_KEY_SECRET="example",
              REGION_ID="cn-hongkong", ECS_INSTANCE_ID=INSTANCE)


class FakeClient:
    def __init__(self, rows, status, target=INSTANCE, code="200"):
        self.requests = []
        self.data = [
            {"TrafficDetails": rows},
            {"Instances": {"Instance": [{"InstanceId": target, "Status": status}]}},
            {"InstanceResponses": {"InstanceResponse": [{"InstanceId": target, "Code": code}]}},
        ]

    def do_action_with_exception(self, req):
        self.requests.append(req)
        return json.dumps(self.data.pop(0)).encode()


class Tests(unittest.TestCase):
    def setUp(self):
        output = redirect_stdout(io.StringIO())
        output.__enter__()
        self.addCleanup(output.__exit__, None, None, None)

    def test_threshold_and_state(self):
        for delta, status, action in [
            (-1, "Stopped", "StartInstances"), (-1, "Running", None),
            (0, "Running", "StopInstances"), (1, "Running", "StopInstances"),
            (1, "Stopped", None), (-1, "Starting", None), (1, "Stopping", None),
        ]:
            with self.subTest(delta=delta, status=status):
                c = FakeClient([{"Traffic": str(guard.THRESHOLD - 1)}, {"Traffic": 1 + delta}], status)
                guard.run(c, INSTANCE, True)
                reqs = c.requests
                expected = ["ListCdtInternetTraffic", "DescribeInstances"] + ([action] if action else [])
                self.assertEqual([req.get_action_name() for req in reqs], expected)
                self.assertTrue(all(req.get_protocol_type() == "https" for req in reqs))
                self.assertEqual(reqs[0].get_domain(), "cdt.aliyuncs.com")
                self.assertEqual(reqs[1].get_InstanceIds(), json.dumps([INSTANCE]))
                if action:
                    self.assertEqual(reqs[2].get_query_params()["InstanceId.1"], INSTANCE)
                if action == "StopInstances":
                    self.assertIs(reqs[2].get_ForceStop(), False)

    def test_invalid_traffic(self):
        for rows in (None, [], [{}], [{"Traffic": 0}, {}], [{"Traffic": True}],
                     [{"Traffic": -1}], [{"Traffic": "abc"}]):
            c = FakeClient(rows, "Stopped")
            with self.assertRaises(guard.GuardError):
                guard.run(c, INSTANCE, True)
            self.assertEqual(len(c.requests), 1)

    def test_unknown_state_or_wrong_instance(self):
        for state, target in [(None, INSTANCE), ("Unknown", INSTANCE), ("Stopped", "i-other")]:
            c = FakeClient([{"Traffic": 0}], state, target)
            with self.assertRaises(guard.GuardError):
                guard.run(c, INSTANCE, True)
            self.assertEqual(len(c.requests), 2)

    def test_read_only(self):
        c = FakeClient([{"Traffic": 0}], "Stopped")
        guard.run(c, INSTANCE)
        self.assertEqual(len(c.requests), 2)

    def test_action_error(self):
        c = FakeClient([{"Traffic": 0}], "Stopped", code="Denied")
        with self.assertRaisesRegex(guard.GuardError, "Denied"):
            guard.run(c, INSTANCE, True)

    def test_credentials_not_logged(self):
        with patch.object(guard.AcsClient, "do_action_with_exception", side_effect=ValueError("secret")):
            with self.assertRaises(guard.GuardError) as caught:
                guard.execute(CONFIG)
            self.assertNotIn("secret", str(caught.exception))

    @patch("guard.sys.stdin.isatty", return_value=True)
    @patch("guard.execute")
    def test_configure(self, check, _):
        with tempfile.TemporaryDirectory() as folder, patch.object(guard, "CONFIG", Path(folder) / "config.json"):
            with patch("guard.getpass.getpass", side_effect=["example", "example"]), \
                    patch("builtins.input", side_effect=["", INSTANCE, "y"]):
                guard.configure()
            check.assert_called_once_with(CONFIG)
            self.assertEqual(json.loads(guard.CONFIG.read_text()), CONFIG)
            with patch("guard.getpass.getpass", return_value=""), \
                    patch("builtins.input", side_effect=["", "i-new", "n"]):
                with self.assertRaises(guard.GuardError):
                    guard.configure()
            self.assertEqual(json.loads(guard.CONFIG.read_text()), CONFIG)
