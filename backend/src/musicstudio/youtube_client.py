"""Official Google OAuth and YouTube transports. Credentials and upload URLs stay private."""

import base64
import hashlib
import json
import logging
import re
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode, urlsplit

import httpx
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select

from musicstudio.models import YouTubeChannel
from musicstudio.providers import provider_config

logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.force-ssl",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]
API = "https://www.googleapis.com"


class YouTubeError(Exception):
    pass


_UPLOADED_CREDS_KEY = "system/youtube_oauth_credentials.json"


class _UploadedYouTubeOAuth:
    class _Secret:
        def __init__(self, val: str):
            self._val = val
        def get_secret_value(self) -> str:
            return self._val

    def __init__(self, client_id: str, client_secret: str, token_encryption_key: str, allow_public: bool = False):
        self.client_id = client_id
        self.client_secret = self._Secret(client_secret)
        self.token_encryption_key = self._Secret(token_encryption_key)
        self.allow_public = allow_public


def save_uploaded_credentials(raw_bytes: bytes) -> dict:
    from musicstudio.storage import storage

    try:
        doc = json.loads(raw_bytes.decode("utf-8"))
    except Exception:
        raise YouTubeError("Uploaded file is not valid UTF-8 JSON") from None
    if not isinstance(doc, dict):
        raise YouTubeError("Credentials JSON must be an object")
    section = doc.get("web") or doc.get("installed") or doc
    if not isinstance(section, dict):
        raise YouTubeError("Invalid Google OAuth credentials structure")
    client_id = str(section.get("client_id") or "").strip()
    client_secret = str(section.get("client_secret") or "").strip()
    if not client_id or not client_secret:
        raise YouTubeError("Credentials JSON must contain client_id and client_secret")
    # Reuse existing encryption key if present so previously connected channels keep working
    enc_key = ""
    try:
        base_cfg = provider_config().services.youtube_oauth
        enc_key = (base_cfg.token_encryption_key.get_secret_value() or "").strip()
    except Exception:
        pass
    if not enc_key:
        try:
            prev = json.loads(storage().get(_UPLOADED_CREDS_KEY).decode("utf-8"))
            enc_key = str(prev.get("token_encryption_key") or "").strip()
        except Exception:
            pass
    if not enc_key:
        enc_key = Fernet.generate_key().decode("ascii")
    payload = {
        "client_id": client_id,
        "client_secret": client_secret,
        "token_encryption_key": enc_key,
        "allow_public": bool(doc.get("allow_public", False)),
    }
    store = storage()
    try:
        store.delete(_UPLOADED_CREDS_KEY)
    except Exception:
        pass
    store.put(_UPLOADED_CREDS_KEY, json.dumps(payload).encode("utf-8"))
    masked = client_id[:12] + "..." + client_id[-18:] if len(client_id) > 34 else client_id
    return {"oauth_ready": True, "client_id_preview": masked}


def config():
    base = provider_config().services.youtube_oauth
    if base.client_id and base.client_secret.get_secret_value():
        return base
    try:
        from musicstudio.storage import storage

        raw = storage().get(_UPLOADED_CREDS_KEY)
        data = json.loads(raw.decode("utf-8"))
        cid = str(data.get("client_id") or "").strip()
        csec = str(data.get("client_secret") or "").strip()
        ekey = str(data.get("token_encryption_key") or "").strip() or base.token_encryption_key.get_secret_value()
        if cid and csec:
            return _UploadedYouTubeOAuth(
                cid, csec, ekey, allow_public=bool(data.get("allow_public", base.allow_public))
            )
    except Exception:
        pass
    return base


def cipher():
    try:
        return Fernet(config().token_encryption_key.get_secret_value().encode())
    except (ValueError, TypeError):
        raise YouTubeError("Configure the private YouTube token encryption key") from None


def seal(value):
    return cipher().encrypt(json.dumps(value).encode()).decode()


def unseal(value):
    try:
        return json.loads(cipher().decrypt(value.encode()))
    except (InvalidToken, ValueError):
        raise YouTubeError(
            "YouTube credentials cannot be decrypted; restore the original encryption key or reconnect"
        ) from None


def check_response(r):
    if r.status_code < 400:
        return r
    reason = ""
    try:
        reason = r.json().get("error", {}).get("errors", [{}])[0].get("reason", "")
    except (ValueError, TypeError, AttributeError, IndexError):
        pass
    safe = (
        reason
        if reason
        in {
            "quotaExceeded",
            "dailyLimitExceeded",
            "uploadLimitExceeded",
            "forbidden",
            "insufficientPermissions",
            "videoNotFound",
            "invalidPublishAt",
            "thumbnailNotAllowed",
        }
        else str(r.status_code)
    )
    raise YouTubeError(
        "YouTube API request failed (" + safe + "); check authorization, quota and channel eligibility"
    )


def oauth_start(redirect):
    cfg = config()
    if not cfg.client_id or not cfg.client_secret.get_secret_value():
        raise YouTubeError("Configure services.youtube_oauth client credentials")
    cipher()
    state = secrets.token_urlsafe(40)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return (
        state,
        verifier,
        "https://accounts.google.com/o/oauth2/v2/auth?"
        + urlencode(
            {
                "client_id": cfg.client_id,
                "redirect_uri": redirect,
                "response_type": "code",
                "scope": " ".join(SCOPES),
                "access_type": "offline",
                "prompt": "consent",
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }
        ),
    )


def exchange(code, verifier, redirect):
    cfg = config()
    with httpx.Client(timeout=30, follow_redirects=False) as client:
        r = client.post(
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": cfg.client_id,
                "client_secret": cfg.client_secret.get_secret_value(),
                "code": code,
                "code_verifier": verifier,
                "redirect_uri": redirect,
                "grant_type": "authorization_code",
            },
        )
    check_response(r)
    token = r.json()
    if (
        not token.get("access_token")
        or not token.get("refresh_token")
        or not set(SCOPES) <= set(token.get("scope", "").split())
    ):
        raise YouTubeError(
            "Offline access and all requested YouTube scopes are required; reconnect with consent"
        )
    return token


def access_token(db, channel):
    row = db.scalar(select(YouTubeChannel).where(YouTubeChannel.id == channel.id).with_for_update())
    if row is None or row.status != "connected":
        raise YouTubeError("Reconnect this YouTube channel before continuing")
    token = unseal(row.credentials)
    if row.expires_at <= datetime.now(timezone.utc) + timedelta(seconds=60):
        cfg = config()
        with httpx.Client(timeout=30, follow_redirects=False) as client:
            r = client.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "client_id": cfg.client_id,
                    "client_secret": cfg.client_secret.get_secret_value(),
                    "refresh_token": token["refresh_token"],
                    "grant_type": "refresh_token",
                },
            )
        if r.status_code in {400, 401}:
            from musicstudio.youtube_data import purge_channel

            purge_channel(db, row, status="reauthorization_required")
            db.commit()
            raise YouTubeError("Google access was revoked or expired; reconnect this channel")
        check_response(r)
        fresh = r.json()
        if not fresh.get("access_token"):
            raise YouTubeError("Google did not return an access token")
        token = {**token, **fresh}
        row.credentials = seal(token)
        row.expires_at = datetime.now(timezone.utc) + timedelta(seconds=int(fresh.get("expires_in", 3600)))
    result = token["access_token"]
    db.commit()
    return result


def request(token, method, path, **kwargs):
    if not path.startswith(("/youtube/v3/", "/upload/youtube/v3/")):
        raise YouTubeError("Unsupported YouTube API path")
    with httpx.Client(timeout=120, follow_redirects=False) as client:
        r = client.request(
            method,
            API + path,
            headers={"Authorization": "Bearer " + token, **kwargs.pop("headers", {})},
            **kwargs,
        )
    return check_response(r)


def mine(token):
    return (
        request(
            token,
            "GET",
            "/youtube/v3/channels",
            params={"part": "snippet,contentDetails,status", "mine": "true", "maxResults": 50},
        )
        .json()
        .get("items", [])
    )


def remote_video(token, identifier, channel_id):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", identifier):
        raise YouTubeError("Invalid video ID")
    items = (
        request(
            token,
            "GET",
            "/youtube/v3/videos",
            params={"part": "snippet,status,processingDetails,statistics,contentDetails", "id": identifier},
        )
        .json()
        .get("items", [])
    )
    if len(items) != 1 or items[0]["snippet"]["channelId"] != channel_id:
        raise YouTubeError("Video is unavailable or belongs to another channel")
    return items[0]


def session_url(value):
    p = urlsplit(value)
    if (
        p.scheme != "https"
        or p.hostname != "www.googleapis.com"
        or p.port not in {443, None}
        or p.username
        or p.password
        or not p.path.startswith("/upload/youtube/v3/videos")
    ):
        raise YouTubeError("Google returned an unexpected upload endpoint")
    return value


def upload_start(token, body, size):
    r = request(
        token,
        "POST",
        "/upload/youtube/v3/videos",
        params={"uploadType": "resumable", "part": "snippet,status"},
        json=body,
        headers={"X-Upload-Content-Length": str(size), "X-Upload-Content-Type": "video/mp4"},
    )
    return session_url(r.headers.get("Location", ""))


def upload_put(token, url, size, data=b"", offset=None):
    session_url(url)
    headers = {
        "Authorization": "Bearer " + token,
        "Content-Type": "video/mp4",
        "Content-Length": str(len(data)),
        "Content-Range": f"bytes {offset}-{offset + len(data) - 1}/{size}"
        if offset is not None and data
        else f"bytes */{size}",
    }
    with httpx.Client(timeout=120, follow_redirects=False) as client:
        r = client.put(url, headers=headers, content=data)
    if r.status_code == 308:
        value = r.headers.get("Range", "")
        match = re.fullmatch(r"bytes=0-(\d+)", value)
        if value and not match:
            raise YouTubeError("Invalid upload progress response")
        received = int(match.group(1)) + 1 if match else 0
        if not 0 <= received <= size:
            raise YouTubeError("Upload progress exceeds the source size")
        return {"offset": received}
    if r.status_code in {404, 410}:
        raise YouTubeError("Upload session expired; reconcile the video before authorizing a new upload")
    check_response(r)
    body = r.json()
    if not body.get("id"):
        raise YouTubeError("Completed upload response is missing its video ID")
    return {"video_id": body["id"]}


def analytics(token, channel_id, start, end, video_id=None, retention=False):
    params = {
        "ids": "channel==" + channel_id,
        "startDate": start,
        "endDate": end,
        "metrics": "views,estimatedMinutesWatched,averageViewDuration,likes,comments",
        "dimensions": "day",
        "sort": "day",
        "maxResults": 1000,
    }
    if video_id:
        params["filters"] = "video==" + video_id
    if retention:
        if not video_id:
            raise YouTubeError("Retention requires a video ID")
        params.update(
            {
                "metrics": "audienceWatchRatio,relativeRetentionPerformance",
                "dimensions": "elapsedVideoTimeRatio",
                "sort": "elapsedVideoTimeRatio",
            }
        )
    with httpx.Client(timeout=60, follow_redirects=False) as client:
        r = client.get(
            "https://youtubeanalytics.googleapis.com/v2/reports",
            headers={"Authorization": "Bearer " + token},
            params=params,
        )
    check_response(r)
    result = r.json()
    return {
        "columnHeaders": result.get("columnHeaders", []),
        "rows": result.get("rows", []),
        "start_date": start,
        "end_date": end,
        "video_id": video_id,
        "impressions": None,
        "ctr": None,
        "limitations": [
            "Impressions and thumbnail CTR are not requested by this supported channel report. Use YouTube Studio for unavailable metrics.",
            "Empty rows can reflect reporting delays or unavailable data. Comparisons are observational, not causal or native experiments.",
        ],
    }
