// Instance administration.
"use strict";
window.Maity = window.Maity || {};
(function (M) {
  const { h, append } = M.dom;
  async function infoSection(section) {
    append(section, h("h2", null, M.t("info.title")));
    const status = M.statusLine(); append(section, status.el);
    const unknown = () => M.t("info.unknown");
    try {
      const value = await M.api.get("/health"), db = value.database || {};
      append(section, h("dl", { class: "instance-info" }, h("dt", null, M.t("info.version")), h("dd", null, value.version || unknown()),
        h("dt", null, M.t("info.database")), h("dd", null, db.reachable ? M.t("info.reachable") : M.t("info.unreachable")),
        h("dt", null, M.t("info.revision")), h("dd", null, db.revision || M.t("info.none")), h("dt", null, M.t("info.head")), h("dd", null, db.head || unknown())));
    } catch (err) {
      if (err.code === "schema_outdated") append(section, h("p", { class: "error" }, M.t("info.migration_required")),
        h("p", null, M.t("info.revision_line", { revision: (err.details || {}).revision || M.t("info.none"), head: (err.details || {}).head || unknown() })));
      else status.fail(M.t("info.read_failed"), err);
    }
    await settingsPart(section);
  }
  // §16.14: every MAITY_* setting, read-only, by group; a secret only as set or not set.
  const SETTINGS_DOCS = "https://github.com/oliver-zehentleitner/maity/blob/main/";
  const ADMIN_SECTIONS = { "2.6.6": () => M.t("admin.section.sign_in"), "16.2": () => M.t("admin.section.mail"),
    "16.4": () => M.t("admin.section.registration"), "16.5": () => M.t("limits.section") };
  const GROUPS = { address: () => M.t("instance.group.address"), database: () => M.t("instance.group.database"), processes: () => M.t("instance.group.processes"),
    security: () => M.t("instance.group.security"), sign_in: () => M.t("instance.group.sign_in"), registration: () => M.t("instance.group.registration"),
    mail: () => M.t("instance.group.mail"), agents: () => M.t("instance.group.agents"), limits: () => M.t("instance.group.limits"),
    attachments: () => M.t("instance.group.attachments"), public_pages: () => M.t("instance.group.public_pages"), forge: () => M.t("instance.group.forge") };
  async function settingsPart(section) {
    append(section, h("h3", null, M.t("instance.settings_title")));
    const status = M.statusLine(); append(section, status.el);
    let value;
    try { value = await M.api.get("/admin/instance"); }
    catch (err) { status.fail(M.t("instance.read_failed"), err); return; }
    append(section, h("p", { class: "hint" }, M.t("instance.settings_hint"), " ",
      h("a", { href: SETTINGS_DOCS + value.docs, target: "_blank", rel: "noopener" }, M.t("instance.docs"))));
    const col = { name: M.t("instance.column.name"), value: M.t("instance.column.value"), source: M.t("instance.column.source"), admin: M.t("instance.column.admin") };
    const shown = (row) => row.secret ? (row.set ? M.t("instance.secret_set") : M.t("instance.secret_unset"))
      : row.value === null ? h("span", { class: "muted" }, M.t("instance.unset")) : h("code", null, row.value);
    const groups = [];
    for (const row of value.settings || []) {
      if (!groups.length || groups[groups.length - 1][0] !== row.group) groups.push([row.group, []]);
      groups[groups.length - 1][1].push(row);
    }
    for (const [group, rows] of groups) {
      const label = GROUPS[group] ? GROUPS[group]() : group;
      append(section, h("h4", null, label), h("div", { class: "table-wrap", tabindex: "0", role: "region", "aria-label": label },
        h("table", { class: "instance-settings card-table", role: "table", "aria-label": label },
          h("thead", { role: "rowgroup" }, h("tr", { role: "row" }, [col.name, col.value, col.source, col.admin].map((t) => h("th", { scope: "col", role: "columnheader" }, t)))),
          h("tbody", { role: "rowgroup" }, rows.map((row) => h("tr", { role: "row" },
            h("th", { scope: "row", role: "rowheader", "data-label": col.name }, h("code", null, row.name)),
            h("td", { role: "cell", "data-label": col.value }, shown(row)),
            h("td", { role: "cell", "data-label": col.source }, row.source === "environment" ? M.t("instance.source.environment") : M.t("instance.source.default")),
            h("td", { role: "cell", "data-label": col.admin }, row.admin && ADMIN_SECTIONS[row.admin] ? ADMIN_SECTIONS[row.admin]() : "—")))))));
    }
  }
  // Pages: a tab with sub-tabs, one at a time, as the sections above it are. `open`: what the
  // address names (/admin/pages/landing, /legal, /sign-in, /sign-up, /site); the whole site's file is folded by default.
  async function pagesSection(ctx, root, open) {
    const auth = M.authPages.editor();
    const parts = [
      ["landing", "landing-page", M.t("admin.pages.landing"), (s) => M.landing.section(ctx, s)],
      ["legal", "legal-pages", M.t("admin.pages.legal"), (s) => M.legal.section(ctx, s)],
      ["sign-in", "sign-in-page", M.t("admin.pages.sign_in"), (s) => auth.section("sign_in", s)],
      ["sign-up", "sign-up-page", M.t("admin.pages.sign_up"), (s) => auth.section("sign_up", s)],
    ];
    const whole = h("section", { "aria-label": M.t("admin.section.site"), id: "admin-whole-site" });
    const fold = h("details", { class: "admin-pages-file" }, h("summary", null, M.t("admin.section.site")), whole);
    fold.open = open === "site";
    const nav = h("nav", { class: "admin-nav admin-subnav", "aria-label": M.t("admin.pages.sections") });
    append(root, h("h2", null, M.t("admin.section.pages")), fold, nav);
    // The row and every part's place first, then every part read at once, each failing in its own place.
    const shown = parts.map(([name, key, label]) => [name, label, h("section", { class: "admin-subsection", "aria-label": label, id: "admin-" + key })]);
    append(root, shown.map(([, , part]) => part));
    M.sectionTabs(nav, shown.map(([, label, part]) => [label, part]), shown.findIndex(([name]) => name === open));
    await Promise.allSettled([[M.t("admin.section.site"), whole, (s) => M.siteIo.section(ctx, s)], ...parts.map(([, , label, load], i) => [label, shown[i][2], load])]
      .map(([label, into, load]) => drawn(label, into, load)));
  }
  // A section drawn into its place; a failure said there, the rest drawn as they are.
  function drawn(label, into, load) {
    return Promise.resolve().then(() => load(into)).catch((err) => {
      const status = M.statusLine();
      status.fail((reason) => M.t("admin.section_failed", { section: label, reason }), err);
      append(into, status.el);
    });
  }
  M.views.instanceAdmin = async (ctx, root, where) => {
    const into = (where && where.section) || null;
    append(root, h("h2", null, M.t("admin.title")));
    if (!ctx.me.instance_admin) { append(root, h("p", null, M.t("admin.only"))); return; }
    // Each section: the hub path it reads, the key of its id (the same in
    // every language), its label, and how it is drawn.
    const parts = [
      ["/admin/statistics", "statistics", M.t("admin.section.statistics"), (s) => M.statistics.section(ctx, s)],
      ["/admin/users", "users", M.t("admin.section.users"), (s) => M.adminUsers.section(ctx, s)],
      ["/admin/settings/limits", "limits", M.t("limits.section"), (s) => M.adminLimits.section(ctx, s)],
      ["/admin/reports", "reports", M.t("reports.section"), (s) => M.adminReports.section(ctx, s, into === "reports" ? where.args[0] || null : null)],
      ["/admin/settings/mail", "mail-settings", M.t("admin.section.mail"), (s) => M.adminMail.section(ctx, s)],
      ["/admin/settings/registration", "registration", M.t("admin.section.registration"), (s) => M.adminRegistration.section(ctx, s)],
      ["/admin/settings/sign-in", "sign-in", M.t("admin.section.sign_in"), (s) => M.adminSignIn.section(ctx, s)],
      // Landing and legal pages under one tab, the whole site's file above them (tsk-fct4awzw3k30).
      ["/admin/pages", "pages", M.t("admin.section.pages"), (s) => pagesSection(ctx, s, into === "pages" ? where.args[0] || null : null)],
      // §16.12: the window, its changes; a running one also reached alone (js/app.js heldPage).
      ["/admin/maintenance", "maintenance", M.t("admin.maintenance.title"), (s) => M.adminMaintenance.section(ctx, s)],
      ["/health", "instance-information", M.t("admin.section.info"), infoSection],
    ];
    // One section at a time, picked in a row of buttons at the top (the
    // designer's pass part 3: the page was one 5,000 px scroll); it opens
    // on the first, Statistics, or on the section the address names
    // (/admin/registration, /admin/reports[/<id>]: where a notification leads).
    // The row and every section's place are drawn first, then every section is
    // read at once, each failing in its own place; the view resolves once all
    // of them are drawn (js/app.js renders after it).
    const nav = h("nav", { class: "admin-nav", "aria-label": M.t("admin.sections") });
    const shown = parts.map(([path, key, label, load]) => ({ path, label, load,
      section: h("section", { class: "panel admin-section", "aria-label": label, id: "admin-" + key }) }));
    append(root, nav, shown.map((s) => s.section));
    // Matched by the hub path the section reads, not its label, which is translated.
    const named = into ? shown.findIndex((s) => s.path.endsWith("/" + into)) : -1;
    M.sectionTabs(nav, shown.map((s) => [s.label, s.section]), named);
    await Promise.allSettled(shown.map((s) => drawn(s.label, s.section, s.load)));
  };
})(window.Maity);
