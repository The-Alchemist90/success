import logging
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, parseaddr

from app.core.config import settings

logger = logging.getLogger("success.email")

_SUBJECTS = {
    "email_verification": {
        "fr": "Success : votre code de vérification",
        "en": "Success: your verification code",
    },
    "password_reset": {
        "fr": "Success : réinitialisation du mot de passe",
        "en": "Success: password reset",
    },
}
_INTRO = {
    "email_verification": {
        "fr": "Voici votre code pour vérifier votre adresse email :",
        "en": "Here is your code to verify your email address:",
    },
    "password_reset": {
        "fr": "Voici votre code pour réinitialiser votre mot de passe :",
        "en": "Here is your code to reset your password:",
    },
}
_FOOTER = {
    "fr": "Ce code expire dans {minutes} minutes. Ne le partagez avec personne. "
          "Si vous n'êtes pas à l'origine de cette demande, ignorez ce message.",
    "en": "This code expires in {minutes} minutes. Never share it with anyone. "
          "If you did not request this, you can ignore this message.",
}


def _build_message(to: str, purpose: str, code: str, lang: str) -> EmailMessage:
    minutes = settings.code_ttl_minutes
    intro = _INTRO[purpose][lang]
    footer = _FOOTER[lang].format(minutes=minutes)

    msg = EmailMessage()
    msg["Subject"] = _SUBJECTS[purpose][lang]
    name, address = parseaddr(settings.email_from)
    msg["From"] = formataddr((name or "Success", address))
    msg["To"] = to

    msg.set_content(f"{intro}\n\n    {code}\n\n{footer}\n\n- Success")
    msg.add_alternative(
        f"""\
<html><body style="margin:0;padding:24px;background:#f4f6f5;font-family:Arial,Helvetica,sans-serif;">
  <div style="max-width:480px;margin:auto;background:#ffffff;border-radius:8px;padding:32px;">
    <h2 style="margin:0 0 16px;color:#0D5C3A;">Success</h2>
    <p style="color:#222;font-size:15px;">{intro}</p>
    <p style="text-align:center;margin:28px 0;">
      <span style="display:inline-block;font-size:32px;letter-spacing:8px;font-weight:bold;
                   color:#0D5C3A;background:#eaf3ee;padding:14px 24px;border-radius:8px;">{code}</span>
    </p>
    <p style="color:#666;font-size:13px;">{footer}</p>
  </div>
</body></html>""",
        subtype="html",
    )
    return msg


def _send_via_smtp(msg: EmailMessage) -> None:
    context = ssl.create_default_context()
    if settings.smtp_security == "ssl":
        server = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=15, context=context)
    else:
        server = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15)
    with server:
        if settings.smtp_security == "starttls":
            server.starttls(context=context)
        if settings.smtp_user:
            server.login(settings.smtp_user, settings.smtp_password)
        server.send_message(msg)


def send_code_email(to: str, purpose: str, code: str, language: str = "fr") -> None:
    """Sends a 6-digit code by email. Called in the BACKGROUND, so it never raises:
    a failure is logged and the user can simply ask for a new code."""
    lang = language if language in ("fr", "en") else "fr"

    if not settings.email_configured:
        if settings.is_production:
            logger.error("Email is not configured: set SMTP_HOST and EMAIL_FROM")
            return
        # Development: no provider needed, the code is printed in the terminal.
        print("\n" + "=" * 60)
        print(f"[DEV EMAIL] To: {to}\n[DEV EMAIL] Subject: {_SUBJECTS[purpose][lang]}")
        print(f"[DEV EMAIL] Code: {code}  (expires in {settings.code_ttl_minutes} minutes)")
        print("=" * 60 + "\n", flush=True)
        return

    try:
        _send_via_smtp(_build_message(to, purpose, code, lang))
        logger.info("Email '%s' sent to %s", purpose, to)
    except Exception:
        logger.exception("Could not send the '%s' email to %s", purpose, to)