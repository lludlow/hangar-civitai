import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch, MagicMock
import credentials as keys
from source import fetch, inspect_model


class SettingsTests(TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.enterContext(
            patch.object(keys, "KEYFILE", Path(folder.name) / "accounts.json")
        )

    @patch("credentials.probe", return_value="Authenticated")
    def test_atomic_save(self, probe):
        body = dict(main="example-secret", shared=True)
        self.assertFalse(keys.configure(body, False)["saved"])
        self.assertFalse(keys.KEYFILE.exists())
        output = keys.configure(body, True)
        self.assertNotIn("example-secret", str(output))
        self.assertEqual(keys.KEYFILE.stat().st_mode & 0o777, 0o600)
        self.assertEqual(keys.effective(keys.load(), "red"), "example-secret")
        probe.return_value = "Key rejected"
        self.assertFalse(
            keys.configure(dict(main="invalid", shared=True), True)["saved"]
        )
        self.assertEqual(keys.load()["main"], "example-secret")
        keys.configure(dict(shared=True, clear_main=True), True)
        self.assertFalse(keys.load()["main"])

    @patch("credentials.requests.get")
    def test_separate_keys(self, get):
        get.return_value.__enter__.return_value.status_code = 200
        get.return_value.__enter__.return_value.json.return_value = {
            "id": 1,
            "username": "test",
        }
        res = keys.configure(dict(shared=False, main="test1", red="test2"), True)
        self.assertTrue(res["saved"])
        self.assertEqual(
            {
                a.args[0]: a.kwargs["headers"]["Authorization"]
                for a in get.call_args_list
            },
            {
                "https://civitai.com/api/v1/me": "Bearer test1",
                "https://civitai.red/api/v1/me": "Bearer test2",
            },
        )
        self.assertTrue(
            all(not a.kwargs["allow_redirects"] for a in get.call_args_list)
        )

    @patch("source.requests.get")
    def test_red_download(self, get):
        keys.store(dict(shared=False, main="test1", red="test2"))
        get.side_effect = [
            MagicMock(
                is_redirect=True, headers={"Location": "https://b2.civitai.com/file"}
            ),
            MagicMock(is_redirect=False, status_code=200),
        ]
        fetch("https://civitai.red/api/download/models/1")
        self.assertEqual(
            get.call_args_list[0].kwargs["headers"]["Authorization"], "Bearer test2"
        )
        self.assertFalse(get.call_args_list[1].kwargs["headers"])

    @patch(
        "source.data",
        return_value={"name": "test", "type": "LORA", "modelVersions": []},
    )
    def test_canonical_hosts(self, data):
        for host, base in keys.ALIASES.items():
            self.assertEqual(
                inspect_model("https://www." + host + "/models/12")["source"], base
            )
