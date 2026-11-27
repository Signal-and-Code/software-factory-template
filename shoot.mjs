// Screenshots of the running app: node shoot.mjs <base-url> <out-dir> /path /other-path ...
// In the cloud it uses @sparticuz/chromium (installed with the agent's packages, no
// download per run); on your machine set CHROMIUM_PATH or have Playwright's browser installed.
import { mkdirSync } from "node:fs";
import { chromium } from "playwright-core";

const [base, out, ...paths] = process.argv.slice(2);
mkdirSync(out, { recursive: true });

let launch = { executablePath: process.env.CHROMIUM_PATH || undefined };
if (!process.env.CHROMIUM_PATH && process.platform === "linux") {
  const sparticuz = (await import("@sparticuz/chromium")).default;
  launch = { executablePath: await sparticuz.executablePath(), args: sparticuz.args, headless: true };
}
const browser = await chromium.launch(launch);
const page = await browser.newPage({ viewport: { width: 1280, height: 800 }, deviceScaleFactor: 2 });
for (const [i, path] of paths.entries()) {
  await page.goto(new URL(path, base).toString(), { waitUntil: "networkidle" });
  const file = `${out}/${String(i + 1).padStart(2, "0")}-${path.replace(/[^a-z0-9]+/gi, "-").replace(/^-|-$/g, "") || "home"}.png`;
  await page.screenshot({ path: file, fullPage: true });
  console.log(file);
}
await browser.close();
