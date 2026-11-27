# Software factory

A [Codiedev](https://codiedev.com) agent you talk to in Slack. Ask for a change,
and it codes it, tests it, screenshots it, and replies with a pull request.

```
you      @factory add a dark mode toggle to the settings page that remembers the choice
factory  On it. I'll reply here with a PR and screenshots.
factory  Added a Dark mode row to the settings page… · tests passed · PR #412
         [settings.png] [home.png]
you      @factory make it a proper switch instead of a button
factory  Picking this up again on the same PR. …
```

Each request runs in a fresh cloud sandbox:

1. clones your repo (or the thread's branch, for a follow-up)
2. runs a coding agent, Codie (Codiedev's harness, on [OpenCode](https://opencode.ai) or [pi](https://github.com/badlogic/pi-mono)), on a model your company approved
3. runs your tests, starts the app, and screenshots the pages the coding agent says it changed
4. pushes a branch, opens a PR, and replies in the Slack thread with the screenshots

A request on the demo app takes about a minute and costs about $0.12 in model
calls with Claude Sonnet 4.6.

Walkthrough: https://codiedev.com/templates/software-factory

## Try it without Slack or GitHub

It ships with a small demo app and works offline: no Slack token means it prints
its replies, and the demo app is never pushed anywhere.

```bash
npm i -g codiedev@latest
git clone https://github.com/Signal-and-Code/software-factory-template factory
cd factory
codiedev agents deploy
codiedev agents run software-factory --input '{"request": "add a dark mode toggle to the settings page"}'
```

To run it on your own machine instead: `npm ci`, `cp .env.example .env`, set
`CHROMIUM_PATH` to a Chromium or Chrome binary, then
`codiedev agents run --local --input '{"request": "…"}'`.

## Connect your repo and Slack

1. `codiedev agents secrets software-factory set TARGET_REPO=your-org/your-app GITHUB_TOKEN=github_pat_…`
   (a fine-grained token with Contents and Pull requests set to read and write, on that repo only)
2. Tell it how your app runs: `INSTALL_COMMAND`, `TEST_COMMAND`, `START_COMMAND`, `APP_PORT`.
3. `codiedev agents webhook software-factory` prints a URL.
4. Create the Slack app from `slack-app-manifest.yaml` with that URL, install it to
   your workspace, then set `SLACK_SIGNING_SECRET` and `SLACK_BOT_TOKEN`.
5. Invite `@factory` to a channel and ask it for something.

## Make it yours

| Change | Where |
|---|---|
| The coding model | `CODING_MODEL` (default: the agent's model) |
| The coding engine | `CODING_HARNESS`: `opencode` (default) or `pi` |
| What the coding agent is told | `prompt` in `agent.py` (add your conventions, or point it at your CLAUDE.md / AGENTS.md) |
| Which pages get screenshotted | The coding agent writes them to `.factory/pages.txt`; `shoot.mjs` takes them |
| Pages behind a login | Log in first in `shoot.mjs` with a test account from secrets |
| Ask before opening a PR | Add an `agents.request_approval()` before the push |

## Files

| File | What it does |
|---|---|
| `agent.py` | The whole flow: Slack event → clone → Codie → tests → screenshots → PR → reply |
| `slack.py` | Slack signature check, replies, thread history, and screenshot uploads |
| `shoot.mjs` | Playwright screenshots of the running app |
| `slack-app-manifest.yaml` | Creates the Slack app with the right permissions |
| `demo-app/` | A tiny app with a dashboard and a settings page, to try it on |
| `AGENTS.md` | The Codiedev agent reference, for your coding agent |
