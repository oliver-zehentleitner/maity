// Prints the Runners view's starter configurations for a few kinds of
// projects, with the command that writes each, as JSON: what
// tools/starter_configs.py hands to `maity-runner check`. Runs the catalog,
// js/i18n.js, js/dom.js and js/runners.js, in the page's order; generating
// them touches no DOM.
"use strict";

const fs = require("fs");
const path = require("path");
const vm = require("vm");

const WEB = path.resolve(__dirname, "..");
const ctx = { window: { Maity: { views: {} } }, JSON, String, Number, Date, Intl, Object, console };
ctx.window.window = ctx.window;
vm.createContext(ctx);
for (const file of ["js/i18n/en.js", "js/i18n.js", "js/dom.js", "js/runners.js"]) {
  vm.runInContext(fs.readFileSync(path.join(WEB, file), "utf8"), ctx, { filename: file });
}
const { runnerStarterConfig: generate, runnerConfigCommand: command } = ctx.window.Maity;

const repo = (url) => ({ url });
const CASES = {
  "one-project": [{ slug: "maity", full_name: "maintainer/maity", repository: repo("https://github.com/oliver-zehentleitner/maity") }],
  // A .git suffix, a trailing slash and a host in capitals, as a forge URL may come.
  "two-projects": [
    { slug: "maity", full_name: "maintainer/maity", repository: repo("https://github.com/oliver-zehentleitner/maity.git") },
    { slug: "sample", full_name: "maintainer/sample", repository: repo("https://GitHub.com/Example/sample-shop/") },
  ],
  "no-repository": [{ slug: "maity", full_name: "maintainer/maity", repository: null }],
  "no-project": [],
};

// The complete proposal (tsk-9s7wtctmpc67): every tool the dashboard offers, models a runner
// advertised, a git identity from an agent's profile, and repositories named twice or in a
// form the runner refuses, so `maity-runner check` sees every key the page can write.
CASES["complete"] = [
  ...CASES["two-projects"],
  { slug: "again", full_name: "maintainer/again", repository: repo("ssh://git@github.com/oliver-zehentleitner/maity") },
  { slug: "scp", full_name: "maintainer/scp", repository: repo("git@github.com:example/scp.git") },
];
const CHOICES = {
  "complete": {
    harnesses: ["claude-code", "codex", "antigravity"],
    models: { "claude-code": ["opus", "sonnet"], codex: ["gpt-5.1-codex"], antigravity: ["gemini-3-pro"] },
    git: { name: "Maity agents", email: "agents@example.org" },
  },
};

const out = {};
for (const [name, projects] of Object.entries(CASES)) {
  const config = generate("https://hub.example", projects, "terminal", CHOICES[name]);
  out[name] = { config, command: command(config) };
  // The service way's file, which replaces the one `maity-runner install` wrote.
  const service = generate("https://hub.example", projects, "service", CHOICES[name]);
  out[name + "-service"] = { config: service, command: command(service, "service"), way: "service" };
}
process.stdout.write(JSON.stringify(out, null, 2) + "\n");
