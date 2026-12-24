"""Hands an accepted invoice to a mail catcher on this machine, and nowhere else."""

from email.message import EmailMessage
from smtplib import SMTP, SMTPException

from argus.domain.business.authority import ActionError
from argus.domain.email_address import email_valid


def deliver_local(port: int, recipient: str, xml: bytes, pdf: bytes) -> None:
    recipient = recipient.strip()
    if not email_valid(recipient) or not recipient.lower().endswith(
        (".test", ".example")
    ):
        raise ActionError("invalid_input", "invoice_local_recipient_required")
    message = EmailMessage()
    message["From"] = "Cuadrao <invoices@cuadrao.test>"
    message["To"] = recipient
    message["Subject"] = "Cuadrao"
    message.set_content("Cuadrao")
    message.add_attachment(
        pdf, maintype="application", subtype="pdf", filename="invoice.pdf"
    )
    message.add_attachment(
        xml, maintype="application", subtype="xml", filename="invoice.xml"
    )
    try:
        with SMTP("127.0.0.1", port, timeout=5) as mail:
            mail.send_message(message)
    except (OSError, SMTPException):
        raise ActionError("stale_version", "invoice_delivery_unavailable") from None
