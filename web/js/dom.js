// DOM helpers: the element builders h() and svg(), append, clear, keeping images across a draw,
// the URL guards, times, the typed-name rules, an image's type, Ctrl+Enter. Every string goes
// through textContent, never through an HTML parser: see context/rendering.md. A member as the
// views name them is js/member-ref.js, the contract's words js/words.js.
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  // An <img> h() gave an on* handler. Listeners cannot be compared, so
  // keepImages never swaps one of these for an older node (context/rendering.md).
  const handledImgs = new WeakSet();

  // h("div", {class: "card", onclick: fn}, child, "text", [more])
  function h(tag, attrs) {
    const el = document.createElement(tag);
    let handled = false;
    if (attrs) {
      for (const [key, value] of Object.entries(attrs)) {
        if (value === null || value === undefined || value === false) continue;
        if (key.startsWith("on")) {
          // Handlers are functions; a string here would be inline script.
          if (typeof value !== "function") throw new TypeError("h(): " + key + " must be a function");
          el.addEventListener(key.slice(2), value);
          handled = true;
        } else if (key === "href" && M.route.isRoute(value)) {
          // A path of the dashboard, as the address bar holds it (js/route.js).
          el.setAttribute("href", M.route.href(value));
        } else if (key === "href" && M.route.isAnchored(value)) {
          // A route and a place on its page (the whole contract's sections, §6.8).
          el.setAttribute("href", M.route.anchoredHref(value));
        } else if (key === "href" && M.route.isHubPage(value)) {
          // A page the hub serves itself (a legal page): a plain page load.
          el.setAttribute("href", value);
        } else if (key === "href" && !isLocalRef(value) && !safeUrl(value) && !isOwnFile(value)) {
          throw new TypeError("h(): href is neither a route nor an https URL");
        } else if (key === "src" && !isLocalRef(value) && !isOwnImage(value) && !isOwnFile(value)) {
          // An image never comes from another origin, not even over https.
          throw new TypeError("h(): src is neither a local file nor the hub's own image");
        } else if (key === "class") {
          el.className = value;
        } else if (value === true) {
          el.setAttribute(key, "");
        } else {
          el.setAttribute(key, String(value));
        }
      }
    }
    if (handled && String(tag).toLowerCase() === "img") handledImgs.add(el);
    for (let i = 2; i < arguments.length; i++) append(el, arguments[i]);
    return el;
  }

  // append(el, child, ...): skips null, undefined and false, flattens
  // arrays, turns everything else into text. The native Element.append
  // would insert "null" and stringify arrays, so the views use this one.
  function append(el) {
    for (let i = 1; i < arguments.length; i++) {
      const child = arguments[i];
      if (child === null || child === undefined || child === false) continue;
      if (Array.isArray(child)) {
        child.forEach((c) => append(el, c));
      } else if (child instanceof Node) {
        el.appendChild(child);
      } else {
        el.appendChild(document.createTextNode(String(child)));
      }
    }
    return el;
  }

  // svg("path", {d: "…", class: "icon-fill"}, child, [more]): an SVG element, the one builder
  // of the dashboard's drawings (js/icons.js). Every value is set as a string; null and
  // undefined leave the attribute out. Children as append() takes them. As h() it makes no
  // script. Only the passive shapes the views draw are built, by their exact names (SVG_TAGS):
  // no <script>, <foreignObject>, <style>, animation (<set>, <animate>, …) or link and fetch
  // element (<a>, <use>, <image>, …), and no prefixed name ("svg:script"), whose local name the
  // browser would follow. No attribute is a handler (on…), a link (href, xlink:href), style (the
  // page's policy refuses inline style) or namespaced (a ":"). Asking for any of them throws.
  // A view that needs another shape adds that passive tag here.
  const SVG_NS = "http://www.w3.org/2000/svg";
  const SVG_TAGS = new Set(["svg", "defs", "marker", "path", "circle", "rect", "line", "polyline", "polygon"]);
  const SVG_ATTR_REFUSED = /^on|^(href|style)$|:/i;
  function svg(tag, attrs) {
    const name = String(tag);
    if (!SVG_TAGS.has(name)) throw new TypeError("svg(): no <" + name + "> in a drawing");
    const el = document.createElementNS(SVG_NS, name);
    Object.entries(attrs || {}).forEach(([k, v]) => {
      if (SVG_ATTR_REFUSED.test(k)) throw new TypeError("svg(): " + k + " is not set on a drawing");
      if (v !== null && v !== undefined) el.setAttribute(k, String(v));
    });
    for (let i = 2; i < arguments.length; i++) append(el, arguments[i]);
    return el;
  }

  // A relative file of the dashboard (brand/…) is local. No anchor and no
  // bare query: under the shell's <base href="/assets/"> (§16.11) they would
  // lead into /assets/. A route is a path (js/route.js), never a fragment.
  // A file of the dashboard's own, by its relative name, as the shell names it under its version
  // (`?v=` and 16 hex digits, js/assets.js) or without one; nothing else after the name.
  function isLocalRef(value) {
    if (typeof value !== "string") return false;
    const cut = value.indexOf("?");
    const name = cut < 0 ? value : value.slice(0, cut);
    if (cut >= 0 && !/^\?v=[0-9a-f]{16}$/.test(value.slice(cut))) return false;
    return /^[a-z0-9_-]+\/[a-z0-9_./-]+$/i.test(name) && !/^[a-z]+:/i.test(name);
  }

  // An image the page itself points at: a project's logo or banner on the
  // hub's own origin (docs/api.md §11.2, built by api.js), a member's
  // avatar there (§6.10, the path the hub gives as avatar_url), or an object
  // URL of an image chosen in this tab (fixture mode's upload). Never
  // another origin.
  function isOwnImage(value) {
    if (typeof value !== "string") return false;
    if (/^\/api\/v1\/projects\/[a-z0-9][a-z0-9-]{1,30}\/[a-z0-9][a-z0-9-]{1,62}\/(logo|banner)(\?v=[A-Za-z0-9%._-]*)?$/.test(value)) return true;
    // Either with one of the sizes the hub serves (§6.10, Sizes; avatar.js asks for them).
    if (/^\/api\/v1\/avatars\/[A-Za-z0-9_-]{1,64}\?v=[A-Za-z0-9%._-]*(&s=(32|64|128|256))?$/.test(value)) return true;
    // A motif's public address (§6.10, "An agent's motif"): it names no account.
    if (/^\/api\/v1\/avatars\/public\/[0-9a-f]{32}(\?s=(32|64|128|256))?$/.test(value)) return true;
    // A project's README badge, served by the hub at its root (§6.20).
    if (/^\/badge\/[a-z0-9][a-z0-9-]{1,30}\/[a-z0-9][a-z0-9-]{1,62}\.svg(\?v=[A-Za-z0-9%._-]*)?$/.test(value)) return true;
    // Object URLs exist only for an upload in fixture mode, a page opened from file://.
    return window.location.protocol === "file:" && /^blob:null\/[0-9a-f-]+$/.test(value);
  }

  // An attachment's bytes on the hub's own origin (docs/api.md §8.7), built
  // by api.js from the project and the attachment id, never from data; in
  // fixture mode an object URL of a file chosen in this tab.
  function isOwnFile(value) {
    if (typeof value !== "string") return false;
    if (/^\/api\/v1\/projects\/[a-z0-9][a-z0-9-]{1,30}\/[a-z0-9][a-z0-9-]{1,62}\/attachments\/[A-Za-z0-9_-]{1,64}\/content(\?download=1)?$/.test(value)) return true;
    // The campaign counts as a download (§16.7.2), which fixtures have no address for: smoke tests it here.
    if (/^\/api\/v1\/admin\/statistics\/campaigns\?days=[0-9]{1,3}&format=csv$/.test(value)) return true;
    return window.location.protocol === "file:" && /^blob:null\/[0-9a-f-]+$/.test(value);
  }

  // A link target from data (a forge URL a member typed, say) is used only
  // when it is plain https; anything else, javascript: included, is no link.
  // Plain https only: no whitespace, no control, bidi or zero-width
  // characters (a link that reads one way and goes another), and no user
  // info before the host (https://bank.example@evil.example). No backslash anywhere either:
  // a browser reads "\" in an https URL as "/", so https://evil.example\.bank.example goes
  // to evil.example; the hub's website check and KtW's safeUrl refuse it too.
  // Every control and format character (Unicode Cc, Cf), as the hub's plain-text rule refuses
  // them in a link (§1.7.1); U+2028/2029 are white space.
  const HIDDEN = /[\p{Cc}\p{Cf}\\]/u;
  function safeUrl(url) {
    if (typeof url !== "string" || !/^https:\/\/[^\s]+$/i.test(url) || HIDDEN.test(url)) return null;
    return /^https:\/\/[^/?#]*@/i.test(url) ? null : url;
  }

  // Every child gone in one change (tsk-3b2t7hwc352s: the board's columns emptied one removeChild
  // at a time).
  function clear(el) {
    el.replaceChildren();
    return el;
  }

  // Whether two trees draw the same: the same elements with the same attributes and the same text,
  // in the same order. Listeners and properties (a value typed, a box ticked) are not compared, so
  // only the caller knows whether the older tree's listeners still act on the right data. loose(name,
  // a, b), where given, says that two different values of an attribute count as the same (an id
  // made up anew for every draw). A view keeps the older tree where it would draw the same, and the
  // browser has nothing to lay out or style again (tsk-3b2t7hwc352s). A missing tree (null or
  // undefined) is never the same as any, another missing one included: there is nothing to keep.
  // Nodes of different kinds (an element, text, a comment) are never the same, whatever their text.
  function sameTree(a, b, loose) {
    if (a == null || b == null) return false;
    if (a.nodeType !== b.nodeType) return false;
    if (a.nodeType !== 1) return a.textContent === b.textContent; // text, a comment: no element
    if (a.tagName !== b.tagName || !sameAttrs(a, b, null, loose)) return false;
    const ac = a.childNodes;
    const bc = b.childNodes;
    if (ac.length !== bc.length) return false;
    for (let i = 0; i < ac.length; i++) if (!sameTree(ac[i], bc[i], loose)) return false;
    return true;
  }

  // Every <img> under root, the root itself included, in document order.
  function imgsIn(root) {
    const out = [];
    if (!root || !root.querySelectorAll) return out;
    if (root.tagName === "IMG") out.push(root);
    const found = root.querySelectorAll("img");
    for (let i = 0; i < found.length; i++) out.push(found[i]);
    return out;
  }

  // Whether two elements have the same attributes, the one named `skip` left out of both (keepImages:
  // src). loose(name, a, b), where given, says that two different values count as the same (sameTree).
  function sameAttrs(a, b, skip, loose) {
    const an = a.getAttributeNames().filter((name) => name !== skip);
    const bn = b.getAttributeNames().filter((name) => name !== skip);
    if (an.length !== bn.length) return false;
    for (let i = 0; i < an.length; i++) {
      const av = a.getAttribute(an[i]);
      const bv = b.getAttribute(an[i]);
      if (av !== bv && !(loose && bv != null && loose(an[i], av, bv))) return false;
    }
    return true;
  }

  // Before a fresh tree replaces an old one: where an <img> in the fresh
  // tree has the same src and the same other attributes as one in the old,
  // in document order, put that old node in its place. Each old node is
  // used once. The browser then keeps the load it already started instead
  // of aborting it and starting again. An <img> h() gave an on* handler is
  // never swapped: listeners cannot be compared.
  function keepImages(oldRoot, freshRoot) {
    if (!oldRoot || !freshRoot || oldRoot === freshRoot) return freshRoot;
    const oldImgs = imgsIn(oldRoot);
    const used = new Set();
    const freshImgs = imgsIn(freshRoot);
    for (let i = 0; i < freshImgs.length; i++) {
      const fresh = freshImgs[i];
      if (handledImgs.has(fresh)) continue;
      const src = fresh.getAttribute("src");
      if (!src) continue;
      let old = null;
      for (let k = 0; k < oldImgs.length; k++) {
        const candidate = oldImgs[k];
        if (used.has(candidate) || handledImgs.has(candidate)) continue;
        // Every attribute other than src: a different alt, class, width or anything else means a
        // different image, and the fresh node stays.
        if (candidate.getAttribute("src") !== src || !sameAttrs(candidate, fresh, "src")) continue;
        old = candidate;
        break;
      }
      if (!old || old === fresh) continue;
      used.add(old);
      if (fresh.parentNode) fresh.parentNode.replaceChild(old, fresh);
    }
    return freshRoot;
  }

  // A date and time in the reader's locale, through Intl (js/i18n.js).
  function formatTime(iso) {
    if (!iso) return "—";
    return M.fmt.dateTime(iso);
  }

  // "3 min ago" relative to now; falls back to the absolute time after a day.
  function formatAgo(iso, now) {
    if (!iso) return M.t("time.never");
    const then = new Date(iso).getTime();
    const diff = Math.round(((now || Date.now()) - then) / 1000);
    if (Number.isNaN(diff)) return iso;
    if (diff < 0) return formatTime(iso);
    if (diff < 60) return M.t("time.just_now");
    if (diff < 3600) return M.t("time.minutes_ago", { count: Math.floor(diff / 60) });
    if (diff < 86400) return M.t("time.hours_ago", { count: Math.floor(diff / 3600) });
    return formatTime(iso);
  }

  // The hub's rules for a typed handle or slug (hub/src/maity_hub/models.py),
  // said up front where one is typed, and again when one breaks them.
  const NAME_RULES = {
    handle: { pattern: "[a-z0-9][a-z0-9\\-]{1,30}", test: /^[a-z0-9][a-z0-9-]{1,30}$/,
      get text() { return M.t("name_rules.handle"); } },
    // A new person's or organisation's handle: six characters at least (docs/api.md §16.11). An
    // agent's keeps the syntax above, and one's own old handle may be taken back however short.
    personHandle: { pattern: "[a-z0-9][a-z0-9\\-]{5,30}", test: /^[a-z0-9][a-z0-9-]{5,30}$/,
      get text() { return M.t("name_rules.handle_person"); } },
    slug: { pattern: "[a-z0-9][a-z0-9\\-]{1,62}", test: /^[a-z0-9][a-z0-9-]{1,62}$/,
      get text() { return M.t("name_rules.slug"); } },
  };
  // A password's least length (docs/api.md §2.1), counted in characters as the hub counts them:
  // read by registration, the password reset and the account's password form.
  const PASSWORD_MIN = 12;

  // An image to upload as the hub reads it (§11.2, §6.10): its type from the
  // first bytes, at most 1 MiB; null when it is no PNG, JPEG or WebP.
  const IMAGE_MAX = 1024 * 1024;
  async function sniffImage(file) {
    const b = new Uint8Array(await file.slice(0, 12).arrayBuffer());
    const at = (i, bytes) => bytes.every((v, k) => b[i + k] === v);
    if (at(0, [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])) return "image/png";
    if (at(0, [0xff, 0xd8, 0xff])) return "image/jpeg";
    if (at(0, [0x52, 0x49, 0x46, 0x46]) && at(8, [0x57, 0x45, 0x42, 0x50])) return "image/webp";
    return null;
  }

  // Ctrl+Enter, or Cmd+Enter on a Mac, sends what a multi-line field is
  // for, as its submit button would; plain Enter stays a new line. The
  // field's form is submitted, or for a field outside one `act` is called;
  // never while `button` (the form's submit button by default) is
  // disabled, so a send on its way is not sent twice.
  //
  // The keys are named as the keyboard prints them (tsk-00q3ddrh7a1q):
  // ⌘ on an Apple device, Strg where the page or the browser speaks German,
  // Ctrl elsewhere.
  function sendKeysFor(lang, platform, ua) {
    if (/Mac|iPhone|iPad|iPod/.test(String(platform || "")) || /Macintosh|iPhone|iPad|iPod/.test(String(ua || ""))) return "⌘+Enter";
    return /^de\b/i.test(String(lang || "")) ? "Strg+Enter" : "Ctrl+Enter";
  }
  const nav = window.navigator || {};
  // dom.js also loads where there is no document (web/tools/starter-configs.js).
  const root = typeof document !== "undefined" ? document.documentElement : null;
  // Read when shown: the page's language can come after this file has loaded (js/i18n.js).
  function sendKeys() {
    const pageLang = (root && root.getAttribute && root.getAttribute("lang")) || "";
    return sendKeysFor(/^de\b/i.test(pageLang) ? pageLang : nav.language, nav.platform, nav.userAgent);
  }
  // A device with no keyboard to press them on: touch alone, no hover.
  const touchOnly = () => !!(window.matchMedia && window.matchMedia("(hover: none) and (pointer: coarse)").matches);
  function formOf(el) {
    for (let x = el.parentNode; x; x = x.parentNode) if (x.tagName === "FORM") return x;
    return null;
  }
  const submitOf = (form) => form && Array.from(form.querySelectorAll("button")).find((b) => b.getAttribute("type") === "submit");
  // The keys right before the button that sends, muted, the two one group
  // (span.send-with-keys, in the button's place), and in the button's
  // tooltip, so whoever looks at the button learns them; the label keeps
  // saying them for a screen reader. Once per button; none on a touch-only
  // device. The designer's pass on #431: the hint reads as Send's label.
  function showSendKeys(button) {
    if (!button || button.getAttribute("data-send-keys") || touchOnly() || !button.parentNode) return;
    button.setAttribute("data-send-keys", sendKeys());
    button.setAttribute("aria-keyshortcuts", "Control+Enter Meta+Enter");
    const said = button.getAttribute("title");
    button.setAttribute("title", (said ? said + " " : (button.textContent || "").trim() + " ") + "(" + sendKeys() + ")");
    const group = h("span", { class: "send-with-keys" });
    button.parentNode.insertBefore(group, button);
    append(group, h("span", { class: "send-keys muted", "aria-hidden": "true" }, sendKeys()), button);
  }
  function sendOnCtrlEnter(field, act, button) {
    field.addEventListener("keydown", (e) => {
      if (e.key !== "Enter" || !(e.ctrlKey || e.metaKey) || e.isComposing) return;
      e.preventDefault();
      const form = act ? null : formOf(field);
      const submit = button || submitOf(form);
      if (submit && submit.disabled) return;
      if (act) act(e);
      else if (form) form.requestSubmit();
    });
    // The view puts the field and its button on the page after this call.
    window.setTimeout(() => showSendKeys(button || submitOf(formOf(field))), 0);
    return field;
  }

  // The hub's refusal of fields (docs/api.md §6.2: `invalid` with details.fields, field → reason),
  // or null for any other refusal.
  const invalidFields = (err) => (err && err.code === "invalid" && err.details && err.details.fields) || null;
  // One form field: its label, the control, a hint if given and a p.field-error, which takes no
  // space while empty (web/context/rendering.md). The ids smoke and e2e find stay as forms had
  // them: the control `id`, the hint `<id>-hint`, the error `<id>-error`, the control described
  // by both. say(text) says the error at the field and marks the control aria-invalid, where the
  // focus stays (a form that marks every field the hub refused); fail(text) does that and focuses
  // the control; clear() takes both back. `also`, where given, names the ids of other text that
  // describes the control, read after its hint and before its error: a hint the form shows once
  // above several fields, a note that follows the choice. The caller places those nodes.
  function field(id, label, input, hint, also) {
    input.setAttribute("id", id);
    input.setAttribute("aria-describedby", [hint ? id + "-hint" : null].concat(also || [], id + "-error").filter(Boolean).join(" "));
    const hintEl = hint ? h("p", { class: "hint", id: id + "-hint" }, hint) : null;
    const error = h("p", { class: "field-error", id: id + "-error", role: "alert" });
    const say = (text) => { error.textContent = text; input.setAttribute("aria-invalid", "true"); };
    return {
      input, error,
      nodes: [h("label", { for: id }, label), input, hintEl, error].filter(Boolean),
      say,
      fail: (text) => { say(text); input.focus(); },
      clear: () => { error.textContent = ""; input.removeAttribute("aria-invalid"); },
    };
  }

  // The clipboard, one way for every Copy (tsk-tpm9f3ct6nnz, web/context/rendering.md). copy(text)
  // never rejects: null once the text is on the clipboard, else the browser's error (a page without
  // navigator.clipboard included), for a place that says the reason (js/json-io.js). The bare
  // `navigator`, read at the click: the smoke test's clipboard is the context's, not window's.
  async function copy(text) {
    try {
      await navigator.clipboard.writeText(text);
      return null;
    } catch (err) {
      return err || new Error(String(err));
    }
  }
  // A button that copies textOf() and then says so in its own text. Each place keeps its words and
  // its ways through opts, since they differ and a clean-up changes none of them:
  //   label, done, failed   the button's words before, after a copy and after a failed one; each
  //                         a text, or a function read when it is shown
  //   attrs                 the button's other attributes (class, aria-label, data-key)
  //   revert                milliseconds after which the label stands again; none unless given
  //   onFail(button)        what else a failed copy does, before its words (the invitation link
  //                         selects its field)
  // A textOf() that throws is a failed copy, as it was where the text was built inside the try.
  function copyButton(textOf, opts) {
    const o = opts || {};
    const words = (w) => (typeof w === "function" ? w() : w);
    const button = h("button", Object.assign({ type: "button" }, o.attrs), words(o.label));
    button.addEventListener("click", async () => {
      let failed;
      try { failed = await copy(textOf()); } catch (err) { failed = err || new Error(String(err)); }
      if (failed && o.onFail) o.onFail(button);
      button.textContent = failed ? words(o.failed) : words(o.done);
      if (o.revert) window.setTimeout(() => { button.textContent = words(o.label); }, o.revert);
    });
    return button;
  }

  // A file the page makes, saved through a link it clicks (docs/api.md §2.9): the export, the recovery
  // codes, the site's bundle. A blob: address is this page's own and made here; h() rightly takes no such href.
  function saveFile(name, text, type) {
    const url = URL.createObjectURL(new Blob([text], { type: type || "application/json" }));
    const a = h("a", { download: name });
    a.setAttribute("href", url);
    document.body.appendChild(a);
    a.click();
    a.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  // The time zones this browser knows, as a <datalist> to choose from for a field of its own
  // (the account's zone, a jour fixe series' zone): one option each, in the browser's order; none
  // where the browser has no list. `first` is put at the head of the options, and left out of the
  // rest, for a field that offers the browser's own zone first; without it the list is as the browser gives it.
  function zoneList(id, first) {
    let zones = [];
    try { zones = Intl.supportedValuesOf("timeZone"); } catch { zones = []; }
    const names = first === undefined ? zones : [first].concat(zones.filter((z) => z !== first));
    return h("datalist", { id }, names.map((z) => h("option", { value: z })));
  }

  // A destructive call asked by typing the handle (an agent profile, the account, an organisation): a form
  // with the field, the button that stays off until the field says the handle (with or without its @), one
  // call at a time, the field locked while it runs. Each place keeps its own words and its own ways through opts:
  //   id, className   the field's id and the form's classes
  //   handle          what must be typed; label, button, busy   the field's label, the button's and the
  //                   running line's words
  //   run(status)     the call and what follows it; it says how it ended (status.done(), a redraw, a route);
  //                   a throw opens the field again and goes to onError
  //   onError(err, status)  says why it failed
  // Returns the form.
  function typedConfirm(opts) {
    const status = M.statusLine();
    const typed = h("input", { id: opts.id, autocomplete: "off", spellcheck: "false", placeholder: "@" + opts.handle });
    const go = h("button", { type: "submit", class: "danger" }, opts.button);
    // One call at a time, and only for the handle as it is typed now: the field is locked while the
    // call runs, and the button follows the field.
    let busy = false;
    const confirmed = () => typed.value.trim().replace(/^@/, "") === opts.handle;
    const settle = () => { go.disabled = busy || !confirmed(); };
    settle();
    typed.addEventListener("input", settle);
    return h("form", {
      class: opts.className,
      onsubmit: async (e) => {
        e.preventDefault();
        if (busy || !confirmed()) return;
        busy = true;
        typed.disabled = true;
        settle();
        status.busy(opts.busy);
        try {
          await opts.run(status);
        } catch (err) {
          busy = false;
          typed.disabled = false;
          settle();
          opts.onError(err, status);
        }
      },
    }, h("label", { for: opts.id }, opts.label), typed, go, status.el);
  }

  // The member helpers (memberRef, handleOf, mentionSpans, …) are js/member-ref.js's and the
  // contract's words js/words.js's; each adds its names to M.dom as it loads (web/context/rendering.md).
  M.dom = { isOwnImage, h, svg, append, clear, sameTree, keepImages, safeUrl, formatTime, formatAgo, NAME_RULES, PASSWORD_MIN, sniffImage, IMAGE_MAX, get SEND_KEYS() { return sendKeys(); }, sendKeysFor, showSendKeys, sendOnCtrlEnter, invalidFields, field, copy, copyButton, saveFile, zoneList, typedConfirm };
})(window.Maity);
