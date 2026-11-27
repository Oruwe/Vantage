from __future__ import annotations

import hashlib
import hmac
import logging
import time
from typing import TYPE_CHECKING

from fastapi import HTTPException, Request

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from shadow_replica.config import TrustedDev

# Replay window: requests with a signature must carry X-Vantage-Timestamp
# within this many seconds of the server's clock. 5 minutes is generous
# for clock skew across dev machines and CI runners.
REPLAY_WINDOW_SECONDS = 300


def verify_request(
    request: Request,
    body: bytes,
    trusted_devs: list["TrustedDev"],
    *,
    require_signature: bool = False,
) -> "TrustedDev":
    """Verify the Authorization bearer token and body HMAC signature.

    Returns the matched TrustedDev on success.
    Raises HTTPException(401) if auth fails.

    When `require_signature` is True, the X-Vantage-Signature header MUST be
    present and valid — this is the push path (/v1/receive). Other callers
    (GET timeline, probe handshake, dashboard) leave it optional so empty-body
    read-only requests don't need to sign.

    When a signature is present, X-Vantage-Timestamp is also required and
    must be within REPLAY_WINDOW_SECONDS of the server's clock to prevent
    replay attacks.
    """
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing bearer token")

    provided_token = auth_header.removeprefix("Bearer ").strip()

    matched: TrustedDev | None = None
    for dev in trusted_devs:
        if hmac.compare_digest(dev.token_value, provided_token):
            matched = dev
            break

    if matched is None:
        raise HTTPException(status_code=401, detail="Unknown or revoked token")

    sig_header = request.headers.get("X-Vantage-Signature", "")
    if not sig_header:
        if require_signature:
            raise HTTPException(status_code=401, detail="Missing body signature")
        return matched

    # Signature is present — enforce timestamp for replay protection.
    ts_header = request.headers.get("X-Vantage-Timestamp", "")
    if not ts_header:
        raise HTTPException(status_code=401, detail="Missing X-Vantage-Timestamp")
    try:
        req_ts = int(ts_header)
    except ValueError:
        raise HTTPException(status_code=401, detail="Invalid X-Vantage-Timestamp")
    now = int(time.time())
    if abs(now - req_ts) > REPLAY_WINDOW_SECONDS:
        raise HTTPException(status_code=401, detail="Request timestamp outside replay window")

    expected_sig = "sha256=" + hmac.new(
        matched.token_value.encode(),
        body,
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(sig_header, expected_sig):
        raise HTTPException(status_code=401, detail="Body signature mismatch")

    return matched
