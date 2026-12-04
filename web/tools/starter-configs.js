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

// A paired runner's card (review A3212): settings to merge into its file, `merge` set, with no
// command. Not a file of its own, so tools/starter_configs.py leaves them out;
// cli/tests/test_dashboard_proposal.py merges each into a complete proposal and reads that.
const { runnerExistingOf: existingOf } = ctx.window.Maity;
const REPORTED = {
  // What a runner with mandatory local approval, an owner-wide grant, its own modes, efforts
  // and installs reports (GET /runners capabilities).
  "card-approval": {
    backend: "local", max_agents: 2, running: 0, targets: [],
    harnesses: [
      { id: "claude-code", modes: ["supervised"], default_mode: "supervised", models: ["opus"], efforts: [] },
      { id: "codex", modes: ["supervised", "interactive"], default_mode: "interactive", models: ["gpt-5.1-codex"], efforts: ["low", "high"] },
    ],
    projects: ["maintainer/maity"], repositories: ["github.com/oliver-zehentleitner/*"], require_local_approval: true,
    tools: [{ id: "claude-code", install: true, update: "daily" }, { id: "codex", install: true, update: "never" }],
  },
  // A report without require_local_approval (review A3213): it says nothing of it.
  "card-no-approval-key": {
    backend: "local", max_agents: 3, running: 0, targets: [],
    harnesses: [{ id: "claude-code", modes: ["supervised"], default_mode: "supervised", models: ["opus"], efforts: [] }],
    projects: ["maintainer/maity"], repositories: ["github.com/oliver-zehentleitner/maity"], tools: [],
  },
  // A runner whose file names no models for Claude Code (one from before models were
  // proposed): it takes none, and the card leaves that so (review A3213).
  "card-empty-models": {
    backend: "local", max_agents: 2, running: 0, targets: [],
    harnesses: [{ id: "claude-code", modes: ["supervised"], default_mode: "supervised", models: [], efforts: [] }],
    projects: ["maintainer/maity"], repositories: ["github.com/oliver-zehentleitner/maity"], require_local_approval: false, tools: [],
  },
  // A runner that has not reported yet.
  "card-unreported": null,
  // A runner that installs agy and keeps it current (review A3231), its Claude Code not managed:
  // the card keeps agy's install and update and writes none for Claude Code.
  "card-agy": {
    backend: "local", max_agents: 2, running: 0, targets: [],
    harnesses: [
      { id: "claude-code", modes: ["supervised"], default_mode: "supervised", models: ["opus"], efforts: [] },
      { id: "antigravity", modes: ["supervised"], default_mode: "supervised", models: [], efforts: ["high"] },
    ],
    projects: ["maintainer/maity"], repositories: ["github.com/oliver-zehentleitner/maity"], require_local_approval: false,
    tools: [{ id: "antigravity", install: true, update: "daily" }],
  },
};
// Review A3231 closure: a runner that reports install = false or update = "never" keeps them on
// its card, for agy and Codex alike, so a merge over a file with other values takes the
// runner's; Claude Code, which these report nothing for, gets neither key.
const POLICIES = { "false-daily": [false, "daily"], "true-never": [true, "never"], "false-never": [false, "never"], "true-daily": [true, "daily"] };
for (const [policy, [install, update]] of Object.entries(POLICIES)) {
  REPORTED["card-policy-" + policy] = {
    backend: "local", max_agents: 2, running: 0, targets: [],
    harnesses: ["claude-code", "codex", "antigravity"].map((id) => ({ id, modes: ["supervised"], default_mode: "supervised", models: [], efforts: [] })),
    projects: ["maintainer/maity"], repositories: ["github.com/oliver-zehentleitner/maity"], require_local_approval: false,
    tools: ["codex", "antigravity"].map((id) => ({ id, install, update })),
  };
}
// The tools ticked on each card: Claude Code and Codex unless named here.
const PICKED = { "card-agy": ["claude-code", "antigravity"] };
Object.keys(POLICIES).forEach((policy) => { PICKED["card-policy-" + policy] = ["claude-code", "codex", "antigravity"]; });
for (const [name, caps] of Object.entries(REPORTED)) {
  // The models as the card takes them (runners.js proposalOn): each advertised tool's list,
  // an empty one too.
  const models = Object.fromEntries((caps ? caps.harnesses : []).filter((t) => Array.isArray(t.models)).map((t) => [t.id, t.models]));
  for (const way of ["terminal", "service"]) {
    const config = generate("https://hub.example", CASES["two-projects"], way, {
      harnesses: PICKED[name] || ["claude-code", "codex"], git: CHOICES.complete.git, existing: existingOf(caps), models,
    });
    out[name + (way === "service" ? "-service" : "")] = { config, merge: true, way };
  }
}
process.stdout.write(JSON.stringify(out, null, 2) + "\n");
