// Two pages of All projects (/all/jour-fixe, /all/why): a project's Jour fixe
// and Why side by side, read per project from the endpoints the project's own
// pages use, so each project's rules on who sees what stay as they are. The
// hub has no read across projects (context/shell.md). And What's new (/all/whats-new), below.
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append, clear, formatTime } = M.dom;

  // One section per project, in the header's order, each filled when its own
  // answer comes: a slow or failing project holds up and hides no other.
  function perProject(ctx, root, title, intro, path, draw) {
    append(root, h("h2", null, title), h("p", { class: "muted" }, intro));
    if (!ctx.projects.length) { append(root, h("p", { class: "muted" }, M.t("all.page.no_projects"))); return; }
    // Not awaited: the page is drawn once the view returns, so it must not wait for an answer.
    ctx.projects.forEach((p) => {
      const box = h("div", null, h("p", { class: "muted" }, M.t("all.page.reading")));
      append(root, h("section", { class: "all-project", "data-project": p.full_name, "aria-label": p.name || p.full_name },
        h("h3", null, h("a", { href: "/" + p.full_name + "/" + draw.view }, p.name || p.full_name)), box));
      M.api.get("/projects/" + M.api.projectPath(p.full_name) + path).then(
        (answer) => append(clear(box), draw.answer(p, answer)),
        (err) => append(clear(box), draw.refused(p, err)));
    });
  }

  const unread = (err) => h("p", { class: "send-status failed" }, M.t("all.page.unread", { reason: err.message }));

  const jourFixe = {
    view: "jour-fixe",
    answer: (p, state) => ((state.series || []).length
      ? h("ul", { class: "all-jf-series" }, state.series.map((s) => h("li", { "data-series": s.id },
        // An owner's series an admin may not read has no topic (§20.1): said, its id is no name.
        M.jourFixeSeries.isPrivate(s) ? h("em", null, M.t("all.jf.private")) : h("strong", null, s.topic),
        h("span", { class: "muted" }, " · " + (s.enabled
          ? M.t("jf.next", { at: s.next_at ? formatTime(s.next_at) : M.t("jf.next.none") }) : M.t("jf.not_scheduled"))),
        s.current_round
          ? h("p", { class: "jf-current" }, M.t("jf.current"), " ",
            h("a", { href: "/" + p.full_name + "/jour-fixe/" + encodeURIComponent(s.current_round.id) }, M.jourFixe.statusWord(s.current_round.status)))
          : null)))
      : h("p", { class: "muted" }, M.t("all.jf.none"))),
    refused: (p, err) => unread(err),
  };

  const whyDrawn = (answer, note) => [note || null, M.why.summaryBox(answer),
    answer.summary.attention
      ? h("details", null, h("summary", null, M.t("why.attention.title")), M.why.attentionList(answer)) : null];

  const why = {
    view: "why",
    answer: (p, answer) => whyDrawn(answer),
    refused: (p, err) => {
      if (err.code === "ktw_not_configured") return h("p", { class: "muted" }, M.t("all.why.none"));
      if (err.code === "ktw_unavailable") {
        const { last, note } = M.why.unavailable(err);
        return last ? whyDrawn(last, note) : note;
      }
      return unread(err);
    },
  };

  M.views.allJourFixe = (ctx, root) => perProject(ctx, root, M.t("all.page.jour_fixe"), M.t("all.jf.intro"), "/jour-fixe", jourFixe);
  M.views.allWhy = (ctx, root) => perProject(ctx, root, M.t("all.page.why"), M.t("all.why.intro"), "/keep-the-why", why);

  // What's new (/all/whats-new, tsk-42dgb3myqgmq; docs/api.md §5.1 "Seen release"): the releases of
  // this hub, newest first, from js/whats-new.js, which web/tools/whats_new.py builds from
  // CHANGELOG.md and whats-new.json. Loaded once, when the help menu's mark or the page needs it.
  const LIST = "js/whats-new.js";
  const CHANGES = "https://github.com/oliver-zehentleitner/maity/blob/main/CHANGELOG.md#";
  let loading = null;
  // A member who has the mark: once per page load, a human whose seen_release is null gets the
  // newest release stored, so the next release is the first one marked.
  let based = null;
  function releases() {
    if (Array.isArray(window.MAITY_WHATS_NEW)) return Promise.resolve(window.MAITY_WHATS_NEW);
    loading = loading || new Promise((resolve, reject) => {
      const done = () => { loading = null; return Array.isArray(window.MAITY_WHATS_NEW) ? resolve(window.MAITY_WHATS_NEW) : failed(); };
      const s = h("script", { src: LIST + M.assetQuery(LIST), onload: done, onerror: () => failed() });
      function failed() { s.remove(); loading = null; reject(new Error(M.t("whats_new.unread"))); }
      append(document.head, s);
    });
    return loading;
  }
  // The releases after the one seen, by their place in the list, never by their numbers. None for
  // a reader who is no human, has seen none yet (null: all up to now counts as seen) or names a
  // release the list lacks.
  function unseen(me, list) {
    const at = me && me.kind === "human" && me.seen_release ? list.findIndex((r) => r.version === me.seen_release) : -1;
    return at > 0 ? list.slice(0, at) : [];
  }
  // The dot on the help button (and, on a narrow phone, on the profile, whose menu has the entries).
  // Only into the header of this context: a late answer never touches a later page's or account's.
  function show(ctx, on) {
    const head = document.getElementById("header");
    if (!head || head.chatCtx !== ctx) return;
    ctx.helpNew = on;
    head.querySelectorAll(".help-dot").forEach((dot) => { dot.hidden = !on; });
    const button = head.querySelector("button.help-menu");
    const label = on ? M.t("menu.help.label_new") : M.t("menu.help.label");
    if (button) { button.setAttribute("aria-label", label); button.setAttribute("title", label); }
  }
  async function seen(ctx, version) {
    const answer = await M.api.patch("/me", { seen_release: version });
    const now = document.getElementById("header").chatCtx;
    if (answer && answer.member && "seen_release" in answer.member && now && now.me && now.me.id === ctx.me.id) ctx.me.seen_release = answer.member.seen_release;
  }
  async function mark(ctx) {
    if (!ctx.me || ctx.me.kind !== "human") return;
    const list = await releases().catch(() => null);
    if (!list || !list.length || document.getElementById("header").chatCtx !== ctx) return;
    if (ctx.me.seen_release === null && based !== ctx.me.id && ctx.scope !== "all-whats-new") {
      based = ctx.me.id;
      seen(ctx, list[0].version).catch(() => {});
    }
    show(ctx, unseen(ctx.me, list).length > 0);
  }

  M.views.whatsNew = async (ctx, root) => {
    append(root, h("h2", null, M.t("whats_new.title")), h("p", { class: "muted" }, M.t("whats_new.intro")));
    let list;
    try {
      list = await releases();
    } catch (err) {
      append(root, h("p", { class: "send-status failed", role: "alert" }, err.message));
      return;
    }
    if (!list.length) { append(root, h("p", { class: "muted" }, M.t("whats_new.none"))); return; }
    const fresh = unseen(ctx.me, list).map((r) => r.version);
    const lang = M.i18n.language;
    if (list.some((r) => r.highlights.en && !r.highlights[lang])) append(root, h("p", { class: "muted" }, M.t("whats_new.english")));
    append(root, list.map((r) => {
      // English where the reader's language has none yet, said as such (lang) to a screen reader.
      const own = r.highlights[lang] ? lang : "en";
      return h("section", { class: "whats-new-release", "data-version": r.version },
        h("h3", null, r.version, " ", h("time", { class: "muted", datetime: r.date }, M.fmt.when(r.date, { year: "numeric", month: "long", day: "numeric", timeZone: "UTC" })),
          fresh.includes(r.version) ? [" ", h("span", { class: "whats-new-mark" }, M.t("whats_new.new"))] : null),
        r.highlights[own] ? h("ul", { lang: own }, r.highlights[own].map((line) => h("li", null, line))) : null,
        h("p", null, h("a", { href: CHANGES + r.anchor, target: "_blank", rel: "noopener noreferrer" }, M.t("whats_new.all_changes"))));
    }));
  };
  // Shown (app.js calls it once the page is in place and still current): the newest release counts
  // as seen (§5.1), a human's only, and the mark goes. The marker only moves forward, from null or a
  // release of this list: one the list lacks is a newer deployment's and stays (review of #2826).
  function opened(ctx, root, here) {
    const list = window.MAITY_WHATS_NEW, me = ctx.me;
    if (!me || me.kind !== "human" || !root.querySelector(".whats-new-release") || !here()) return;
    if (me.seen_release !== null && list.findIndex((r) => r.version === me.seen_release) < 1) return;
    seen(ctx, list[0].version).then(() => { if (here()) show(ctx, false); }, () => {});
  }
  M.whatsNew = { mark, opened, releases, unseen };
})(window.Maity);
