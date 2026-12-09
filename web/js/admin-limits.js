// Limits, a section of /admin (docs/api.md §16.5; js/instance-admin.js
// shows it to the instance admin only): the caps on what one human may
// hold — agent profiles, the live instances of all of them and organisations owned —, on the projects per namespace (a human's
// or an organisation's) and on the earlier names of one id (a human, an organisation, an agent
// profile or a project), with each value's source (§16.2) and how many humans, namespace
// owners or ids are at or over it, the attachment storage of
// each project (no count beside it: a project's own total is in its view, §6.1), and the
// attachment storage of the whole hub with what is stored now. A value is
// a number (1–10000; earlier names 1–8, never no limit; a project's storage in MiB, the hub's in GiB,
// both sent as bytes), no limit, or the
// default; one set by the environment is shown and not changed here, and
// a number left as it was is not sent again. Only what changed is sent, and a change
// asks for the password or a code where the hub requires it (§2.8.4).
// Lowering a value deletes and pauses nothing (§16.5).
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append, clear } = M.dom;

  const PATH = "/admin/settings/limits";
  const GIB = 1024 * 1024 * 1024;
  const MIB = 1024 * 1024;
  // What is stored: in MiB below 1 GiB, so a hub with a few files does not read as empty.
  // Rounded to a tenth of a MiB first, so a total just under 1 GiB does not read as 1,024 MiB.
  const stored = (bytes) => (Math.round((bytes / MIB) * 10) / 10 < 1024
    ? M.t("limits.storage.used_mib", { size: M.fmt.number(bytes / MIB, { maximumFractionDigits: 1 }) })
    : M.t("limits.storage.used", { size: M.fmt.number(bytes / GIB, { maximumFractionDigits: 2 }) }));
  const FIELDS = [
    { key: "max_agents_per_human", at: "humans_at_limit", label: () => M.t("limits.agents.label"), hint: () => M.t("limits.agents.hint"),
      atWords: (n) => M.t("limits.agents.at", { count: n }), unit: 1, max: 10000, invalid: () => M.t("limits.error.invalid") },
    // The live instances of all the agents one person owns, across every project (§16.5).
    { key: "max_instances_per_human", at: "humans_at_instance_limit", label: () => M.t("limits.instances.label"), hint: () => M.t("limits.instances.hint"),
      atWords: (n) => M.t("limits.instances.at", { count: n }), unit: 1, max: 10000, invalid: () => M.t("limits.error.invalid") },
    { key: "max_orgs_per_human", at: "humans_at_org_limit", label: () => M.t("limits.orgs.label"), hint: () => M.t("limits.orgs.hint"),
      atWords: (n) => M.t("limits.orgs.at", { count: n }), unit: 1, max: 10000, invalid: () => M.t("limits.error.invalid") },
    { key: "max_projects_per_owner", at: "owners_at_project_limit", label: () => M.t("limits.projects.label"), hint: () => M.t("limits.projects.hint"),
      atWords: (n) => M.t("limits.projects.at", { count: n }), unit: 1, max: 10000, invalid: () => M.t("limits.error.invalid") },
    // Earlier names of one id (§6.24–§6.26): 1 to 8, and no "no limit" to choose.
    { key: "max_aliases", at: "names_at_alias_limit", label: () => M.t("limits.aliases.label"), hint: () => M.t("limits.aliases.hint"),
      atWords: (n) => M.t("limits.aliases.at", { count: n }), unit: 1, max: 8, bounded: true, invalid: () => M.t("limits.error.invalid_aliases") },
    // Each project's alike, whoever owns it (§8.7): in MiB here, bytes for the hub, 1 MiB to 1 PiB.
    { key: "max_attachment_storage_per_project", label: () => M.t("limits.project_storage.label"), hint: () => M.t("limits.project_storage.hint"),
      unit: MIB, max: 1024 * 1024 * 1024, invalid: () => M.t("limits.error.invalid_project_storage") },
    // The whole hub's, not a person's (§8.7): in GiB here, bytes for the hub, 1 GiB to 1 PiB.
    { key: "max_attachment_storage", at: "attachment_storage_used", label: () => M.t("limits.storage.label"), hint: () => M.t("limits.storage.hint"),
      atWords: (n) => stored(n), unit: GIB, max: 1024 * 1024, invalid: () => M.t("limits.error.invalid_storage") },
  ];
  const SOURCES = { default: () => M.t("limits.source.default"), admin: () => M.t("limits.source.admin"), env: () => M.t("limits.source.env") };
  const sourceOf = (s) => (Object.hasOwn(SOURCES, s) ? SOURCES[s]() : s);
  const REASONS = { out_of_range: () => M.t("limits.error.invalid"), invalid: () => M.t("limits.error.invalid"), set_by_environment: () => M.t("limits.error.env"),
    read_only: () => M.t("limits.error.read_only"), extra_forbidden: () => M.t("limits.error.unknown") };

  async function section(ctx, root) {
    const status = M.statusLine();
    const body = h("div");
    const stepSlot = h("div", { class: "step-up-slot" });
    stepSlot.hidden = true;
    append(root, h("h2", null, M.t("limits.title")), h("p", { class: "muted" }, M.t("limits.intro")), status.el, stepSlot, body);
    let current = await M.api.get(PATH);

    function draw(said) {
      clear(body);
      const formStatus = M.statusLine();
      const parts = FIELDS.map((f) => {
        const v = current[f.key] || { value: null, source: "default" };
        const id = "limits-" + f.key;
        const locked = v.source === "env";
        // How the value is chosen: a number, no limit, or the default.
        const mode = h("select", { id: id + "-mode", disabled: locked ? true : null },
          h("option", { value: "number" }, M.t("limits.mode.number")),
          f.bounded ? null : h("option", { value: "unlimited" }, M.t("limits.mode.unlimited")),
          h("option", { value: "default" }, M.t("limits.mode.default")));
        mode.value = v.source === "default" ? "default" : v.value === "unlimited" ? "unlimited" : "number";
        const number = h("input", { id, type: "number", min: "1", max: String(f.max), step: "1", disabled: locked ? true : null,
          "aria-describedby": id + "-hint " + id + "-error" });
        // A stored value that is no whole GiB or MiB (set in bytes) is shown rounded and kept unless edited.
        const shown = typeof v.value === "number" ? String(f.unit === 1 ? v.value : Math.round((v.value / f.unit) * 100) / 100) : "";
        number.value = shown;
        const showNumber = () => { number.hidden = mode.value !== "number"; };
        mode.addEventListener("change", showNumber);
        showNumber();
        // Typed into: then the number counts even when it equals the rounded value shown.
        let touched = false;
        number.addEventListener("input", () => { touched = true; });
        const error = h("p", { class: "field-error", id: id + "-error", role: "alert" });
        return { f, v, mode, number, shown, touched: () => touched, error, locked, nodes: h("fieldset", { class: "limits-field field-stack" },
          h("legend", null, f.label()),
          h("label", { for: id + "-mode" }, M.t("limits.mode")), mode,
          h("label", { for: id, class: "visually-hidden" }, f.label()), number,
          h("p", { class: "hint", id: id + "-hint" }, f.hint() + " " + (locked ? M.t("limits.locked") : M.t("limits.source", { source: sourceOf(v.source) }))),
          f.at ? h("p", { class: "muted limits-at" }, f.atWords(current[f.at] || 0)) : null,
          error) };
      });
      const save = h("button", { type: "submit" }, M.t("limits.save"));
      append(body, h("form", {
        class: "inline-form admin-limits",
        // The script checks each field itself: a stored storage value that is no whole unit,
        // shown rounded, must not let the browser's step check stop the whole form.
        novalidate: true,
        onsubmit: async (e) => {
          e.preventDefault();
          const patch = {};
          let bad = null;
          parts.forEach((p) => {
            p.error.textContent = "";
            p.number.removeAttribute("aria-invalid");
            if (p.locked) return;
            let want;
            if (p.mode.value === "default") want = null;
            else if (p.mode.value === "unlimited") want = "unlimited";
            else if (typeof p.v.value === "number" && p.v.source !== "default" && !p.touched() && p.number.value === p.shown) return;
            else {
              const n = Number(p.number.value);
              if (!Number.isInteger(n) || n < 1 || n > p.f.max) {
                p.error.textContent = p.f.invalid();
                p.number.setAttribute("aria-invalid", "true");
                bad = bad || p.number;
                return;
              }
              want = n * p.f.unit;
            }
            const now = p.v.source === "default" ? null : p.v.value;
            if (want !== now) patch[p.f.key] = want;
          });
          if (bad) { bad.focus(); return; }
          if (!Object.keys(patch).length) { formStatus.ok(M.t("limits.unchanged")); return; }
          save.disabled = true;
          formStatus.busy(M.t("limits.saving"));
          try {
            current = await M.stepUp.run(() => M.api.patch(PATH, patch), stepSlot, M.t("limits.step_up"));
            draw(M.t("limits.saved"));
          } catch (err) {
            save.disabled = false;
            if (err.code === "cancelled") { formStatus.done(); return; }
            // Said at its field; a refusal naming no field shown here is said in the status line.
            const said = M.fieldRefusal(err, {
              at: Object.fromEntries(parts.map((p) => [p.f.key, p.error])),
              reasons: (why, key) => {
                const p = parts.find((x) => x.f.key === key);
                // `out_of_range` since the limits of one project or account (§16.5.1); `invalid` is
                // what a hub before that answers, read too for one release.
                return p && (why === "out_of_range" || why === "invalid") ? p.f.invalid() : Object.hasOwn(REASONS, why) ? REASONS[why]() : why;
              },
            });
            if (said && said.at.length) { formStatus.done(); return; }
            formStatus.fail(M.t("limits.not_saved"), err);
          }
        },
      }, parts.map((p) => p.nodes), h("p", { class: "hint" }, M.t("limits.lowering")), save, formStatus.el));
      if (said) append(body, h("p", { class: "ok", role: "status" }, said));
    }
    draw();
    status.done();
  }

  M.adminLimits = { section };
})(window.Maity);
