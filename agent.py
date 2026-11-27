"""software-factory: ask for a change in Slack, get a pull request with screenshots.

  @factory add a dark mode toggle to settings
    -> clones your repo into this run's sandbox and runs a coding agent (opencode) on it
    -> runs your tests, starts the app, and screenshots the pages it changed
    -> pushes a branch, opens a PR, and replies in the thread with the screenshots
  A reply in the same thread ("@factory make the toggle smaller") updates the same PR.

Started by your Slack app's Events API webhook, or by hand:
  codiedev agents run software-factory --input '{"request": "add a dark mode toggle to settings"}'
"""

import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import time

import codiedev_agents as agents

import slack

TARGET_REPO = os.environ.get("TARGET_REPO", "bundle:demo-app")
CODING_MODEL = os.environ.get("CODING_MODEL") or os.environ.get("CODIEDEV_MODEL") or "anthropic/claude-sonnet-4.6"
TEST_COMMAND = os.environ.get("TEST_COMMAND", "npm test")
START_COMMAND = os.environ.get("START_COMMAND", "npm start")
INSTALL_COMMAND = os.environ.get("INSTALL_COMMAND", "")
PORT = int(os.environ.get("APP_PORT", "3000"))
DRY_RUN = os.environ.get("DRY_RUN") == "1"
TOKEN = os.environ.get("GITHUB_TOKEN", "")
HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(HERE, "node_modules", ".bin")


def sh(cmd, cwd, timeout=600, check=True, env=None) -> subprocess.CompletedProcess:
    # PWD too: some tools (opencode) read it instead of the real working directory.
    env = {**(env or os.environ), "PWD": cwd}
    res = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout, shell=isinstance(cmd, str), env=env, stdin=subprocess.DEVNULL)
    if check and res.returncode:
        out = (res.stdout + res.stderr)[-2000:]
        raise RuntimeError(f"{cmd if isinstance(cmd, str) else ' '.join(cmd[:3])} failed: {out.replace(TOKEN, '***') if TOKEN else out}")
    return res


# ---- 1. Work out what was asked, and where to answer ---------------------------

task = agents.input() or {}
req = agents.request()
if req:
    if not slack.verify(req):
        agents.respond({"error": "bad signature"}, status=401)
        agents.output({"rejected": "bad Slack signature"})
        raise SystemExit(0)
    if {k.lower(): v for k, v in req["headers"].items()}.get("x-slack-retry-num"):
        agents.output({"skipped": "Slack retry"})  # Slack resends if we're slow to answer; the first run has it
        raise SystemExit(0)

event = task.get("event") or {}
if event:
    if event.get("type") != "app_mention" or event.get("bot_id"):
        agents.output({"skipped": f"ignored {event.get('type')}"})
        raise SystemExit(0)
    if agents.state.get(f"event:{task.get('event_id')}"):
        agents.output({"skipped": "already handled"})
        raise SystemExit(0)
    agents.state.set(f"event:{task.get('event_id')}", True, ttl=86400)
    channel, thread_ts = event["channel"], event.get("thread_ts") or event["ts"]
    request = re.sub(r"<@[A-Z0-9]+>", "", event.get("text", "")).strip()
else:
    channel, thread_ts = task.get("channel", ""), task.get("thread", f"manual-{int(time.time())}")
    request = task.get("request", "")
if not request:
    raise SystemExit('Nothing asked. Mention the app with a request, or pass {"request": "..."}.')

key = f"thread:{channel}:{thread_ts}"
known = agents.state.get(key, {})
branch = known.get("branch") or "factory/" + (re.sub(r"[^a-z0-9]+", "-", request.lower()).strip("-")[:40] or "change") + f"-{int(time.time()) % 100000}"
agents.step("ack", lambda: slack.post(channel, thread_ts, ("Picking this up again on the same PR." if known else "On it. I'll reply here with a PR and screenshots.")) or True)

# ---- 2. Get the code ---------------------------------------------------------------

work = tempfile.mkdtemp(prefix="factory-")
repo_dir = os.path.join(work, "repo")
if TARGET_REPO.startswith("bundle:"):
    # The demo app ships inside this agent, so you can try everything before connecting a repo.
    shutil.copytree(os.path.join(HERE, TARGET_REPO.split(":", 1)[1]), repo_dir)
    sh(["git", "init", "-q", "-b", "main"], repo_dir)
    sh("git add -A && git -c user.name=factory -c user.email=factory@example.com commit -qm 'demo app'", repo_dir)
else:
    if TARGET_REPO.startswith("file:"):  # a local git remote, for testing pushes and follow-ups without GitHub
        url = TARGET_REPO[5:]
    else:
        url = f"https://x-access-token:{TOKEN}@github.com/{TARGET_REPO}.git" if TOKEN else f"https://github.com/{TARGET_REPO}.git"
    sh(["git", "clone", "--depth", "20", url, repo_dir], work)
    if known.get("branch"):
        sh(["git", "fetch", "--depth", "20", "origin", f"{branch}:{branch}"], repo_dir)
        sh(["git", "checkout", branch], repo_dir)
if not known.get("branch"):
    sh(["git", "checkout", "-q", "-b", branch], repo_dir)
if INSTALL_COMMAND:
    sh(INSTALL_COMMAND, repo_dir, timeout=900)

# ---- 3. Let the coding agent make the change ------------------------------------------

history = slack.thread(channel, thread_ts)
prompt = f"""You are working in a web app's repository. Make this change:

{request}

{"Earlier messages in this thread, for context:" + chr(10) + chr(10).join(history) if history else ""}

Rules:
- Make the smallest change that does what was asked, in the app's existing style.
- Keep the tests passing ({TEST_COMMAND}). Add a test if the change is testable.
- Don't commit; I'll do that.
- When you're done, write two files:
  .factory/pages.txt   the URL paths a reviewer should look at, one per line (for example /settings)
  .factory/summary.md  two or three sentences on what you changed and why, for the pull request
"""
if "OPENAI_BASE_URL" not in os.environ:
    raise SystemExit("No model gateway in this environment. Locally, run: codiedev exec -- codiedev agents run --local ...")
config = {
    "$schema": "https://opencode.ai/config.json", "autoupdate": False, "share": "disabled", "permission": "allow",
    "provider": {"codiedev": {"npm": "@ai-sdk/openai-compatible",
                              "options": {"baseURL": "{env:OPENAI_BASE_URL}", "apiKey": "{env:OPENAI_API_KEY}",
                                          # Counts the coding agent's model calls toward this run's cost.
                                          **({"headers": {"X-Codiedev-Run-Id": os.environ["CODIEDEV_RUN_ID"]}} if os.environ.get("CODIEDEV_RUN_ID", "local").startswith("local") is False else {})},
                              "models": {CODING_MODEL: {}}}},
}
os.makedirs(os.path.join(repo_dir, ".factory"), exist_ok=True)
with open(os.path.join(repo_dir, "opencode.json"), "w") as f:
    json.dump(config, f)
print(f"opencode ({CODING_MODEL}) on {TARGET_REPO}: {request}")
started = time.time()
code = sh([os.path.join(BIN, "opencode"), "run", *(["--print-logs"] if os.environ.get("FACTORY_DEBUG") else []), "--model", f"codiedev/{CODING_MODEL}", prompt], repo_dir, timeout=20 * 60, check=False)
print((code.stdout + code.stderr)[-3000:])
print(f"opencode finished in {time.time() - started:.0f}s")


def read(path: str, default: str = "") -> str:
    try:
        return open(os.path.join(repo_dir, path)).read().strip()
    except OSError:
        return default


summary = read(".factory/summary.md", "Made the requested change.")
pages = [p.strip() for p in read(".factory/pages.txt", "/").splitlines() if p.strip().startswith("/")][:4] or ["/"]
shutil.rmtree(os.path.join(repo_dir, ".factory"), ignore_errors=True)
os.remove(os.path.join(repo_dir, "opencode.json"))
changed = sh(["git", "status", "--porcelain"], repo_dir).stdout.strip()
if not changed:
    slack.post(channel, thread_ts, f"I couldn't make that change: the coding agent didn't edit any files.\n{summary}")
    agents.output({"request": request, "changed": False, "summary": summary})
    raise SystemExit(0)

# ---- 4. Test it, run it, look at it -------------------------------------------------

tests = sh(TEST_COMMAND, repo_dir, timeout=900, check=False) if TEST_COMMAND else None
tests_line = "no tests configured" if tests is None else ("tests passed" if tests.returncode == 0 else "tests FAILED")
print(tests_line + ("" if tests is None else "\n" + (tests.stdout + tests.stderr)[-1500:]))

server = subprocess.Popen(START_COMMAND, cwd=repo_dir, shell=True, env={**os.environ, "PORT": str(PORT)},
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
for _ in range(120):
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", PORT)) == 0:
            break
    time.sleep(1)
if os.path.exists("/usr/bin/apt-get") and not os.path.exists("/usr/lib/x86_64-linux-gnu/libnss3.so"):
    # The cloud sandbox is Debian without the libraries a browser needs; installing them takes a few seconds.
    sh("apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends libnss3", "/", timeout=300, check=False)
shots_dir = os.path.join(work, "shots")
shots = sh(["node", os.path.join(HERE, "shoot.mjs"), f"http://127.0.0.1:{PORT}", shots_dir, *pages], HERE, timeout=300, check=False)
os.killpg(server.pid, 15)
images = [l for l in shots.stdout.splitlines() if l.endswith(".png")]
if shots.returncode:
    print("screenshots failed:", (shots.stdout + shots.stderr)[-1500:])

# ---- 5. Open (or update) the pull request, and answer in the thread ---------------------

diffstat = sh(["git", "diff", "--stat"], repo_dir).stdout.strip().splitlines()[-1:] or [""]
git = ["git", "-c", "user.name=software-factory", "-c", "user.email=software-factory@users.noreply.github.com"]
sh([*git, "add", "-A"], repo_dir)
sh([*git, "commit", "-qm", request[:72]], repo_dir)

pr = known.get("pr")
if DRY_RUN or TARGET_REPO.startswith("bundle:"):
    print(f"[dry run] would push {branch} and {'update' if pr else 'open'} a PR on {TARGET_REPO}")
    print(sh(["git", "show", "--stat", "--format=%s", "HEAD"], repo_dir).stdout)
else:
    sh([*git, "push", "-q", "origin", branch], repo_dir)
    if not pr and not TARGET_REPO.startswith("file:"):
        import urllib.request
        api = lambda method, path, body=None: json.loads(urllib.request.urlopen(urllib.request.Request(
            f"https://api.github.com/repos/{TARGET_REPO}{path}", data=json.dumps(body).encode() if body else None, method=method,
            headers={"Authorization": f"Bearer {TOKEN}", "Accept": "application/vnd.github+json", "User-Agent": "software-factory"}), timeout=30).read())
        base = api("GET", "")["default_branch"]
        body = f"{summary}\n\nAsked in Slack: _{request}_\n\n{tests_line}. Opened by **software-factory** on Codiedev."
        pr = agents.step("pr", lambda: api("POST", "/pulls", {"title": request[:72], "head": branch, "base": base, "body": body})["html_url"])
agents.state.set(key, {"branch": branch, "pr": pr}, ttl=30 * 86400)

message = f"{summary}\n\n{tests_line} · {diffstat[0].strip()}" + (f"\nPR: {pr}" if pr else "") + "\nReply here with @factory to change it."
if images:
    slack.upload(channel, thread_ts, [(p, os.path.basename(p)) for p in images], message)
else:
    slack.post(channel, thread_ts, message + "\n(I couldn't take screenshots this time.)")

agents.output({"request": request, "branch": branch, "pr": pr, "tests": tests_line, "pages": pages, "screenshots": images, "summary": summary})
