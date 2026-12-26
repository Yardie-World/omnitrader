import logging

from app.config import get_settings
from app.utils.security import mask_secret

logger = logging.getLogger(__name__)


class NotificationService:
    def __init__(self) -> None:
        self.settings = get_settings()
        self.email_enabled = bool(self.settings.SMTP_HOST)

    async def send_email(self, to: str, subject: str, body: str) -> bool:
        if not self.email_enabled:
            logger.info("Email not configured; would send to %s: %s", to, subject)
            return False
        try:
            import smtplib
            from email.mime.text import MIMEText

            msg = MIMEText(body, "plain", "utf-8")
            msg["From"] = self.settings.SMTP_FROM
            msg["To"] = to
            msg["Subject"] = subject
            with smtplib.SMTP(self.settings.SMTP_HOST, self.settings.SMTP_PORT) as server:
                server.starttls()
                if self.settings.SMTP_USER:
                    server.login(self.settings.SMTP_USER, self.settings.SMTP_PASS)
                server.send_message(msg)
            return True
        except Exception as exc:  # pragma: no cover
            logger.error("Failed to send email: %s", mask_secret(str(exc)))
            return False

    async def send_telegram(self, chat_id: str, message: str) -> bool:
        chat_id = chat_id or self.settings.TELEGRAM_CHAT_ID
        token = self.settings.TELEGRAM_BOT_TOKEN
        if not (token and chat_id):
            logger.info("Telegram not configured: %s", message[:80])
            return False
        try:
            import httpx

            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(
                    f"https://api.telegram.org/bot{token}/sendMessage",
                    json={"chat_id": chat_id, "text": message},
                )
            return resp.status_code == 200
        except Exception as exc:  # pragma: no cover
            logger.error("Telegram send failed: %s", mask_secret(str(exc)))
            return False

    async def notify(self, subject: str, body: str) -> None:
        """Fan-out to every configured channel."""
        await self.send_email(self.settings.SMTP_FROM, subject, body)
        await self.send_telegram("", f"{subject}\n{body}")
