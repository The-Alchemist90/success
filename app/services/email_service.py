from app.core.config import settings

_SUBJECTS = {
    "email_verification": {"fr": "Success : code de verification", "en": "Success: verification code"},
    "password_reset": {"fr": "Success : reinitialisation du mot de passe", "en": "Success: password reset"},
}
_BODIES = {
    "fr": "Votre code est {code}. Il expire dans {minutes} minutes. Ne le partagez avec personne.",
    "en": "Your code is {code}. It expires in {minutes} minutes. Do not share it with anyone.",
}


def send_code_email(to: str, purpose: str, code: str, language: str = "fr") -> None:
    """Sends a 6-digit code by email.

    DEVELOPMENT: the email is printed in the server console (no email provider needed yet).
    PRODUCTION: plug a real provider here (SMTP, Brevo, Resend...) later.
    """
    lang = language if language in ("fr", "en") else "fr"
    subject = _SUBJECTS[purpose][lang]
    body = _BODIES[lang].format(code=code, minutes=settings.code_ttl_minutes)

    if not settings.is_production:
        print("\n" + "=" * 60)
        print(f"[DEV EMAIL] To: {to}\n[DEV EMAIL] Subject: {subject}\n[DEV EMAIL] {body}")
        print("=" * 60 + "\n", flush=True)
        return

    raise NotImplementedError("Configure an email provider before going to production")