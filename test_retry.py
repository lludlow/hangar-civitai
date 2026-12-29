from unittest import TestCase
from unittest.mock import MagicMock, patch
import requests
from source import data, Issue
from transport import HangarSession


class RetryTests(TestCase):
    @patch("source.time.sleep")
    @patch("source.fetch")
    def test_metadata(self, get, sleep):
        good = MagicMock()
        r = good.__enter__.return_value
        r.headers = {"Content-Type": "application/json"}
        r.json.return_value = {"id": 4}
        get.side_effect = [requests.ReadTimeout(), good]
        self.assertEqual(data("models/4"), {"id": 4})
        sleep.assert_called_once_with(1)
        get.side_effect = requests.ReadTimeout()
        with self.assertRaisesRegex(Issue, "Version metadata failed after 3"):
            data("model-versions/5")
        get.reset_mock()
        get.side_effect = Issue("Access denied")
        with self.assertRaisesRegex(Issue, "Access denied"):
            data("models/4")
        self.assertEqual(get.call_count, 1)

    @patch("transport.time.sleep")
    @patch("requests.Session.request")
    def test_completion_only(self, send, sleep):
        client = HangarSession("http://hangar")
        failed = MagicMock(status_code=500)
        ok = MagicMock(status_code=200)
        send.side_effect = [failed, ok, failed, failed]
        payload = {"oid": "abc", "parts": [{"partNumber": 1, "etag": "x"}]}
        result = client.post("http://hangar/x/y.git/info/lfs/uploads/1", json=payload)
        self.assertIs(result, ok)
        self.assertEqual(send.call_args_list[0], send.call_args_list[1])
        self.assertIs(
            client.post("http://hangar/api/models/x/y/commit/main", json=payload),
            failed,
        )
        self.assertIs(
            client.post("http://other/x/y.git/info/lfs/uploads/1", json=payload), failed
        )
        self.assertEqual(send.call_count, 4)
