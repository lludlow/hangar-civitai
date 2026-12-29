import os
import unittest
from unittest.mock import patch


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "HANGAR": "http://hangar:8080/",
                    "HANGAR_PUBLIC_URL": "https://models.example.org",
                    "HANGAR_NAMESPACE": "example",
                    "HANGAR_TOKEN": "fixture-token",
                    "IMPORTER_PASSWORD": "fixture-password",
                    "ORIGIN": "https://import.example.org",
                },
            )
        )
        # Import after configuring the container environment.
        import app

        self.client = app.app.test_client()
        self.origin = os.environ["ORIGIN"]
        self.auth = ("admin", os.environ["IMPORTER_PASSWORD"])

    def test_private_ui_and_browser_links(self):
        for route in ["/", "/settings"]:
            self.assertEqual(
                self.client.get(route, base_url=self.origin).status_code, 401
            )
            page = self.client.get(route, base_url=self.origin, auth=self.auth)
            self.assertEqual(page.status_code, 200)
            self.assertIn(b"https://models.example.org", page.data)
            for private in [
                b"fixture-token",
                b"fixture-password",
                b"http://hangar:8080",
            ]:
                self.assertNotIn(private, page.data)

    def test_reject_wrong_host_or_origin(self):
        self.assertEqual(
            self.client.get(
                "/", base_url="https://wrong.example.org", auth=self.auth
            ).status_code,
            403,
        )
        response = self.client.post(
            "/api/settings/save",
            base_url=self.origin,
            auth=self.auth,
            json={"shared": True},
            headers={"Origin": "https://wrong.example.org"},
        )
        self.assertEqual(response.status_code, 403)
