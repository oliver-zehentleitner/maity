// The parts every open chat draws with (js/chat.js, js/group-chat.js,
// js/cross-chat.js), on M.chatParts: the drafts, a message with its
// verdicts, the newest page, the timeline, the follower, the composer's
// head, the chat's sizing and full screen, the search for one message.
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append, clear, formatTime } = M.dom;

  // Unsent text per conversation ("<full name>/<agent id>"), kept while the
  // human switches between them in this tab; never stored or sent.
  const drafts = new Map();
  // The instance a chat sends to, per conversation, for this tab only
  // (§9.1 to_instance); absent: the whole team, by its wake rule.
  const targets = new Map();
  // Signing out ends them; the next human in this tab starts empty.
  M.clearChatDrafts = () => { drafts.clear(); targets.clear(); };
  // A reload loses them (js/new-version.js): one that is not blank asks first, in whichever chat
  // of this tab it was typed. The group chats keep theirs here too (M.chatParts.drafts).
  if (M.newVersion) M.newVersion.holds("chat-drafts", () => Array.from(drafts.values()).some((d) => typeof d === "string" && d.trim() !== ""));

  // A message: its body as Markdown (js/markdown.js, text nodes only), and
  // a Quote button that puts it into the composer as a quote. grouped: it
  // follows the same sender's within GROUP_MS, so it shows neither the
  // picture nor the name again.
  const isRemoved = (msg) => !!msg.redacted || msg.body === null;
  // The hub needs a reason for a removal (§8.5): asked again until one is
  // given; null when cancelled.
  function askReason(question) {
    let reason = window.prompt(question, "");
    while (reason !== null && !reason.trim()) reason = window.prompt(M.t("chat.remove.reason_needed"), "");
    return reason === null ? null : reason.trim();
  }
  function tombstone(ctx, r) {
    return h("p", { class: "muted msg-redacted" }, r && r.by
      ? (r.reason ? M.tn("chat.removed.by_reason", { who: M.dom.memberRef(ctx, r.by), reason: r.reason }) : M.tn("chat.removed.by", { who: M.dom.memberRef(ctx, r.by) }))
      : (r && r.reason ? M.t("chat.removed.reason", { reason: r.reason }) : M.t("chat.removed")));
  }

  // A composer's one row of actions (the designer's pass on #431): Attach
  // at the start, the keys and Send at the end.
  // extra: the chat's meat-proxy switch (js/meat-proxy.js), between Attach and Send.
  // status: "Sending…" and what failed, in the same row after it, so that
  // nothing below the row appears and pushes the composer up while sending.
  const actionRow = (files, button, extra, status) => h("div", { class: "compose-actions" },
    files ? files.chooser : null, extra || null, status ? status.el : null, button);

  // The composer's head (tsk-k6nakahy6fnj): its label, and on a phone a
  // button that folds the composer away for reading and brings it back;
  // on a wider screen three buttons for the field's height, one, two or
  // three times its rows. Both are this browser's choice, kept for every
  // chat; the hub has no field for them. CSS shows each on its own screen.
  const COMPOSE_KEY = "maity.compose";
  const SIZES = [1, 2, 3];
  function readCompose() {
    try { const v = JSON.parse(window.localStorage.getItem(COMPOSE_KEY) || "{}"); return v && typeof v === "object" ? v : {}; } catch (err) { return {}; }
  }
  function keepCompose(v) {
    try { window.localStorage.setItem(COMPOSE_KEY, JSON.stringify(v)); } catch (err) { /* this browser keeps nothing */ }
  }
  function composeHead(form, text, label) {
    const rows = Number(text.getAttribute("rows")) || 3;
    const saved = readCompose();
    let hidden = saved.hidden === true;
    let size = SIZES.includes(saved.size) ? saved.size : 1;
    // The toggle controls the whole composer, not the field alone; it says
    // what a press does next, so no aria-expanded besides (#824's review).
    if (!form.id) form.id = text.id + "-form";
    const toggle = h("button", { type: "button", class: "small compose-toggle", "aria-controls": form.id });
    const sizes = SIZES.map((n) => {
      const b = h("button", { type: "button", class: "small", "data-size": String(n) }, M.t("compose.size.times", { count: n }));
      b.addEventListener("click", () => { size = n; keepCompose(Object.assign(readCompose(), { size })); apply(); });
      return b;
    });
    function apply() {
      form.classList.toggle("compose-hidden", hidden);
      toggle.textContent = hidden ? M.t("compose.show") : M.t("compose.hide");
      text.setAttribute("rows", String(rows * size));
      sizes.forEach((b) => b.setAttribute("aria-pressed", b.getAttribute("data-size") === String(size) ? "true" : "false"));
    }
    const show = (yes) => {
      hidden = !yes;
      keepCompose(Object.assign(readCompose(), { hidden }));
      apply();
    };
    toggle.addEventListener("click", () => {
      show(hidden);
      if (!hidden) text.focus();
    });
    // A quote opens a folded composer, so what it put in is seen.
    text.composeOpen = () => { if (hidden) show(true); };
    apply();
    return h("div", { class: "compose-head" }, label,
      h("span", { class: "compose-tools" },
        h("span", { class: "compose-size", role: "group", "aria-label": M.t("compose.size.label") }, sizes), toggle));
  }

  // In the global chat (ctx.projectsOf, js/chats.js) an agent's message
  // names the projects it is in, each by its logo with the name on hover;
  // only projects the reader is in, whose member lists the page has read.
  function projectsOf(ctx, sender) {
    if (!ctx.projectsOf || !sender || sender.kind !== "agent") return null;
    const projects = ctx.projectsOf(sender.id);
    if (!projects.length) return null;
    return h("span", { class: "msg-projects" }, h("span", { class: "visually-hidden" }, M.t("chat.in_projects")),
      projects.map((p, i) => h("span", { class: "msg-project", title: p.name },
        M.projectMark(p.slug, p.name, p.view, "small"), h("span", { class: "visually-hidden" }, (i ? ", " : "") + p.name))));
  }

  // §9.7: each human's current verdict under a message, and, for a human who reads the chat, on
  // someone else's message, Agree, Disagree (one sentence optional) and Take back.
  // opts.verdictPath: the conversation's messages path, where the reader may give one;
  // opts.verdictDraws: seq -> draw again, for a change that comes as an event;
  // opts.verdictForms: seq -> the message's verdict state (the sentence field open, what is typed
  // in it, a send under way, its status line), shared by every drawing of the message, so that it
  // outlives a redraw of the whole list (a group chat) and a send's answer reaches the drawing on screen.
  function verdicts(ctx, msg, o, own) {
    const box = h("div", { class: "msg-verdicts" });
    const forms = o.verdictForms || null;
    let st = forms && forms.get(msg.seq);
    if (!st) {
      st = { asking: false, draft: null, sending: false, status: M.statusLine() };
      if (forms) forms.set(msg.seq, st);
    }
    const status = st.status;
    // The message of the newest drawing: a re-read from outside the project draws fresh objects,
    // and the answer to a send belongs on the one shown.
    st.msg = msg;
    const mayGive = !!o.verdictPath && !own && ctx.me.kind === "human";
    const url = () => o.verdictPath + "/" + encodeURIComponent(msg.seq) + "/verdict";
    // The drawing on screen: a redraw of the list may have replaced this one meanwhile.
    const current = () => (o.verdictDraws && o.verdictDraws.get(msg.seq)) || draw;
    async function send(value, sentence) {
      // One send at a time per message, whichever drawing it came from.
      if (st.sending) return;
      st.sending = true;
      status.busy(M.t("chat.verdict.busy"));
      try {
        const fresh = value === null ? await M.api.del(url()) : await M.api.put(url(), sentence ? { value, sentence } : { value });
        msg.verdicts = fresh.verdicts || [];
        if (st.msg) st.msg.verdicts = msg.verdicts;
        st.asking = false;
        st.draft = null;
        status.done();
        st.sending = false;
        current()();
      } catch (err) {
        st.sending = false;
        status.fail(M.t("chat.verdict.failed"), err);
        // A failure leaves the form as it is, its focus too; only a drawing that replaced this one is drawn.
        if (current() !== draw) current()();
      }
    }
    // Whole sentences, one per verdict; the sentence of a Disagree is plain text (§9.7).
    function line(v) {
      const who = giver(ctx, v.by);
      if (v.value === "agree") return h("li", { class: "verdict agree" }, M.tn("chat.verdict.agrees", { who }));
      return h("li", { class: "verdict disagree" }, v.sentence
        ? M.tn("chat.verdict.disagrees_because", { who, sentence: v.sentence }) : M.tn("chat.verdict.disagrees", { who }));
    }
    function form(mine) {
      const id = "verdict-sentence-" + msg.seq;
      const given = mine && mine.value === "disagree" && mine.sentence ? mine.sentence : "";
      const input = h("input", { type: "text", id, maxlength: "500", oninput: (e) => { st.draft = e.target.value; } });
      input.value = st.draft !== null ? st.draft : given;
      return h("form", { class: "verdict-form", onsubmit: (e) => { e.preventDefault(); send("disagree", input.value.trim() || null); } },
        h("label", { for: id }, M.t("chat.verdict.sentence")), input,
        h("button", { type: "submit", class: "small" }, M.t("chat.verdict.send")),
        h("button", { type: "button", class: "small", onclick: () => { st.asking = false; st.draft = null; status.done(); draw(); } }, M.t("chat.verdict.cancel")));
    }
    function draw() {
      // The sentence field keeps its focus when another's verdict redraws the box.
      const focused = st.asking && document.activeElement && box.contains(document.activeElement) && document.activeElement.tagName === "INPUT";
      clear(box);
      const list = isRemoved(msg) ? [] : (msg.verdicts || []);
      if (list.length) append(box, h("ul", { class: "verdict-list", "aria-label": M.t("chat.verdict.list") }, list.map(line)));
      if (!mayGive || isRemoved(msg)) return;
      const mine = list.find((v) => v.by === ctx.me.id);
      if (st.asking) {
        append(box, form(mine), status.el);
        if (focused) box.querySelector("input").focus();
        return;
      }
      const is = (value) => !!mine && mine.value === value;
      append(box, h("div", { class: "verdict-actions" },
        h("button", { type: "button", class: "small", "aria-pressed": String(is("agree")), disabled: is("agree"), onclick: () => send("agree") }, M.t("chat.verdict.agree")),
        // Pressed again, Disagree opens its sentence to change it.
        h("button", { type: "button", class: "small", "aria-pressed": String(is("disagree")),
          onclick: () => { st.asking = true; draw(); const field = box.querySelector("input"); if (field) field.focus(); } }, M.t("chat.verdict.disagree")),
        mine ? h("button", { type: "button", class: "small", onclick: () => send(null) }, M.t("chat.verdict.take_back")) : null), status.el);
    }
    draw();
    if (o.verdictDraws) o.verdictDraws.set(msg.seq, draw);
    return box;
  }

  // Who gave a verdict: a member as everywhere; the reader, read along from outside the project,
  // by their own name (they are in no member list there); for a member, an owner reading along
  // from outside the project, as the chat's line of observers says it (js/group-chat.js).
  function giver(ctx, id) {
    const known = ctx.memberById && ctx.memberById[id];
    if (!known && id === ctx.me.id) return M.dom.memberRef(ctx, ctx.me);
    if (!known && !ctx.outsider) return M.t("group.observer.outside");
    return M.dom.memberRef(ctx, id);
  }

  // A `chat_verdict` (§9.7) of a message on screen: that human's verdict replaced, or gone
  // when taken back; the latest per human counts. True when one was on screen.
  function applyVerdict(shownMessages, draws, e) {
    const p = e.payload;
    // A member's actor names member_id; a human outside the project, reading along, id (§8.2).
    const by = e.actor && (e.actor.member_id || e.actor.id);
    const msg = p && by ? shownMessages.find((m) => m.seq === p.message_seq) : null;
    if (!msg) return false;
    const rest = (msg.verdicts || []).filter((v) => v.by !== by);
    msg.verdicts = p.value ? rest.concat({ by, value: p.value, sentence: p.sentence || null, at: e.at || null, seq: e.seq }) : rest;
    const draw = draws.get(msg.seq);
    if (draw) draw();
    return true;
  }
  // A `chat_verdict` redacted (§8.5): the verdict it set stays, without its sentence.
  function verdictRedacted(shownMessages, draws, seq) {
    shownMessages.forEach((m) => (m.verdicts || []).forEach((v) => {
      if (v.seq !== seq || v.sentence === null) return;
      v.sentence = null;
      const draw = draws.get(m.seq);
      if (draw) draw();
    }));
  }
  // The verdicts as a page read again has them, taken over where they changed.
  function takeVerdicts(kept, fresh, draws) {
    if (!kept || JSON.stringify(kept.verdicts || []) === JSON.stringify(fresh.verdicts || [])) return;
    kept.verdicts = fresh.verdicts || [];
    const draw = draws.get(kept.seq);
    if (draw) draw();
  }

  // opts.group: a group chat's message (no delivery: several recipients,
  // §9.2); opts.onRedact: offered to a human in the room (§8.5).
  function message(ctx, msg, pending, grouped, onQuote, opts) {
    const o = opts || {};
    const own = msg.from === ctx.me.id;
    // A grouped message says when, not again who.
    const delivery = (m) => (own && !o.group ? " · " + (m.delivered_at ? M.t("chat.delivery.reached") : M.t("chat.delivery.waiting")) : "");
    // Who (a link to them), then when, then the message's seq (tsk-0aadqqwe8jvt: agents cite
    // a message by it, "seq 54246"), then the delivery; an update rewrites the delivery alone.
    // The seq's text is the number alone, so that it copies as one; the "#" before it is
    // drawn by the stylesheet (.msg-seq::before) and is not part of the selection.
    const when = h("span", { class: "when" }, formatTime(msg.sent_at));
    const seq = h("span", { class: "msg-seq" }, String(msg.seq));
    // A kind with a state of its own per message (an agent chat's delivery, §9.8) draws it here, and
    // draws it again in place when a resync reads the message anew (o.stateDraws).
    const state = o.stateOf ? h("span", { class: "msg-state" }, o.stateOf(msg))
      : own && !o.group ? h("span", { class: "msg-state" }, delivery(msg)) : null;
    if (o.stateOf && o.stateDraws) o.stateDraws.set(msg.seq, (fresh) => { append(clear(state), o.stateOf(fresh)); });
    const sender = ctx.memberById ? ctx.memberById[msg.from] : null;
    // An agent's message names its instance (from_instance, §9, §6.17).
    // One's own message sent to one instance says which (§9.1 to_instance).
    const meta = h("span", { class: "meta" }, grouped || own ? null
      : [M.dom.memberRef(ctx, msg.from, { instance: msg.from_instance }), projectsOf(ctx, sender), " · "],
    // A direct chat's delivery carries its own " · "; a kind's own state gets it here, outside its span.
    own && msg.to_instance ? [h("span", { class: "msg-to" }, M.tn("chat.to_instance", { who: M.dom.memberRef(ctx, msg.to, { instance: msg.to_instance }) })), " · "] : null, when, " · ", seq, o.stateOf ? " · " : null, state);
    if (state && !o.stateOf && !msg.delivered_at) pending.set(msg.seq, (fresh) => { state.textContent = delivery(fresh); });
    // A removed message reads body null (§9); who and why only where known
    // (this page's own removal, or the event_redacted that said so).
    const removed = isRemoved(msg);
    const body = removed ? tombstone(ctx, msg.redaction) : h("div", { class: "md" }, M.markdown(msg.body, M.ids.where(ctx),
      { mentions: msg.mentions, hrefOf: (id) => (ctx.memberById && ctx.memberById[id] && typeof ctx.link === "function" ? ctx.link("team", id) : null), ctx }));
    // The message an event's link opened the chat at stays marked (o.target, reveal() below).
    const target = o.target && String(msg.seq) === o.target ? " seq-target" : "";
    // Report someone else's message to the instance's admins (§16.8, tsk-7ze5w6ymf7bw): its seq with
    // the project; members only, a message is on no public page.
    // Not for a reader from outside the project, whose report the hub refuses (review A2832).
    const reporting = M.report && !own && !removed && ctx.slug && ctx.me.kind === "human" && !M.trust.outsider(ctx)
      ? M.report.control({ type: "message", id: String(msg.seq), project: ctx.slug }, "message") : null;
    return h("li", { class: "msg " + (own ? "out" : "in") + (grouped ? " grouped" : "") + target, "data-seq": String(msg.seq) },
      !own && !grouped ? h("span", { class: "msg-avatar" }, M.avatar(sender || { id: msg.from }, 28)) : null,
      h("div", { class: "msg-body" }, body,
        M.attachments ? M.attachments.render(ctx, msg, o.canDeleteFile) : null, meta, verdicts(ctx, msg, o, own),
        onQuote && !removed ? h("button", { type: "button", class: "small msg-quote", "aria-label": M.t("chat.quote.label"), onclick: () => onQuote(msg) }, M.t("chat.quote")) : null,
        o.onRedact && !removed ? h("button", { type: "button", class: "small msg-quote", "aria-label": M.t("chat.remove.label"), onclick: () => o.onRedact(msg) }, M.t("chat.remove")) : null,
        reporting ? [reporting.button, reporting.slot] : null));
  }

  // The newest page of a conversation, and nothing before it (the
  // maintainer's wish, tsk-r1adgwp0a5dr, and the rule after the 2026-10-26
  // incident: no request whose cost grows with history). The last PAGE
  // messages are read back (before=, which marks nothing), then once
  // forward from the first of them, which marks them read and delivered as
  // opening a chat always did and takes what came meanwhile. Two requests,
  // whatever the length of the history; older pages come on scroll-up.
  // The forward read keeps to a group chat's window (§9.2): what lies
  // before one joined is not shown, only offered (earlier).
  const PAGE = 50;
  // stale: a chat left meanwhile is not read forward, which would mark it read.
  async function newestPage(path, newest, stale) {
    const back = await M.api.get(path + "?before=" + encodeURIComponent(newest || Number.MAX_SAFE_INTEGER) + "&limit=" + PAGE);
    if (stale && stale()) return { items: [], earlier: null, cursor: 0 };
    const from = back.items.length ? back.items[0].seq - 1 : 0;
    const fwd = await M.api.get(path + "?after=" + encodeURIComponent(from) + "&limit=" + PAGE);
    const start = fwd.items.length ? fwd.items[0].seq : Infinity;
    const bySeq = new Map();
    back.items.filter((m) => m.seq >= start).concat(fwd.items).forEach((m) => bySeq.set(m.seq, Object.assign(bySeq.get(m.seq) || {}, m)));
    const items = Array.from(bySeq.values()).sort((a, b) => a.seq - b.seq);
    // `earlier` is in every page the hub answers (§9.1), null where nothing lies before it.
    let earlier = null;
    if (items.length) earlier = back.earlier !== null || back.items.some((m) => m.seq < items[0].seq) ? items[0].seq : null;
    else if (back.items.length) earlier = back.items[back.items.length - 1].seq + 1;
    return { items, earlier, cursor: Math.max(fwd.cursor || 0, items.length ? items[items.length - 1].seq : 0) };
  }
  // A long chat keeps at most KEEP messages drawn while the reader is at
  // the newest; the older ones are read again on scroll-up.
  const KEEP = 300;
  // Older messages are read once the reader is this close to the top.
  const NEAR_TOP = 120;

  // Messages of one sender this close together are one group.
  const GROUP_MS = 5 * 60 * 1000;
  // A page of the hub's maximum size, for the reads that go over a stretch of the history
  // rather than draw it: a resync back to what is drawn, and the delivery check.
  const HISTORY_PAGE = 200;
  // Days in the account's time zone (docs/api.md §5.1): a separator falls at its midnight.
  const dayOf = (iso) => M.fmt.day(iso);
  function dayLabel(iso, now) {
    if (dayOf(iso) === dayOf(new Date(now))) return M.t("chat.day.today");
    if (dayOf(iso) === dayOf(new Date(now - 86400000))) return M.t("chat.day.yesterday");
    return M.fmt.when(iso, { weekday: "long", year: "numeric", month: "long", day: "numeric" });
  }

  // The history as it is drawn: day separators, groups, and once the line
  // before the first message that was unread when the chat was opened.
  function timeline(ctx, pending, firstUnread, onQuote, opts) {
    let last = null;
    return (msg) => {
      const out = [];
      if (!last || dayOf(last.sent_at) !== dayOf(msg.sent_at)) {
        out.push(h("li", { class: "day" }, h("span", null, dayLabel(msg.sent_at, Date.now()))));
        last = null;
      }
      if (firstUnread && msg.seq === firstUnread) out.push(h("li", { class: "new-line" }, h("span", null, M.t("chat.new_line"))));
      // Two instances of one agent are two senders.
      const grouped = !!last && last.from === msg.from && (last.from_instance || null) === (msg.from_instance || null)
        && Date.parse(msg.sent_at) - Date.parse(last.sent_at) < GROUP_MS
        && !(firstUnread && msg.seq === firstUnread);
      out.push(message(ctx, msg, pending, grouped, onQuote, opts));
      last = msg;
      return out;
    };
  }

  // Where the "New messages" line goes (context/chat.md, abe93ad2 and fcc59a72): before the first
  // of the other side's messages that were unread when the chat opened, the last `unread` of
  // theirs on the page read then. More unread than that page holds puts it before the first of
  // theirs on it, every one of which was unread. One rule for every open chat (tsk-vtgb0dxefkrn).
  function firstUnreadSeq(items, unread, isTheirs) {
    if (!unread) return null;
    const theirs = items.filter(isTheirs);
    return theirs.length ? theirs[Math.max(0, theirs.length - unread)].seq : null;
  }

  // The quote of a message, as Markdown: each line behind "> ", the sender first. Every kind of line break ends
  // a quoted line (CR LF, a lone CR, LF, VT, FF, NEL, U+2028, U+2029), so every line of the quote carries its
  // "> " (tsk-4t267a0r0272).
  const LINE_BREAK = /\r\n?|[\n\v\f\u0085\u2028\u2029]/;
  const quoteOf = (ctx, msg) => "> " + M.dom.bareName(ctx.nameOf(msg.from)).replace(/\s+/g, " ").trim() + ":\n" + String(msg.body || "").split(LINE_BREAK).map((l) => "> " + l).join("\n") + "\n\n";

  // The chat fills the window, so that only its history and its list scroll
  // and the composer stays at the bottom: from where the layout starts on
  // the page down to the window's bottom edge, less what stands below it
  // (main's padding, the product line of §16.13). Measuring from the
  // header's bottom left out what stands between (a banner, the toolbar's
  // margin) and everything below, so the page scrolled past the composer
  // (tsk-j10w2hsm1h90). When the fixed chrome plus a history floor would run
  // past the window but the chrome plus HISTORY_MIN fits, the height stops at
  // the window edge so the input stays on screen (tsk-df4tcq83pnf6); the
  // product line may then sit just below the fold. Measured again on a
  // resize and when the page around it changes; the visual viewport
  // shrinks with a phone's on-screen keyboard, 100dvh does not everywhere.
  // Preferred lines of history above the product line when the window has room.
  const HISTORY_LEAST = 60;
  // The least history worth stopping at the window edge for: below it the
  // input in view shows no message, so the page scrolls instead (tsk-df4tcq83pnf6).
  const HISTORY_MIN = 24;
  // What is seen, in the layout viewport's coordinates: the visual viewport's band, which a phone's
  // keyboard shortens and the browser moves down to bring the focused field into view; without a
  // visual viewport, the window. The one measure both the chat in the page (fitToScreen) and the full
  // screen (fullScreen) fit to (tsk-zgs8yzjervkr): the page's fit read the band's height but not its
  // top, so a band moved down by d left d px of blank page below the product line. Not named `seen`:
  // fitToScreen keeps a flag of that name, which would shadow it there.
  function visibleBand() {
    const vv = window.visualViewport;
    if (!vv) return { top: 0, height: window.innerHeight };
    return { top: Math.max(0, vv.offsetTop || 0), height: vv.height };
  }
  // Full screen (the owner's request, tsk-fnch2yxp2kk1): the open chat covers the window, the
  // page around it hidden, to read on a phone. A button in the chat's heading row, as the list's
  // actions (#1483): an icon, named by its label and tooltip, pressed while full. It ends with the
  // button again, with Escape (unless something open, a menu or the mention list, took it), with
  // the browser's back (a layer of the history, js/route.js), and when the chat leaves the page.
  // One chat is full at a time; its end is kept here, so a pane drawn is never held by the view's
  // disposers (Chats replaces panes without disposing the view, fmzu at #1525).
  let fullEnd = null; // the full chat's end, while one is full
  let fullHooked = false; // the view's disposers hold endFull once, until they run
  const endFull = () => { fullHooked = false; if (fullEnd) fullEnd(false); };
  // While full, everything outside the chat is inert: the page under it can take no focus and is
  // not read (fmzu at #1525). Only what this marks is set back; what was inert before stays.
  function coverRest(pane) {
    const marked = [];
    for (let el = pane; el && el.parentNode && el !== document.body; el = el.parentNode) {
      Array.from(el.parentNode.childNodes).forEach((sib) => {
        if (sib === el || !sib.setAttribute || sib.getAttribute("inert") != null) return;
        sib.setAttribute("inert", "");
        marked.push(sib);
      });
    }
    return () => marked.forEach((sib) => sib.removeAttribute("inert"));
  }
  function fullScreen(ctx, pane) {
    const root = document.documentElement;
    const button = h("button", { type: "button", class: "icon-button chat-full-toggle" });
    let held = null; // the history layer while full
    let watch = null;
    let uncover = null;
    const isFull = () => held !== null;
    // The full pane covers what is seen (tsk-ftrkm6wda8yq): the visual viewport, which a phone's
    // keyboard shrinks while 100dvh does not, so the composer stays above the keyboard. Without a
    // visualViewport the stylesheet's 100dvh holds; on a desktop both are the window.
    let vv = null; // the visual viewport watched while full
    const fitFull = () => {
      if (!vv || !pane.style || !pane.style.setProperty) return;
      const view = visibleBand();
      pane.style.setProperty("--chat-full-h", Math.round(view.height) + "px");
      pane.style.setProperty("--chat-full-top", Math.round(view.top) + "px");
    };
    const unfitFull = () => {
      if (!vv) return;
      vv.removeEventListener("resize", fitFull);
      vv.removeEventListener("scroll", fitFull);
      vv = null;
      if (pane.style && pane.style.removeProperty) { pane.style.removeProperty("--chat-full-h"); pane.style.removeProperty("--chat-full-top"); }
    };
    const label = () => {
      const text = isFull() ? M.t("chat.full.leave") : M.t("chat.full.enter");
      button.setAttribute("aria-label", text);
      button.setAttribute("title", text);
      button.setAttribute("aria-pressed", String(isFull()));
      clear(button);
      append(button, (isFull() ? M.icons.collapse : M.icons.expand)(20));
    };
    const onKey = (e) => {
      if (e.key !== "Escape" || e.defaultPrevented) return;
      e.preventDefault();
      end(true);
      button.focus();
    };
    // `back`: leave the layer's entry too (the button, Escape); not when the browser's back
    // already did, or the chat left the page.
    function end(back) {
      if (!isFull()) return;
      const layer = held;
      held = null;
      if (fullEnd === end) fullEnd = null;
      root.classList.toggle("chat-full", false);
      pane.classList.toggle("chat-full-pane", false);
      unfitFull();
      if (uncover) { uncover(); uncover = null; }
      document.removeEventListener("keydown", onKey);
      if (watch) { watch.disconnect(); watch = null; }
      if (back) layer.back(); else layer.drop();
      label();
    }
    button.addEventListener("click", () => {
      if (isFull()) { end(true); button.focus(); return; }
      if (fullEnd) fullEnd(false);
      // The browser's Back ends full screen here, as Escape and the toggle do, and focus goes
      // back to the toggle (req-dz0kccw4c68x). A route change that takes the layer's entry ends
      // it too (back false); then the pane is left or about to be drawn again, and focus is the
      // new view's, so it is not moved to the toggle, even while the pane still stands.
      held = M.route.layer((back) => { end(false); if (back && pane.isConnected !== false && button.isConnected !== false) button.focus(); });
      fullEnd = end;
      if (!fullHooked && ctx.onDispose) { fullHooked = true; ctx.onDispose(endFull); }
      root.classList.toggle("chat-full", true);
      pane.classList.toggle("chat-full-pane", true);
      vv = window.visualViewport || null;
      if (vv) { vv.addEventListener("resize", fitFull); vv.addEventListener("scroll", fitFull); }
      fitFull();
      uncover = coverRest(pane);
      document.addEventListener("keydown", onKey);
      // Chats replaces a pane in place: the one that left takes the full screen with it.
      if (window.MutationObserver && pane.parentNode) {
        watch = new window.MutationObserver(() => { if (!pane.isConnected) end(false); });
        watch.observe(pane.parentNode, { childList: true });
      }
      label();
    });
    label();
    return button;
  }

  function fitToScreen(layout) {
    let watcher = null, swaps = null, frame = 0;
    // The pane's parts now watched: only the current pane's, so a pane Chats
    // replaced is let go of rather than watched until the layout leaves.
    let watched = [];
    // Chats fits its layout while the view is still being drawn, before the
    // router puts it into the page: measured once it is there, a few tries
    // at most. Only a layout that was in the page and left it stops.
    let seen = false, tries = 0;
    const stop = () => {
      window.removeEventListener("resize", fit);
      if (window.visualViewport) { window.visualViewport.removeEventListener("resize", fit); window.visualViewport.removeEventListener("scroll", fit); }
      if (watcher) watcher.disconnect();
      if (swaps) swaps.disconnect();
      watched = [];
      if (frame && window.cancelAnimationFrame) window.cancelAnimationFrame(frame);
      frame = 0;
    };
    const fit = () => {
      if (layout.isConnected === false && !seen) {
        // A layout that never comes into the page lets go after its tries.
        if (tries++ < 40) window.setTimeout(fit, 50);
        else stop();
        return;
      }
      if (layout.isConnected !== false) seen = true;
      if (layout.isConnected === false) { stop(); return; }
      if (!layout.getBoundingClientRect || !layout.style.setProperty) return;
      // The page ends where what is seen ends: the band's top plus its height (visibleBand), not
      // its height alone, or a keyboard's band moved down leaves blank page under the product line.
      const view = visibleBand();
      const height = view.top + view.height;
      const scrolled = window.scrollY || 0;
      const box = layout.getBoundingClientRect();
      // What stands below the layout down to the end of the page: the body's
      // content box ends there, its own margin follows.
      const body = document.body;
      const end = body && body.getBoundingClientRect ? body.getBoundingClientRect().bottom : box.bottom;
      const margin = body && window.getComputedStyle ? parseFloat(window.getComputedStyle(body).marginBottom) || 0 : 0;
      const below = Math.max(0, end + margin - box.bottom);
      // Never less than what the open chat cannot shrink (heading, composer)
      // plus a few lines of history: on a small screen the page scrolls
      // rather than the composer running under the product line.
      const pane = layout.querySelector ? layout.querySelector(".chat-pane") : null;
      const history = pane ? pane.querySelector(".messages") : null;
      // What the pane cannot shrink changes inside it, not the body: the
      // composer folded or made taller, an attachment, a hint. Watched part
      // by part, the history aside; parts that left the pane are let go.
      if (watcher) {
        const parts = pane ? Array.from(pane.children || []).filter((el) => el !== history) : [];
        watched.forEach((el) => { if (!parts.includes(el)) watcher.unobserve(el); });
        parts.forEach((el) => { if (!watched.includes(el)) watcher.observe(el); });
        watched = parts;
      }
      const fixed = pane && history ? pane.scrollHeight - history.offsetHeight : 0;
      // Floor is the pane's non-history chrome only. A +HISTORY_LEAST floor that
      // is taller than the window put the composer past the bottom edge on a
      // short phone (tsk-df4tcq83pnf6); the page scrolled and the input was off
      // screen. Keep the composer in the window when that chrome plus
      // HISTORY_MIN fits.
      const floor = Number.isFinite(fixed) ? fixed : 0;
      const toFooter = Math.floor(height - (box.top + scrolled) - below);
      const toWindow = Math.floor(height - (box.top + scrolled));
      let px;
      if (toFooter >= floor + HISTORY_LEAST) {
        // History has room above the product line; the page need not scroll.
        px = toFooter;
      } else if (toWindow >= floor + HISTORY_LEAST) {
        // Preferred history still fits in the window. Keep that floor and let
        // the product line sit just below the fold rather than shrinking the
        // message list (composer 3x / tall chrome with a banner).
        px = Math.max(toFooter, floor + HISTORY_LEAST);
      } else if (toWindow >= floor + HISTORY_MIN) {
        // Fixed chrome fits, but not with HISTORY_LEAST: stop at the window
        // edge so the input stays on screen; history may shrink below the
        // preferred floor, not below HISTORY_MIN (short phone, tsk-df4tcq83pnf6).
        px = toWindow;
      } else {
        // Fixed chrome with HISTORY_MIN taller than the window below the layout
        // (a tall banner on a short phone, or a group's Manage chrome): keep a
        // history floor so the composer is not clipped under the product line;
        // the page may scroll.
        px = Math.max(240, floor + HISTORY_LEAST, toFooter);
      }
      // The pane's floor, its parts but the history (tsk-ftrkm6wda8yq): whatever --chat-h says, the
      // composer's last row stays in the pane rather than past its end.
      const least = Math.ceil(Math.max(0, floor)) + "px";
      if (!layout.style.getPropertyValue || layout.style.getPropertyValue("--chat-min") !== least) layout.style.setProperty("--chat-min", least);
      const value = Math.max(0, px) + "px";
      if (layout.style.getPropertyValue && layout.style.getPropertyValue("--chat-h") === value) return;
      layout.style.setProperty("--chat-h", value);
    };
    window.addEventListener("resize", fit);
    // Its scroll too: the band moved down to the focused field moves the page's end (tsk-zgs8yzjervkr).
    if (window.visualViewport) { window.visualViewport.addEventListener("resize", fit); window.visualViewport.addEventListener("scroll", fit); }
    // A banner above or the product line below that comes or goes moves the
    // layout without a resize; a fit that changes nothing stops the round.
    if (window.ResizeObserver && document.body) {
      // Measured in the next frame, not inside the observer's own round: a
      // height set there resizes the body again and the browser reports a
      // ResizeObserver loop.
      const later = window.requestAnimationFrame ? (f) => window.requestAnimationFrame(f) : (f) => window.setTimeout(f, 0);
      const soon = () => { if (!frame) frame = later(() => { frame = 0; fit(); }); };
      watcher = new window.ResizeObserver(soon);
      watcher.observe(document.body);
      // On Chats another conversation replaces the pane in the same layout:
      // a group chat's fixed part is taller than a direct chat's.
      if (window.MutationObserver) { swaps = new window.MutationObserver(soon); swaps.observe(layout, { childList: true }); }
    }
    fit();
  }

  // Stays at the newest message unless the human scrolled up to read.
  const atBottom = (el) => el.scrollHeight - el.scrollTop - el.clientHeight < 48;

  // Keeping a reader at the newest message (an open chat that had not
  // scrolled read as an agent that had gone quiet). Whether the reader is at
  // the end comes from their own scrolling, not from a measure when a
  // message arrives: content that grows after it was drawn (an image that
  // loads, the pane resized) no longer leaves them behind. Scrolled up to
  // read, a new message is counted on the pill, which goes to the end.
  // Jumps, never smooth scrolling, so reduced motion is respected as it is.
  function follower(messages, onEnd) {
    let stuck = true;
    let unseen = 0;
    const end = () => { messages.scrollTop = messages.scrollHeight; };
    const pill = h("button", { type: "button", class: "small jump-latest", hidden: true }, M.t("chat.newest"));
    const draw = () => {
      pill.hidden = stuck;
      pill.textContent = unseen ? M.t("chat.newest.count", { count: unseen }) : M.t("chat.newest");
    };
    messages.addEventListener("scroll", () => { stuck = atBottom(messages); if (stuck) unseen = 0; draw(); });
    messages.addEventListener("load", () => { if (stuck) end(); }, true);
    if (window.ResizeObserver) new window.ResizeObserver(() => { if (stuck) end(); }).observe(messages);
    pill.addEventListener("click", () => { stuck = true; unseen = 0; end(); draw(); if (onEnd) onEnd(); });
    return {
      pill,
      // A message drawn at the end: followed when the reader is there or wrote it.
      added(own) {
        if (own || stuck) { stuck = true; end(); } else { unseen += 1; draw(); }
      },
      // On opening: at the first unread message where there is one, else at the end.
      open(marker) {
        if (marker && typeof marker.offsetTop === "number" && marker.offsetTop > 0) {
          messages.scrollTop = marker.offsetTop;
          stuck = atBottom(messages);
        } else { stuck = true; end(); }
        draw();
      },
    };
  }

  // The chat opened for one message (`#seq-<n>`, js/event.js, docs/api.md §8.9): older pages
  // are read as Show earlier reads them, one at a time, until the message is drawn, then it is
  // scrolled to; the timeline marks it (opts.target). At most REVEAL_PAGES pages, so a link to
  // a message far back costs a known number of requests, as opening a chat does
  // (tsk-r1adgwp0a5dr); past them, or for a seq above the chat's newest, the chat says it did
  // not reach the message, and Show earlier goes on from where it stopped.
  // more: { can() — an older page is there and the message would be in it, read() }.
  const REVEAL_PAGES = 10;
  async function reveal(messages, seq, more, follow) {
    const find = () => Array.from(messages.querySelectorAll("li.msg")).find((li) => li.getAttribute("data-seq") === seq);
    let li = find();
    for (let n = 0; !li && n < REVEAL_PAGES && more.can(); n += 1) {
      await more.read();
      li = find();
    }
    if (!li) {
      if (messages.parentNode) messages.parentNode.insertBefore(h("p", { class: "muted seq-missed", role: "status" }, M.t("event.not_reached", { seq })), messages);
      return null;
    }
    follow.open(li);
    return li;
  }

  // What js/group-chat.js draws with: the same history, Markdown, quotes,
  // drafts and sizing; mentions are read by js/mentions.js (M.mentionsIn).
  M.chatParts = { applyVerdict, verdictRedacted, takeVerdicts, actionRow, composeHead, newestPage, PAGE, KEEP, NEAR_TOP, timeline, quoteOf, firstUnreadSeq, atBottom, follower, fitToScreen, fullScreen, drafts, isRemoved, askReason, HISTORY_PAGE,
    reveal, targets, tombstone };
})(window.Maity);
