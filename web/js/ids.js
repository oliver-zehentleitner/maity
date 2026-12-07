// Ids in text become links (the maintainer's ask, tsk-dcj6qwjxc9cq):
// wherever the dashboard renders what someone wrote, a well-formed card,
// request or member id links to its page, and #123 to the project
// repository's pull request or issue. Linked by shape only: no id is
// looked up, the page it opens says when there is no such thing. The
// link's text is the id as written, and outside the id's project a card's
// or request's carries the project's full name before it (docs/api.md
// §6.25: oliver/maity/tsk-…; the hub never parses the prefix, the
// dashboard reads it as a link); nothing else of
// the text changes, and no mention is made (§8.6 is the hub's). Code stays
// plain, except a code span that is one id alone (only()); fenced blocks
// are never passed here. An event's number, `seq 68216` or `seq-68216`,
// links to the dashboard's page of that event (docs/api.md §8.9,
// tsk-6g2h8dag2fkg), which opens it where it lives.
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h } = M.dom;

  // hub/src/maity_hub/ids.py: a prefix and 12 Crockford base32 characters
  // (no i, l, o, u). #n is a forge number (docs/api.md §6.13), not part of
  // a word, a path or a URL's fragment.
  // A card or request may carry its project's full name before it
  // (§6.25, models.py's handle and slug shapes): it links into that project.
  // A match right after a slash is kept or dropped in link(): a regular
  // expression cannot tell `#909/#911` from `issues/#5/#6`.
  const ID = /(?<![\w\-#&?=.])(?:(?:([a-z0-9][a-z0-9-]{1,30})\/([a-z0-9][a-z0-9-]{1,62})\/)?(tsk|req)-([0-9a-hjkmnp-tv-z]{12})|(agt|hum)-([0-9a-hjkmnp-tv-z]{12})|#([1-9][0-9]{0,6})|seq[ -]([1-9][0-9]{0,18}))(?![\w\-])/g;
  const PAGE = { tsk: "tasks", req: "inbox", agt: "team", hum: "team" };
  // An event's number (§8.9, "The dashboard's links"): lowercase `seq`, one
  // space or one hyphen, 1 to 19 digits without a leading zero, at most
  // 2⁶³ − 1 (the regular expression above holds all but the bound). Not in
  // a path or a URL: never after a slash, a `+`, `%`, `:` or `~`, never
  // before a slash or a `.` that goes on as a word (`seq-5.json`); `?seq=5`
  // never matches at all. `#…` stays a forge number.
  const SEQ_MAX = BigInt("9223372036854775807");
  const seqIn = (s, m) => !/[/+%:~]/.test(s[m.index - 1] || "")
    && !/^(?:\/|\.\w)/.test(s.slice(m.index + m[0].length)) && BigInt(m[8]) <= SEQ_MAX;

  // The forge numbers resolve on: GitHub only (§6.13, the one forge of V1),
  // read as the hub reads a repository (hub/src/maity_hub/forge.py): the
  // host github.com in any case, owner and name the first two segments.
  function forgeBase(url) {
    const m = /^https:\/\/([^/?#\s]+)\/([A-Za-z0-9-]+)\/([A-Za-z0-9._-]+?)(?:\.git)?(?:[/?#].*)?$/.exec(String(url || ""));
    return m && m[1].toLowerCase() === "github.com" ? "https://github.com/" + m[2] + "/" + m[3] : null;
  }

  // Where a text belongs: the project it is part of, from a view's context,
  // and whether it is shown outside that project (the global chat, the
  // views across projects). Read along from outside (/observe,
  // ctx.outsider) nothing of the project opens, so nothing links, as for a
  // member's name (M.dom.memberRef).
  function where(ctx) {
    if (!ctx || ctx.outsider) return { slug: null, repository: null };
    const p = ctx && ctx.project;
    return { slug: (ctx && ctx.slug) || null, repository: (p && p.repository && p.repository.url) || null,
      outside: !!(ctx.scope && ctx.scope !== "project") };
  }

  // A card's or a request's reference as it reads: the id alone inside its
  // project, `<full name>/<id>` outside it (§6.25). The one place that
  // writes the prefix.
  const ref = (full, id, outside) => (outside && full ? full + "/" + id : id);

  // A reference's text as nodes: a full one (`owner/slug/tsk-…`) may wrap in its project's
  // name and right before the id, never inside the id (tsk-e9d52pfhvk3v: on a phone a chat
  // bubble grew past the screen with an unbreakable `oliver-zehentleitner/maity/req-…`).
  // The text reads and copies as written.
  function refText(text) {
    const cut = text.lastIndexOf("/");
    return cut < 0 ? [text] : [h("span", { class: "ref-prefix" }, text.slice(0, cut + 1)), h("wbr"), h("span", { class: "ref-id" }, text.slice(cut + 1))];
  }
  const refClass = (text) => (text.includes("/") ? "id-ref full" : "id-ref");

  // A text as strings and links. `at`: {slug, repository, outside}; without
  // a slug ids stay text (there is no page to open), without a GitHub
  // repository numbers do.
  function link(text, at) {
    const s = String(text == null ? "" : text);
    const slug = at && at.slug;
    const forge = at && forgeBase(at.repository);
    if (!slug && !forge) return [s];
    const out = [];
    let from = 0;
    let lastEnd = -1;
    for (const m of s.matchAll(ID)) {
      // After a slash only as the next of a list of references (#909/#911);
      // otherwise the slash belongs to a path or a URL.
      if (s[m.index - 1] === "/" && lastEnd !== m.index - 1) continue;
      // An event's number links into the text's own project only (§8.9:
      // a text with no project of its own links none).
      if (m[8] !== undefined) {
        if (!seqIn(s, m)) continue;
        const route = slug ? "/" + M.api.projectPath(slug) + "/events/" + m[8] : null;
        if (!route || !M.route.isRoute(route)) continue;
        lastEnd = m.index + m[0].length;
        if (m.index > from) out.push(s.slice(from, m.index));
        out.push(h("a", { class: "id-ref seq-ref", href: route }, m[0]));
        from = lastEnd;
        continue;
      }
      lastEnd = m.index + m[0].length;
      const kind = m[3] || m[5];
      const id = kind && kind + "-" + (m[4] || m[6]);
      // The project the id names, else the text's own. A first word the
      // dashboard or the hub keeps for itself (api, admin, …) names no
      // project, and only a path of the dashboard is ever a link here:
      // anything else is the id as text, never a broken or foreign target.
      const project = m[1] ? m[1] + "/" + m[2] : slug;
      const named = !m[1] || !(M.reservedFirst || []).includes(m[1]);
      const route = kind && slug && named ? "/" + M.api.projectPath(project) + "/" + PAGE[kind] + "/" + id : null;
      const href = kind
        ? (route && M.route.isRoute(route) ? route : null)
        : (forge ? forge + "/issues/" + m[7] : null);
      if (!href && !kind) continue;
      if (m.index > from) out.push(s.slice(from, m.index));
      // An id with nowhere to open still reads as one, never broken.
      const shown = !href || !kind || m[1] ? m[0] : kind === "tsk" || kind === "req" ? ref(slug, id, at.outside) : id;
      if (!href) out.push(h("span", { class: refClass(shown) }, refText(shown)));
      else out.push(kind
        ? h("a", { class: refClass(shown), href }, refText(shown))
        : h("a", { class: "id-ref", href, rel: "noopener noreferrer", target: "_blank" }, m[0]));
      from = m.index + m[0].length;
    }
    if (from < s.length || !out.length) out.push(s.slice(from));
    return out;
  }

  // Only the links of a text, for a place that cannot hold links itself
  // (an entry's title inside its button).
  const refs = (text, at) => link(text, at).filter((x) => typeof x !== "string");

  // A code span that is one id and nothing else, as a link drawn as code:
  // agents write ids in backticks, and the reader wants the card, not a
  // copy of its id. Anything more in the span, or an id with nowhere to
  // open, is null: the span stays code that copies itself.
  function only(text, at) {
    const parts = link(String(text).trim(), at);
    // Card, request and member ids only: a lone #12 in backticks stays code.
    const a = parts.length === 1 && typeof parts[0] !== "string" && parts[0].tagName === "A" && parts[0].textContent.charAt(0) !== "#" ? parts[0] : null;
    if (a) a.appendChild(h("code", null, Array.from(a.childNodes)));
    return a;
  }

  // A reference as drawn text, not a link, for a place inside a link already (the inbox's
  // Card row): the same markup as link() gives it, so a full one wraps the same way.
  const plain = (text) => h("span", { class: refClass(String(text)) }, refText(String(text)));

  // SEQ_MAX: the one bound of an event's number, js/event.js reads it. forgeBase is read outside
  // this file only by tools/smoke.js ("ids: the repository read as the hub reads it").
  M.ids = { link, refs, only, where, ref, plain, forgeBase, SEQ_MAX };
})(window.Maity);
