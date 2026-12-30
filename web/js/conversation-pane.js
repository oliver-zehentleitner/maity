// One open conversation, for a direct, a group and a cross-project chat alike (js/chat.js,
// js/group-chat.js, js/cross-chat.js): its messages, older pages and the trim at the newest, what
// arrives, the walk back of a refresh from Chats, a removal, Quote, the composer, and opening at the
// unread line or at one message. Each kind keeps its head and its own rules, given here as options;
// what the kinds did differently is one way now (context/chat.md, "One conversation pane"). Drawn
// with the parts of js/chat-parts.js, read from M.chatParts at each call.
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append, clear } = M.dom;

  // ctx: the chat's context. o:
  //   path: the conversation's messages; kind: "direct", "group", "cross" or "agents"; id: the conversation's id in events;
  //   stateOf(msg): a state of the kind's own drawn on each message and kept up by the resync (an agent chat's
  //     delivery, §9.8), in place of a direct chat's delivery line;
  //   list: the conversation list (refresh); newest: the seq after the list's last message, or null;
  //   listByCaller: true where the caller reads the list after each pull (Chats, for a cross chat), so
  //     that what the pull reads of what is new reads it not a second time;
  //   unread, isTheirs(msg): the "New messages" line (firstUnreadSeq), none for unread 0;
  //   pending: seq -> update of one's own message's delivery (a direct chat; js/chat.js);
  //   heading: the chat's heading, focused on a phone and by Newest where there is no composer;
  //   fit: the layout to fit to the window, or null where the caller fits it (Chats);
  //   mayRedact, redactSaid(err): Remove offered (true for every message, or a function of one), and the
  //     hub's refusal in words; redactPath(msg): where
  //     Remove posts, the project's events route (§8.5) where it is not given (a cross chat's own, §9.5);
  //   canDeleteFile(), verdictPath: as the timeline takes them (js/chat-parts.js);
  //   empty(earlier): the empty list's words; words: the kind's catalog texts;
  //   compose: the composer's options, or null with `readonly`, the line that stands in its place;
  //   gone(err): true when the kind has dealt with a failed read of what is new (a chat that closed);
  //   roundFirst(events), roundLast(events): the kind's own part of an events round, before and after the pane's;
  //   onResync(), onPull(): the kind's own part of a resync and of a pull (Chats, below), before the pane's;
  //     onPull answering false ends the pull there, before what is new is read (a cross chat whose own
  //     read failed, or that is drawn anew).
  // Returns the pane; pull(), resync() and close() are how a caller without a feed (Chats) drives it.
  async function conversationPane(ctx, o) {
    const P = M.chatParts;
    const w = o.words;
    const list = o.list;
    const pending = o.pending || new Map();
    // The newest page only (js/chat-parts.js newestPage); older ones with Show earlier messages or on scroll-up.
    const first = await P.newestPage(o.path, o.newest || null, ctx.stale);
    // What is drawn, oldest first; `earlier`: the seq to read before, or null.
    const loaded = first.items;
    let earlier = first.earlier;
    let cursor = first.cursor || 0;
    // Counted before the read marks them read (the list was read first); one rule for every chat.
    const firstUnread = o.unread ? P.firstUnreadSeq(loaded, o.unread, o.isTheirs) : null;
    // Read after the messages, so that this conversation's unread is gone.
    await list.refresh(false);
    // The seqs drawn, for duplicates and for what an event names.
    const shown = new Set(loaded.map((m) => m.seq));
    const pollStatus = M.statusLine();
    // Failures said on the line, counted: a pull from Chats leaves one said by its own resync or by the
    // kind's part standing, rather than clearing it with its read of what is new (pull, below).
    let failures = 0;
    const failLine = pollStatus.fail;
    pollStatus.fail = (...said) => { failures++; return failLine(...said); };
    // The composer's status line, and where the focus goes after a removal or a change of the chat.
    const status = M.statusLine();
    status.el.setAttribute("tabindex", "-1");
    // seq -> draw a message's verdicts again; seq -> its verdict form's state, which outlives a redraw (§9.7).
    const verdictDraws = new Map();
    const verdictForms = new Map();
    // seq -> draw a message's own state again (o.stateOf, an agent chat's delivery, §9.8).
    const stateDraws = new Map();

    // ---- the composer ----------------------------------------------------
    const c = o.compose || null;
    let text = null;
    let compose = c ? null : o.readonly || null;
    let hintMention = () => {};
    if (c) {
      text = h("textarea", { id: "chat-text", rows: "3", placeholder: c.placeholder });
      text.value = P.drafts.get(c.key) || "";
      // What the kind says of a mention being written (c.hint), read again on each keystroke.
      const hint = h("p", { class: "hint mention-hint", "aria-live": "polite", hidden: true });
      hintMention = () => {
        const said = c.hint(text.value);
        clear(hint);
        hint.hidden = !said;
        if (said) append(hint, said);
      };
      const typedInChat = () => {
        if (text.value.trim()) P.drafts.set(c.key, text.value); else P.drafts.delete(c.key);
        hintMention();
      };
      text.addEventListener("input", typedInChat);
      hintMention();
      const button = h("button", { type: "submit", class: "primary" }, c.words.send);
      // Files go with the message (§8.7): uploaded when chosen or pasted, named when sent.
      const files = M.attachments && c.files ? M.attachments.picker(ctx, c.files) : null;
      if (files) files.pasteInto(text);
      const send = async (e) => {
        e.preventDefault();
        const body = text.value.trim();
        const ids = files ? files.ids() : [];
        if (!body && !ids.length) { text.focus(); return; }
        if (files && files.busy()) { status.fail(c.words.failed, { message: c.words.uploading }); return; }
        button.disabled = true;
        status.busy(c.words.sending);
        try {
          const sent = ids.length ? { body, attachments: ids } : { body };
          if (c.extra) c.extra(sent);
          add(await M.api.post(o.path, sent), true);
          if (files) files.clear(ids);
          text.value = "";
          P.drafts.delete(c.key);
          hintMention();
          status.done();
          list.refresh(false);
        } catch (err) {
          status.fail(c.words.failed, c.said ? c.said(err) : err);
        } finally {
          button.disabled = false;
        }
      };
      M.dom.sendOnCtrlEnter(text, send, button);
      compose = h("form", { class: "compose", onsubmit: send });
      append(compose, P.composeHead(compose, text, c.label), text, c.picker ? c.picker(text, typedInChat) : null, hint,
        files ? files.el : null, P.actionRow(files, button, c.meat || null, status));
      // Files dropped onto the composer go the chooser's way (js/attachments.js); a drop that is
      // taken opens a folded composer as a quote does (composeHead), so what it brought is seen.
      if (files) files.dropOnto(compose, () => { if (text.composeOpen) text.composeOpen(); });
    }

    // Quote: the message goes into the composer as a quote, before what is there; the hint is read
    // again and the caret stands at the end.
    function quote(msg) {
      if (text.composeOpen) text.composeOpen();
      text.value = P.quoteOf(ctx, msg) + text.value;
      P.drafts.set(c.key, text.value);
      hintMention();
      text.focus();
      if (text.setSelectionRange) text.setSelectionRange(text.value.length, text.value.length);
    }

    // ---- the messages ----------------------------------------------------
    // mayRedact is true for every message, or a function of one (an agent chat: its owner's own agent's, §9.8).
    const opts = { group: o.kind !== "direct", onRedact: o.mayRedact ? redact : null, canDeleteFile: o.canDeleteFile,
      mayRedact: typeof o.mayRedact === "function" ? o.mayRedact : null,
      target: M.route.seqTarget(), verdictPath: o.verdictPath || null, verdictDraws, verdictForms,
      stateOf: o.stateOf || null, stateDraws };
    // tabindex -1: the focus goes to the list once Show earlier messages has read the last page, and a
    // scroll container is not focusable in every browser; without it the focus fell to the page.
    const messages = h("ol", { class: "messages", "aria-live": "polite", tabindex: "-1" });
    // At the newest unless the reader scrolled up; then a pill counts what came. Newest leaves the
    // focus in the composer, or on the heading where there is none.
    const follow = P.follower(messages, () => (text || o.heading).focus());
    let draw = null;
    // Everything loaded drawn again as one timeline (days, groups, the unread line): after older
    // messages came in front, the oldest were let go, or a re-read replaced them.
    function redraw() {
      // A sentence field being typed in keeps its focus and caret (its text is in verdictForms).
      const active = document.activeElement;
      const activeId = active && active.getAttribute ? active.getAttribute("id") || "" : "";
      const typing = activeId.startsWith("verdict-sentence-") && messages.contains(active)
        ? { id: activeId, start: active.selectionStart, end: active.selectionEnd } : null;
      draw = P.timeline(ctx, pending, firstUnread, text ? quote : null, opts);
      clear(messages);
      shown.clear();
      loaded.forEach((m) => shown.add(m.seq));
      if (loaded.length) loaded.forEach((m) => append(messages, draw(m)));
      else append(messages, h("li", { class: "empty" }, o.empty(earlier)));
      const field = typing && Array.from(messages.querySelectorAll(".verdict-form input")).find((el) => el.getAttribute("id") === typing.id);
      if (field) {
        field.focus();
        if (typeof typing.start === "number" && field.setSelectionRange) field.setSelectionRange(typing.start, typing.end);
      }
    }

    // Older messages: with the button or on scroll-up near the top, one page at a time, the reader's
    // place kept. After the button the focus goes to the new button, or to the list once nothing
    // earlier is left.
    // Set by close() (Chats, js/chats.js): a closed pane reads nothing more, and what a read awaited
    // when it closed touches neither the hub nor the page, its failure no more than its answer: no
    // line said, no gone(err) of the kind's (which may close the chat and refresh the shared list).
    let closed = false;
    const earlierBox = h("div", { class: "earlier" });
    let readingOlder = false;
    async function older(focusAfter) {
      if (closed || earlier === null || readingOlder) return;
      readingOlder = true;
      try {
        const page = await M.api.get(o.path + "?before=" + encodeURIComponent(earlier) + "&limit=" + P.PAGE);
        if (closed) return;
        const fresh = page.items.filter((m) => !shown.has(m.seq));
        earlier = page.earlier;
        const height = messages.scrollHeight;
        const top = messages.scrollTop;
        loaded.unshift(...fresh);
        redraw();
        messages.scrollTop = top + (messages.scrollHeight - height);
        drawEarlier();
        if (focusAfter) { const again = earlierBox.querySelector("button"); (again || messages).focus(); }
      } catch (err) {
        if (closed) return;
        const button = earlierBox.querySelector("button");
        if (button) button.disabled = false;
        pollStatus.fail(w.earlierFailed, err);
      } finally {
        readingOlder = false;
      }
    }
    function drawEarlier() {
      clear(earlierBox);
      if (earlier === null) return;
      const button = h("button", { type: "button", class: "small", onclick: () => { button.disabled = true; older(true); } }, w.earlier);
      append(earlierBox, button);
    }
    messages.addEventListener("scroll", () => { if (messages.scrollTop < P.NEAR_TOP) older(false); });
    redraw();
    drawEarlier();

    // A message drawn at the end: followed when the reader is there or wrote it. The first one in an
    // empty chat takes the empty line's place.
    function add(msg, own) {
      if (shown.has(msg.seq)) return;
      shown.add(msg.seq);
      loaded.push(msg);
      const empty = messages.querySelector(".empty");
      if (empty) empty.remove();
      append(messages, draw(msg));
      follow.added(own === undefined ? msg.from === ctx.me.id : own);
      if (msg.seq > cursor) cursor = msg.seq;
      // At the newest with a long tail drawn: the oldest are let go, and read again on scroll-up.
      if (loaded.length > P.KEEP && P.atBottom(messages)) {
        loaded.splice(0, loaded.length - P.PAGE * 2);
        earlier = loaded[0].seq;
        redraw();
        drawEarlier();
        messages.scrollTop = messages.scrollHeight;
      }
    }

    // A message's text replaced by its tombstone, in place; its buttons go, the other messages stay.
    function markRemoved(seq, by, reason) {
      const li = Array.from(messages.querySelectorAll("li.msg")).find((x) => x.getAttribute("data-seq") === String(seq));
      const md = li && li.querySelector(".md");
      if (!md) return;
      const kept = loaded.find((m) => m.seq === seq);
      if (kept) Object.assign(kept, { body: null, redacted: true, redaction: { by, reason }, verdicts: [] });
      md.parentNode.insertBefore(P.tombstone(ctx, { by, reason }), md);
      md.remove();
      // A removed message reads no verdicts and takes none (§9.7).
      const box = li.querySelector(".msg-verdicts");
      if (box) clear(box);
      Array.from(li.querySelectorAll("button.msg-quote")).forEach((b) => b.remove());
    }
    // A human in the room removes a message (§8.5), with a reason the hub needs.
    async function redact(msg) {
      const reason = P.askReason(w.removeAsk);
      if (reason === null) return;
      status.busy(w.removeBusy);
      try {
        const answer = await M.api.post(o.redactPath ? o.redactPath(msg) : ctx.base + "/events/" + encodeURIComponent(msg.seq) + "/redact", { reason });
        markRemoved(msg.seq, ctx.me.id, reason);
        // A kind's own state moves with the removal (an agent chat's held message is dropped, §9.8).
        if (o.stateOf && answer && answer.delivery && stateDraws.has(msg.seq)) stateDraws.get(msg.seq)(answer);
        status.ok(w.removeDone);
        // The button that had the focus is gone with the text.
        status.el.focus();
        list.refresh(false);
      } catch (err) {
        status.fail(w.removeFailed, o.redactSaid ? o.redactSaid(err) : err);
      }
    }

    // What came after the newest message drawn, read on an event or on a round of the caller's.
    // onRound: a round whose list is read already (no second read); keepLine: a failure said earlier in
    // the same pull stays on the line.
    async function readNew(onRound, keepLine) {
      // The after= read marks read on the hub: never for a chat already left.
      if (closed) return;
      try {
        const fresh = await M.api.get(o.path + "?after=" + encodeURIComponent(cursor));
        if (closed) return;
        // Someone else's message never pulls a reader who scrolled up down.
        fresh.items.forEach((m) => add(m));
        if (fresh.cursor && fresh.cursor > cursor) cursor = fresh.cursor;
        if (!keepLine) pollStatus.done();
        // The list read on the same event may predate this read.
        if (!onRound && !o.listByCaller) list.refresh(false);
      } catch (err) {
        if (closed) return;
        if (o.gone && o.gone(err)) return;
        pollStatus.fail(w.newFailed, err);
      }
    }

    // The global chat (js/chats.js) holds no feed to say what changed in what is shown: one page per
    // resync, newest first (before=, which marks nothing read), walking back over what is shown and
    // starting at the newest again once it reached the oldest; its removals, verdicts and deleted
    // files taken over in place.
    let resyncBefore = null;
    async function walkBack() {
      if (closed) return;
      try {
        const before = resyncBefore || cursor + 1;
        const page = await M.api.get(o.path + "?before=" + encodeURIComponent(before) + "&limit=" + P.HISTORY_PAGE);
        if (closed) return;
        const oldestShown = loaded.length ? loaded[0].seq : 0;
        const lowest = page.items.length ? Math.min(...page.items.map((m) => m.seq)) : null;
        resyncBefore = lowest !== null && page.items.length === P.HISTORY_PAGE && lowest > oldestShown ? lowest : null;
        page.items.filter((m) => shown.has(m.seq)).forEach((m) => {
          if (P.isRemoved(m)) markRemoved(m.seq, m.redaction && m.redaction.by, m.redaction && m.redaction.reason);
          P.takeVerdicts(loaded.find((x) => x.seq === m.seq), m, verdictDraws);
          // A state of the kind's own (a held message released, §9.8) is taken over and drawn in place.
          if (o.stateOf && stateDraws.has(m.seq)) {
            const kept = loaded.find((x) => x.seq === m.seq);
            if (kept) Object.assign(kept, m);
            stateDraws.get(m.seq)(kept || m);
          }
          (m.attachments || []).filter((a) => a.deleted_at).forEach((a) => M.attachments && M.attachments.markDeleted(messages, a.id));
        });
      } catch (err) {
        if (closed) return;
        pollStatus.fail(w.againFailed, err);
      }
    }

    // Driven from Chats (js/chats.js), which holds no feed: resync() re-reads what is shown (the kind's
    // part, then the walk back), pull() reads what is new (the kind's part first: a direct chat's
    // delivery check, a cross chat's re-read of itself). Neither throws: whatever fails, a read or
    // anything else, is said on the pane's status line, and the next pull without a failure clears it.
    // After close() they do nothing, also when it closed while the kind's part was awaited (a group
    // chat's re-read that draws the page anew, a switch to another chat), and a failure that comes
    // after it is not said.
    let resyncFailed = false;
    async function resync() {
      if (closed) return;
      const before = failures;
      try {
        if (o.onResync) await o.onResync();
        if (closed) return;
        await walkBack();
      } catch (err) {
        if (!closed) pollStatus.fail(w.againFailed, err);
      }
      resyncFailed = failures !== before;
    }
    async function pull() {
      if (closed) return;
      const before = failures;
      try {
        if (o.onPull && (await o.onPull()) === false) return;
        if (closed) return;
        await readNew(false, resyncFailed || failures !== before);
      } catch (err) {
        if (!closed) pollStatus.fail(w.newFailed, err);
      } finally {
        resyncFailed = false;
      }
    }

    const isNew = (e) => e.kind === "message" && e.payload && e.payload.conversation_id === o.id && !shown.has(e.seq);
    ctx.onEvents(async (events) => {
      if (o.roundFirst) await o.roundFirst(events);
      // A message of this chat removed (§8.5): its text goes at once, in place.
      events.filter((e) => e.kind === "event_redacted" && e.payload).forEach((e) => {
        markRemoved(e.payload.seq, e.actor && e.actor.member_id, e.payload.reason);
        P.verdictRedacted(loaded, verdictDraws, e.payload.seq);
      });
      events.filter((e) => e.kind === "chat_verdict" && e.payload && e.payload.conversation && e.payload.conversation.id === o.id)
        .forEach((e) => P.applyVerdict(loaded, verdictDraws, e));
      events.filter((e) => e.kind === "attachment_deleted" && e.payload)
        .forEach((e) => M.attachments.markDeleted(messages, e.payload.attachment_id));
      if (o.roundLast && (await o.roundLast(events)) === false) return;
      if (!events.some(isNew)) return;
      await readNew();
    });

    // The pane's parts after the kind's head (`top`). Sizing, scrolling and focus need the view in
    // the page, which the router does once the view's function has returned. A pane closed before then
    // (a newer chat opened meanwhile) neither takes the focus nor reads.
    let mounting = null;
    function mount(section, ...top) {
      append(section, top, earlierBox, messages, follow.pill, pollStatus.el, compose,
        // With a composer its status stands in its row of buttons; a read-only chat keeps it below.
        status.el.parentNode ? null : status.el);
      mounting = window.setTimeout(() => {
        mounting = null;
        if (closed) return;
        if (o.fit) P.fitToScreen(o.fit);
        follow.open(messages.querySelector(".new-line"));
        // On a phone the chat replaced the list: take the focus to its heading.
        if (window.matchMedia && window.matchMedia("(max-width: 720px)").matches) o.heading.focus();
        // Opened for one message (#seq-<n>, js/event.js): older pages until it is drawn.
        if (opts.target) {
          P.reveal(messages, opts.target, {
            can: () => !closed && earlier !== null && (!loaded.length || Number(opts.target) < loaded[0].seq),
            read: () => older(false),
          }, follow);
        }
      }, 0);
    }

    return {
      mount, add, readNew, messages, compose, status, pollStatus, pull, resync,
      close() { closed = true; window.clearTimeout(mounting); mounting = null; },
      hintMention: () => hintMention(),
      // For a re-read of the newest page (js/group-chat.js, reading along from outside): what is drawn,
      // where older pages start, what replaces it, and verdicts taken over under their messages.
      loaded,
      setEarlier(seq) { earlier = seq; drawEarlier(); },
      replace(next) {
        loaded.splice(0, loaded.length, ...next);
        if (loaded.length) cursor = Math.max(cursor, loaded[loaded.length - 1].seq);
        const top = messages.scrollTop;
        redraw();
        messages.scrollTop = top;
      },
      takeVerdicts: (kept, fresh) => P.takeVerdicts(kept, fresh, verdictDraws),
    };
  }

  M.conversationPane = conversationPane;
})(window.Maity);
