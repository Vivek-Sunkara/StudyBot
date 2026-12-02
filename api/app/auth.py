import base64
from email.message import EmailMessage
import hashlib
import hmac
import json
import os
import secrets
import smtplib
import time

from fastapi import HTTPException, Request

from api.app.config import settings

SESSION_SECONDS = 7 * 24 * 60 * 60
OTP_SECONDS = 10 * 60
OTP_COOLDOWN_SECONDS = 60
OTP_MAX_ATTEMPTS = 5
_LOCAL_SECRET = secrets.token_bytes(32)


def _secret():
    if settings.auth_secret:
        if len(settings.auth_secret) < 32:
            raise HTTPException(503, "AUTH_SECRET must contain at least 32 characters.")
        return settings.auth_secret.encode("utf-8")
    if os.getenv("VERCEL"):
        raise HTTPException(503, "AUTH_SECRET must be configured for authentication.")
    return _LOCAL_SECRET


def ensure_auth_configured():
    _secret()


def normalize_name(name):
    return " ".join(name.split()).casefold()


def hash_password(password):
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1)
    return "scrypt${}${}".format(
        base64.urlsafe_b64encode(salt).decode("ascii"),
        base64.urlsafe_b64encode(digest).decode("ascii"),
    )


def verify_password(password, encoded):
    try:
        algorithm, salt_value, digest_value = encoded.split("$")
        if algorithm != "scrypt":
            return False
        salt = base64.urlsafe_b64decode(salt_value.encode("ascii"))
        expected = base64.urlsafe_b64decode(digest_value.encode("ascii"))
        actual = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1)
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def make_otp_hash(email, otp):
    message = "{}:{}".format(email, otp).encode("utf-8")
    return hmac.new(_secret(), message, hashlib.sha256).hexdigest()


def create_session(user):
    now = int(time.time())
    payload = {
        "sub": user["id"],
        "email": user["email"],
        "ver": user["session_version"],
        "exp": now + SESSION_SECONDS,
    }
    encoded = base64.urlsafe_b64encode(
        json.dumps(payload, separators=(",", ":")).encode("utf-8")
    ).rstrip(b"=").decode("ascii")
    signature = hmac.new(_secret(), encoded.encode("ascii"), hashlib.sha256).digest()
    signed = base64.urlsafe_b64encode(signature).rstrip(b"=").decode("ascii")
    return "{}.{}".format(encoded, signed)


def read_session(token):
    if not token or len(token) > 2048:
        return None
    try:
        encoded, signature = token.split(".", 1)
        expected = hmac.new(_secret(), encoded.encode("ascii"), hashlib.sha256).digest()
        supplied = base64.urlsafe_b64decode(signature + "=" * (-len(signature) % 4))
        if not hmac.compare_digest(expected, supplied):
            return None
        raw = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
        payload = json.loads(raw.decode("utf-8"))
        if not isinstance(payload, dict):
            return None
        expires_at = payload.get("exp")
        if (not isinstance(payload.get("sub"), str)
                or not isinstance(expires_at, int) or isinstance(expires_at, bool)
                or expires_at <= int(time.time())):
            return None
        if not isinstance(payload.get("ver"), int):
            return None
        return payload
    except (ValueError, TypeError, UnicodeDecodeError, json.JSONDecodeError):
        return None


def send_password_reset_email(email, otp):
    if not all((settings.smtp_host, settings.smtp_username, settings.smtp_password, settings.smtp_from_email)):
        raise RuntimeError("SMTP_HOST, SMTP_USERNAME, SMTP_PASSWORD, and SMTP_FROM_EMAIL must be configured.")
    message = EmailMessage()
    message["Subject"] = "Your StudyRAG password reset code"
    message["From"] = settings.smtp_from_email
    message["To"] = email
    message.set_content(
        "Your StudyRAG password reset code is: {}\n\n"
        "It expires in 10 minutes. If you did not request this, you can ignore this email.".format(otp)
    )
    if settings.smtp_port == 465:
        with smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=15) as server:
            server.login(settings.smtp_username, settings.smtp_password)
            server.send_message(message)
    else:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as server:
            server.starttls()
            server.login(settings.smtp_username, settings.smtp_password)
            server.send_message(message)


def require_user(request: Request):
    from api.index import db

    payload = read_session(request.cookies.get("studyrag_session"))
    if not payload:
        raise HTTPException(401, "Please sign in to continue.")
    user = db.get_user_by_id(payload["sub"])
    if not user or user["session_version"] != payload["ver"]:
        raise HTTPException(401, "Please sign in to continue.")
    return user
