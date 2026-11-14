import hashlib
import hmac
import logging
import time
import urllib.parse
import urllib.request
import uuid

from app.core.config import settings

logger = logging.getLogger("success.media")

ALLOWED_FORMATS = "jpg,png,webp"
AVATAR_TRANSFORM = "c_fill,g_face,w_256,h_256,f_auto,q_auto"  # face-aware square crop, light format


def avatar_public_id(user_id: uuid.UUID) -> str:
    """One fixed place per student: a new photo REPLACES the old one (nothing piles up)."""
    return f"avatars/{user_id}"


def _digest(text: str, algorithm: str) -> str:
    return hashlib.new(algorithm, text.encode("utf-8")).hexdigest()


def sign_params(params: dict[str, str], algorithm: str = "sha1") -> str:
    """Cloudinary rule: 'name=value' pairs sorted by name, joined with '&',
    the API secret added at the end (no separator), then hashed."""
    payload = "&".join(f"{name}={params[name]}" for name in sorted(params))
    return _digest(payload + settings.cloudinary_api_secret, algorithm)


def build_avatar_upload(user_id: uuid.UUID) -> dict:
    """Everything the browser needs to upload ONE photo straight to Cloudinary.
    The server decides the place (public_id) and the allowed formats: the browser cannot change them,
    because they are part of the signature. A signature is valid for one hour."""
    params = {
        "allowed_formats": ALLOWED_FORMATS,
        "invalidate": "true",
        "overwrite": "true",
        "public_id": avatar_public_id(user_id),
        "timestamp": str(int(time.time())),
    }
    return {
        "upload_url": f"https://api.cloudinary.com/v1_1/{settings.cloudinary_cloud_name}/image/upload",
        "fields": {**params, "api_key": settings.cloudinary_api_key, "signature": sign_params(params)},
    }


def verify_upload_response(public_id: str, version: int, signature: str) -> bool:
    """Cloudinary signs its JSON answer with 'public_id=...&version=...'. This proves that the
    browser really uploaded the file (it cannot invent a valid signature without our secret)."""
    payload = f"public_id={public_id}&version={version}" + settings.cloudinary_api_secret
    given = signature.strip().lower()
    return any(hmac.compare_digest(_digest(payload, algo), given) for algo in ("sha1", "sha256"))


def stored_avatar_id(public_id: str, version: int) -> str:
    """What we keep in users.profile_pic_cloudinary_id. The version makes the browser fetch
    the new picture right after a change instead of showing a cached one."""
    return f"v{version}/{public_id}"


def avatar_url(stored: str | None) -> str | None:
    if not stored or not settings.cloudinary_cloud_name:
        return None
    return f"https://res.cloudinary.com/{settings.cloudinary_cloud_name}/image/upload/{AVATAR_TRANSFORM}/{stored}"


def delete_remote_avatar(user_id: uuid.UUID) -> None:
    """Best effort, run in the background: removes the file from Cloudinary. Never raises."""
    try:
        params = {
            "invalidate": "true",
            "public_id": avatar_public_id(user_id),
            "timestamp": str(int(time.time())),
        }
        form = {**params, "api_key": settings.cloudinary_api_key, "signature": sign_params(params)}
        request = urllib.request.Request(
            f"https://api.cloudinary.com/v1_1/{settings.cloudinary_cloud_name}/image/destroy",
            data=urllib.parse.urlencode(form).encode("utf-8"),
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            logger.info("Cloudinary delete answered %s", response.status)
    except Exception:
        logger.exception("Could not delete the profile picture of %s from Cloudinary", user_id)