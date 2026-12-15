"""Read one specific Xmax session after SDK close. Never create or renew a session."""
from dataclasses import dataclass, field
import hashlib
import hmac
import json
import re

import requests

# Match the *realtime* roots of the pinned Windows SDK (Config::base_url(true)).
# No custom roots, credential-bearing redirects, ambient proxy or account-wide list.
_ROOTS = {"cn": "https://cloud.xmax.22duck.cn/open/api/v1",
          "global": "https://api.xmax.ai/open/api/v1"}
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,122}\Z", re.ASCII)
ENDED = frozenset(("closed", "timeout"))


def valid_id(value):
    return isinstance(value, str) and bool(_ID.fullmatch(value))


def key_tag(key):
    return hashlib.sha256(key.encode()).digest()


def _request(url, key):
    with requests.Session() as client:
        client.trust_env = False
        with client.get(url, headers={"X-Api-Key": key, "Accept": "application/json",
                                     "Cache-Control": "no-cache"},
                        timeout=(2, 3), stream=True, allow_redirects=False) as reply:
            if reply.status_code != 200:
                return None
            data = bytearray()
            for chunk in reply.iter_content(8192):
                if len(data) + len(chunk) > 65536:
                    return None
                data.extend(chunk)
            return json.loads(data)


@dataclass(frozen=True, repr=False)
class SessionCheck:
    """Ephemeral identity only. No stored key or public session identifier."""
    uid: str
    region: str
    fingerprint: bytes = field(repr=False)

    def query(self, credentials):
        # The SDK's close return alone cannot attest to remote cleanup. The
        # official session GET includes closed sessions, unlike an active list.
        try:
            if not credentials or not valid_id(self.uid) or credentials["region"] != self.region:
                return "unknown"
            key = credentials["api_key"]
            if not hmac.compare_digest(self.fingerprint, key_tag(key)):
                return "unknown"
            result = _request(f"{_ROOTS[self.region]}/session/{self.uid}", key)
            if (not isinstance(result, dict) or result.get("success") is not True or
                    type(result.get("code")) is not int or result["code"] != 200):
                return "unknown"
            data = result.get("data")
            if not isinstance(data, dict) or data.get("sessionUid") != self.uid:
                return "unknown"
            return {"CLOSED": "closed", "TIMEOUT": "timeout", "ACTIVE": "active"}.get(
                data.get("status"), "unknown")
        except requests.Timeout:
            return "query_timeout"
        except Exception:
            # Provider errors may contain request URLs, credentials or the reply.
            return "unknown"
