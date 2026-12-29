import time
from urllib.parse import urlsplit

import requests


class HangarSession(requests.Session):
    def __init__(self, hub):
        super().__init__()
        self.hub = hub

    def request(self, method, url, **kwargs):
        payload = kwargs.get("json")
        response = super().request(method, url, **kwargs)
        # Hangar can assemble the blob but fail to clean up open parts on shfs.
        # Repeat only completion for the same upload ID, never a commit or tag.
        if (
            response.status_code == 500
            and url.startswith(self.hub + "/")
            and "/info/lfs/" in urlsplit(url).path
            and method.upper() == "POST"
            and isinstance(payload, dict)
            and payload.get("parts")
            and payload.get("oid")
        ):
            response.close()
            time.sleep(1)
            return super().request(method, url, **kwargs)
        return response
