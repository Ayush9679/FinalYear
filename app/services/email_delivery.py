import asyncio
import smtplib
from email.message import EmailMessage

from app.core.config import Settings
from app.core.exceptions import AppError


class EmailDelivery:
    """Small provider-independent SMTP adapter; Mailpit is a local test target."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def send_account_link(self, recipient: str, subject: str, link: str) -> None:
        if self.settings.EMAIL_BACKEND == "disabled":
            raise AppError(503, "EMAIL_DELIVERY_UNAVAILABLE", "Email delivery is unavailable.")
        message = EmailMessage()
        message["From"] = self.settings.EMAIL_FROM
        message["To"] = recipient
        message["Subject"] = subject
        message.set_content(
            f"Use this one-time link to continue: {link}\n\nIf you did not request this, ignore this message."
        )
        try:
            await asyncio.to_thread(self._send, message)
        except (OSError, smtplib.SMTPException):
            raise AppError(
                503, "EMAIL_DELIVERY_UNAVAILABLE", "Email delivery is temporarily unavailable."
            ) from None

    def _send(self, message: EmailMessage) -> None:
        host = self.settings.EMAIL_HOST
        if not host:
            raise OSError("Email host is not configured")
        with smtplib.SMTP(host, self.settings.EMAIL_PORT, timeout=5) as client:
            if self.settings.EMAIL_USE_TLS:
                client.starttls()
            if self.settings.EMAIL_USERNAME and self.settings.EMAIL_PASSWORD:
                client.login(
                    self.settings.EMAIL_USERNAME, self.settings.EMAIL_PASSWORD.get_secret_value()
                )
            client.send_message(message)
