// Every page loads the stylesheet and links back to the others.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";

const pages = readdirSync(new URL("../public", import.meta.url)).filter((f) => f.endsWith(".html"));

for (const page of pages) {
  test(`${page} loads styles and has the nav`, () => {
    const html = readFileSync(new URL(`../public/${page}`, import.meta.url), "utf8");
    assert.match(html, /<link rel="stylesheet" href="\/styles.css">/);
    assert.match(html, /<nav>/);
  });
}
