"""Slack: check the request really came from Slack, read the thread, reply,
and upload screenshots. Needs SLACK_BOT_TOKEN and SLACK_SIGNING_SECRET from
your Slack app (slack-app-manifest.yaml creates it). Without a bot token, or
with DRY_RUN=1, messages are printed instead of sent."""

import hashlib
import hmac
import json
import os
import time
import urllib.parse
import urllib.request

TOKEN = os.environ.get("SLACK_BOT_TOKEN", "")
OFFLINE = not TOKEN or os.environ.get("DRY_RUN") == "1"


def verify(req: dict) -> bool:
    """Slack signs every request: v0=HMAC_SHA256(signing secret, "v0:<timestamp>:<body>")."""
    secret = os.environ.get("SLACK_SIGNING_SECRET")
    if not secret:
        return True  # not set up yet: manual and local runs
    h = {k.lower(): v for k, v in req["headers"].items()}
    ts = h.get("x-slack-request-timestamp", "0")
    if abs(time.time() - int(ts)) > 300:
        return False
    mine = "v0=" + hmac.new(secret.encode(), f"v0:{ts}:{req['body']}".encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(mine, h.get("x-slack-signature", ""))


def call(method: str, payload: dict) -> dict:
    req = urllib.request.Request(f"https://slack.com/api/{method}", data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json; charset=utf-8", "Authorization": f"Bearer {TOKEN}"})
    with urllib.request.urlopen(req, timeout=30) as res:
        out = json.loads(res.read())
    if not out.get("ok"):
        raise RuntimeError(f"Slack {method}: {out.get('error')}")
    return out


def post(channel: str, thread_ts: str, text: str) -> None:
    if OFFLINE:
        print(f"[slack {channel} thread {thread_ts}] {text}")
        return
    call("chat.postMessage", {"channel": channel, "thread_ts": thread_ts, "text": text, "unfurl_links": False})


def thread(channel: str, thread_ts: str) -> list[str]:
    """Earlier messages in the thread, so a follow-up has the context."""
    if OFFLINE or not channel:
        return []
    q = urllib.parse.urlencode({"channel": channel, "ts": thread_ts, "limit": 30})
    req = urllib.request.Request(f"https://slack.com/api/conversations.replies?{q}", headers={"Authorization": f"Bearer {TOKEN}"})
    with urllib.request.urlopen(req, timeout=30) as res:
        msgs = json.loads(res.read()).get("messages", [])
    return [f"{'bot' if m.get('bot_id') else 'person'}: {m.get('text', '')}" for m in msgs]


def upload(channel: str, thread_ts: str, files: list[tuple[str, str]], comment: str) -> None:
    """Uploads (path, title) images into the thread with one message."""
    if OFFLINE:
        print(f"[slack {channel} thread {thread_ts}] {comment}\n  + " + "\n  + ".join(f"{t} ({p})" for p, t in files))
        return
    done = []
    for path, title in files:
        size = os.path.getsize(path)
        q = urllib.parse.urlencode({"filename": os.path.basename(path), "length": size})
        req = urllib.request.Request(f"https://slack.com/api/files.getUploadURLExternal?{q}", headers={"Authorization": f"Bearer {TOKEN}"})
        with urllib.request.urlopen(req, timeout=30) as res:
            slot = json.loads(res.read())
        if not slot.get("ok"):
            raise RuntimeError(f"Slack files.getUploadURLExternal: {slot.get('error')}")
        with open(path, "rb") as f:
            urllib.request.urlopen(urllib.request.Request(slot["upload_url"], data=f.read(), method="POST"), timeout=60)
        done.append({"id": slot["file_id"], "title": title})
    call("files.completeUploadExternal", {"files": done, "channel_id": channel, "thread_ts": thread_ts, "initial_comment": comment})
