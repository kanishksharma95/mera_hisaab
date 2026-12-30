/* Mera Hisaab — AI Sahayak chat.
 *
 * One implementation drives both the full-page assistant and the floating
 * widget that follows the shopkeeper around the app. Everything that differs
 * between them (URLs, labels, element ids) arrives in the config object, so
 * this file holds no copy, no URLs and no knowledge of any shop's data.
 */
(function (window, document) {
  "use strict";

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  // Light, SAFE markdown: escape first, then bold / code / headings /
  // bullet + numbered lists / tables / rules.
  //
  // This runs on *partial* text while the answer streams, so every block type
  // has to render sensibly half-finished — a table with only its header row
  // in, for instance.
  function formatReply(raw) {
    var inline = function (s) {
      return escapeHtml(s)
        .replace(/`([^`]+)`/g, "<code>$1</code>")
        .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
        .replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>");
    };

    // "| a | b |" -> ["a", "b"]; the outer pipes are optional.
    var cells = function (line) {
      return line.replace(/^\s*\|/, "").replace(/\|\s*$/, "").split("|")
        .map(function (c) { return c.trim(); });
    };
    // The "|---|:--:|" divider carries alignment only; it is never a data row.
    var isDivider = function (line) {
      return /^[\s|:-]+$/.test(line) && line.indexOf("-") !== -1;
    };

    var lines = String(raw).split(/\r?\n/);
    var html = "", list = null, table = null;

    var closeList = function () { if (list) { html += "</" + list + ">"; list = null; } };

    var closeTable = function () {
      if (!table) return;
      var rows = table;
      table = null;
      if (!rows.length) return;
      var head = rows.shift();
      var out = '<div class="mh-table-wrap"><table class="mh-table"><thead><tr>';
      head.forEach(function (c) { out += "<th>" + inline(c) + "</th>"; });
      out += "</tr></thead>";
      if (rows.length) {
        out += "<tbody>";
        rows.forEach(function (r) {
          out += "<tr>";
          for (var i = 0; i < head.length; i++) {
            out += "<td>" + inline(r[i] === undefined ? "" : r[i]) + "</td>";
          }
          out += "</tr>";
        });
        out += "</tbody>";
      }
      html += out + "</table></div>";
    };

    var closeBlocks = function () { closeList(); closeTable(); };

    lines.forEach(function (line) {
      var t = line.trim();

      // Tables first: a "|" row must not be mistaken for anything else.
      // Only a leading pipe opens or continues one, so an ordinary sentence
      // that happens to contain "|" is never swallowed into the table.
      if (t.indexOf("|") === 0) {
        closeList();
        if (!table) table = [];
        if (!isDivider(t)) table.push(cells(t));
        return;
      }

      var head = t.match(/^(#{1,6})\s+(.+?)\s*#*$/);
      var ul = t.match(/^[-*•]\s+(.*)$/);
      var ol = t.match(/^\d+[.)]\s+(.*)$/);

      if (head) {
        closeBlocks();
        var tag = head[1].length <= 2 ? "h4" : "h5";
        html += "<" + tag + ' class="mh-h">' + inline(head[2]) + "</" + tag + ">";
      } else if (/^([-*_])\1{2,}$/.test(t)) {
        closeBlocks();
        html += '<hr class="mh-hr">';
      } else if (ul) {
        closeTable();
        if (list !== "ul") { closeList(); html += "<ul>"; list = "ul"; }
        html += "<li>" + inline(ul[1]) + "</li>";
      } else if (ol) {
        closeTable();
        if (list !== "ol") { closeList(); html += "<ol>"; list = "ol"; }
        html += "<li>" + inline(ol[1]) + "</li>";
      } else if (t === "") {
        closeBlocks();
      } else {
        closeBlocks(); html += "<p>" + inline(t) + "</p>";
      }
    });
    closeBlocks();
    return html || "<p>" + inline(raw) + "</p>";
  }

  // Line items on a sale or purchase. The agent sends whatever key the tool
  // documents, so several spellings are accepted and anything unrecognised
  // falls back to the generic rendering rather than being dropped.
  function prettyItem(item) {
    var name = item.product_id_or_name || item.product_id_or_sku ||
               item.product || item.name || "";
    var qty = item.quantity !== undefined ? item.quantity : item.qty;
    var rate = item.unit_price !== undefined ? item.unit_price
             : (item.rate !== undefined ? item.rate : item.price);
    if (!name || qty === undefined) return null;
    var text = name + " \u00d7 " + qty;
    if (rate !== undefined && rate !== null && rate !== "") text += " @ \u20b9" + rate;
    return text;
  }

  function prettyValue(value) {
    if (value === null || value === undefined || value === "") return "—";
    if (Array.isArray(value)) {
      return value.map(function (v) {
        if (!v || typeof v !== "object") return String(v);
        return prettyItem(v) ||
          Object.keys(v).map(function (k) { return k.replace(/_/g, " ") + ": " + v[k]; }).join(", ");
      }).join("\n");
    }
    if (typeof value === "object") {
      return Object.keys(value).map(function (k) {
        return k.replace(/_/g, " ") + ": " + value[k];
      }).join(", ");
    }
    return String(value);
  }

  /**
   * @param {Object} cfg
   *   urls      {chat, stream, clear}
   *   csrf      CSRF token
   *   nodes     {log, input, send, mic, lang, clear}  (elements, not ids)
   *   labels    translated UI strings
   *   speechLangs  array of BCP-47 codes
   *   history   [{role, text, time}]
   *   pageContext  function returning {path, title} or null
   */
  function init(cfg) {
    var n = cfg.nodes;
    if (!n || !n.log || !n.input || !n.send) return null;

    var labels = cfg.labels || {};
    var actionLabels = cfg.actionLabels || {};
    var fieldLabels = cfg.fieldLabels || {};
    var busy = false;

    // Follow the newest message only while the shopkeeper is already at the
    // bottom. Without this, every streamed chunk drags them back down while
    // they are scrolled up reading an earlier answer.
    var SLACK = 80;
    var stick = true;
    // Our own scrolls fire scroll events too, and they land AFTER the next
    // chunk of content has been appended — measuring then reads "not at the
    // bottom" and raises the jump button while the shopkeeper is in fact
    // following along. So events within a short window of an automatic
    // scroll are ignored. A window rather than a one-shot flag: an automatic
    // scroll that changes nothing fires no event at all, and a flag left
    // standing would swallow the user's next real scroll.
    var autoUntil = 0;

    function atBottom() {
      return n.log.scrollHeight - n.log.scrollTop - n.log.clientHeight < SLACK;
    }

    var jump = document.createElement("button");
    jump.type = "button";
    jump.className = "mh-jump";
    jump.setAttribute("aria-label", labels.jumpLatest || "Scroll to latest");
    jump.innerHTML = '<i class="bi bi-arrow-down"></i>';
    jump.addEventListener("click", function () { stick = true; scrollDown(true); });
    // A zero-height anchor sits between the log and the composer, so the
    // button floats just above the composer in both the page and the dock —
    // and does not scroll away with the messages.
    if (n.log.parentNode) {
      var anchor = document.createElement("div");
      anchor.className = "mh-jump-anchor";
      anchor.appendChild(jump);
      n.log.parentNode.insertBefore(anchor, n.log.nextSibling);
    }

    function syncJump() { jump.classList.toggle("show", !stick); }

    n.log.addEventListener("scroll", function () {
      if (Date.now() < autoUntil) return;
      stick = atBottom();
      syncJump();
    });

    function scrollDown(force) {
      if (force || stick) {
        stick = true;
        autoUntil = Date.now() + 120;
        n.log.scrollTop = n.log.scrollHeight;
      }
      syncJump();
    }
    function nowTime() {
      return new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    }
    function welcomeEl() { return n.log.querySelector("[data-assistant-welcome]"); }

    function addMessage(content, who, stamp) {
      var w = welcomeEl(); if (w) w.remove();
      var row = document.createElement("div");
      row.className = "mh-row " + who;
      var ava = who === "user"
        ? '<div class="mh-mini-ava"><i class="bi bi-person-fill"></i></div>'
        : '<div class="mh-mini-ava"><i class="bi bi-robot"></i></div>';
      var body = who === "user" ? "<p>" + escapeHtml(content) + "</p>" : formatReply(content);
      row.innerHTML = ava +
        '<div class="mh-row-body"><div class="mh-bubble">' + body + "</div>" +
        '<div class="mh-time">' + (stamp || nowTime()) + "</div></div>";
      n.log.appendChild(row);
      scrollDown(who === "user");
      return row;
    }

    function addTyping() {
      var row = document.createElement("div");
      row.className = "mh-row bot";
      row.setAttribute("role", "status");
      row.setAttribute("aria-label", labels.thinking || "AI Sahayak soch raha hai\u2026");
      row.innerHTML = '<div class="mh-mini-ava"><i class="bi bi-robot"></i></div>' +
        '<div class="mh-bubble"><span class="mh-typing"><span></span><span></span><span></span></span>' +
        '<span class="mh-step"></span></div>';
      n.log.appendChild(row);
      scrollDown();
      return row;
    }

    function setBusy(state) {
      busy = state;
      n.input.disabled = state;
      n.send.disabled = state;
      n.send.classList.toggle("loading", state);
    }

    // ---- Confirmation card: rendered purely from the server's payload -----
    function addPendingCard(row, pending) {
      var host = row.querySelector(".mh-row-body") || row;
      var card = document.createElement("div");
      card.className = "mh-confirm";

      var details = pending.details || {};
      var rows = Object.keys(details).map(function (k) {
        // Fall back to the raw name so a tool added later still renders.
        var label = fieldLabels[k] || k.replace(/_/g, " ");
        var shown = escapeHtml(prettyValue(details[k])).replace(/\n/g, "<br>");
        return '<div class="row-i"><span class="k">' + escapeHtml(label) +
          '</span><span class="v">' + shown + "</span></div>";
      }).join("");

      var action = pending.action || "";
      var title = escapeHtml(
        actionLabels[action] || action.replace(/_/g, " ") || (labels.confirmTitle || "Confirm")
      );
      card.innerHTML =
        '<div class="mh-confirm-head"><i class="bi bi-exclamation-triangle-fill"></i><span>' + title + "</span></div>" +
        (rows ? '<div class="mh-confirm-list">' + rows + "</div>" : "") +
        '<div class="mh-confirm-actions">' +
        '<button type="button" class="ok"><i class="bi bi-check-lg"></i> ' + escapeHtml(labels.confirmYes || "Yes") + "</button>" +
        '<button type="button" class="no"><i class="bi bi-x-lg"></i> ' + escapeHtml(labels.confirmNo || "No") + "</button>" +
        "</div>";

      function finish(noteText) {
        card.classList.add("done");
        var note = document.createElement("div");
        note.className = "mh-confirm-done-note";
        note.textContent = noteText;
        card.appendChild(note);
      }

      card.querySelector(".ok").addEventListener("click", function () {
        if (busy) return;
        finish(labels.confirmedNote || "");
        send(pending.confirm_reply, labels.confirmYes);
      });
      card.querySelector(".no").addEventListener("click", function () {
        if (busy) return;
        finish(labels.cancelledNote || "");
        send(pending.cancel_reply, labels.confirmNo);
      });

      beforeTime(host, card);
      scrollDown();
    }

    // ---- Result cards: the figures behind the answer ---------------------
    //
    // Built entirely from the server's payload, which in turn comes straight
    // from the tool the agent ran — so a card can never disagree with the
    // sentence above it, and the browser never computes a total of its own.

    // Only ever follow a plain http(s) link. The URLs here are built by our
    // own server, but this renders into the DOM, so a "javascript:" value
    // must not survive a future change upstream.
    function safeUrl(value) {
      var url = String(value || "").trim();
      return /^https?:\/\//i.test(url) ? url : "";
    }

    function cardRow(r, reserveAction) {
      var tone = ({ danger: "danger", warn: "warn", ok: "ok" })[r.tone] || "";
      var action = reserveAction ? '<span class="mh-ac-act-gap"></span>' : "";
      var href = r.action ? safeUrl(r.action.href) : "";
      if (href) {
        action = '<a class="mh-ac-act" target="_blank" rel="noopener" href="' +
          escapeHtml(href) + '"><i class="bi bi-' +
          (r.action.icon === "whatsapp" ? "whatsapp" : "box-arrow-up-right") + '"></i> ' +
          escapeHtml(r.action.label || "") + "</a>";
      }
      return '<li class="mh-ac-row">' +
        '<span class="t">' + escapeHtml(r.title || "") +
        (r.subtitle ? '<small>' + escapeHtml(r.subtitle) + "</small>" : "") + "</span>" +
        '<span class="v ' + tone + '">' + escapeHtml(r.value || "") + "</span>" +
        action + "</li>";
    }

    function buildCard(card) {
      if (!card || !card.kind) return null;
      var el = document.createElement("div");
      el.className = "mh-ac";
      var html = card.title
        ? '<div class="mh-ac-title">' + escapeHtml(card.title) + "</div>" : "";

      if (card.kind === "stats") {
        var items = card.items || [];
        if (!items.length) return null;
        html += '<div class="mh-ac-stats">';
        items.forEach(function (it) {
          html += '<div class="mh-ac-stat' + (it.lead ? " lead" : "") + '">' +
            '<span class="num">' + escapeHtml(it.value || "") + "</span>" +
            '<span class="cap">' + escapeHtml(it.label || "") + "</span></div>";
        });
        html += "</div>";
      } else if (card.kind === "list") {
        var rows = card.rows || [];
        if (!rows.length) return null;
        var anyAction = rows.some(function (r) {
          return r.action && safeUrl(r.action.href);
        });
        html += '<ul class="mh-ac-list">' + rows.map(function (r) {
          return cardRow(r, anyAction);
        }).join("") + "</ul>";
        if (card.more > 0) {
          html += '<div class="mh-ac-more">+' + escapeHtml(String(card.more)) + " " +
            escapeHtml(labels.andMore || "aur") + "</div>";
        }
      } else {
        return null;
      }

      if (card.note) html += '<div class="mh-ac-note">' + escapeHtml(card.note) + "</div>";
      el.innerHTML = html;
      return el;
    }

    function beforeTime(host, el) {
      var time = host.querySelector(".mh-time");
      if (time) host.insertBefore(el, time); else host.appendChild(el);
    }

    function addCards(host, cards) {
      (cards || []).forEach(function (card) {
        var el = buildCard(card);
        if (el) beforeTime(host, el);
      });
    }

    // ---- Follow-up chips: every answer offers its obvious next step -------
    function addSuggestions(host, suggestions) {
      var list = suggestions || [];
      if (!list.length) return;
      var wrap = document.createElement("div");
      wrap.className = "mh-suggest";
      list.forEach(function (sg) {
        if (!sg || !sg.prompt) return;
        var b = document.createElement("button");
        b.type = "button";
        b.className = "mh-chip";
        b.setAttribute("data-q", sg.prompt);
        b.innerHTML = '<i class="bi bi-arrow-return-right"></i> ' +
          escapeHtml(sg.label || sg.prompt);
        wrap.appendChild(b);
      });
      if (wrap.childNodes.length) host.appendChild(wrap);
    }

    // ---- Copy / retry on an answer ---------------------------------------
    function copyText(text) {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        return navigator.clipboard.writeText(text);
      }
      // Older browsers, and any page not served over https.
      return new Promise(function (resolve, reject) {
        var ta = document.createElement("textarea");
        ta.value = text;
        ta.setAttribute("readonly", "");
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.select();
        var ok = false;
        try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
        document.body.removeChild(ta);
        ok ? resolve() : reject();
      });
    }

    function addMsgActions(host, origin, text) {
      var bar = document.createElement("div");
      bar.className = "mh-msg-acts";

      var copy = document.createElement("button");
      copy.type = "button";
      copy.className = "mh-msg-act";
      copy.setAttribute("aria-label", labels.copy || "Copy");
      copy.innerHTML = '<i class="bi bi-clipboard"></i>';
      copy.addEventListener("click", function () {
        copyText(text || "").then(function () {
          copy.innerHTML = '<i class="bi bi-check-lg"></i>';
          setTimeout(function () { copy.innerHTML = '<i class="bi bi-clipboard"></i>'; }, 1400);
        }, function () { /* nothing to show; the text is still on screen */ });
      });
      bar.appendChild(copy);

      // A photo turn cannot be replayed: the file is gone once sent, and
      // re-asking without it would quietly answer a different question.
      if (origin && origin.message && !origin.hasPhoto) {
        var again = document.createElement("button");
        again.type = "button";
        again.className = "mh-msg-act";
        again.setAttribute("aria-label", labels.retry || "Dobara poochho");
        again.innerHTML = '<i class="bi bi-arrow-clockwise"></i>';
        again.addEventListener("click", function () {
          if (busy) return;
          send(origin.message);
        });
        bar.appendChild(again);
      }

      host.appendChild(bar);
    }

    // ---- Error bubble that can be retried --------------------------------
    function addErrorRow(text, origin, info) {
      var row = addMessage(text || labels.genericError || "Error", "bot");
      row.classList.add("mh-row-err");
      if (!info || !info.retryable || !origin || !origin.message || origin.hasPhoto) {
        return row;
      }

      var host = row.querySelector(".mh-row-body") || row;
      var bar = document.createElement("div");
      bar.className = "mh-retry";
      var btn = document.createElement("button");
      btn.type = "button";
      var base = labels.retryNow || "Dobara koshish karein";
      btn.textContent = base;
      bar.appendChild(btn);
      host.appendChild(bar);

      // A rate limit knows exactly how long to wait, so count it down rather
      // than inviting a click that would be refused again.
      var left = parseInt(info.retryAfter, 10) || 0;
      var timer = null;
      function tick() {
        if (left <= 0) {
          btn.disabled = false;
          btn.textContent = base;
          if (timer) { clearInterval(timer); timer = null; }
          return;
        }
        btn.disabled = true;
        btn.textContent = base + " (" + left + ")";
        left -= 1;
      }
      if (left > 0) { tick(); timer = setInterval(tick, 1000); }

      btn.addEventListener("click", function () {
        if (busy || btn.disabled) return;
        if (timer) clearInterval(timer);
        bar.remove();
        send(origin.message);
      });
      return row;
    }

    // Everything that hangs off a finished answer, in one place so the
    // streaming and JSON paths cannot drift apart.
    function decorate(row, origin, result) {
      var host = row.querySelector(".mh-row-body") || row;
      addCards(host, result.cards);
      if (result.pending) addPendingCard(row, result.pending);
      addMsgActions(host, origin, result.reply || "");
      addSuggestions(host, result.suggestions);
      scrollDown();
    }

    var attached = null; // {file, dataUrl} while a photo is waiting to be sent

    function buildPayload(message) {
      var payload = { message: message };
      if (typeof cfg.pageContext === "function") {
        var ctx = cfg.pageContext();
        if (ctx) payload.context = ctx;
      }
      return payload;
    }

    // With a photo the turn goes as multipart; without one it stays JSON, so
    // the common case is unchanged.
    function requestBody(payload, photo) {
      if (!photo) {
        return {
          headers: { "Content-Type": "application/json", "X-CSRFToken": cfg.csrf },
          body: JSON.stringify(payload),
        };
      }
      var form = new FormData();
      form.append("message", payload.message);
      if (payload.context) form.append("context", JSON.stringify(payload.context));
      form.append("image", photo.file, photo.file.name || "photo.jpg");
      // No Content-Type: the browser sets the multipart boundary itself.
      return { headers: { "X-CSRFToken": cfg.csrf }, body: form };
    }

    function showStep(typing, text) {
      var step = typing.querySelector(".mh-step");
      if (step) step.textContent = text || "";
      scrollDown();
    }

    // ---- Streaming transport, with the plain JSON endpoint as fallback ----
    async function streamTurn(payload, typing, photo, origin) {
      var sent = requestBody(payload, photo);
      var res = await fetch(cfg.urls.stream, {
        method: "POST",
        headers: sent.headers,
        body: sent.body,
      });
      if (!res.ok || !res.body || !window.TextDecoder) {
        throw new Error("stream unavailable");
      }

      var reader = res.body.getReader();
      var decoder = new TextDecoder();
      var buffer = "", result = null, row = null, text = "";

      function handle(evt) {
        if (evt.type === "step") {
          showStep(typing, evt.label || "");
        } else if (evt.type === "delta") {
          if (!row) {
            typing.remove();
            row = addMessage("", "bot");
            row.setAttribute("aria-busy", "true");
          }
          text += evt.text || "";
          var bubble = row.querySelector(".mh-bubble");
          if (bubble) { bubble.innerHTML = formatReply(text); scrollDown(); }
        } else if (evt.type === "done" || evt.type === "error") {
          result = evt;
        }
      }

      while (true) {
        var chunk = await reader.read();
        if (chunk.done) break;
        buffer += decoder.decode(chunk.value, { stream: true });
        var parts = buffer.split("\n\n");
        buffer = parts.pop();
        parts.forEach(function (block) {
          block.split("\n").forEach(function (line) {
            if (line.indexOf("data:") !== 0) return;
            try { handle(JSON.parse(line.slice(5).trim())); } catch (e) { /* keep reading */ }
          });
        });
      }

      if (!result) throw new Error("stream ended early");
      if (result.type === "error") {
        if (row) row.remove(); else typing.remove();
        addErrorRow(result.message, origin, {
          retryable: result.retryable,
          retryAfter: result.retry_after,
        });
        return;
      }

      // The final payload is authoritative: it carries the full reply text.
      if (!row) { typing.remove(); row = addMessage(result.reply || "", "bot"); }
      else {
        var bubble = row.querySelector(".mh-bubble");
        if (bubble && result.reply) bubble.innerHTML = formatReply(result.reply);
      }
      row.removeAttribute("aria-busy");
      decorate(row, origin, result);
    }

    async function jsonTurn(payload, typing, photo, origin) {
      var sent = requestBody(payload, photo);
      var res = await fetch(cfg.urls.chat, {
        method: "POST",
        headers: sent.headers,
        body: sent.body,
      });
      var data = await res.json().catch(function () { return {}; });
      typing.remove();
      if (!res.ok || !data.reply) {
        // "Busy" and "too many questions" are waits, not failures, and the
        // server says so — offer the retry rather than a dead end.
        addErrorRow(data.error, origin, {
          retryable: data.retryable,
          retryAfter: data.retry_after,
        });
        return;
      }
      decorate(addMessage(data.reply, "bot"), origin, data);
    }

    // `displayAs` lets Confirm/Cancel show a short label while the precise
    // instruction built by the server is what actually gets sent.
    async function send(message, displayAs) {
      message = (message || "").trim();
      var photo = attached;
      // A photo on its own is a complete question.
      if ((!message && !photo) || busy) return;
      stick = true;
      var row = addMessage(displayAs || message || (labels.photoSent || ""), "user");
      if (photo) addThumbnail(row, photo.dataUrl);
      clearAttachment();
      n.input.value = ""; autoGrow();
      setBusy(true);
      var typing = addTyping();
      var payload = buildPayload(message);
      // What this answer came from, so it can be asked again. A photo turn
      // is not replayable, which addMsgActions/addErrorRow honour.
      var origin = { message: message, hasPhoto: !!photo };

      try {
        if (cfg.urls.stream) {
          try {
            await streamTurn(payload, typing, photo, origin);
          } catch (streamError) {
            // Proxies and older browsers can break SSE; the JSON endpoint
            // produces the same answer, just without the live updates.
            if (!document.body.contains(typing)) throw streamError;
            await jsonTurn(payload, typing, photo, origin);
          }
        } else {
          await jsonTurn(payload, typing, photo, origin);
        }
      } catch (e) {
        if (document.body.contains(typing)) typing.remove();
        addErrorRow(labels.networkError || "Network error.", origin, { retryable: true });
      } finally {
        setBusy(false);
        n.input.focus();
      }
    }

    function autoGrow() {
      n.input.style.height = "auto";
      n.input.style.height = Math.min(n.input.scrollHeight, 120) + "px";
    }

    n.send.addEventListener("click", function (e) { e.preventDefault(); send(n.input.value); });
    n.input.addEventListener("keydown", function (e) {
      if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(n.input.value); }
    });
    n.input.addEventListener("input", autoGrow);

    // Quick-start chips carry their own prompt text.
    n.log.addEventListener("click", function (e) {
      var chip = e.target.closest ? e.target.closest(".mh-chip") : null;
      if (chip) send(chip.getAttribute("data-q"));
    });

    if (n.clear) {
      n.clear.addEventListener("click", async function () {
        if (busy) return;
        setBusy(true);
        try {
          await fetch(cfg.urls.clear, { method: "POST", headers: { "X-CSRFToken": cfg.csrf } });
        } catch (e) { /* clearing the view is still useful offline */ }
        if (cfg.reloadOnClear) { window.location.reload(); return; }
        n.log.querySelectorAll(".mh-row").forEach(function (r) { r.remove(); });
        setBusy(false);
      });
    }

    // ---- Photo input (supplier bills, handwritten khata pages) -----------
    function addThumbnail(row, dataUrl) {
      var bubble = row.querySelector(".mh-bubble");
      if (!bubble || !dataUrl) return;
      var img = document.createElement("img");
      img.className = "mh-photo";
      img.src = dataUrl;
      img.alt = labels.photoSent || "photo";
      bubble.insertBefore(img, bubble.firstChild);
    }

    function clearAttachment() {
      attached = null;
      if (n.preview) { n.preview.innerHTML = ""; n.preview.classList.remove("has"); }
      if (n.file) n.file.value = "";
    }

    function showAttachment(file, dataUrl) {
      attached = { file: file, dataUrl: dataUrl };
      if (!n.preview) return;
      n.preview.innerHTML = "";
      n.preview.classList.add("has");

      var img = document.createElement("img");
      img.src = dataUrl;
      img.alt = file.name || "";

      var drop = document.createElement("button");
      drop.type = "button";
      drop.className = "mh-attach-x";
      drop.setAttribute("aria-label", labels.removePhoto || "Remove");
      drop.innerHTML = '<i class="bi bi-x-lg"></i>';
      drop.addEventListener("click", clearAttachment);

      var wrap = document.createElement("span");
      wrap.className = "mh-attach-chip";
      wrap.appendChild(img);
      wrap.appendChild(drop);
      n.preview.appendChild(wrap);
      scrollDown();
    }

    if (n.file && n.attach) {
      n.attach.addEventListener("click", function () {
        if (busy) return;
        n.file.click();
      });

      n.file.addEventListener("change", function () {
        var file = n.file.files && n.file.files[0];
        if (!file) return;

        // Reject oversized files here too, so a weak connection is not spent
        // uploading something the server will refuse anyway.
        if (cfg.maxImageBytes && file.size > cfg.maxImageBytes) {
          clearAttachment();
          addMessage(labels.photoTooBig || "Photo too large.", "bot");
          return;
        }

        var reader = new FileReader();
        reader.onload = function () { showAttachment(file, reader.result); };
        reader.onerror = function () {
          clearAttachment();
          addMessage(labels.photoUnreadable || "Could not read that photo.", "bot");
        };
        reader.readAsDataURL(file);
      });
    }

    // ---- Voice input (absent where the browser lacks support) ------------
    (function initVoice() {
      var langs = cfg.speechLangs || [];
      var Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
      if (!n.mic || !Recognition || !langs.length) return;

      var STORE_KEY = "mh.assistant.speechLang";
      var saved = null;
      try { saved = localStorage.getItem(STORE_KEY); } catch (e) { saved = null; }
      if (n.lang && saved && langs.indexOf(saved) !== -1) n.lang.value = saved;
      if (n.lang) {
        n.lang.addEventListener("change", function () {
          try { localStorage.setItem(STORE_KEY, n.lang.value); } catch (e) { /* private mode */ }
        });
      }

      n.mic.classList.remove("d-none");
      var recog = null, listening = false, baseText = "";

      n.mic.addEventListener("click", function () {
        if (busy) return;
        if (listening && recog) { try { recog.stop(); } catch (e) { /* already stopped */ } return; }

        recog = new Recognition();
        recog.lang = (n.lang && n.lang.value) || saved || langs[0];
        recog.interimResults = true;
        recog.continuous = false;
        baseText = n.input.value ? n.input.value.replace(/\s+$/, "") + " " : "";

        recog.onstart = function () { listening = true; n.mic.classList.add("rec"); };
        recog.onend = function () { listening = false; n.mic.classList.remove("rec"); n.input.focus(); };
        recog.onerror = function () { listening = false; n.mic.classList.remove("rec"); };
        recog.onresult = function (event) {
          var text = "";
          for (var i = event.resultIndex; i < event.results.length; i++) {
            text += event.results[i][0].transcript;
          }
          var max = n.input.maxLength > 0 ? n.input.maxLength : undefined;
          n.input.value = (baseText + text).slice(0, max);
          autoGrow();
        };

        try { recog.start(); } catch (e) { listening = false; n.mic.classList.remove("rec"); }
      });
    })();

    // Replayed turns get copy / ask-again too, so an answer from before the
    // page reload behaves like one from this minute. Cards and suggestions
    // are not stored with a turn, so those are simply absent there.
    (function replayHistory() {
      var lastAsked = "";
      (cfg.history || []).forEach(function (m) {
        var who = m.role === "user" ? "user" : "bot";
        var row = addMessage(m.text, who, m.time);
        if (who === "user") { lastAsked = m.text || ""; return; }
        addMsgActions(
          row.querySelector(".mh-row-body") || row,
          { message: lastAsked, hasPhoto: false },
          m.text || ""
        );
      });
      scrollDown(true);
    })();

    return {
      send: send,
      addMessage: addMessage,
      focus: function () { n.input.focus(); },
      clearAttachment: clearAttachment,
    };
  }

  window.MeraHisaabAssistant = { init: init };
})(window, document);
