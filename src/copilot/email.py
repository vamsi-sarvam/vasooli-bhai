"""Outbound email delivery for Vasooli Bhai analysis reports.

Sends HTML emails via SMTP (TLS/STARTTLS).  Supports:
  - Plain-text + HTML body (analysis report as formatted HTML)
  - Inline PNG chart attachments
  - CSV data attachments

Configuration (env vars / .env):
  EMAIL_ENABLED=true
  SMTP_HOST=smtp.gmail.com
  SMTP_PORT=587
  SMTP_USER=vasooli@sarvam.ai
  SMTP_PASSWORD=<app-password>
  SMTP_FROM=Vasooli Bhai <vasooli@sarvam.ai>
  SMTP_USE_TLS=true

Uses asyncio.to_thread so the synchronous smtplib call doesn't block
the event loop.
"""

from __future__ import annotations

import asyncio
import smtplib
from email import encoders
from email.mime.base import MIMEBase
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import TYPE_CHECKING

from copilot.logging_config import get_logger

if TYPE_CHECKING:
    from copilot.config import EmailSettings

log = get_logger(__name__)


def _markdown_to_html(text: str) -> str:
    """Very lightweight markdown → HTML converter (no external deps).

    Handles bold (*text*), headers (# Heading), horizontal rules (---/━━━),
    bullet lists (• or -), and newlines.  Good enough for analysis reports.
    """
    import re
    lines = text.split("\n")
    html_lines: list[str] = []
    in_ul = False

    for line in lines:
        # Horizontal rules
        if re.match(r"^[━─=\-]{3,}\s*$", line):
            if in_ul:
                html_lines.append("</ul>")
                in_ul = False
            html_lines.append("<hr>")
            continue

        # Headers
        if line.startswith("### "):
            if in_ul:
                html_lines.append("</ul>")
                in_ul = False
            html_lines.append(f"<h4>{line[4:]}</h4>")
            continue
        if line.startswith("## "):
            if in_ul:
                html_lines.append("</ul>")
                in_ul = False
            html_lines.append(f"<h3>{line[3:]}</h3>")
            continue
        if line.startswith("# "):
            if in_ul:
                html_lines.append("</ul>")
                in_ul = False
            html_lines.append(f"<h2>{line[2:]}</h2>")
            continue

        # Bullet list items (• or - or *)
        m = re.match(r"^[\s]*[•\-\*]\s+(.*)", line)
        if m:
            if not in_ul:
                html_lines.append("<ul>")
                in_ul = True
            item = m.group(1)
            # Bold: **text** or *text*
            item = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", item)
            item = re.sub(r"\*(.+?)\*", r"<em>\1</em>", item)
            html_lines.append(f"<li>{item}</li>")
            continue

        if in_ul:
            html_lines.append("</ul>")
            in_ul = False

        if not line.strip():
            html_lines.append("<br>")
            continue

        # Bold: **text** or *text*
        line = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", line)
        line = re.sub(r"\*(.+?)\*", r"<em>\1</em>", line)
        html_lines.append(f"<p>{line}</p>")

    if in_ul:
        html_lines.append("</ul>")

    body = "\n".join(html_lines)
    return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
  body {{font-family: -apple-system, Arial, sans-serif; font-size: 14px;
         color: #1a202c; max-width: 800px; margin: 0 auto; padding: 20px;}}
  h2, h3, h4 {{color: #1A6BFF; margin-top: 20px;}}
  hr {{border: none; border-top: 2px solid #e2e8f0; margin: 16px 0;}}
  p {{line-height: 1.6; margin: 4px 0;}}
  ul {{padding-left: 20px;}}
  li {{line-height: 1.8;}}
  .footer {{margin-top: 32px; padding-top: 12px; border-top: 1px solid #e2e8f0;
             font-size: 12px; color: #718096;}}
</style>
</head>
<body>
{body}
<div class="footer">Sent by Vasooli Bhai · Sarvam Collections Analytics</div>
</body>
</html>"""


def _send_smtp(
    *,
    settings: "EmailSettings",
    to: list[str],
    subject: str,
    body_text: str,
    body_html: str,
    chart_pngs: list[tuple[str, bytes]],   # [(filename, png_bytes), ...]
    csv_attachments: list[tuple[str, bytes]],  # [(filename, csv_bytes), ...]
) -> None:
    """Synchronous SMTP send — run via asyncio.to_thread."""
    msg = MIMEMultipart("mixed")
    msg["Subject"] = subject
    msg["From"] = settings.sender
    msg["To"] = ", ".join(to)

    # Multipart alternative: plain text + HTML
    alt = MIMEMultipart("alternative")
    alt.attach(MIMEText(body_text, "plain", "utf-8"))
    alt.attach(MIMEText(body_html, "html", "utf-8"))
    msg.attach(alt)

    # Inline chart images
    for fname, png_bytes in chart_pngs:
        img = MIMEImage(png_bytes, name=fname)
        img.add_header("Content-Disposition", "attachment", filename=fname)
        msg.attach(img)

    # CSV data attachments
    for fname, csv_bytes in csv_attachments:
        part = MIMEBase("text", "csv")
        part.set_payload(csv_bytes)
        encoders.encode_base64(part)
        part.add_header("Content-Disposition", "attachment", filename=fname)
        msg.attach(part)

    pw = settings.smtp_password.get_secret_value()
    if settings.smtp_use_tls:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=30) as smtp:
            smtp.ehlo()
            smtp.starttls()
            smtp.ehlo()
            if settings.smtp_user and pw:
                smtp.login(settings.smtp_user, pw)
            smtp.sendmail(settings.sender, to, msg.as_bytes())
    else:
        with smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=30) as smtp:
            if settings.smtp_user and pw:
                smtp.login(settings.smtp_user, pw)
            smtp.sendmail(settings.sender, to, msg.as_bytes())


async def send_report_email(
    *,
    settings: "EmailSettings",
    to: list[str],
    subject: str,
    body_text: str,
    chart_pngs: list[tuple[str, bytes]] | None = None,
    csv_attachments: list[tuple[str, bytes]] | None = None,
) -> dict[str, Any]:
    """Send an analysis report email.

    Args:
        settings:        EmailSettings (from config.Settings.email)
        to:              Recipient addresses
        subject:         Email subject line
        body_text:       Report body in markdown/plain text — auto-converted to HTML
        chart_pngs:      [(filename, png_bytes), ...] — chart images as attachments
        csv_attachments: [(filename, csv_bytes), ...] — data CSV attachments

    Returns:
        {"sent": True, "recipients": [...], "attachments": N}
    """
    if not settings.enabled:
        return {"error": "Email is disabled. Set EMAIL_ENABLED=true and configure SMTP_* vars."}

    body_html = _markdown_to_html(body_text)

    await asyncio.to_thread(
        _send_smtp,
        settings=settings,
        to=to,
        subject=subject,
        body_text=body_text,
        body_html=body_html,
        chart_pngs=chart_pngs or [],
        csv_attachments=csv_attachments or [],
    )

    log.info(
        "email.sent",
        to=to,
        subject=subject,
        charts=len(chart_pngs or []),
        csvs=len(csv_attachments or []),
    )
    return {
        "sent": True,
        "recipients": to,
        "subject": subject,
        "attachments": len(chart_pngs or []) + len(csv_attachments or []),
    }


# Needed for the type annotation on send_report_email return
from typing import Any  # noqa: E402
