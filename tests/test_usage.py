"""Change log: v3.0.0 (2026-12-30) Weekly reporting, isolated from external services."""
from unittest import mock

from tests import pretend
import common
import panel
import sweep
import usage


# Change log: v3.0.1 (2026-12-31) Simulate a version distinct from the installed release.
class Reporting(pretend.Case):
    def setUp(self):
        super().setUp()
        self.server("gmail", [])
        self.server("icloud", [])
        self.config()
        self.now = 1_800_000_000
        for target, name, value in (
                (usage.time, "time", lambda: self.now),
                (usage.subprocess, "Popen", mock.Mock()),
                (usage.http.client, "HTTPSConnection", mock.Mock())):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.launch = usage.subprocess.Popen
        self.connect = usage.http.client.HTTPSConnection

    def reserve(self):
        usage.after_sweep()
        self.launch.assert_not_called()
        self.now += usage.DAY
        usage.after_sweep()
        self.launch.assert_called_once()
        self.assertEqual(self.launch.call_args.args[0][-1], str(self.now))

    def test_shared_limit_and_private_request(self):
        self.assertTrue(sweep.run())
        self.now += usage.DAY - 1
        self.assertTrue(sweep.run(True))
        self.launch.assert_not_called()
        self.now += 1
        self.assertTrue(sweep.run())
        self.assertTrue(sweep.run(True))
        self.launch.assert_called_once()
        usage._send(self.now)
        self.connect.assert_called_once_with("myspamsieve.goatcounter.com", timeout=5)
        version = common.PROJECT_VERSION
        self.connect.return_value.request.assert_called_once_with(
            "GET", "/count?p=/active/myspamsieve/" + version,
            headers={"User-Agent": f"MySpamSieve/{version} (Mac)"})
        self.connect.return_value.close.assert_called_once()
        self.now += usage.WEEK - 1
        usage.after_sweep()
        self.launch.assert_called_once()
        self.now += 1
        usage.after_sweep()
        self.assertEqual(self.launch.call_count, 2)

    def test_refusal_does_not_count(self):
        self.servers["gmail"].password = "refuse"
        self.assertFalse(sweep.run())
        self.assertNotIn("usage", common.load_state())

    def test_off_before_dispatch_and_reenable(self):
        self.reserve()
        panel.switch_usage({"on": False})
        usage._send(self.now)
        self.connect.assert_not_called()
        self.now += usage.WEEK
        usage.after_sweep()
        panel.switch_usage({"on": True})
        usage.after_sweep()
        self.launch.assert_called_once()
        self.now += usage.DAY
        usage.after_sweep()
        self.assertEqual(self.launch.call_count, 2)

    def test_invalid_preference_and_version(self):
        for opt in (False, "true", 1, None, {}):
            self.config(usage_reporting=opt)
            self.assertFalse(usage.enabled(common.load_config()))
            usage.after_sweep()
        self.config()
        with mock.patch.object(common, "PROJECT_VERSION", "3.0.0?private"):
            usage.after_sweep()
        self.assertNotIn("usage", common.load_state())
        self.launch.assert_not_called()

    def test_update_or_clock_reset(self):
        self.reserve()
        self.now += usage.DAY
        with mock.patch.object(common, "PROJECT_VERSION", "99.0.0"):
            usage.after_sweep()
            self.assertEqual(common.load_state()["usage"]["next"], self.now + 6 * usage.DAY)
            self.now -= usage.WEEK
            usage.after_sweep()
            self.assertEqual(common.load_state()["usage"]["next"], self.now + usage.DAY)
            self.launch.assert_called_once()

    def test_failures_cannot_start_retries_or_break_sweeps(self):
        usage.after_sweep()
        self.now += usage.DAY
        with mock.patch.object(common, "_write_json", side_effect=OSError):
            usage.after_sweep()
        self.launch.assert_not_called()
        self.launch.side_effect = OSError
        self.assertTrue(sweep.run())
        self.assertTrue(sweep.run())
        self.launch.assert_called_once()
        self.assertEqual(self.problems(), "")

    def test_opt_out_during_connection(self):
        self.reserve()
        connection = self.connect.return_value
        connection.connect.side_effect = lambda: panel.switch_usage({"on": False})
        usage._send(self.now)
        connection.request.assert_not_called()
        connection.close.assert_called_once()

    def test_connection_failure_reserves_the_week(self):
        self.reserve()
        self.connect.return_value.connect.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            usage._send(self.now)
        self.connect.return_value.close.assert_called_once()
        self.now += usage.WEEK - 1
        usage.after_sweep()
        self.launch.assert_called_once()

    def test_stale_helper_and_unreadable_settings(self):
        self.reserve()
        usage._send(self.now - 61)
        with mock.patch.object(common, "load_config", side_effect=OSError):
            usage.after_sweep()
        self.connect.assert_not_called()
        self.launch.assert_called_once()
