"""One read-only status check for a Vidu session retained in this process."""
from dataclasses import dataclass
import hashlib
import hmac
from uuid import uuid4

import requests


def key_tag(key):
    return hashlib.sha256(key.encode("utf-8")).digest()


@dataclass(frozen=True, slots=True, repr=False)
class SessionCheck:
    """Never persist this object or expose it through task status."""
    live_id: str
    region: str
    mode: str
    fingerprint: bytes

    def valid(self):
        from .vidu_api import _live_id
        return (bool(_live_id(self.live_id)) and self.region in ("cn", "global")
                and self.mode in ("edit", "avatar") and isinstance(self.fingerprint, bytes)
                and len(self.fingerprint) == 32)

    def query(self, credentials):
        try:
            if not self.valid() or not credentials or credentials["region"] != self.region:
                return "unknown"
            key = credentials["api_key"]
            if not key.startswith("vda_") or not hmac.compare_digest(self.fingerprint, key_tag(key)):
                return "unknown"
            # Use the original control protocol, including its authorization
            # scheme. Never retry creation, list sessions or open a socket.
            from .vidu_api import ViduClient
            from .vidu_avatar import ViduAvatarClient
            client = ViduAvatarClient if self.mode == "avatar" else ViduClient
            status, payload = client({"api_key": key, "region": self.region})._request(
                "GET", f"/live/v1/lives/{self.live_id}", str(uuid4()), timeout=(2, 3))
            live = payload.get("live") if isinstance(payload, dict) else None
            if status != 200 or not isinstance(live, dict) or live.get("id") != self.live_id:
                return "unknown"
            if live.get("status") == "ended":
                return "closed"
            # Only on_live confirms an active stream. Preparation and ending
            # phases cannot confirm either a running stream or its closure.
            return "active" if live.get("status") == "on_live" else "unknown"
        except requests.Timeout:
            return "query_timeout"
        except Exception:
            # A transport error can contain the request URL, credentials or response.
            return "unknown"
