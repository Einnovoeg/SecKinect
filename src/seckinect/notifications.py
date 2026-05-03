"""Email alarm notifications."""

from __future__ import annotations

from dataclasses import dataclass
from email.message import EmailMessage
import os
import smtplib


class NotificationError(RuntimeError):
    """Raised when a notification provider fails."""


@dataclass
class EmailConfig:
    enabled: bool
    smtp_host: str
    smtp_port: int
    username: str
    sender: str
    recipient: str
    password_env: str
    use_tls: bool = True


class EmailNotifier:
    """Send concise trigger alerts through an SMTP account."""

    def __init__(self, config: EmailConfig):
        self.config = config

    def send_alarm(self, subject: str, body: str) -> None:
        if not self.config.enabled:
            return
        password = os.environ.get(self.config.password_env)
        if not password:
            raise NotificationError(f"SMTP password environment variable {self.config.password_env} is not set.")
        if not self.config.smtp_host or not self.config.recipient:
            raise NotificationError("SMTP host and recipient are required.")

        message = EmailMessage()
        message["Subject"] = subject
        message["From"] = self.config.sender or self.config.username
        message["To"] = self.config.recipient
        message.set_content(body)

        if self.config.use_tls:
            with smtplib.SMTP(self.config.smtp_host, self.config.smtp_port, timeout=20) as smtp:
                smtp.starttls()
                if self.config.username:
                    smtp.login(self.config.username, password)
                smtp.send_message(message)
        else:
            with smtplib.SMTP_SSL(self.config.smtp_host, self.config.smtp_port, timeout=20) as smtp:
                if self.config.username:
                    smtp.login(self.config.username, password)
                smtp.send_message(message)
