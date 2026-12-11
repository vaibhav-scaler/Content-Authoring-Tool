"""Tells an author by email and by Slack when their script is approved or sent back for changes, so they hear about it without opening the tool.

Nothing is sent unless it is switched on in backend/.env:

  Email   SMTP_HOST (and usually SMTP_PORT, SMTP_USER, SMTP_PASSWORD, SMTP_FROM; SMTP_TLS=starttls|ssl|none, default starttls)
  Slack   SLACK_BOT_TOKEN  (a bot with the users:read.email and chat:write scopes; the message goes to the person as a direct message)

Optional:
  APP_BASE_URL         the address of this tool, put in the message as a link
  NOTIFY_ENABLED=0     switches every message off at once
  NOTIFY_OVERRIDE_TO   send every email and Slack message to this one address instead (for a trial run: nobody else is messaged)

A message is sent from a background thread and a failure is only logged, so a mail server that is down never slows or breaks an approval."""
import json
import logging
import os
import re
import smtplib
import ssl
import threading
import urllib.error
import urllib.parse
import urllib.request
from email.message import EmailMessage

log = logging.getLogger("notify")

SLACK_API = "https://slack.com/api"


def _one_line(text: str, limit: int = 200) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()[:limit]


def enabled_channels() -> list:
    """Which of 'email' and 'slack' are set up right now."""
    if os.getenv("NOTIFY_ENABLED", "1").strip().lower() in ("0", "false", "no", "off"):
        return []
    out = []
    if os.getenv("SMTP_HOST", "").strip():
        out.append("email")
    if os.getenv("SLACK_BOT_TOKEN", "").strip():
        out.append("slack")
    return out


def compose(event: str, *, class_title: str, program: str, actor: str, note: str = "") -> dict:
    """The words of a message: {'subject', 'text'}. event is 'changes' or 'approved'."""
    title = _one_line(class_title, 120) or "your script"
    where = f" ({_one_line(program, 80)})" if program else ""
    who = _one_line(actor, 80)
    base = os.getenv("APP_BASE_URL", "").strip().rstrip("/")
    link = f"\n\nOpen it: {base}" if base else ""
    if event == "approved":
        subject = f"Approved: {title}"
        text = f"{who + ' approved' if who else 'Approved:'} {title}{where}. It is marked Good To Go.{link}"
    else:
        subject = f"Changes requested: {title}"
        reason = _one_line(note, 600)
        text = f"{who + ' asked' if who else 'Someone asked'} for changes on {title}{where}." + (f"\n\nWhat to change: {reason}" if reason else "") + link
    return {"subject": subject, "text": text}


def _send_email(to_email: str, subject: str, text: str) -> None:
    host = os.getenv("SMTP_HOST", "").strip()
    port = int(os.getenv("SMTP_PORT", "587") or 587)
    user = os.getenv("SMTP_USER", "").strip()
    password = os.getenv("SMTP_PASSWORD", "")
    sender = os.getenv("SMTP_FROM", "").strip() or user or "script-studio@localhost"
    mode = os.getenv("SMTP_TLS", "starttls").strip().lower()
    msg = EmailMessage()
    msg["Subject"] = _one_line(subject, 150)
    msg["From"] = _one_line(sender, 200)
    msg["To"] = _one_line(to_email, 200)
    msg.set_content(text)
    ctx = ssl.create_default_context()
    if mode == "ssl":
        server = smtplib.SMTP_SSL(host, port, timeout=15, context=ctx)
    else:
        server = smtplib.SMTP(host, port, timeout=15)
    with server:
        if mode == "starttls":
            server.starttls(context=ctx)
        if user:
            server.login(user, password)
        server.send_message(msg)


def _slack_call(method: str, token: str, *, params: dict = None, body: dict = None) -> dict:
    url = f"{SLACK_API}/{method}" + (f"?{urllib.parse.urlencode(params)}" if params else "")
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method="POST" if body is not None else "GET")
    req.add_header("Authorization", f"Bearer {token}")
    if data is not None:
        req.add_header("Content-Type", "application/json; charset=utf-8")
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode() or "{}")


def _slack_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _send_slack(to_email: str, subject: str, text: str) -> None:
    token = os.getenv("SLACK_BOT_TOKEN", "").strip()
    found = _slack_call("users.lookupByEmail", token, params={"email": to_email})
    if not found.get("ok"):
        raise RuntimeError(f"Slack could not find {to_email}: {found.get('error')}")
    sent = _slack_call("chat.postMessage", token, body={"channel": found["user"]["id"], "text": f"*{_slack_escape(subject)}*\n{_slack_escape(text)}"})
    if not sent.get("ok"):
        raise RuntimeError(f"Slack did not accept the message: {sent.get('error')}")


def deliver(to_email: str, subject: str, text: str) -> dict:
    """Send now, on every channel that is set up. Returns {channel: 'sent' | error text}. Never raises."""
    result = {}
    target = os.getenv("NOTIFY_OVERRIDE_TO", "").strip() or to_email
    for channel in enabled_channels():
        try:
            (_send_email if channel == "email" else _send_slack)(target, subject, text)
            result[channel] = "sent"
        except Exception as err:                                 # a mail server that is down must never break an approval
            log.warning("could not send the %s message about '%s': %s", channel, subject, err)
            result[channel] = f"failed: {_one_line(err, 160)}"
    return result


def notify_author(event: str, *, to_email: str, class_title: str, program: str = "", actor: str = "", note: str = "", background: bool = True):
    """Tell one person that their script was approved (event='approved') or sent back (event='changes').
    Does nothing when no channel is set up or there is no address. In the background by default."""
    if not to_email or "@" not in to_email or not enabled_channels():
        return None
    msg = compose(event, class_title=class_title, program=program, actor=actor, note=note)
    if not background:
        return deliver(to_email, msg["subject"], msg["text"])
    threading.Thread(target=deliver, args=(to_email, msg["subject"], msg["text"]), daemon=True, name="notify").start()
    return None
