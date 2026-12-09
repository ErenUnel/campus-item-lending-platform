"""Sends the registration code e-mail (FR-01).

With SMTP_HOST set, the code is sent over SMTP (STARTTLS on port 587, or implicit TLS when
SMTP_USE_SSL is true). Without SMTP_HOST, nothing is sent: the e-mail is printed to the
terminal that runs Flask, so the project can be run and demonstrated without a mail account.
"""

import smtplib
import ssl
import sys
from email.message import EmailMessage


class MailDeliveryError(RuntimeError):
    pass


def _message(sender, recipient, code, full_name, student_no, valid_minutes):
    message = EmailMessage()
    message["Subject"] = f"Campus Item Lending verification code: {code}"
    message["From"] = sender
    message["To"] = recipient
    message.set_content(
        f"Hello {full_name},\n\n"
        f"Your verification code is: {code}\n\n"
        f"Enter it on the registration page within {valid_minutes} minutes to create your "
        f"Campus Item Lending account (student number {student_no}).\n\n"
        "If you did not register, ignore this e-mail: no account is created without the code. "
        "Never share the code with anyone.\n"
    )
    return message


def create_code_sender(config):
    """Return send(recipient, code, full_name, student_no, valid_minutes) for the app config."""
    host = config.get("SMTP_HOST")
    if not host:
        print(
            "WARNING: SMTP_HOST is not set; verification codes are printed here instead of "
            "being e-mailed.",
            file=sys.stderr,
            flush=True,
        )

        def print_code(recipient, code, full_name, student_no, valid_minutes):
            print(
                f"[verification e-mail] to {recipient}: code {code} "
                f"(valid for {valid_minutes} minutes)",
                file=sys.stderr,
                flush=True,
            )

        return print_code

    port = int(config.get("SMTP_PORT") or 587)
    use_ssl = str(config.get("SMTP_USE_SSL", "")).lower() in ("1", "true", "yes")
    username = config.get("SMTP_USERNAME")
    password = config.get("SMTP_PASSWORD")
    sender = config.get("MAIL_FROM") or username
    if not sender:
        raise RuntimeError("Set MAIL_FROM (or SMTP_USERNAME) to send verification e-mails.")

    def send_code(recipient, code, full_name, student_no, valid_minutes):
        message = _message(sender, recipient, code, full_name, student_no, valid_minutes)
        context = ssl.create_default_context()
        try:
            if use_ssl:
                server = smtplib.SMTP_SSL(host, port, timeout=10, context=context)
            else:
                server = smtplib.SMTP(host, port, timeout=10)
            with server:
                if not use_ssl:
                    server.starttls(context=context)
                if username:
                    server.login(username, password or "")
                server.send_message(message)
        except (OSError, smtplib.SMTPException) as error:
            raise MailDeliveryError("The verification e-mail could not be sent.") from error

    return send_code
