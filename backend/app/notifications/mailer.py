"""Trimiterea efectivă prin SMTP; configurarea vine doar din mediu (app/core/config.py)."""

import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from app.core.config import get_settings


class MailError(Exception):
    pass


def smtp_configured() -> bool:
    s = get_settings()
    return bool(s.smtp_host and (s.smtp_from or s.smtp_user))


def sender_address() -> str:
    s = get_settings()
    return s.smtp_from or s.smtp_user or ""


def send_email(to: str, subject: str, body: str) -> None:
    """Trimite un mesaj text (UTF-8). Orice eroare de rețea/SMTP devine `MailError` cu text citibil."""
    s = get_settings()
    if not smtp_configured():
        raise MailError("Serverul SMTP nu este configurat (SMTP_HOST / SMTP_FROM în mediu)")
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = sender_address(), to, subject
    msg["Date"], msg["Message-ID"] = formatdate(localtime=True), make_msgid(domain="contahub.local")
    msg.set_content(body)
    try:
        if s.smtp_ssl:
            server: smtplib.SMTP = smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, timeout=s.smtp_timeout_seconds, context=ssl.create_default_context())
        else:
            server = smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=s.smtp_timeout_seconds)
        with server:
            server.ehlo()
            if s.smtp_starttls and not s.smtp_ssl:
                server.starttls(context=ssl.create_default_context())
                server.ehlo()
            if s.smtp_user and s.smtp_password:
                server.login(s.smtp_user, s.smtp_password)
            server.send_message(msg)
    except (smtplib.SMTPException, OSError) as exc:
        raise MailError(f"{type(exc).__name__}: {exc}"[:500]) from exc
