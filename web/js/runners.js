// (8) Runners (/runners): the small services on the operator's own
// machines that start agents for the projects they are allowed in
// (docs/api.md §15). The hub never starts anything itself; a runner does,
// within what its own configuration allows. This view pairs a runner (the
// line shown once, with the starter configuration and the steps that make
// it start), lists them in plain words, and renames, revokes, re-pairs and
// removes them; on one's own runner's card, Edit projects allows it in or detaches it from
// the projects one administers, all in one place. What a runner advertises is data and
// rendered as text.
// Pair a runner is one button at the head that opens the pairing form, as Join an agent opens
// its panel (tsk-raghxwjf3e0e): closed by default, open at once at /runners/pair (the "+"
// menu's Runner, the project's "Pair one" link) and while no runner is paired yet. The address
// follows what the person does with it (/runners/pair open, /runners closed).
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append, clear, formatAgo, formatTime } = M.dom;

  const PRESENCE_MS = 30000;
  // A runner's name follows the rule for handles.
  const NAME_PATTERN = M.dom.NAME_RULES.handle.pattern;
  const NAME = M.dom.NAME_RULES.handle.test;
  // Read when shown: the rule's text is the catalog's (a getter in dom.js).
  const nameRule = () => M.dom.NAME_RULES.handle.text;
  // The runner and the CLI its agents use, two packages on PyPI: maity-runner brings the
  // runner's own commands, maity the agents' CLI.
  const CLI_INSTALL = "pipx install maity-runner && pipx install maity";
  const CONFIG_PATH = "~/.config/maity-runner/runner.toml";
  // The service way (`maity-runner install`, cli/runner/src/maity_runner/install.py): its fixed
  // paths, the home of the user it makes, and where the runner keeps the tools it installs.
  // A command as maity-runner starts in `/` (`cd / &&`), or Claude Code in that user's home:
  // sudo keeps the caller's directory, which maity-runner may not enter (Ubuntu's 0750
  // homes), and Claude Code would ask to trust it (web/context/runners.md).
  const SERVICE = {
    config: "/etc/maity-runner/runner.toml",
    home: "/var/lib/maity-runner",
    state: "/var/lib/maity-runner/state",
    workspaces: "/var/lib/maity-runner/workspaces",
    packages: "sudo apt install tmux socat bubblewrap git pipx",
    // `postgresql` brings the server's programs; the cluster apt makes and starts with them is
    // not what a project's scripts use (they start their own), so it is stopped (review A2146).
    checks: "sudo apt install make python3-venv python3-dev build-essential postgresql && sudo systemctl disable --now postgresql",
    cli: "sudo pipx install --global maity-runner && sudo pipx install --global maity",
    start: "sudo systemctl restart maity-runner",
    stop: "sudo systemctl stop maity-runner",
    // The unit's state and the runner's log (docs/runners.md, step 5).
    status: "systemctl status maity-runner",
    log: "journalctl -u maity-runner",
    // The system journal is read by root and a few groups only (journalctl(1)): a person with
    // sudo but outside them sees no entry of the service. sudo then, and no pager as root.
    logSudo: "sudo journalctl -u maity-runner --no-pager",
    check: "cd / && sudo -u maity-runner -H maity-runner check --config /etc/maity-runner/runner.toml",
    versions: "sudo ls /var/lib/maity-runner/.local/share/maity-runner/tools/claude-code/versions",
    login: "sudo -u maity-runner -H sh -c 'cd && exec /var/lib/maity-runner/.local/share/maity-runner/tools/claude-code/versions/<version>/bin/claude'",
    codexVersions: "sudo ls /var/lib/maity-runner/.local/share/maity-runner/tools/codex/versions",
    codexLogin: "sudo -u maity-runner -H sh -c 'cd && exec /var/lib/maity-runner/.local/share/maity-runner/tools/codex/versions/<version>/codex/bin/codex login'",
    agyVersions: "sudo ls /var/lib/maity-runner/.local/share/maity-runner/tools/antigravity/versions",
    agyLogin: "sudo -u maity-runner -H sh -c 'cd && exec /var/lib/maity-runner/.local/share/maity-runner/tools/antigravity/versions/<version>/bin/agy'",
    // gh where it is missing (docs/runners.md, step 7): optional, and a line of its own like
    // every command of the steps.
    forgeInstall: "sudo apt install gh",
    forge: "cd / && sudo -u maity-runner -H gh auth login",
    forgeGit: "cd / && sudo -u maity-runner -H gh auth setup-git",
    // A re-pair: the runner's credential moved aside, since `pair` refuses while one is there.
    aside: "sudo -u maity-runner mv /var/lib/maity-runner/state/credential /var/lib/maity-runner/state/credential.old",
  };
  // The terminal way's re-pair: the default state directory's credential moved aside.
  const TERMINAL_ASIDE = "mv ~/.local/state/maity-runner/credential ~/.local/state/maity-runner/credential.old";
  // The terminal way's check and start. Every command of the pairing steps is a line of its
  // own with a copy button, never inside a sentence: a copy must not take the sentence's
  // punctuation along (web/context/runners.md). On macOS caffeinate keeps the Mac awake
  // while serve runs (docs/runners.md, macOS).
  const TERMINAL = {
    check: "maity-runner check",
    serve: "maity-runner serve",
    serveMac: "caffeinate -i maity-runner serve",
  };

  // ---- plain words for what a runner advertises (shared with Project → Runners)

  const TOOLS = {
    "claude-code": "Claude Code", codex: "Codex", opencode: "OpenCode", antigravity: "Antigravity",
    pi: "pi", hermes: "Hermes",
    kimi: "Kimi Code", cline: "Cline", omp: "oh-my-pi", get stub() { return M.t("runners.tool.stub"); },
  };
  const toolName = (id) => (Object.hasOwn(TOOLS, id) ? TOOLS[id] : id);
  const MODES = {
    get interactive() { return M.t("runners.mode.interactive"); },
    get supervised() { return M.t("runners.mode.supervised"); },
  };
  // Names in a sentence: "a, b, c" in English, in the catalog's language.
  const names = (list) => M.fmt.list(list);

  // local: one machine; ssh: hosts; k8s: a pool of pods.
  function backendLabel(runner) {
    const c = runner.capabilities;
    if (!c) return M.t("runners.backend.unreported");
    const targets = names((c.targets || []).map((t) => t.name));
    if (c.backend === "local") return M.t("runners.backend.local");
    if (c.backend === "ssh") return M.t("runners.backend.ssh", { targets });
    if (c.backend === "k8s") return M.t("runners.backend.k8s", { targets });
    return c.backend;
  }

  function presenceText(runner) {
    if (runner.removed_at) return M.t("runners.presence.removed", { ago: formatAgo(runner.removed_at) });
    if (runner.credential_state === "revoked") return M.t("runners.presence.revoked");
    if (runner.credential_state === "none") return M.t("runners.presence.unpaired");
    if (runner.presence === "online") return M.t("runners.presence.online");
    const away = runner.presence === "away";
    if (!runner.last_seen_at) return away ? M.t("runners.presence.away_never") : M.t("runners.presence.offline_never");
    const ago = formatAgo(runner.last_seen_at);
    return away ? M.t("runners.presence.away_seen", { ago }) : M.t("runners.presence.offline_seen", { ago });
  }

  const presenceClass = (runner) => (runner.credential_state !== "active" || runner.removed_at ? "revoked" : (runner.presence || "offline"));

  // "Agents on this machine run as user oliver, with the runner, together."
  function isolationSentence(runner, target) {
    const name = runner.capabilities.backend === "local" ? runner.name : target.name;
    const iso = target.isolation || {};
    if (iso.kind === "shared_user") {
      const user = iso.user || "?";
      return iso.runner_separate ? M.t("runners.isolation.shared_separate", { name, user }) : M.t("runners.isolation.shared", { name, user });
    }
    if (iso.kind === "own_user") return M.t("runners.isolation.own_user", { name });
    if (iso.kind === "pod") return M.t("runners.isolation.pod", { name });
    return M.t("runners.isolation.unreported", { name, kind: iso.kind || "unknown" });
  }

  function targetLine(runner, target) {
    const c = runner.capabilities;
    let line = M.t("runners.target.running", { running: target.running, count: target.max_agents });
    if (target.reachable === false) {
      line = target.unreachable_since ? M.t("runners.target.unreachable_since", { line, ago: formatAgo(target.unreachable_since) })
        : M.t("runners.target.unreachable", { line });
    }
    if (c.backend === "local") return line;
    return c.backend === "ssh" ? M.t("runners.target.host", { name: target.name, line }) : M.t("runners.target.pool", { name: target.name, line });
  }

  // Why a tool the runner lists is offered to no placement: its reason (§15.3) in words. A tool
  // the runner installs itself (§15.16, `capabilities.tools`) is not found while its install
  // runs or after it failed: that is said instead of "not installed" (review A2146).
  function unavailableText(runner, tool) {
    const values = { tool: toolName(tool.id), runner: runner.name, reason: tool.reason };
    const managed = tool.reason === "binary_not_found"
      ? ((runner.capabilities && runner.capabilities.tools) || []).find((t) => t.id === tool.id) : null;
    if (managed && managed.state === "installing") return M.t("runners.tool.installing", values);
    if (managed && managed.state === "failed") {
      return M.t("runners.tool.install_failed", Object.assign({}, values, { reason: managed.reason || "?" }));
    }
    return tool.reason === "binary_not_found" ? M.t("runners.tool.not_installed", values)
      : tool.reason === "version_failed" ? M.t("runners.tool.no_version", values)
        : tool.reason === "login_needed" ? M.t("runners.tool.login_needed", values)
          : tool.reason ? M.t("runners.tool.unavailable_reason", values) : M.t("runners.tool.unavailable", values);
  }

  function toolLine(runner, tool) {
    if (tool.available === false) return h("li", { class: "unavailable" }, unavailableText(runner, tool));
    const bounds = tool.confinement === "allowlist" ? M.t("runners.tool.allowlist")
      : tool.confinement === "pod" ? M.t("runners.tool.pod")
        : tool.confinement === "none" ? M.t("runners.tool.tests_only") : tool.confinement;
    // `sandbox` (codex): the OS sandbox is the whole boundary, so its state is the sentence.
    const kept = tool.confinement === "sandbox"
      ? (tool.sandbox === "on" ? M.t("runners.tool.sandbox_on") : M.t("runners.tool.sandbox_off"))
      : tool.sandbox === "on" ? M.t("runners.tool.sandboxed", { bounds }) : bounds;
    const parts = [kept,
      // "; or ": a mode's own words hold a comma.
      (tool.modes || []).map((m) => (Object.hasOwn(MODES, m) ? MODES[m] : m)).join(M.t("runners.tool.or"))];
    if ((tool.models || []).length) parts.push(M.t("runners.tool.models", { models: names(tool.models) }));
    return h("li", null, h("strong", null, toolName(tool.id)), (tool.version ? " " + tool.version : "") + " · " + parts.join(" · "));
  }

  // Whole sentences, one each: an empty list has a sentence of its own rather than a word put
  // into the list's place ("allows the projects none").
  function allows(c) {
    return [
      (c.projects || []).length ? M.t("runners.caps.projects", { projects: names(c.projects) }) : M.t("runners.caps.projects_none"),
      (c.repositories || []).length ? M.t("runners.caps.repositories", { repositories: names(c.repositories) })
        : M.t("runners.caps.repositories_none"),
      c.require_local_approval ? M.t("runners.caps.approval") : null,
    ].filter(Boolean).join(" ");
  }

  // What a runner can do, in words: hosts or pools, tools, how agents are kept apart.
  function capabilities(runner) {
    const c = runner.capabilities;
    if (!c) return h("p", { class: "muted" }, M.t("runners.caps.unreported"));
    return h("div", { class: "runner-caps" },
      h("ul", { class: "runner-targets" }, (c.targets || []).map((t) => h("li", null, targetLine(runner, t)))),
      h("h4", null, M.t("runners.caps.tools")),
      (c.harnesses || []).length ? h("ul", { class: "runner-tools" }, c.harnesses.map((t) => toolLine(runner, t)))
        : h("p", { class: "muted" }, M.t("runners.caps.no_tools")),
      h("h4", null, M.t("runners.caps.isolation")),
      h("ul", { class: "runner-isolation" }, (c.targets || []).map((t) => h("li", null, isolationSentence(runner, t)))),
      h("p", { class: "muted" }, allows(c)));
  }

  // A runner card's head, the same on Runners and a project's Settings → Runners: its presence
  // dot, name, presence in words, backend and version.
  function head(runner) {
    return h("header", null,
      h("span", { class: "dot " + presenceClass(runner) }),
      h("h3", null, runner.name),
      h("span", { class: "presence " + presenceClass(runner) }, presenceText(runner)),
      h("span", { class: "muted" }, " · " + backendLabel(runner) + (runner.version ? " · " + runner.version : "")));
  }

  M.runnerWords = { toolName, backendLabel, presenceText, presenceClass, capabilities, head, isolationSentence, unavailableText, MODES };

  // ---- the proposed configuration -------------------------------------------

  // The file's text stays English: it is the runner's configuration, which
  // tools/starter_configs.py checks as written, not words of the page.
  // From what the dashboard knows: this hub, the projects the human
  // administers with their repositories, their agents' git identities. No
  // secret: the credential comes from the pairing line and is written by
  // maity-runner pair or install; the logins stay with the agents' user.
  // A TOML basic string: quote, backslash, control characters and DEL
  // escaped; a lone surrogate, which TOML cannot carry, becomes U+FFFD.
  const q = (s) => "\"" + String(s).replace(/[\ud800-\udbff](?![\udc00-\udfff])|(?<![\ud800-\udbff])[\udc00-\udfff]/g, "\ufffd")
    .replace(/["\\\u0000-\u001f\u007f]/g, (c) => (c === "\"" || c === "\\" ? "\\" + c : "\\u" + c.charCodeAt(0).toString(16).padStart(4, "0"))) + "\"";

  // The proposal is the complete file (tsk-9s7wtctmpc67): the identity the agents commit as,
  // a grant for each repository, the tools the person picks with their models, max_agents
  // and, on the service way, install's paths. Every key is one the runner reads
  // (cli/runner/src/maity_runner/config.py, which refuses unknown keys), and
  // tools/starter_configs.py loads each case with `maity-runner check`.
  // `way` "service": the file replaces the one `maity-runner install` wrote, so it
  // keeps install's state_dir (where install paired) and workspaces, and the runner
  // installs and updates the tools it has an installer for (web/context/runners.md).
  // The tools a proposal offers: the harnesses the runner runs unattended with a sandbox or a
  // command allowlist of its own. OpenCode is left out: it has no sandbox, and docs/runners.md
  // asks for an OS user of its own for it, which the service's single layout is not.
  const HARNESS_CHOICES = ["claude-code", "codex", "antigravity"];
  // The tools the runner has an installer for (cli/runner/src/maity_runner/installers.py,
  // INSTALLERS): `install` or `update` on any other harness is refused.
  const INSTALLERS = ["claude-code", "codex", "opencode", "antigravity"];
  const DEFAULT_MODELS = { "claude-code": ["opus", "sonnet"] };
  const MAX_AGENTS = 4; // agents at once: the runner's own default, written out to be seen and changed
  // config.py REPOSITORY without the owner-wide `*`: host/owner/name after normalising.
  const REPOSITORY = /^[a-z0-9.-]+(:[0-9]+)?\/[A-Za-z0-9._-]+\/[A-Za-z0-9._-]+$/;

  // A project's repository URL as the runner names it (config.py normalise_repository): scheme
  // and user dropped, trailing `/` and `.git` stripped, host lowercased. null where that is no
  // host/owner/name, which the runner would refuse: such a repository is left out.
  function repositoryOf(url) {
    let rest = String(url).trim();
    const scheme = rest.indexOf("://");
    if (scheme !== -1) rest = rest.slice(scheme + 3);
    rest = rest.replace(/\/+$/, "");
    if (rest.endsWith(".git")) rest = rest.slice(0, -4).replace(/\/+$/, "");
    const slash = rest.indexOf("/");
    const host = (slash === -1 ? rest : rest.slice(0, slash));
    const name = host.slice(host.lastIndexOf("@") + 1).toLowerCase() + (slash === -1 ? "" : "/" + rest.slice(slash + 1));
    return REPOSITORY.test(name) ? name : null;
  }

  // What config.py's _git_name and _git_email take: printable as Python's str.isprintable()
  // (no control, format, private, unassigned or separator character but the ASCII space),
  // a name of 1 to 200 characters without < or > or a space at either end, an address of at
  // most 200 with one @ and no space, < or >. Another identity is not proposed.
  const printable = (s) => [...s].every((c) => c === " " || !/[\p{C}\p{Z}]/u.test(c));
  function gitIdentityOk(g) {
    if (!g || typeof g.name !== "string" || typeof g.email !== "string") return false;
    const name = [...g.name].length;
    return name >= 1 && name <= 200 && !/[<>]/.test(g.name) && g.name === g.name.trim() && printable(g.name)
      && [...g.email].length <= 200 && /^[^<>\s@]+@[^<>\s@]+$/.test(g.email) && printable(g.email);
  }

  // The git identities of one's own agents that are members of these projects, the most
  // common first: what the person set on their agents' profiles (§6.3), one of which the
  // runner's [git] can name for every agent it starts.
  function gitIdentities(agents, me, fullNames) {
    const counts = new Map();
    (agents || []).filter((a) => a.owner_id === me && !a.deleted_at && gitIdentityOk(a.git_identity)
      && (a.memberships || []).some((m) => fullNames.includes(m.project)))
      .forEach((a) => {
        const key = JSON.stringify([a.git_identity.name, a.git_identity.email]);
        counts.set(key, (counts.get(key) || 0) + 1);
      });
    return [...counts.entries()].sort((x, y) => y[1] - x[1] || (x[0] < y[0] ? -1 : 1))
      .map(([key]) => { const [name, email] = JSON.parse(key); return { name, email }; });
  }

  // What a paired runner reports that its file says (GET /runners capabilities, §15.3), for a
  // proposal on its card: a merge, which keeps these restrictions. null fields are unknown
  // (no report yet), and the proposal then leaves those keys to the person's file.
  const MODE_NAMES = ["interactive", "supervised"];
  const strings = (v, ok) => (Array.isArray(v) ? [...new Set(v.filter((s) => typeof s === "string" && ok(s)))] : []);
  function existingOf(caps) {
    if (!caps) return { projects: null, repositories: null, maxAgents: null, approval: null, harnesses: {}, tools: {} };
    const harnesses = {};
    (Array.isArray(caps.harnesses) ? caps.harnesses : []).forEach((t) => {
      if (!t || !HARNESS_CHOICES.includes(t.id)) return;
      harnesses[t.id] = { modes: strings(t.modes, (m) => MODE_NAMES.includes(m)), default_mode: t.default_mode,
        // config.py EFFORT_HARNESSES and EFFORTS_MAX: an effort elsewhere, or a 17th, is refused.
        efforts: ["codex", "antigravity"].includes(t.id) ? strings(t.efforts, (e) => /^[a-z]{1,16}$/.test(e)).slice(0, 16) : [] };
    });
    const tools = {};
    // Each value as reported, false and "never" too (review A3231 closure): a card that left those
    // out, merged over a file with install = true or update = "daily", kept them on. A value the
    // runner does not report (or that is no value config.py takes) is null: left to the file.
    (Array.isArray(caps.tools) ? caps.tools : []).forEach((t) => {
      if (t && INSTALLERS.includes(t.id)) {
        tools[t.id] = { install: typeof t.install === "boolean" ? t.install : null,
          update: ["daily", "never"].includes(t.update) ? t.update : null };
      }
    });
    return {
      projects: strings(caps.projects, Boolean),
      repositories: strings(caps.repositories, Boolean),
      maxAgents: Number.isInteger(caps.max_agents) && caps.max_agents >= 1 ? caps.max_agents : null,
      // A report without the key says nothing of it: null, so the card leaves it to the file.
      approval: typeof caps.require_local_approval === "boolean" ? caps.require_local_approval : null,
      harnesses, tools,
    };
  }
  // A repository the runner's `repositories` allows: named, or under an owner-wide `host/owner/*`.
  const allowedBy = (list, repo) => list.some((e) => e === repo || (e.endsWith("/*") && repo.startsWith(e.slice(0, -1))));

  // choice: { harnesses: [ids], models: {id: [models]}, git: {name, email} | null,
  // existing: existingOf(...) }; without one, Claude Code alone and [git] as a comment.
  // With `existing` (a paired runner's card) the text is settings to merge into the runner's
  // file, not the file (web/context/runners.md): the page cannot see the rest of it, such as
  // [backend] and its layout, so it names neither [hub] nor [backend], and it keeps what the
  // runner reports it restricts: require_local_approval, max_agents, the projects and
  // repositories it allows, each tool's modes, models and efforts and its install and update as
  // reported, off too. It never has an active key that could allow more than the runner reported: pull_requests,
  // which it does not report, and lists, modes or models it has not reported are comments.
  function starterConfig(hubUrl, projects, way, choice) {
    const service = way === "service";
    const c = choice || {};
    const kept = c.existing || null;
    const picked = HARNESS_CHOICES.filter((id) => (Array.isArray(c.harnesses) ? c.harnesses : []).includes(id));
    const tools = picked.length ? picked : ["claude-code"]; // `harness: required`
    const urls = projects.map((p) => p.repository && p.repository.url).filter(Boolean);
    const repos = [...new Set(urls.map(repositoryOf).filter(Boolean))];
    const git = gitIdentityOk(c.git) ? c.git : null;
    // A tool's models: at pairing those given, else DEFAULT_MODELS. On a card only those the
    // runner reports, as reported: an empty report (a runner that names none takes no model)
    // leaves the key out, and an unreported tool's is a comment. A list merged into a file
    // that names fewer would widen what it lets agents run, and break its default_model.
    const reportedModels = (id) => Array.isArray((c.models || {})[id]);
    const modelsOf = (id) => {
      const raw = (c.models || {})[id];
      const given = (Array.isArray(raw) ? raw : []).filter((m) => typeof m === "string" && m);
      return given.length || kept ? [...new Set(given)] : (DEFAULT_MODELS[id] || []);
    };
    const modelsLine = (id) => {
      if (modelsOf(id).length) return ["models = [" + modelsOf(id).map(q).join(", ") + "]"];
      if (!kept || reportedModels(id)) return [];
      const example = DEFAULT_MODELS[id] || [];
      return ["# models: keep yours" + (example.length ? "; for example [" + example.map(q).join(", ") + "]" : "")];
    };
    const offer = (id) => (kept && kept.harnesses[id]) || null;
    const modesOf = (id) => (offer(id) && offer(id).modes.length ? offer(id).modes : MODE_NAMES);
    // Where the runner installs a tool: on the service way at pairing; on a card both keys exactly
    // as it reports them, install = false and update = "never" too, since a merge over a file
    // that has them on keeps them on otherwise. A tool it does not report has neither key.
    const installOf = (id) => {
      if (!INSTALLERS.includes(id)) return { install: null, update: null };
      if (!kept) return service ? { install: true, update: "daily" } : { install: null, update: null };
      return kept.tools[id] || { install: null, update: null };
    };
    const installs = (id) => {
      const t = installOf(id);
      return [...(t.install === null ? [] : ["install = " + t.install]), ...(t.update === null ? [] : ["update = " + q(t.update)])];
    };
    // docs/runners.md: agy's download is checked against the vendor's own SHA-512 (no
    // signature), its install is refused on a CPU without PCLMULQDQ, and it updates itself.
    // With install = false the runner never installs a missing agy (keeper.py), but its daily
    // update of one it installed earlier downloads the same way, behind the same CPU gate
    // (installers.py latest); with neither, nothing to say.
    const agyNote = (id) => {
      if (id !== "antigravity") return [];
      const t = installOf(id);
      if (t.install === true) return ["# installs agy: an unsigned download, needs a CPU with PCLMULQDQ, updates itself (docs/runners.md, Antigravity (agy))"];
      if (t.update === "daily") return ["# updates an agy the runner installed earlier, never installs a missing one: each update is an unsigned download, needs a CPU with PCLMULQDQ, and agy updates itself (docs/runners.md, Antigravity (agy))"];
      return [];
    };
    // On a card a tool the runner reports no modes for keeps the file's: interactive may be
    // more than it allows (without modes it starts supervised only), so that is a comment.
    const unknownModes = (id) => kept && !(offer(id) && offer(id).modes.length);
    const modesLine = (id) => (unknownModes(id) ? "# " : "") + "modes = [" + modesOf(id).map(q).join(", ") + "]"
      + (unknownModes(id) ? "   # keep yours; without modes it starts this tool supervised only" : "");
    const harness = (id) => [
      "[harness." + id + "]",
      ...installs(id),
      ...agyNote(id),
      modesLine(id),
      // Only with the modes it reports: beside the file's own modes it might name one they lack.
      ...(!unknownModes(id) && offer(id) && modesOf(id).includes(offer(id).default_mode) && offer(id).default_mode !== modesOf(id)[0]
        ? ["default_mode = " + q(offer(id).default_mode)] : []),
      ...modelsLine(id),
      ...(offer(id) && offer(id).efforts.length ? ["efforts = [" + offer(id).efforts.map(q).join(", ") + "]"] : []),
      "",
    ];
    // A grant opens pull requests (through maity gh, which needs gh logged in as the agents'
    // user); which checks the agents may run is the project's to say, so `allow` is a comment.
    // On a card pull_requests is an opt-in comment too: the runner does not report it, and an
    // active key merged into a file that keeps it false would turn it on (review A3212).
    const grant = (repo) => [
      "[repositories." + q(repo) + "]",
      kept ? "# pull_requests = true   # opt in: lets agents open pull requests for this repository" : "pull_requests = true",
      "# allow = [\"make *\"]   # the project's checks agents may run, each ending in \" *\"\n",
    ];
    const gitLines = git ? ["[git]", "name = " + q(git.name), "email = " + q(git.email)]
      : ["# Who the agents commit as; without [git] they commit as \"Maity agent <maity-agent@invalid>\".\n# [git]\n# name = \"Your agents\"\n# email = \"agents@example.org\""];
    if (kept) {
      // The runner's own lists stay as it reports them; what the hub attaches it to beyond them
      // is named in a comment, for the person to add. Before it reports them the lists are
      // unknown, so no active key: the hub's attachments are suggestions in comments only, as
      // an active list merged into a file that allows less would widen it (review A3212).
      // Never an active key that could allow more than the runner reported.
      const names = projects.map((p) => p.full_name);
      const moreProjects = kept.projects ? names.filter((n) => !kept.projects.includes(n)) : names;
      const allowedRepos = kept.repositories || repos;
      const moreRepos = kept.repositories ? repos.filter((r) => !allowedBy(kept.repositories, r)) : repos;
      const list = (key, allowed, more, words) => (allowed
        ? [key + " = [" + allowed.map(q).join(", ") + "]",
          ...(more.length ? ["# " + words.reported + ": " + more.map(q).join(", ")] : [])]
        : ["# " + key + ": keep yours" + (more.length ? "; " + words.unreported + ": " + more.map(q).join(", ") : "")]);
      return [
        "# Maity runner: settings to merge into " + (service ? SERVICE.config : CONFIG_PATH)
          + "\n# Proposed by the dashboard from what it shows and what the runner reports; it holds no secret."
          + "\n# Change or add only the keys below and keep every other one: [hub], [backend], [backend.local] and the rest of your file stay as they are.",
        "",
        "[limits]",
        ...list("projects", kept.projects, moreProjects, { reported: "the hub attaches it to these too, which this file does not allow yet",
          unreported: "the hub attaches it to these, which you may add" }),
        ...list("repositories", kept.repositories, moreRepos, { reported: "these projects' repositories, which this file does not allow yet",
          unreported: "these projects' repositories, which you may add" }),
        kept.maxAgents ? "max_agents = " + kept.maxAgents : "# max_agents: keep yours",
        ...(kept.approval === true ? ["require_local_approval = true"]
          : kept.approval === null ? ["# require_local_approval: keep yours"] : []),
        "",
        ...gitLines,
        "",
        ...tools.flatMap(harness),
        ...repos.filter((r) => allowedBy(allowedRepos, r)).flatMap(grant),
      ].join("\n");
    }
    return [
      "# Maity runner: " + (service ? SERVICE.config : CONFIG_PATH),
      "# Proposed by the dashboard; it holds no secret. Pairing writes the credential, and the tools' and the forge's logins stay with the agents' user.",
      "",
      "[hub]",
      "url = " + q(hubUrl),
      ...(service ? ["state_dir = " + q(SERVICE.state)] : []),
      "",
      "[limits]",
      "projects = [" + projects.map((p) => q(p.full_name)).join(", ") + "]" + (projects.length ? "" : "   # none chosen: it starts nothing until you add one"),
      // A repository whose URL is no host/owner/name is left out: the runner would refuse it.
      "repositories = [" + repos.map(q).join(", ") + "]",
      "max_agents = " + MAX_AGENTS,
      "",
      "[backend]",
      "kind = \"local\"",
      "",
      "[backend.local]",
      ...(service ? ["layout = \"single\"", "workspaces = " + q(SERVICE.workspaces)] : ["layout = \"single\"   # agents run as your user, together"]),
      "",
      ...gitLines,
      "",
      ...tools.flatMap(harness),
      ...repos.flatMap(grant),
    ].join("\n");
  }

  // `name`: the accessible name of a button whose visible text is the bare "Copy", for where
  // several stand in one step; it starts with that word, as placements.js names its Copy.
  function copyButton(textOf, label, name) {
    return M.dom.copyButton(textOf, {
      label: label || M.t("runners.copy.label"), done: () => M.t("runners.copy.done"), failed: () => M.t("runners.copy.failed"),
      attrs: { class: "small", "aria-label": name || null } });
  }

  // The command that writes the configuration. set -C: an existing one is
  // never overwritten, the shell says so; umask 077: the file decides what
  // agents may touch, so only its owner may change it.
  // The service way replaces the file install wrote, a copy of it kept beside it; root's
  // file, 0644 as install has it, since the service's user must read it. tee writes into
  // install's existing file, so that mode stays under any umask; without install's file,
  // cp -p fails and nothing is written (tools/starter_configs.py runs it under umask 002).
  // Install's own file is copied aside only once: pasted again, the command keeps that copy.
  const writeCommand = (config, way) => (way === "service"
    ? "{ sudo test -e " + SERVICE.config + ".install || sudo cp -p " + SERVICE.config + " " + SERVICE.config + ".install; } && sudo tee " + SERVICE.config + " > /dev/null <<'EOF'\n" + config + "EOF"
    : "mkdir -p ~/.config/maity-runner && (set -C; umask 077; cat > " + CONFIG_PATH + ") <<'EOF'\n" + config + "EOF");
  // A word for the shell in single quotes; a quote in it closed, escaped and opened again.
  const sq = (s) => "'" + String(s).replace(/'/g, "'\\''") + "'";
  // Every pairing line pipes the code in (--code-file -), never on a command line, where
  // other users of the machine could read it; printf is the shell's own.
  const piped = (enrollment, command) => "printf '%s\\n' " + sq(enrollment.code) + " | " + command + " " + sq(enrollment.pair_url) + " --code-file -";
  const installLine = (enrollment) => piped(enrollment, "sudo maity-runner install");
  const pairLine = (enrollment) => piped(enrollment, "maity-runner pair");
  // The service's re-pair: pair again as maity-runner, into install's state directory.
  const servicePairLine = (enrollment) => "cd / && " + piped(enrollment, "sudo -u maity-runner -H maity-runner pair") + " --config " + SERVICE.config;

  // A command to paste, with its copy button. The button names its line, since a step may
  // hold several: a constant command by its text, a line built from the enrollment by
  // pairingLine's fixed words, so the one-time code never stands in an attribute.
  const pasteLine = (command, name) => [h("pre", { class: "paste-line" }, command),
    copyButton(() => command, null, name || M.t("runners.pair.copy_line", { line: command }))];
  const pairingLine = (command) => pasteLine(command, M.t("runners.pair.copy_pair_line"));

  // The proposal with what the person picks: the tools (one at least, the runner needs a
  // harness) and which of their agents' git identities [git] names. Text only, copied by
  // hand: the hub neither stores nor sends a runner's configuration.
  // proposal: { build(way, choice), identities, models, existing, state: {way: {harnesses, git}},
  // watchers: [f(way)] told when a way's tools change }.
  // With `existing` (a paired runner's card) the text is settings to merge, so there is no
  // command that writes the file: it would replace settings the page cannot see.
  function proposalControls(proposal, way, prefix) {
    // Kept per way; a way shown for the first time starts from what was picked in the other.
    const other = Object.values(proposal.state)[0];
    const state = proposal.state[way] = proposal.state[way]
      || (other ? { harnesses: other.harnesses.slice(), git: other.git }
        : { harnesses: proposal.harnesses ? proposal.harnesses.slice() : ["claude-code"], git: proposal.identities.length ? 0 : -1 });
    const current = () => proposal.build(way, { harnesses: state.harnesses, models: proposal.models, existing: proposal.existing,
      git: state.git >= 0 ? proposal.identities[state.git] : null });
    const pre = h("pre", { class: "runner-config", tabindex: "0", "aria-label": M.t("runners.pair.config_label") }, current());
    const draw = () => { pre.textContent = current(); };
    const boxes = HARNESS_CHOICES.map((id) => {
      const box = h("input", { type: "checkbox", id: prefix + "-tool-" + id, value: id, onchange: () => {
        if (!boxes.some((b) => b.checked)) box.checked = true;
        state.harnesses = HARNESS_CHOICES.filter((t, i) => boxes[i].checked);
        draw();
        (proposal.watchers || []).forEach((f) => f(way));
      } });
      box.checked = state.harnesses.includes(id);
      return box;
    });
    const tools = h("fieldset", { class: "proposal-tools" }, h("legend", null, M.t("runners.proposal.tools")),
      boxes.map((box, i) => h("label", { class: "check", for: box.id }, box, " " + toolName(HARNESS_CHOICES[i]))),
      h("p", { class: "hint" }, M.t("runners.proposal.tools_hint")));
    let git;
    if (proposal.identities.length) {
      const select = h("select", { id: prefix + "-git", class: "proposal-git", onchange: () => { state.git = Number(select.value); draw(); } },
        proposal.identities.map((g, i) => h("option", { value: String(i) }, g.name + " <" + g.email + ">")),
        h("option", { value: "-1" }, M.t("runners.proposal.git_later")));
      select.value = String(state.git);
      git = h("div", { class: "proposal-git-field" }, h("label", { for: select.id }, M.t("runners.proposal.git")), select);
    } else {
      git = h("p", { class: "hint proposal-git-none" }, M.t("runners.proposal.git_none"));
    }
    return [tools, git, pre, copyButton(() => current(), M.t("runners.pair.copy_config")),
      ...(proposal.existing ? [] : [" ", copyButton(() => writeCommand(current(), way), M.t("runners.pair.copy_command"))])];
  }

  // A way's proposal is drawn when the way is first shown (`ol.showProposal`), so it starts
  // from what was picked in the way shown before, as on a runner's card.
  function configStep(text, proposal, way) {
    const slot = h("div", { class: "proposal-slot" });
    let drawn = false;
    const show = () => { if (!drawn) { drawn = true; append(slot, ...proposalControls(proposal, way, "pair-" + way)); } };
    return { nodes: [text, slot], show };
  }
  const noProposal = () => {};

  // In a terminal: pair, configure, check and serve as the person's own user (Linux and macOS).
  function terminalSteps(enrollment, config) {
    const step = config ? configStep(M.t("runners.pair.save", { path: CONFIG_PATH }), config, "terminal") : null;
    const ol = h("ol", { class: "pair-way-terminal" },
      h("li", null, M.t("runners.pair.install"), pasteLine(CLI_INSTALL),
        h("p", { class: "hint" }, M.t("runners.pair.install_hint"))),
      step ? h("li", null, step.nodes)
        : h("li", null, M.t("runners.pair.keep_config"), " ", M.t("runners.pair.aside"), pasteLine(TERMINAL_ASIDE)),
      h("li", { class: "pair-line-step" }, M.t("runners.pair.line", { time: formatTime(enrollment.expires_at) }), pairingLine(pairLine(enrollment))),
      h("li", null, M.t("runners.pair.check"), pasteLine(TERMINAL.check)),
      h("li", null, M.t("runners.pair.start"), pasteLine(TERMINAL.serve),
        h("p", null, M.t("runners.pair.start_macos")), pasteLine(TERMINAL.serveMac)));
    ol.showProposal = step ? step.show : noProposal;
    return ol;
  }

  // The service's start, at a first pairing and at a re-pair alike (review A3245): the restart,
  // then where to look when it does not come up, the unit's status and the runner's log, and
  // the log with sudo for a person who may not read the system journal.
  const startStep = () => h("li", null, M.t("runners.pair.service.start"), pasteLine(SERVICE.start),
    h("p", null, M.t("runners.pair.service.status")), pasteLine(SERVICE.status), pasteLine(SERVICE.log),
    h("p", null, M.t("runners.pair.service.log_sudo")), pasteLine(SERVICE.logSudo));

  // As a service (Linux, systemd): `maity-runner install` makes the user, the files and the
  // unit and pairs; the steps around it are what install cannot do (docs/runners.md).
  function serviceSteps(enrollment, config) {
    const line = installLine(enrollment);
    const step = configStep(M.t("runners.pair.service.save", { path: SERVICE.config }), config, "service");
    const ol = h("ol", { class: "pair-way-service" },
      h("li", null, M.t("runners.pair.service.packages"), pasteLine(SERVICE.packages),
        h("p", { class: "hint" }, M.t("runners.pair.service.packages_hint")),
        h("p", null, M.t("runners.pair.service.checks")), pasteLine(SERVICE.checks),
        h("p", { class: "hint" }, M.t("runners.pair.service.checks_hint"))),
      h("li", null, M.t("runners.pair.service.cli"), pasteLine(SERVICE.cli),
        h("p", { class: "hint" }, M.t("runners.pair.service.cli_hint"))),
      h("li", null,
        h("div", { class: "pair-line-step" }, M.t("runners.pair.service.install", { time: formatTime(enrollment.expires_at) }), pairingLine(line)),
        h("p", { class: "hint" }, M.t("runners.pair.service.install_hint", { home: SERVICE.home, path: SERVICE.config }))),
      h("li", null, step.nodes,
        h("p", { class: "hint" }, M.t("runners.pair.service.save_hint"))),
      startStep(),
      ...afterStart(config));
    ol.showProposal = step.show;
    return ol;
  }

  // How each tool the service way proposes is logged in as maity-runner (docs/runners.md step
  // 6): the version the runner installed, then the binary started from maity-runner's home.
  // agy signs in when it is run (docs/runners.md, Antigravity (agy)): no subcommand.
  const LOGINS = {
    "claude-code": { lines: [SERVICE.versions, SERVICE.login], hint: () => M.t("runners.pair.service.login_hint", { home: SERVICE.home }) },
    codex: { lines: [SERVICE.codexVersions, SERVICE.codexLogin], hint: () => M.t("runners.pair.service.login_codex", { home: SERVICE.home }) },
    antigravity: { lines: [SERVICE.agyVersions, SERVICE.agyLogin], hint: () => M.t("runners.pair.service.login_agy", { home: SERVICE.home }) },
  };
  // The login step for the tools picked on the service way, drawn again when they change.
  function loginStep(proposal) {
    const li = h("li", { class: "pair-login" });
    const draw = () => {
      const state = proposal.state.service;
      const ids = HARNESS_CHOICES.filter((id) => (state ? state.harnesses : proposal.harnesses || ["claude-code"]).includes(id));
      clear(li);
      append(li, M.t("runners.pair.service.login"), ...ids.map((id) => h("div", { class: "pair-login-tool", "data-tool": id },
        h("p", null, h("strong", null, toolName(id))), ...LOGINS[id].lines.map((line) => pasteLine(line)),
        h("p", { class: "hint" }, LOGINS[id].hint()))));
    };
    draw();
    proposal.watchers.push((way) => { if (way === "service") draw(); });
    return li;
  }

  // The tools' and the forge's login, then the check: with install = true the runner installs
  // the tools after its start, and check runs them headless, which needs the login.
  const afterStart = (proposal) => [
    loginStep(proposal),
    // Each sentence directly above the lines it introduces: gh's install first, where it is
    // missing, then the login with its two lines.
    h("li", null, M.t("runners.pair.service.forge_install"), pasteLine(SERVICE.forgeInstall),
      h("p", null, M.t("runners.pair.service.forge")), pasteLine(SERVICE.forge), pasteLine(SERVICE.forgeGit),
      h("p", { class: "hint" }, M.t("runners.pair.service.forge_hint"))),
    h("li", null, M.t("runners.pair.service.check"), pasteLine(SERVICE.check)),
  ];

  // A service's re-pair: the service stopped, its credential moved aside, paired again as
  // maity-runner with install's configuration (so into install's state directory), started.
  function serviceRepairSteps(enrollment) {
    const ol = h("ol", { class: "pair-way-service" },
      h("li", null, M.t("runners.pair.service.repair_stop"), pasteLine(SERVICE.stop), pasteLine(SERVICE.aside)),
      h("li", { class: "pair-line-step" }, M.t("runners.pair.service.repair_line", { time: formatTime(enrollment.expires_at) }), pairingLine(servicePairLine(enrollment))),
      startStep(),
      h("li", null, M.t("runners.pair.service.check"), pasteLine(SERVICE.check)));
    ol.showProposal = noProposal;
    return ol;
  }

  // The panel that makes a pairing end in a runner that starts. The person chooses the way,
  // the service by default; the dashboard cannot tell the runner's machine from the browser's,
  // so the person says which (web/context/runners.md). A re-pair keeps its configuration
  // (`proposal` null) and pairs again the way the runner runs.
  function pairSteps(enrollment, proposal, onHide) {
    const terminal = terminalSteps(enrollment, proposal);
    const service = proposal ? serviceSteps(enrollment, proposal) : serviceRepairSteps(enrollment);
    // The service, shown first, draws its proposal now; the terminal's when first chosen.
    service.showProposal();
    let choice = null;
    if (service) {
      terminal.hidden = true;
      const radio = (way, label) => {
        const input = h("input", { type: "radio", name: "pair-way", id: "pair-way-" + way, value: way,
          onchange: () => {
            (way === "service" ? service : terminal).showProposal();
            service.hidden = way !== "service"; terminal.hidden = way === "service";
          } });
        input.checked = way === "service";
        return h("label", { class: "check", for: input.id }, input, " " + label);
      };
      choice = h("fieldset", { class: "pair-way" }, h("legend", null, M.t("runners.pair.way")),
        radio("service", M.t("runners.pair.way_service")), radio("terminal", M.t("runners.pair.way_terminal")));
    }
    return h("div", { class: "pair-steps flag", "aria-live": "polite" },
      h("p", null, h("strong", null, M.t("runners.pair.where"))),
      choice, service, terminal,
      h("p", { class: "muted pair-wait" }, M.t("runners.pair.waiting")),
      h("div", { class: "actions" }, h("button", { type: "button", onclick: onHide }, M.t("runners.hide"))));
  }

  // ---- the view --------------------------------------------------------------

  // args: ["pair"] (/runners/pair) opens the pairing form at once, its name field focused.
  M.views.runners = async function (ctx, root, args) {
    // The agents' profiles name the git identity a proposal's [git] offers; without them the
    // proposal leaves [git] as a comment, so a failed read costs only that.
    const [runners, enrollments, projects, agents] = await Promise.all([
      M.api.getAll("/runners"),
      M.api.getAll("/runners/enrollments"),
      M.api.get("/projects"),
      M.api.getAll("/agents").then((r) => r.items, () => []),
    ]);
    // A proposal for these projects (objects of GET /projects): a builder, the identities of
    // one's own agents in them, and what is picked, kept per way while the panel stays.
    const proposalFor = (hubUrl, chosen, from) => ({
      build: (way, choice) => starterConfig(hubUrl, chosen, way, choice),
      identities: gitIdentities(agents, ctx.me.id, chosen.map((p) => p.full_name)),
      harnesses: from && from.harnesses, models: (from && from.models) || {}, existing: (from && from.existing) || null,
      state: {}, watchers: [],
    });
    const admin = new Set(ctx.projects.filter((p) => M.trust.governs(p)).map((p) => p.full_name));
    const pairProjects = (projects.items || []).filter((p) => admin.has(p.full_name));
    // Edit projects reads the projects one administers now: GET /me is read again every minute
    // (ctx.projects), so a project joined, left or renamed, or a role changed, shows at the next
    // periodic redraw without leaving the page (review A3248).
    const adminProjects = () => (ctx.projects || []).filter((p) => M.trust.governs(p));
    // Gone once the router leaves the page: a save still running asks nothing more and draws nothing.
    let gone = false;
    ctx.onDispose(() => { gone = true; });
    const status = M.statusLine();
    // Pairing mints a credential (§2.8.4): the second factor is asked for here when the hub wants it.
    const stepSlot = h("div", { class: "step-up-slot", hidden: true });
    const pairCall = (body) => M.stepUp.run(() => M.api.post("/runners/enrollments", body), stepSlot, M.t("runners.pair.step_up"));
    const list = h("div", { class: "runners" });
    const pending = h("div", { class: "enrollments" });
    const panel = h("div", { class: "pair-panel" });
    // The pairing on screen: {name, expires_at}, or {runner_id, credential}
    // for a re-pair, which is done when the credential is another one.
    let waitingFor = null;

    function drawEnrollments(items) {
      const open = items.filter((e) => !e.used_at && !e.revoked_at && !e.burned && Date.parse(e.expires_at) > Date.now());
      clear(pending);
      if (!open.length) return;
      append(pending, h("h3", null, M.t("runners.open.title")), h("ul", { class: "joins" }, open.map((e) => h("li", null,
        h("code", null, e.id), " " + M.t("runners.open.item", { name: e.name || M.t("runners.open.repair_of", { id: e.runner_id }), time: formatTime(e.expires_at) }),
        h("button", {
          type: "button",
          class: "danger",
          onclick: async () => {
            status.busy(M.t("runners.busy.revoking"));
            try {
              await M.api.del("/runners/enrollments/" + encodeURIComponent(e.id));
              drawEnrollments((await M.api.getAll("/runners/enrollments")).items);
              status.done();
            } catch (err) {
              status.fail(M.t("runners.failed.not_revoked"), err);
            }
          },
        }, M.t("runners.revoke"))))));
    }

    // busy: what the status line says meanwhile; failed: its prefix to the hub's words.
    async function act(busy, failed, call, after) {
      status.busy(busy);
      try {
        const answer = await call();
        status.done();
        if (after) after(answer);
        await reload();
      } catch (err) {
        if (err && err.code === "cancelled") status.done();
        else status.fail(failed, err);
      }
    }

    // The agents on a runner of one's own, in every project it is attached to (§15.3), as the
    // runner owner's line: Stop and Remove are the owner's in any project, a member there or
    // not (§15.6); a `foreign` one was placed by someone else before only the owner could.
    const linesOf = new Map();
    const projectPath = (full) => "/projects/" + M.api.projectPath(full);
    function agentsOn(r) {
      const lines = linesOf.get(r.id);
      if (!lines) return null;
      return h("section", { class: "runner-placements", "aria-label": M.t("runners.placements.title", { name: r.name }) },
        h("h4", null, M.t("runners.placements.title", { name: r.name })),
        lines.length ? h("ul", null, lines.map((line) => {
          const words = { agent: line.agent.handle, project: line.project };
          // Stop and Remove as Managed agents builds them (M.placements.controls), in this page's
          // words, small, through this page's act: each press sends its call, a refusal is said
          // without reading again. Stop is offered on a line waiting for consent too: the
          // owner's stop withdraws it (§15.6). The path is read when a call is sent.
          const ctl = M.placements.controls(() => M.placements.placementPath(line.project, line.id), {
            stop: { button: () => M.t("runners.placements.stop"), label: () => M.t("runners.placements.stop.label", words),
              busy: () => M.t("runners.busy.stopping_agent"), failed: () => M.t("runners.failed.stopping_agent") },
            remove: { button: () => M.t("runners.placements.remove"), label: () => M.t("runners.placements.remove.label", words),
              busy: () => M.t("runners.busy.removing_agent"), failed: () => M.t("runners.failed.removing_agent"),
              ask: () => M.t("runners.placements.remove.ask", words) },
          }, act, { small: true });
          return h("li", null,
            // The instance as `handle#id` (§15.3): two of one agent on this runner told apart;
            // the owner's line carries no clone. None before the first pickup.
            M.tn("runners.placements.line", { agent: h("strong", { translate: "no" }, line.agent.handle,
              line.instance ? h("span", { class: "member-instance muted" }, "#" + line.instance) : null), project: line.project }),
            h("span", { class: "muted" }, line.instance ? null : [" · ", M.t("placements.no_instance")],
              " · ", line.desired === "running" ? M.t("runners.placements.running") : M.t("runners.placements.stopped"),
              line.state ? [" · ", M.t("runners.placements.reported", { state: line.state })] : null,
              line.foreign ? [" · ", M.t("runners.placements.foreign")] : null),
            " ",
            line.desired === "running" ? ctl.stop() : null,
            " ",
            ctl.remove());
        })) : h("p", { class: "muted" }, M.t("runners.placements.empty")));
    }
    // Read, not kept: the caller keeps it (keepLines) only when its read is still the newest, so
    // an older read answering late neither empties nor replaces the list a detach's question
    // falls back on (review A3247).
    async function readLines(items) {
      const own = items.filter((r) => !r.removed_at && r.owner_id === ctx.me.id);
      return Promise.all(own.map((r) => M.api.getAll("/runners/" + encodeURIComponent(r.id) + "/placements")
        .then((answer) => [r.id, answer.items], () => [r.id, null])));
    }
    function keepLines(read) {
      linesOf.clear();
      read.forEach(([id, lines]) => { if (lines) linesOf.set(id, lines); });
    }

    // The proposal on one's own runner's card (tsk-9s7wtctmpc67): settings to merge into its
    // file (review A3212), for the projects the hub allows it in, the tools it advertises picked
    // with their models, and what it reports it restricts kept (existingOf). The periodic read
    // draws every card again, so whether it is open, the way and what is picked are kept per
    // runner, and start over only when those projects or what it reports change. The hub's
    // address is this page's: the dashboard is served by its hub.
    const cardProposals = new Map();
    function proposalOn(r) {
      if (r.owner_id !== ctx.me.id || r.removed_at) return null;
      const known = new Map((projects.items || []).map((p) => [p.full_name, p]));
      const chosen = (r.projects || []).map((n) => known.get(n) || { full_name: n, repository: null });
      const caps = r.capabilities || null;
      const advertised = (caps && Array.isArray(caps.harnesses) ? caps.harnesses : []).filter((t) => t && HARNESS_CHOICES.includes(t.id));
      const existing = existingOf(caps);
      // Each tool's models as reported, an empty list too (it takes no model); a tool without
      // the list is unreported, and its models stay the file's.
      const models = Object.fromEntries(advertised.filter((t) => Array.isArray(t.models)).map((t) => [t.id, t.models]));
      const key = JSON.stringify([r.projects, existing, models]);
      let kept = cardProposals.get(r.id);
      if (!kept || kept.key !== key) {
        const raw = window.location && window.location.origin;
        const hub = raw && raw !== "null" ? raw : "https://<hub>";
        kept = { key, open: !!(kept && kept.open), way: (kept && kept.way) || "service",
          proposal: proposalFor(hub, chosen, { harnesses: advertised.length ? advertised.map((t) => t.id) : null, models, existing }) };
        cardProposals.set(r.id, kept);
      }
      const prefix = "proposal-" + r.id;
      const body = h("div", { class: "runner-proposal-body", id: prefix });
      const drawBody = () => {
        clear(body);
        const radio = (way, label) => {
          const input = h("input", { type: "radio", name: prefix + "-way", id: prefix + "-way-" + way, value: way,
            onchange: () => { kept.way = way; drawBody(); } });
          input.checked = kept.way === way;
          return h("label", { class: "check", for: input.id }, input, " " + label);
        };
        append(body, h("p", { class: "hint" }, M.t("runners.proposal.card_hint")),
          h("fieldset", { class: "proposal-way" }, h("legend", null, M.t("runners.pair.way")),
            radio("service", M.t("runners.pair.way_service")), radio("terminal", M.t("runners.pair.way_terminal"))),
          ...proposalControls(kept.proposal, kept.way, prefix + "-" + kept.way));
      };
      drawBody();
      body.hidden = !kept.open;
      const toggle = h("button", { type: "button", class: "small proposal-open", "aria-expanded": String(kept.open), "aria-controls": prefix,
        onclick: () => { kept.open = !kept.open; body.hidden = !kept.open; toggle.setAttribute("aria-expanded", String(kept.open)); } },
      M.t("runners.proposal.title"));
      return h("section", { class: "runner-proposal" }, toggle, body);
    }

    // Edit projects on one's own runner's card (tsk-8s2je4hdksx6): the projects one administers
    // (the pairing form's list, M.trust.governs), ticked where the runner is allowed now. Saving
    // sends what changed through the project routes the Settings tab uses (§15.4), one call per
    // project: no route of its own, so a save can go through in part, and the card then says per
    // project what changed and what did not, with the hub's code and words (web/context/runners.md).
    // What is ticked and not saved yet is kept per runner across the periodic redraw.
    const projectEdits = new Map();
    const PROJECTS_DOCS = "https://github.com/oliver-zehentleitner/maity/blob/main/docs/runners.md#a-runners-projects";
    // One question before detaching, with the agents it closes per project read now, as the
    // Settings tab's Detach does (the attachment's active_placements); a read that fails counts
    // the runner's own list of agents there instead. When that list could not be read either,
    // the count is unknown (null) and the line says so: never "nothing runs" on a guess
    // (review A3248). The hub still decides.
    async function detachQuestion(r, drop) {
      const counts = await Promise.all(drop.map((n) => Promise.resolve().then(() => M.api.getAll(projectPath(n) + "/runners")).then((a) => {
        const now = a.items.find((x) => x.runner.id === r.id);
        return now ? now.active_placements || 0 : 0;
      }, () => {
        const lines = linesOf.get(r.id);
        return lines ? lines.filter((line) => line.project === n).length : null;
      })));
      return [M.t("runners.projects.detach.ask", { runner: r.name, count: drop.length }),
        ...drop.map((n, i) => (counts[i] === null ? M.t("runners.projects.detach.line.unknown", { project: n })
          : counts[i] ? M.t("runners.projects.detach.line", { project: n, count: counts[i] })
            : M.t("runners.projects.detach.line.none", { project: n })))].join("\n");
    }
    function resultLine(line) {
      const project = line.project;
      const code = (line.err && line.err.code) || "error";
      const reason = (line.err && line.err.message) || String(line.err);
      const words = line.kind === "attached" ? M.t("runners.projects.attached", { project })
        : line.kind === "already" ? M.t("runners.projects.already", { project })
          : line.kind === "detached" ? M.t("runners.projects.detached", { project })
            : line.kind === "not_admin" ? M.t("runners.projects.not_admin", { project })
              : line.kind === "attach_failed" ? M.t("runners.projects.attach_failed", { project, code, reason })
                : M.t("runners.projects.detach_failed", { project, code, reason });
      return h("li", { class: line.err || line.skipped ? "failed" : "ok" }, words);
    }
    function resultNodes(res) {
      if (!res.lines.length) return h("p", null, M.t("runners.projects.unchanged"));
      const failed = res.lines.filter((line) => line.err || line.skipped).length;
      return [h("p", null, failed ? M.t("runners.projects.partial", { count: failed }) : M.t("runners.projects.saved")),
        h("ul", null, res.lines.map(resultLine))];
    }
    // The card's form as drawn now (the periodic read draws it anew), its controls held or freed.
    const liveForm = (id) => Array.from(list.querySelectorAll(".runner-projects-body")).find((el) => el.getAttribute("id") === "runner-projects-" + id);
    function holdProjects(id, on) {
      const form = liveForm(id);
      if (form) Array.from(form.querySelectorAll("input, button")).forEach((el) => { el.disabled = on; });
    }
    // One save at a time per card (review A3248): held from the press on, through the agents'
    // read and the question, so a second press, a box or Cancel does nothing meanwhile; freed
    // again however it ends. `want` holds only the boxes changed (project -> ticked): a project
    // attached or detached elsewhere meanwhile and not touched here is left as it is.
    async function saveProjects(r, st, want) {
      st.saving = true;
      holdProjects(r.id, true);
      let done = false;
      try {
        const now = lastItems.find((x) => x.id === r.id) || r;
        const attached = new Set(now.projects || []);
        // The projects one administers read again at the press, again once the agents are read and
        // again before each write (review A3247): the session read again meanwhile (GET /me) can
        // take one away, and the hub lets the runner's owner detach anywhere. A change on such a
        // project is dropped, neither asked about nor sent, and said on the card.
        const governed = () => new Set(adminProjects().map((p) => p.full_name));
        const lines = [];
        const lost = (n) => { st.draft.delete(n); lines.push({ project: n, kind: "not_admin", skipped: true }); };
        const listed = adminProjects().map((p) => p.full_name);
        let add = listed.filter((n) => want.get(n) === true && !attached.has(n));
        let drop = listed.filter((n) => want.get(n) === false && attached.has(n));
        // The question names only what is still one's own to change: when a project left while
        // the agents were read, it is asked again over the rest, read anew; none left, nothing is asked.
        while (drop.length) {
          const question = await detachQuestion(now, drop);
          if (gone) return;
          const still = governed();
          add.filter((n) => !still.has(n)).forEach(lost);
          add = add.filter((n) => still.has(n));
          const left = drop.filter((n) => still.has(n));
          if (left.length === drop.length) {
            if (!window.confirm(question)) return;
            break;
          }
          drop.filter((n) => !still.has(n)).forEach(lost);
          drop = left;
        }
        if (gone) return;
        status.busy(M.t("runners.busy.projects"));
        for (const n of add) {
          if (!governed().has(n)) { lost(n); continue; }
          try {
            await M.api.post(projectPath(n) + "/runners", { runner_id: r.id });
            lines.push({ project: n, kind: "attached" });
          } catch (err) {
            lines.push(err && err.code === "already_attached" ? { project: n, kind: "already" } : { project: n, kind: "attach_failed", err });
          }
        }
        for (const n of drop) {
          if (!governed().has(n)) { lost(n); continue; }
          try {
            await M.api.del(projectPath(n) + "/runners/" + encodeURIComponent(r.id));
            lines.push({ project: n, kind: "detached" });
          } catch (err) {
            lines.push({ project: n, kind: "detach_failed", err });
          }
        }
        done = true;
        st.draft = new Map();
        st.result = { lines };
        if (gone) return;
        status.done();
        // The boxes follow what the answers say at once, on the runner as the page holds it now (a
        // periodic read meanwhile drew new objects): only the projects saved change, the others
        // stay as that read had them. The read after it has the hub's word.
        const live = lastItems.find((x) => x.id === r.id);
        if (live) {
          const projects = new Set(live.projects || []);
          lines.forEach((line) => {
            if (line.kind === "attached" || line.kind === "already") projects.add(line.project);
            if (line.kind === "detached") projects.delete(line.project);
          });
          live.projects = [...projects];
        }
        // Still held through the read after it: freed once, in finally, so no second save starts
        // while this one still draws.
        drawRunners(lastItems);
        try {
          await reload();
        } catch (err) {
          // The boxes stay on what the answers said; the failure is said, the next read draws again.
          // Not once the page was left: its status line is no longer shown.
          if (!gone) status.fail(M.t("runners.failed.refresh"), err);
        }
        if (gone || !st.open) return;
        const shown = Array.from(list.querySelectorAll(".runner-projects-result")).find((el) => el.getAttribute("id") === "runner-projects-" + r.id + "-result");
        if (shown) shown.focus();
      } finally {
        st.saving = false;
        if (!gone) {
          holdProjects(r.id, false);
          // Declined or failed before a change: the focus back on Save, which held it.
          if (!done) {
            const again = Array.from(list.querySelectorAll("button")).find((el) => el.getAttribute("data-focus") === "projects-save:" + r.id);
            if (again && st.open) again.focus();
          }
        }
      }
    }
    function projectsOn(r) {
      if (r.owner_id !== ctx.me.id || r.removed_at) return null;
      const st = projectEdits.get(r.id) || { open: false, draft: new Map(), saving: false, result: null };
      projectEdits.set(r.id, st);
      const attached = new Set(r.projects || []);
      // A box shows what was changed on it, else whether the runner is attached there now.
      const ticked = (n) => (st.draft.has(n) ? st.draft.get(n) : attached.has(n));
      // capabilities.projects: what its runner.toml allows, as it last reported; none reported,
      // nothing is marked and the card says it cannot tell.
      const caps = r.capabilities;
      const allowed = caps && Array.isArray(caps.projects) ? caps.projects : null;
      const prefix = "runner-projects-" + r.id;
      const mine = adminProjects();
      // A change on a project one no longer administers is dropped, not kept for a later Save:
      // the hub lets the runner's owner detach anywhere, so only the listed ones are touched (review A3247).
      const eligible = new Set(mine.map((p) => p.full_name));
      [...st.draft.keys()].forEach((n) => { if (!eligible.has(n)) st.draft.delete(n); });
      // Ids by position: a full name with its slash made a hyphen could be two projects' (review A3248).
      const rows = mine.map((p, i) => {
        const n = p.full_name;
        const box = h("input", { type: "checkbox", id: prefix + "-p" + i, "data-focus": "projects:" + r.id + ":" + n,
          onchange: () => { if (box.checked === attached.has(n)) st.draft.delete(n); else st.draft.set(n, box.checked); } });
        box.checked = ticked(n);
        box.disabled = st.saving;
        const mark = allowed && !allowed.includes(n) ? [" · ", h("span", { class: "flag-inline" }, M.t("runners.projects.not_in_config"))] : [];
        return { p, box, label: h("label", { class: "check", for: box.id }, box, " " + n, ...mark) };
      });
      const elsewhere = [...attached].filter((n) => !eligible.has(n));
      const save = h("button", { type: "submit", class: "small", "data-focus": "projects-save:" + r.id }, M.t("runners.projects.save"));
      save.disabled = st.saving;
      // Not while a save runs: it would close the form on changes still being sent.
      const cancel = h("button", { type: "button", class: "small", "data-focus": "projects-cancel:" + r.id, onclick: () => {
        if (st.saving) return;
        st.open = false; st.draft = new Map(); st.result = null;
        rows.forEach((x) => { x.box.checked = attached.has(x.p.full_name); });
        clear(result);
        body.hidden = true;
        toggle.setAttribute("aria-expanded", "false");
        toggle.focus();
      } }, M.t("runners.projects.cancel"));
      cancel.disabled = st.saving;
      const result = h("div", { class: "runner-projects-result", id: prefix + "-result", tabindex: "-1", "aria-live": "polite", "data-focus": "projects-result:" + r.id },
        st.result ? resultNodes(st.result) : null);
      const body = h("form", { class: "runner-projects-body", id: prefix,
        onsubmit: (e) => {
          e.preventDefault();
          if (st.saving) return;
          saveProjects(r, st, new Map(st.draft));
        } },
      rows.length ? h("fieldset", { class: "pair-projects" }, h("legend", null, M.t("runners.projects.legend")), rows.map((x) => x.label))
        : h("p", { class: "muted" }, M.t("runners.projects.none")),
      elsewhere.length ? h("p", { class: "hint" }, M.t("runners.projects.elsewhere", { projects: names(elsewhere) })) : null,
      h("p", { class: "hint" }, M.tn("runners.projects.limits", { docs: h("a", { href: PROJECTS_DOCS, target: "_blank", rel: "noopener" }, M.t("runners.projects.docs")) })),
      allowed ? null : h("p", { class: "hint" }, M.t("runners.projects.unreported")),
      rows.length ? h("div", { class: "actions" }, cancel, " ", save) : null,
      result);
      body.hidden = !st.open;
      const toggle = h("button", { type: "button", class: "small projects-open", "aria-expanded": String(st.open), "aria-controls": prefix, "data-focus": "projects-open:" + r.id,
        onclick: () => { st.open = !st.open; body.hidden = !st.open; toggle.setAttribute("aria-expanded", String(st.open)); } },
      M.t("runners.projects.title"));
      return h("section", { class: "runner-projects" }, toggle, body);
    }

    function runnerCard(r) {
      const id = "runner-name-" + r.id;
      const nameInput = h("input", { id, value: r.name, pattern: NAME_PATTERN, required: true });
      const rename = h("form", {
        class: "inline-form rename",
        onsubmit: (e) => {
          e.preventDefault();
          const name = nameInput.value.trim();
          if (!NAME.test(name)) { status.fail(M.t("runners.failed.not_renamed"), { message: nameRule() }); return; }
          if (name === r.name) return;
          act(M.t("runners.busy.renaming"), M.t("runners.failed.renaming"), () => M.api.patch("/runners/" + encodeURIComponent(r.id), { name }));
        },
      }, h("label", { for: id }, M.t("runners.name")), nameInput, h("button", { type: "submit", class: "small" }, M.t("runners.rename")));
      const cred = r.credential;
      return h("article", { class: "runner", "aria-label": r.name },
        head(r),
        r.projects && r.projects.length
          ? h("p", null, M.t("runners.allowed_in", { projects: names(r.projects) }))
          : h("p", { class: "muted" }, M.t("runners.allowed_nowhere")),
        projectsOn(r),
        capabilities(r),
        agentsOn(r),
        proposalOn(r),
        cred
          ? h("p", { class: "muted" }, M.tn("runners.credential", { id: h("code", null, cred.id), time: formatTime(cred.created_at) }),
            cred.last_used_at ? " · " + M.t("runners.credential.used", { ago: formatAgo(cred.last_used_at) }) : "",
            cred.revoked_at ? " · " + (cred.revoked_reason ? M.t("runners.credential.revoked_why", { time: formatTime(cred.revoked_at), reason: cred.revoked_reason })
              : M.t("runners.credential.revoked", { time: formatTime(cred.revoked_at) })) : "")
          : null,
        h("div", { class: "runner-actions" },
          rename,
          h("button", {
            type: "button",
            onclick: () => act(M.t("runners.busy.repairing"), M.t("runners.failed.repairing"), () => pairCall({ runner_id: r.id }),
              (e) => showPairing(e, null, { runner_id: r.id, name: r.name, expires_at: e.expires_at, credential: cred && cred.id })),
          }, M.t("runners.repair")),
          r.credential_state === "active"
            ? h("button", {
              type: "button",
              class: "danger separated",
              onclick: () => {
                if (!window.confirm(M.t("runners.confirm.revoke", { name: r.name }))) return;
                act(M.t("runners.busy.revoking"), M.t("runners.failed.revoking"), () => M.api.post("/runners/" + encodeURIComponent(r.id) + "/revoke", {}));
              },
            }, M.t("runners.revoke"))
            : null,
          h("button", {
            type: "button",
            class: "danger" + (r.credential_state === "active" ? "" : " separated"),
            onclick: () => {
              if (!window.confirm(M.t("runners.confirm.remove", { name: r.name }))) return;
              act(M.t("runners.busy.removing"), M.t("runners.failed.removing"), () => M.api.del("/runners/" + encodeURIComponent(r.id)), showRemoved);
            },
          }, M.t("runners.remove"))));
    }

    function showRemoved(answer) {
      const still = answer.still_running || [];
      clear(panel);
      append(panel, h("div", { class: "flag", role: "status" },
        h("p", null, h("strong", null, M.t("runners.removed.title", { name: answer.name }))),
        still.length
          ? [h("p", null, M.tn("runners.removed.still", { command: h("code", null, "maity-runner stop-all") })),
          h("ul", null, still.map((id) => h("li", null, h("code", null, id))))]
          : h("p", null, M.t("runners.removed.nothing")),
        h("div", { class: "actions" }, h("button", { type: "button", onclick: () => clear(panel) }, M.t("runners.hide")))));
    }

    function showPairing(enrollment, proposal, waiting) {
      waitingFor = waiting;
      clear(panel);
      append(panel, pairSteps(enrollment, proposal, () => { waitingFor = null; clear(panel); }));
    }

    let pairName = null; // the form's name field, where the focus goes when it opens
    function pairForm() {
      const name = h("input", { id: "pair-name", required: true, pattern: NAME_PATTERN, maxlength: "31", placeholder: M.t("runners.pair.name_placeholder"),
        autocomplete: "off", spellcheck: "false", "aria-describedby": "pair-name-rule" });
      pairName = name;
      const ttl = h("select", { id: "pair-ttl" },
        [900, 600, 300].map((v) => h("option", { value: String(v) }, M.t("runners.pair.minutes", { count: v / 60 }))));
      ttl.value = "900";
      const boxes = pairProjects.map((p, i) => {
        const box = h("input", { type: "checkbox", id: "pair-attach-" + i });
        box.checked = true;
        return { p, box };
      });
      return h("form", {
        class: "inline-form pair-form",
        onsubmit: (e) => {
          e.preventDefault();
          const n = name.value.trim();
          if (!NAME.test(n)) { status.fail(M.t("runners.failed.no_line"), { message: M.t("runners.pair.name_rule", { rule: nameRule() }) }); name.focus(); return; }
          const attach = boxes.filter((b) => b.box.checked).map((b) => b.p.full_name);
          const chosen = pairProjects.filter((p) => attach.includes(p.full_name));
          const create = () => pairCall({ name: n, ttl_seconds: Number(ttl.value), attach });
          act(M.t("runners.busy.pairing"), M.t("runners.failed.pairing"), create,
            (enr) => showPairing(enr, proposalFor(new URL(enr.pair_url).origin, chosen), { name: n, expires_at: enr.expires_at }));
        },
      },
      h("h3", null, M.t("runners.pair.title")),
      h("p", { class: "hint" }, M.t("runners.pair.hint")),
      h("label", { for: "pair-name" }, M.t("runners.pair.name")), name, h("p", { class: "hint", id: "pair-name-rule" }, nameRule()),
      boxes.length ? h("fieldset", { class: "pair-projects" }, h("legend", null, M.t("runners.pair.allow_in")),
        boxes.map(({ p, box }) => h("label", { class: "check", for: box.id }, box, " " + p.name))) : null,
      h("label", { for: "pair-ttl" }, M.t("runners.pair.ttl")), ttl,
      h("div", { class: "actions" },
        h("button", { type: "button", class: "pair-cancel", onclick: () => { closePair(true); follow(false); } }, M.t("runners.pair.cancel")),
        h("button", { type: "submit" }, M.t("runners.pair.submit"))));
    }

    // Pair a runner at the head: a disclosure button for the form under it (aria-expanded,
    // aria-controls). Opened by the button, the focus goes to the name; Cancel and a second
    // press close it, the focus back on the button. What is typed stays across a close.
    const formSlot = h("div", { class: "pair-form-slot", id: "pair-form-slot" }, pairForm());
    const pairOpen = h("button", { type: "button", class: "primary pair-open", "aria-expanded": "false", "aria-controls": "pair-form-slot" },
      M.t("runners.pair.title"));
    // What the person does with the form, the address follows: /runners/pair open, /runners
    // closed, the entry changed in place and nothing drawn again (route.go quiet), so what is
    // typed stays and Back leaves the page as before. A link to /runners/pair (the "+" menu's
    // Runner) is then never the address one is at with the form closed, which the router would
    // skip, leaving the form shut (review of #2263, web/context/runners.md a7a3cb2a).
    function follow(open) {
      const at = M.route.current();
      if (at.path !== "/runners" && at.path !== "/runners/pair") return;
      const query = at.query.toString();
      M.route.go((open ? "/runners/pair" : "/runners") + (query ? "?" + query : ""), { quiet: true });
    }
    function openPair(focus) {
      formSlot.hidden = false;
      pairOpen.setAttribute("aria-expanded", "true");
      if (!focus) return;
      // On a page the router has not attached yet (a direct /runners/pair), the focus waits
      // until it is in the document, as js/join.js's focusSoon does.
      const name = pairName;
      if (name.isConnected === false) window.setTimeout(() => { if (name.isConnected !== false) name.focus(); }, 0);
      else name.focus();
    }
    function closePair(refocus) {
      formSlot.hidden = true;
      pairOpen.setAttribute("aria-expanded", "false");
      if (refocus) pairOpen.focus();
    }
    pairOpen.addEventListener("click", () => {
      const opening = formSlot.hidden;
      if (opening) openPair(true); else closePair(false);
      follow(opening);
    });
    formSlot.hidden = true;

    let hadLive = null; // whether the last drawing listed a runner
    let lastItems = [];
    function drawRunners(items) {
      lastItems = items;
      // A control of Edit projects that has the focus has it again after the redraw (its
      // data-focus key), as on the Settings tab: the periodic read must not take it away. Its
      // result too, which a save gives the focus.
      const had = document.activeElement && list.contains(document.activeElement) ? document.activeElement.getAttribute("data-focus") : null;
      clear(list);
      const live = items.filter((r) => !r.removed_at);
      if (!live.length) append(list, h("div", { class: "empty-state" }, h("p", null, M.t("runners.empty"))));
      // The last runner gone (removed here or elsewhere): the form opens, as on a page drawn with
      // none, no focus move. Only on that change, so a Cancel on the empty page stays closed
      // through the periodic reads.
      if (!live.length && hadLive) openPair(false);
      hadLive = live.length > 0;
      live.forEach((r) => append(list, runnerCard(r)));
      const again = had && Array.from(list.querySelectorAll("input, button, .runner-projects-result")).find((el) => el.getAttribute("data-focus") === had);
      if (again) again.focus();
      // The pairing on screen, also while no runner is paired yet: say when its runner has paired and come online;
      // once the line is used or expired it leaves the page.
      const wait = panel.querySelector(".pair-wait");
      if (waitingFor && wait) {
        const r = live.find((x) => (waitingFor.runner_id ? x.id === waitingFor.runner_id : x.name === waitingFor.name));
        const paired = r && r.credential_state === "active" && (!waitingFor.runner_id || (r.credential && r.credential.id) !== waitingFor.credential);
        // One line step per way (the service's install line, the terminal's pair line).
        const steps = panel.querySelectorAll(".pair-line-step");
        if (paired) {
          wait.textContent = r.presence === "online" ? M.t("runners.paired.online", { name: r.name }) : M.t("runners.paired.offline", { name: r.name });
          wait.className = "ok pair-wait";
          steps.forEach((step) => append(clear(step), M.t("runners.paired.used")));
        } else if (steps.length && Date.parse(waitingFor.expires_at) <= Date.now()) {
          steps.forEach((step) => append(clear(step), M.t("runners.paired.expired")));
          wait.textContent = "";
        }
      }
    }

    // The newest read draws: a periodic one still in flight when an action
    // reloads would otherwise answer last and undo what the action shows.
    let reads = 0;
    // Nothing once the page was left: a read answering late draws on no page.
    async function reload() {
      if (gone) return;
      const read = ++reads;
      const [r, e] = await Promise.all([M.api.getAll("/runners"), M.api.getAll("/runners/enrollments")]);
      const lines = await readLines(r.items);
      if (read !== reads || gone) return;
      keepLines(lines);
      drawRunners(r.items);
      drawEnrollments(e.items);
    }

    append(root, M.pageHead({ title: M.t("runners.title"), actions: [pairOpen] }),
      h("p", { class: "muted" }, M.t("runners.intro")),
      formSlot, panel, stepSlot, status.el, pending, list);
    // Asked for (/runners/pair): open, the name focused. No runner yet: open too, as the project's
    // Agents opens its join panel without an agent of one's own; the empty state names what a
    // runner is but not how to get one (web/context/runners.md). The focus stays where the page
    // puts it then: nothing was pressed.
    const asked = !!(args && args[0] === "pair");
    if (asked || !runners.items.some((r) => !r.removed_at)) openPair(false);
    keepLines(await readLines(runners.items));
    drawRunners(runners.items);
    drawEnrollments(enrollments.items);
    // After the last read, so the timer runs once the router has attached the page.
    if (asked) openPair(true);
    // Presence and capabilities emit no events: re-read them (docs/api.md §15.1).
    // One periodic read at a time: a slow one is not overtaken by the next tick,
    // which would leave every answer discarded and the page old.
    let polling = false;
    ctx.every(PRESENCE_MS, async () => {
      if (polling) return;
      polling = true;
      try {
        await reload();
      } catch (err) {
        status.fail(M.t("runners.failed.refresh"), err);
      } finally {
        polling = false;
      }
    });
  };

  M.runnerStarterConfig = starterConfig;
  M.runnerExistingOf = existingOf;
  M.runnerGitIdentities = gitIdentities;
  M.runnerConfigCommand = writeCommand;
  M.runnerShellWord = sq;
})(window.Maity);
