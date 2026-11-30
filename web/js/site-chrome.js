// The frame of the pages without a session (docs/api.md §16.7.5): the landing page's header and
// full footer around the sign-in and registration wherever they are drawn without a session, from GET /site/chrome in the page's language, with
// the frame's three stylesheets under /assets/landing/. The hub draws the same frame around
// its landing and legal pages from the same model (hub/src/maity_hub/render.py), so the markup
// here is that file's. The stylesheets are on only while such a page stands: landing.css sets
// :root, body, headings and links for the whole document, so every other view leaves the frame
// (app.js render: in one place once a session is known, else in each view that is not the door). A failed read draws the page without header and footer, as sign-in never
// depends on this call (§16.7.4); the door's own layout still comes from public-pages.css.
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append } = M.dom;
  // Asked without ?v=<digest>: the hub then answers the current file with no-cache and an ETag
  // (hub/src/maity_hub/landing_files.py), so a revalidation costs no body and never goes stale.
  // Where the hub's shell already links one with its digest (a stored page in the dashboard's
  // design, §16.9), that link is taken over instead, so the file is loaded once.
  // The third is the public pages' design (the project's hero, its figures band, its tab bar, the
  // sections), the hub's own as it stores those pages in it (§16.9); it builds on the landing's
  // tokens and classes, so it comes last.
  const SHEETS = ["/assets/landing/landing.css", "/assets/landing/public-pages.css", "/assets/landing/public-sections.css"];
  const ON = "public-frame";
  let links = [];
  let header = null;
  let footer = null;
  // Each drawing counts; an answer for an earlier one, or one after leave(), draws nothing.
  let round = 0;

  // The frame's sheets already in the head: the shell's, with their digest, or ours.
  function linkedSheets() {
    return Array.from(document.head.querySelectorAll("link"))
      .filter((l) => l.getAttribute("rel") === "stylesheet" && SHEETS.includes((l.getAttribute("href") || "").split("?")[0]));
  }
  function sheets(on) {
    if (!on && !links.length) {
      // Leaving before the frame was ever entered (a failed page, a session found after all):
      // the shell's links are not taken over yet, but are on, and landing.css styles the whole
      // document, so they go off too.
      linkedSheets().forEach((link) => { link.disabled = true; });
      return;
    }
    if (on && !links.length) {
      const linked = linkedSheets();
      links = SHEETS.map((href) => {
        const had = linked.find((l) => (l.getAttribute("href") || "").split("?")[0] === href);
        if (had) return had;
        const link = document.createElement("link");
        link.setAttribute("rel", "stylesheet");
        link.setAttribute("href", href);
        document.head.appendChild(link);
        return link;
      });
    }
    links.forEach((link) => { link.disabled = !on; });
  }
  function mark(on) {
    const root = document.documentElement;
    const names = (root.className || "").split(/\s+/).filter((c) => c && c !== ON);
    root.className = (on ? names.concat(ON) : names).join(" ");
  }
  // The header and the footer the hub put into the served page (data-served-frame, hub/src/
  // maity_hub/shell.py `page_in_shell`): the same frame as drawn below, so a visitor without
  // script has the links. Drawn once the read answers, they are replaced by this file's own;
  // while the read is pending or fails, they stay. A view that leaves the frame removes them.
  // Sign in (`next=`) and the footer's language links belong to the route that stands
  // (`data-served-path`). A later enter() rewrites only those two, from the current route's
  // own path and query (only `lang` is replaced on a language link, as language() does once
  // the frame is taken over), including a query-only change on the same path. Other anchors
  // (an operator-configured header CTA to a project) stay as they are, so a failed read
  // after an in-app move does not send the visitor back and does not retarget the CTA (A2820).
  function served() {
    return ["site-header", "site-footer"].map((id) => document.getElementById(id))
      .filter((el) => el && el.getAttribute("data-served-frame") != null);
  }
  function retargetServed() {
    const at = M.route && M.route.current ? M.route.current() : null;
    const path = at && at.path;
    if (!path) return;
    served().forEach((el) => {
      const sign = el.querySelector("a.signin");
      if (sign) {
        const href = sign.getAttribute("href") || "";
        const cut = href.indexOf("#");
        const before = cut < 0 ? href : href.slice(0, cut);
        const hash = cut < 0 ? "" : href.slice(cut);
        if (/^\/login(?:\?|$)/.test(before) && /[?&]next=/.test(before)) {
          sign.setAttribute("href", before.replace(/([?&])next=[^&]*/, "$1next=" + encodeURIComponent(path)) + hash);
        }
      }
      el.querySelectorAll("p.langs a").forEach((a) => {
        const tag = a.getAttribute("lang");
        if (!tag) return;
        const query = new URLSearchParams(at.query);
        query.set("lang", tag);
        a.setAttribute("href", path + "?" + query.toString());
      });
      el.setAttribute("data-served-path", path);
    });
  }
  function drop() {
    if (header) header.remove();
    if (footer) footer.remove();
    header = footer = null;
    const app = document.getElementById("header");
    if (app && !served().length) app.hidden = false;
    line();
  }

  // The product line (§16.13) stands where render() wants it (not under a stored hub page), and
  // neither a frame footer stands nor a drawing without a known session waits to learn whether
  // it gets one: the landing page's footer takes its place (req-5k1gvfsmcg9k). So it shows
  // neither while a read is pending, on the way in or between the frame's pages, nor once the
  // frame stands, and comes back where the frame is left or not drawn (a failed read, a model
  // without header or footer).
  let lineWanted = true, lineHeld = false;
  function line(wanted, held) {
    if (wanted !== undefined) lineWanted = !!wanted;
    if (held !== undefined) lineHeld = !!held;
    if (M.productLine) M.productLine.show(lineWanted && !lineHeld && !footer && !document.getElementById("site-footer"));
  }

  // An address of the model as a link: an https URL, or a path of this host. A dashboard route
  // goes through M.route.href (fixture mode keeps it in the fragment); every other path, the
  // landing page with its section, a legal page or ?lang=, is a page load as on the hub's pages.
  function link(item, attrs) {
    const href = item.href;
    const path = typeof href === "string" ? href.split(/[?#]/)[0] : "";
    const local = typeof href === "string" && /^\/(?![/\\])/.test(href) && !/[\s\p{Cc}\p{Cf}\\]/u.test(href);
    if (!local && !M.dom.safeUrl(href)) return h("span", null, item.label);
    const a = h("a", attrs || null, item.label);
    a.setAttribute("href", local && path !== "/" && M.route.isRoute(href.split("#")[0]) ? M.route.href(href.split("#")[0]) : href);
    // As every outside link of the dashboard: no referrer, since these pages' addresses can hold an
    // invitation's token (?next=/invite/…); a social link that names its owner's profile is rel=me (§16.7.5).
    if (!local) a.setAttribute("rel", (item.rel === "me" ? ["noopener", "noreferrer", "me"] : ["noopener", "noreferrer"]).join(" "));
    return a;
  }

  // The mark as the hub inlines it (landing_assets/mark.svg), without its style attributes: the
  // dashboard's policy (default-src 'self', no inline style) refuses them. Its colours, the
  // header's tokens, come from public-pages.css (`.site-header .mark rect`, …).
  const SVG = "http://www.w3.org/2000/svg";
  function home() {
    const svg = document.createElementNS(SVG, "svg");
    [["viewBox", "0 0 64 64"], ["aria-hidden", "true"], ["focusable", "false"], ["class", "mark"]].forEach(([k, v]) => svg.setAttribute(k, v));
    const part = (tag, attrs) => {
      const el = document.createElementNS(SVG, tag);
      Object.entries(attrs).forEach(([k, v]) => el.setAttribute(k, v));
      svg.appendChild(el);
    };
    part("rect", { x: "26", y: "4", width: "12", height: "12", rx: "3" });
    [[51, 21], [51, 43], [32, 54], [13, 43], [13, 21]].forEach(([cx, cy]) => part("circle", { cx: String(cx), cy: String(cy), r: "6" }));
    part("path", { d: "M23.5 38V31a4.25 4.25 0 0 1 8.5 0v7M32 31a4.25 4.25 0 0 1 8.5 0v7", fill: "none", "stroke-width": "3.5" });
    const a = h("a", { class: "brand" }, svg, "maity");
    // The instance's start page, the hub's own (§16.7): a page load, in fixture mode too; M.route
    // leaves every click on `/` to the browser (web/context/routing.md).
    a.setAttribute("href", "/");
    return a;
  }

  // The landing page's header: the mark, the sections, sign in and the call to action. The page
  // being drawn marks its own link as the current one.
  function siteHeader(model, current, next) {
    const top = model.header || {};
    // A page a visitor reads (js/visitor.js): Sign in comes back to it, as the app's bar's link did.
    const signIn = top.sign_in && next && typeof top.sign_in.href === "string" && top.sign_in.href.split(/[?#]/)[0] === "/login"
      ? Object.assign({}, top.sign_in, { href: M.route.withNext(top.sign_in.href, next) }) : top.sign_in;
    const mine = (item) => (current && item && typeof item.href === "string" && item.href.split("?")[0] === current ? { "aria-current": "page" } : null);
    return h("header", { class: "site-header dz", id: "site-header" }, h("div", { class: "wrap" },
      home(),
      h("nav", { class: "site-nav" }, (top.nav || []).map((item) => link(item))),
      themeButton(),
      signIn ? link(signIn, Object.assign({ class: "signin" }, mine(top.sign_in))) : null,
      top.cta ? link(top.cta, Object.assign({ class: "btn btn-primary" }, mine(top.cta))) : null));
  }

  // The theme stays the visitor's to choose without a session (js/theme.js): one button that
  // turns light and dark over, as the landing page's own switch does.
  function themeButton() {
    if (!M.theme) return null;
    const dark = () => M.theme.get() === "dark" || (M.theme.get() === "system" && !!(window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches));
    const button = h("button", { type: "button", class: "theme-toggle", "aria-label": M.t("frame.theme"), title: M.t("frame.theme"), "aria-pressed": String(dark()) }, "◐");
    button.addEventListener("click", () => {
      M.theme.set(dark() ? "light" : "dark");
      button.setAttribute("aria-pressed", String(dark()));
    });
    return button;
  }

  // A language of the footer: this page's own address with ?lang=<tag>, its query kept (a sign-in's
  // next). A path, never a bare query, which under the shell's <base href="/assets/"> would lead into
  // /assets/ (routing.md). A click chooses the language itself (as the page's own picker does, which
  // writes it into an address's ?lang=, js/i18n.js) and draws the page again at that address.
  function language(one) {
    const at = M.route.current();
    const query = new URLSearchParams(at.query);
    query.set("lang", one.tag);
    const address = at.path + "?" + query.toString();
    if (!M.route.isRoute(address)) return h("span", { lang: one.tag }, one.name);
    return h("a", { lang: one.tag, href: address, onclick: (e) => {
      e.preventDefault();
      M.i18n.choose(one.tag).then(() => { if (!M.route.go(address, { replace: true }) && M.redraw) M.redraw(); });
    } }, one.name);
  }

  // The full footer: its columns, the operator's line and the languages.
  function siteFooter(model) {
    const foot = model.footer || {};
    const columns = (foot.columns || []).filter((c) => c && (c.links || []).length).map((c) => h("nav", { class: "foot-col", "aria-label": c.title },
      h("h3", null, c.title), h("ul", null, c.links.map((item) => h("li", null, link(item))))));
    const languages = (foot.languages || []).map(language);
    return h("footer", { class: "site-footer", id: "site-footer" }, h("div", { class: "wrap" },
      h("div", { class: "foot-cols" }, columns),
      foot.operator ? h("p", { class: "operator" }, foot.operator) : null,
      languages.length ? h("p", { class: "langs" }, languages.flatMap((a, i) => (i ? [" ", a] : [a]))) : null));
  }

  // Called by the page that stands in the frame, once its own content is drawn. `current` is its
  // path (/login, /register), so the header's link to it is marked. Resolves true once the frame
  // stands, false where the read failed or another drawing came first; `drawn` runs then, with
  // the model, before anything else of the page changes. options.next: the address Sign in
  // comes back to (a visitor's page).
  async function enter(current, drawn, options) {
    const mine = ++round;
    retargetServed();
    // Every read holds the line back until it decides, also one a page starts itself without
    // render() (the login's language picker), after an earlier read failed and let it go.
    line(undefined, true);
    sheets(true);
    mark(true);
    // Until the read settles no bar is shown that the frame's header then pushes aside; a frame
    // already standing stays until the new one replaces it.
    const bar = document.getElementById("header");
    if (bar && !header) bar.hidden = true;
    let model;
    try {
      // The address i18n read the visitor's language from, with the raw ?lang= or none: the
      // hub then chooses as the landing page does, and the browser's cache answers this read.
      model = await M.api.get(M.i18n.frameAddress());
    } catch (err) {
      if (mine === round) { lineHeld = false; drop(); }
      return false;
    }
    if (mine !== round) return false;
    // A model without its header or footer is no frame: the page stands as it would without one.
    if (!model || !model.header || !model.footer) { lineHeld = false; drop(); return false; }
    drop();
    served().forEach((el) => el.remove());
    const app = bar;
    const main = document.getElementById("main");
    header = siteHeader(model, current, options && options.next);
    footer = siteFooter(model);
    // The words of the model are in its language, the page's may be another (§16.7.5).
    if (model.language && model.language !== M.i18n.language) {
      header.setAttribute("lang", model.language);
      footer.setAttribute("lang", model.language);
    }
    app.parentNode.insertBefore(header, app.nextSibling);
    main.parentNode.insertBefore(footer, main.nextSibling);
    app.hidden = true;
    line();
    if (drawn) drawn(model);
    // The page follows the landing page's language (js/i18n.js): drawn again once where the
    // two differed, never when they agree, under an account or after a choice on the page.
    // i18n.frame itself refuses under an account's language, also after a session that ended.
    if (model.language) {
      M.i18n.frame(model.language).then((changed) => { if (changed && mine === round && M.redraw) M.redraw(); });
    }
    return true;
  }

  // Every other view: the frame and its stylesheets go, the app's header comes back.
  function leave() {
    round++;
    lineHeld = false;
    served().forEach((el) => el.remove());
    drop();
    sheets(false);
    mark(false);
  }

  // `link`: an address of the model as the header draws it, for a page that repeats one of its
  // links in its own content (a visitor's project page repeats the call to action, js/visitor.js).
  M.siteChrome = { enter, leave, line, link, active: () => (document.documentElement.className || "").split(/\s+/).includes(ON) };
})(window.Maity);
