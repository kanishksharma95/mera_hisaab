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

  function prettyValue(value) {
    if (value === null || value === undefined || value === "") return "—";
    if (Array.isArray(value)) {
      return value.map(function (v) {
        return (v && typeof v === "object")
          ? Object.keys(v).map(function (k) { return k.replace(/_/g, " ") + ": " + v[k]; }).join(", ")
          : String(v);
      }).join(" · ");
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

    n.log.addEventListener("scroll", function () { stick = atBottom(); syncJump(); });

    function scrollDown(force) {
      if (force || stick) { stick = true; n.log.scrollTop = n.log.scrollHeight; }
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
        return '<div class="row-i"><span class="k">' + escapeHtml(label) +
          '</span><span class="v">' + escapeHtml(prettyValue(details[k])) + "</span></div>";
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

      host.appendChild(card);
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
    async function streamTurn(payload, typing, photo) {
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
        addMessage(result.message || labels.genericError || "Error", "bot");
        return;
      }

      // The final payload is authoritative: it carries the full reply text.
      if (!row) { typing.remove(); row = addMessage(result.reply || "", "bot"); }
      else {
        var bubble = row.querySelector(".mh-bubble");
        if (bubble && result.reply) bubble.innerHTML = formatReply(result.reply);
      }
      row.removeAttribute("aria-busy");
      if (result.pending) addPendingCard(row, result.pending);
    }

    async function jsonTurn(payload, typing, photo) {
      var sent = requestBody(payload, photo);
      var res = await fetch(cfg.urls.chat, {
        method: "POST",
        headers: sent.headers,
        body: sent.body,
      });
      var data = await res.json().catch(function () { return {}; });
      typing.remove();
      var ok = res.ok && data.reply;
      var row = addMessage(ok ? data.reply : (data.error || labels.genericError || "Error"), "bot");
      if (ok && data.pending) addPendingCard(row, data.pending);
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

      try {
        if (cfg.urls.stream) {
          try {
            await streamTurn(payload, typing, photo);
          } catch (streamError) {
            // Proxies and older browsers can break SSE; the JSON endpoint
            // produces the same answer, just without the live updates.
            if (!document.body.contains(typing)) throw streamError;
            await jsonTurn(payload, typing, photo);
          }
        } else {
          await jsonTurn(payload, typing, photo);
        }
      } catch (e) {
        if (document.body.contains(typing)) typing.remove();
        addMessage(labels.networkError || "Network error.", "bot");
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

    (cfg.history || []).forEach(function (m) {
      addMessage(m.text, m.role === "user" ? "user" : "bot", m.time);
    });

    return {
      send: send,
      addMessage: addMessage,
      focus: function () { n.input.focus(); },
      clearAttachment: clearAttachment,
    };
  }

  window.MeraHisaabAssistant = { init: init };
})(window, document);
