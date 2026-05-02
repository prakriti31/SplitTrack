"""Brevo SMTP sanity check — send a real test email.

This is a standalone CLI script. It does not require Docker, Mongo, or any
other service. It only needs Python 3 (stdlib) + your Brevo SMTP credentials.

    # Default: read creds from .env in the repo root, send to your own account
    python scripts/test_brevo.py --to you@example.com

    # Or override any value from the CLI
    python scripts/test_brevo.py \\
        --to you@example.com \\
        --host smtp-relay.brevo.com \\
        --port 587 \\
        --user 'your-brevo-login@smtp-brevo.com' \\
        --password 'xkeysib-...' \\
        --from no-reply@tracksplitai.com \\
        --from-name 'TrackSplitAI'

On success you'll see `OK: delivered to ...`. On failure you get a clear
reason (auth, sender not verified, connection timeout, etc.).
"""
from __future__ import annotations

import argparse
import os
import smtplib
import ssl
import sys
import time
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path


# --- .env loader (no python-dotenv needed) -------------------------------


def _load_dotenv(path: Path) -> dict[str, str]:
    """Minimal KEY=VALUE parser. Ignores comments and blank lines.

    Respects single and double quoting but does not try to handle shell
    expansion — values are taken literally.
    """
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        out[key] = val
    return out


# --- CLI ------------------------------------------------------------------


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--to", help="Recipient email (defaults to SMTP_FROM)")
    p.add_argument("--host", help="SMTP host (default: $SMTP_HOST)")
    p.add_argument("--port", type=int, help="SMTP port (default: $SMTP_PORT or 587)")
    p.add_argument("--user", help="SMTP username (default: $SMTP_USER)")
    p.add_argument("--password", help="SMTP password / API key (default: $SMTP_PASS)")
    p.add_argument("--from", dest="sender", help="From email (default: $SMTP_FROM)")
    p.add_argument("--from-name", help="From display name (default: $SMTP_FROM_NAME)")
    p.add_argument("--subject", default="TrackSplitAI - Brevo SMTP test")
    p.add_argument("--env-file", default=".env", help="Path to .env (default: .env)")
    p.add_argument("--insecure", action="store_true",
                   help="Skip TLS cert verification (debug only)")
    return p.parse_args()


def _resolve(args: argparse.Namespace) -> dict[str, str]:
    env = _load_dotenv(Path(args.env_file))
    # CLI > env file > os.environ > default
    def pick(cli, key, default=None):
        return cli or env.get(key) or os.environ.get(key) or default

    host = pick(args.host, "SMTP_HOST")
    port = args.port or int(env.get("SMTP_PORT") or os.environ.get("SMTP_PORT") or 587)
    user = pick(args.user, "SMTP_USER")
    password = pick(args.password, "SMTP_PASS")
    sender = pick(args.sender, "SMTP_FROM")
    from_name = pick(args.from_name, "SMTP_FROM_NAME", "TrackSplitAI")
    to = args.to or sender

    missing = [k for k, v in [("SMTP_HOST", host), ("SMTP_USER", user),
                              ("SMTP_PASS", password), ("SMTP_FROM", sender)] if not v]
    if missing:
        sys.exit(f"error: missing required config: {', '.join(missing)}")
    if password.startswith("your-") or "placeholder" in password:
        sys.exit("error: SMTP_PASS looks like the template placeholder — fill in a real value")
    if not to:
        sys.exit("error: need either --to or SMTP_FROM to know who to deliver to")
    return {"host": host, "port": port, "user": user, "password": password,
            "sender": sender, "from_name": from_name, "to": to}


# --- Build + send --------------------------------------------------------


def _build_msg(sender: str, from_name: str, to: str, subject: str) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = f"{from_name} <{sender}>" if from_name else sender
    msg["To"] = to
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain="tracksplitai.com")

    text_body = (
        "This is a test email from TrackSplitAI.\n\n"
        "If you can read this, your Brevo SMTP integration is working.\n"
        f"Sent at: {time.strftime('%Y-%m-%d %H:%M:%S %Z')}\n"
    )
    html_body = f"""\
<html>
  <body style="font-family:-apple-system,Inter,sans-serif;background:#0b0e14;color:#f4f5f7;margin:0;padding:40px 20px;">
    <div style="max-width:520px;margin:0 auto;background:#11151d;border:1px solid rgba(255,255,255,0.08);border-radius:16px;padding:32px;">
      <div style="display:inline-block;width:28px;height:28px;border-radius:8px;
                  background:linear-gradient(135deg,#10b981,#22d3ee);vertical-align:middle;"></div>
      <span style="font-size:18px;font-weight:600;margin-left:10px;
                   background:linear-gradient(90deg,#10b981,#22d3ee);
                   -webkit-background-clip:text;color:transparent;">TrackSplit<strong>AI</strong></span>
      <h2 style="margin-top:24px;color:#f4f5f7;">SMTP test delivered</h2>
      <p style="color:#c3c9d6;line-height:1.6;">
        This is a test email sent from the <code style="color:#34d399;">scripts/test_brevo.py</code>
        utility. If you received it, your Brevo SMTP configuration is working.
      </p>
      <p style="color:#8b93a7;font-size:12px;margin-top:20px;">Sent at {time.strftime('%Y-%m-%d %H:%M:%S %Z')}</p>
    </div>
  </body>
</html>
"""
    msg.set_content(text_body)
    msg.add_alternative(html_body, subtype="html")
    return msg


def _send(cfg: dict, msg: EmailMessage, insecure: bool) -> None:
    print(f"  connecting to {cfg['host']}:{cfg['port']} ...")
    t0 = time.time()
    try:
        with smtplib.SMTP(cfg["host"], cfg["port"], timeout=20) as s:
            s.set_debuglevel(0)  # flip to 1 if you want the raw SMTP conversation
            s.ehlo()
            ctx = ssl._create_unverified_context() if insecure else ssl.create_default_context()
            s.starttls(context=ctx)
            s.ehlo()
            print(f"  TLS up, logging in as {cfg['user']} ...")
            s.login(cfg["user"], cfg["password"])
            print(f"  authenticated, sending ...")
            refused = s.send_message(msg)
            if refused:
                print(f"WARN: some recipients were refused: {refused}")
    except smtplib.SMTPAuthenticationError as e:
        sys.exit(f"AUTH FAILED: {e.smtp_code} {e.smtp_error!r}\n"
                 f"  * Check SMTP_USER matches the exact Brevo login (often '<digits>@smtp-brevo.com').\n"
                 f"  * Check SMTP_PASS is the generated SMTP *key*, not your account password.")
    except smtplib.SMTPSenderRefused as e:
        sys.exit(f"SENDER REFUSED: {e.smtp_code} {e.smtp_error!r}\n"
                 f"  * Brevo requires the sender email ({cfg['sender']}) to be verified first.\n"
                 f"  * Add + verify it in: Senders & IP -> Senders.")
    except smtplib.SMTPRecipientsRefused as e:
        sys.exit(f"RECIPIENT REFUSED: {e.recipients!r}")
    except smtplib.SMTPConnectError as e:
        sys.exit(f"CONNECT FAILED: {e}\n  * Firewall? Is port {cfg['port']} egress allowed?")
    except (TimeoutError, OSError) as e:
        sys.exit(f"NETWORK ERROR: {e}")
    print(f"OK: delivered to {cfg['to']} in {time.time() - t0:.2f}s")
    print("  Check your inbox (and spam). Brevo usually delivers within a few seconds.")
    print(f"  Message-ID: {msg['Message-ID']}")


def main() -> None:
    args = _parse_args()
    cfg = _resolve(args)
    print(f"TrackSplitAI - Brevo SMTP test")
    print(f"  From: {cfg['from_name']} <{cfg['sender']}>")
    print(f"  To:   {cfg['to']}")
    msg = _build_msg(cfg["sender"], cfg["from_name"], cfg["to"], args.subject)
    _send(cfg, msg, args.insecure)


if __name__ == "__main__":
    main()
