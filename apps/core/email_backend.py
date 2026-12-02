"""SMTP backend that tolerates self-signed certificates on internal mail relays.

The stock backend verifies the relay certificate, which fails on the internal
mail servers this platform is deployed against. Only the TLS context is relaxed;
connection handling, login and ``fail_silently`` are inherited.
"""

import smtplib
import ssl

from django.core.mail.backends.smtp import EmailBackend as SMTPEmailBackend


class EmailBackend(SMTPEmailBackend):
    def open(self):
        """Open the SMTP connection using an unverified SSL context."""
        if self.connection:
            return False

        ssl_context = ssl._create_unverified_context()
        try:
            if self.use_ssl:
                # Implicit TLS (port 465).
                self.connection = smtplib.SMTP_SSL(
                    self.host,
                    self.port,
                    context=ssl_context,
                    timeout=self.timeout,
                )
            else:
                # Plain connection upgraded with STARTTLS (port 587).
                self.connection = smtplib.SMTP(
                    self.host,
                    self.port,
                    timeout=self.timeout,
                )
                if self.use_tls:
                    self.connection.starttls(context=ssl_context)

            if self.username and self.password:
                self.connection.login(self.username, self.password)
            return True
        except Exception:
            if not self.fail_silently:
                raise
            return False
