/* vgc-mcp MCP Apps bridge (spec 2026-01-26). Vanilla JS; the only fetch is sprite <img> loads.
 * JSON-RPC 2.0 over window.parent.postMessage. Data from the host is only ever
 * rendered with textContent / DOM APIs, never as markup. */
(function () {
  "use strict";
  var PROTOCOL = "2026-01-26";
  var host = window.parent && window.parent !== window ? window.parent : null;
  var nextId = 1;
  var pending = {};
  var handlers = {};
  var hostCaps = null; /* hostCapabilities from ui/initialize; null = unknown */
  var TOOL_TIMEOUT_MS = 30000; /* 8 calcs plus a Render free-plan cold start */
  var CONTEXT_TIMEOUT_MS = 10000; /* ui/update-model-context answer, else "not synced" */
  var lastSize = { width: 0, height: 0 };
  var syncState = null; /* last trackSync outcome {ok, time}, re-rendered on a language switch */
  var SPRITE_PREFIX = "https://play.pokemonshowdown.com/sprites/";
  var I18N = /*VGC_I18N*/null; /* card labels in 9 languages, inlined from ui/i18n_strings.json */

  /* No host theme yet: follow the OS so dark mode never starts light-on-dark. */
  try {
    if (window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches) {
      document.documentElement.setAttribute("data-theme", "dark");
    }
  } catch (e) { /* old browser */ }

  function post(msg) {
    if (!host) return;
    try { host.postMessage(msg, "*"); } catch (e) { /* host gone */ }
  }

  /* JSON-RPC request; the response is matched by id in the message listener. */
  function request(method, params, timeoutMs) {
    return new Promise(function (resolve, reject) {
      if (!host) { reject(new Error("no host")); return; }
      var id = nextId++;
      pending[id] = { resolve: resolve, reject: reject };
      post({ jsonrpc: "2.0", id: id, method: method, params: params || {} });
      setTimeout(function () {
        if (!pending[id]) return;
        delete pending[id];
        var t = new Error("timeout: " + method);
        t.code = "timeout";
        reject(t);
      }, timeoutMs || 30000);
    });
  }

  /* Message of a failed tool result: structured message first, else its text. */
  function toolErrorMessage(result) {
    var sc = result && result.structuredContent;
    if (sc && typeof sc.message === "string") return sc.message;
    var c = (result && result.content) || [];
    for (var i = 0; i < c.length; i++) {
      if (c[i] && c[i].type === "text" && c[i].text) return String(c[i].text).split("\n")[0];
    }
    return "The tool returned an error";
  }

  function reducedMotion() {
    try { return !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches); }
    catch (e) { return false; }
  }

  /* Sync pill text from the stored outcome, in the current language. */
  function paintSync() {
    var badge = document.getElementById("sync-badge");
    if (!badge || !syncState) return;
    badge.textContent = syncState.ok ? window.VGCApp.t("synced", { time: syncState.time }) : window.VGCApp.t("not_synced");
    badge.className = "sync-badge " + (syncState.ok ? "synced" : "unsynced");
  }

  function notify(method, params) {
    post({ jsonrpc: "2.0", method: method, params: params || {} });
  }

  function applyTheme(ctx) {
    if (!ctx) return;
    var root = document.documentElement;
    if (ctx.theme === "dark" || ctx.theme === "light") root.setAttribute("data-theme", ctx.theme);
    var vars = ctx.styles && ctx.styles.variables;
    if (vars && typeof vars === "object") {
      Object.keys(vars).forEach(function (k) {
        if (k.indexOf("--") === 0 && typeof vars[k] === "string") root.style.setProperty(k, vars[k]);
      });
    }
  }

  /* structuredContent first; else the first text block that parses as JSON. */
  function extract(result) {
    if (!result) return null;
    if (result.structuredContent && typeof result.structuredContent === "object") return result.structuredContent;
    var content = result.content || [];
    for (var i = 0; i < content.length; i++) {
      if (content[i] && content[i].type === "text") {
        try { return JSON.parse(content[i].text); } catch (e) { /* markdown fallback */ }
      }
    }
    return null;
  }

  function dispatch(method, params) {
    if (method === "ui/notifications/host-context-changed") { applyTheme(params); return; }
    if (method === "ui/notifications/tool-input" && handlers.onInput) handlers.onInput(params && params.arguments);
    if (method === "ui/notifications/tool-result" && handlers.onResult) {
      var data = extract(params);
      if (params && params.isError) handlers.onError && handlers.onError(params);
      else if (data) handlers.onResult(data, params._meta || {});
    }
    if (method === "ui/notifications/tool-cancelled" && handlers.onCancelled) handlers.onCancelled(params);
  }

  window.addEventListener("message", function (ev) {
    if (!host || ev.source !== host) return;
    var m = ev.data;
    if (!m || typeof m !== "object" || m.jsonrpc !== "2.0") return;
    if (m.method === undefined && m.id !== undefined) {
      var p = pending[m.id];
      if (!p) return;
      delete pending[m.id];
      if (m.error) p.reject(new Error((m.error && m.error.message) || "host error")); else p.resolve(m.result);
      return;
    }
    if (typeof m.method !== "string") return;
    if (m.id !== undefined) {
      if (m.method === "ping" || m.method === "ui/resource-teardown") {
        post({ jsonrpc: "2.0", id: m.id, result: {} });
      } else {
        post({ jsonrpc: "2.0", id: m.id, error: { code: -32601, message: "Method not found" } });
      }
      return;
    }
    try { dispatch(m.method, m.params); } catch (e) { /* never throw into the host */ }
  });

  function watchSize() {
    if (!host || typeof ResizeObserver === "undefined") return;
    var timer = null;
    new ResizeObserver(function () {
      clearTimeout(timer);
      timer = setTimeout(function () {
        var r = document.documentElement.getBoundingClientRect();
        var size = { width: Math.ceil(r.width), height: Math.ceil(r.height) };
        if (size.width === lastSize.width && size.height === lastSize.height) return;
        lastSize = size;
        notify("ui/notifications/size-changed", size);
      }, 60);
    }).observe(document.documentElement);
  }

  window.VGCApp = {
    start: function (h) {
      handlers = h || {};
      if (!host) return; // standalone: nothing to report sizes to
      request("ui/initialize", {
        protocolVersion: PROTOCOL,
        appInfo: { name: "vgc-mcp", version: "__VGC_VERSION__" },
        appCapabilities: { availableDisplayModes: ["inline"] }
      }).then(function (res) {
        hostCaps = (res && res.hostCapabilities) || null;
        applyTheme(res && res.hostContext);
        notify("ui/notifications/initialized", {});
        watchSize(); // size-changed only after initialized
      }, function () { /* standalone or old host: keep the waiting state */ });
    },
    /* Each call replaces what the model sees about the user's current focus. */
    updateModelContext: function (text, structured) {
      if (!host) return Promise.resolve(false);
      return request("ui/update-model-context", {
        content: [{ type: "text", text: text }],
        structuredContent: structured || {}
      }, CONTEXT_TIMEOUT_MS).then(function () { return true; }, function () { return false; /* host may not support it */ });
    },
    /* Polite screen-reader announcement through the card's single #live region. */
    announce: function (msg) {
      var live = document.getElementById("live");
      if (!live || !msg) return;
      live.textContent = "";
      setTimeout(function () { live.textContent = String(msg); }, 30);
    },
    /* Awaits an updateModelContext promise: the "Synced to Claude HH:MM" pill only
     * after the host answered without error; nothing misleading otherwise. */
    trackSync: function (promise) {
      var A = window.VGCApp, badge = document.getElementById("sync-badge");
      return Promise.resolve(promise).then(function (ok) {
        if (!badge) return ok;
        if (ok) {
          var d = new Date(), hh = ("0" + d.getHours()).slice(-2), mm = ("0" + d.getMinutes()).slice(-2);
          syncState = { ok: true, time: hh + ":" + mm };
          paintSync();
          if (!reducedMotion()) {
            badge.classList.remove("pulse");
            void badge.offsetWidth; /* restart the pulse */
            badge.classList.add("pulse");
          }
          A.announce(badge.textContent);
        } else if (host) {
          syncState = { ok: false };
          paintSync();
        }
        return ok;
      });
    },
    /* Clipboard: navigator.clipboard, then a selectable <textarea> + execCommand("copy"),
     * then leave the textarea selected with a "Press Ctrl/Cmd+C" hint. */
    copyText: function (text, fallbackBox) {
      var A = window.VGCApp;
      function done() { A.announce(A.t("copied")); return "copied"; }
      function manual() {
        if (!fallbackBox) return Promise.resolve("failed");
        A.clear(fallbackBox);
        var ta = A.el("textarea", "copy-box");
        ta.value = text;
        ta.readOnly = true;
        ta.setAttribute("aria-label", A.t("copy_manual"));
        ta.rows = Math.min(14, String(text).split("\n").length + 1);
        fallbackBox.appendChild(ta);
        fallbackBox.classList.remove("hidden");
        ta.focus();
        ta.select();
        var ok = false;
        try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
        if (ok) { fallbackBox.classList.add("hidden"); return Promise.resolve(done()); }
        fallbackBox.appendChild(A.el("p", "small", A.t("copy_manual")));
        A.announce(A.t("copy_manual"));
        return Promise.resolve("manual");
      }
      try {
        if (navigator.clipboard && navigator.clipboard.writeText) {
          return navigator.clipboard.writeText(String(text)).then(done, manual);
        }
      } catch (e) { /* blocked in this frame */ }
      return manual();
    },
    /* ui/message: ask the host to post a user message (it may ask the user first or refuse). */
    sendMessage: function (text) {
      if (!host) return Promise.reject(new Error("no host"));
      return request("ui/message", { role: "user", content: { type: "text", text: text } });
    },
    /* False when there is no host, or it declared capabilities without serverTools. */
    canCallTools: function () { return !!host && (!hostCaps || !!hostCaps.serverTools); },
    /* tools/call through the host (spec 2026-01-26; the tool needs "app" visibility).
     * Resolves with the result's data; rejects on a JSON-RPC error, result.isError,
     * timeout, or a host without serverTools (err.code = "unsupported"). */
    callTool: function (name, args) {
      if (!window.VGCApp.canCallTools()) {
        var e = new Error("This host cannot run tools from the card");
        e.code = "unsupported";
        return Promise.reject(e);
      }
      return request("tools/call", { name: name, arguments: args || {} }, TOOL_TIMEOUT_MS).then(function (result) {
        if (!result || result.isError) throw new Error(toolErrorMessage(result));
        var data = extract(result);
        if (!data) throw new Error("The tool returned no card data");
        return data;
      });
    },
    /* ---- languages: label table inlined at load (ui/i18n_strings.json) ---- */
    langs: ["en", "ja", "es", "ko", "fr", "de", "it", "zh-Hans", "zh-Hant"],
    lang: "en",
    /* Label in the current language (English fallback), "{name}" placeholders filled. */
    t: function (key, vars) {
      var table = I18N || {}, s = (table[window.VGCApp.lang] || {})[key];
      if (typeof s !== "string") s = (table.en || {})[key];
      if (typeof s !== "string") s = key;
      if (vars) Object.keys(vars).forEach(function (k) { s = s.split("{" + k + "}").join(String(vars[k])); });
      return s;
    },
    setLang: function (code) {
      if (window.VGCApp.langs.indexOf(code) >= 0) window.VGCApp.lang = code;
      document.documentElement.setAttribute("lang", window.VGCApp.lang);
      /* Static labels carry data-i18n (text) / data-i18n-aria (aria-label). */
      var nodes = document.querySelectorAll("[data-i18n]");
      for (var i = 0; i < nodes.length; i++) nodes[i].textContent = window.VGCApp.t(nodes[i].getAttribute("data-i18n"));
      nodes = document.querySelectorAll("[data-i18n-aria]");
      for (var j = 0; j < nodes.length; j++) nodes[j].setAttribute("aria-label", window.VGCApp.t(nodes[j].getAttribute("data-i18n-aria")));
      paintSync();
    },
    /* <select> of the 9 card languages, each named in its own language. */
    langSelect: function (id, onChange) {
      var s = document.createElement("select");
      s.id = id;
      s.className = "lang-select";
      window.VGCApp.langs.forEach(function (code) {
        var o = document.createElement("option");
        o.value = code;
        o.textContent = ((I18N || {})[code] || {}).lang_name || code;
        s.appendChild(o);
      });
      s.value = window.VGCApp.lang;
      s.addEventListener("change", function () { onChange(s.value); });
      return s;
    },
    /* Accessible searchable dropdown (ARIA 1.2 combobox): a bordered field with a
     * chevron button; clicking or focusing it opens the full grouped list at once,
     * typing filters, aria-activedescendant follows the arrow keys. Only listed
     * options can be chosen; typed text never becomes the value (blur / Escape
     * restore the selected option's label). o = {id, label, groups:
     * [{label, options: [{value, label}]}], value, onChange}. */
    combobox: function (o) {
      var A = window.VGCApp, MAX = 300;
      var wrap = A.el("div", "cb");
      var row = A.el("div", "cb-row");
      var input = A.el("input", "cb-input");
      var btn = A.el("button", "cb-btn");
      var list = A.el("ul", "cb-list hidden");
      var lbId = o.id + "-lb", flat = [], active = -1, selected = null, open = false, total = 0;
      input.id = o.id;
      input.type = "text";
      input.setAttribute("role", "combobox");
      input.setAttribute("aria-autocomplete", "list");
      input.setAttribute("aria-expanded", "false");
      input.setAttribute("aria-controls", lbId);
      input.setAttribute("autocomplete", "off");
      input.setAttribute("spellcheck", "false");
      input.setAttribute("placeholder", A.t("search"));
      if (o.label) input.setAttribute("aria-label", o.label);
      list.id = lbId;
      list.setAttribute("role", "listbox");
      if (o.label) list.setAttribute("aria-label", o.label);
      function fold(s) { return String(s || "").normalize("NFKC").toLowerCase().replace(/[\s\-_'’.·・]/g, ""); }
      (o.groups || []).forEach(function (g) {
        (g.options || []).forEach(function (op) { total += 1; if (!selected && op.value === o.value) selected = op; });
      });
      /* The chevron is a pointer affordance; keyboard users open with ArrowDown / focus. */
      btn.type = "button";
      btn.tabIndex = -1;
      btn.setAttribute("aria-label", A.t("show_options"));
      btn.setAttribute("aria-controls", lbId);
      input.value = selected ? selected.label : "";
      function highlight(i) {
        active = i;
        for (var k = 0; k < flat.length; k++) flat[k].node.setAttribute("aria-selected", k === i ? "true" : "false");
        if (i >= 0 && flat[i]) {
          input.setAttribute("aria-activedescendant", flat[i].node.id);
          if (flat[i].node.scrollIntoView) flat[i].node.scrollIntoView({ block: "nearest" });
        } else input.removeAttribute("aria-activedescendant");
      }
      function build(filter) {
        A.clear(list);
        flat = [];
        var f = fold(filter), n = 0;
        (o.groups || []).forEach(function (g, gi) {
          var hits = (g.options || []).filter(function (op) { return !f || fold(op.label).indexOf(f) >= 0 || fold(op.value).indexOf(f) >= 0; });
          if (!hits.length || n >= MAX) return;
          var grp = A.el("li", "cb-group");
          grp.setAttribute("role", "group");
          var head = A.el("span", "cb-head", g.label);
          head.id = o.id + "-g" + gi;
          head.setAttribute("role", "presentation");
          grp.setAttribute("aria-labelledby", head.id);
          grp.appendChild(head);
          var ul = A.el("ul", "cb-sub");
          ul.setAttribute("role", "none");
          hits.forEach(function (op) {
            if (n >= MAX) return;
            var li = A.el("li", "cb-opt", op.label);
            li.id = o.id + "-o" + n;
            li.setAttribute("role", "option");
            li.setAttribute("aria-selected", "false");
            if (selected && op.value === selected.value) li.className += " cb-current";
            li.addEventListener("mousedown", function (ev) { ev.preventDefault(); });
            li.addEventListener("click", function () { choose(op); });
            ul.appendChild(li);
            flat.push({ node: li, op: op });
            n += 1;
          });
          grp.appendChild(ul);
          list.appendChild(grp);
        });
        if (!flat.length) {
          var none = A.el("li", "cb-empty", A.t(total ? "no_match" : "no_options"));
          none.setAttribute("role", "presentation");
          list.appendChild(none);
        }
      }
      function show(filter) {
        build(filter);
        list.classList.remove("hidden");
        input.setAttribute("aria-expanded", "true");
        open = true;
        highlight(flat.length ? 0 : -1);
      }
      function hide(revert) {
        list.classList.add("hidden");
        input.setAttribute("aria-expanded", "false");
        input.removeAttribute("aria-activedescendant");
        open = false;
        active = -1;
        if (revert) input.value = selected ? selected.label : "";
      }
      function choose(op) {
        selected = op;
        input.value = op.label;
        hide(false);
        if (o.onChange) o.onChange(op.value);
      }
      input.addEventListener("input", function () { show(input.value); });
      input.addEventListener("focus", function () { input.select && input.select(); if (!open) show(""); });
      input.addEventListener("click", function () { if (!open) show(""); });
      btn.addEventListener("mousedown", function (ev) { ev.preventDefault(); /* keep focus where it is */ });
      btn.addEventListener("click", function () {
        if (open) { hide(true); return; }
        if (document.activeElement !== input) input.focus(); /* focus opens the list */
        if (!open) show("");
      });
      input.addEventListener("keydown", function (ev) {
        if (ev.key === "ArrowDown") { ev.preventDefault(); if (!open) show(""); else highlight(Math.min(active + 1, flat.length - 1)); }
        else if (ev.key === "ArrowUp") { ev.preventDefault(); if (open) highlight(Math.max(active - 1, 0)); }
        else if (ev.key === "Enter") { if (open && active >= 0 && flat[active]) { ev.preventDefault(); choose(flat[active].op); } }
        else if (ev.key === "Escape") { if (open) { ev.preventDefault(); hide(true); } }
        else if (ev.key === "Tab") { if (open) hide(true); }
      });
      input.addEventListener("blur", function () { setTimeout(function () { if (document.activeElement !== input) hide(true); }, 0); });
      row.appendChild(input);
      row.appendChild(btn);
      wrap.appendChild(row);
      wrap.appendChild(list);
      wrap.appendChild(A.el("span", "cb-hint", A.t("n_options", { n: total })));
      return {
        node: wrap,
        input: input,
        /* The selected option's value, never the typed text. */
        value: function () { return selected ? selected.value : null; }
      };
    },
    el: function (tag, cls, text) {
      var n = document.createElement(tag);
      if (cls) n.className = cls;
      if (text !== undefined && text !== null) n.textContent = String(text);
      return n;
    },
    typeBadge: function (type) {
      var t = String(type || "").toLowerCase().replace(/[^a-z]/g, "");
      var n = document.createElement("span");
      n.className = "type type-" + t;
      n.textContent = t ? t.charAt(0).toUpperCase() + t.slice(1) : "?";
      return n;
    },
    clear: function (node) { while (node.firstChild) node.removeChild(node.firstChild); },
    /* Original elemental symbols for unavailable sprite images. */
    monogram: function (name, types, cls) {
      var paths = {
        fire: "M12 2 C14 8 20 10 19 16 C18 23 6 23 5 16 C4 12 8 9 9 6 C9 12 13 12 12 2 Z",
        water: "M12 2 C9 8 5 12 5 16 A7 7 0 0 0 19 16 C19 12 15 8 12 2 Z",
        grass: "M3 20 C3 7 12 4 21 3 C20 15 14 22 3 20 Z M4 19 L17 8",
        electric: "M13 2 L4 14 H11 L9 22 L21 9 H13 Z",
        ice: "M12 2 V22 M3 7 L21 17 M3 17 L21 7 M9 4 L12 7 L15 4 M9 20 L12 17 L15 20",
        fighting: "M5 12 V8 Q6 5 9 8 V5 Q11 3 13 5 V6 Q16 3 17 7 L19 8 V16 L15 21 H8 L4 16 Z M9 9 V13 M13 7 V12 M17 8 V12",
        poison: "M12 3 C7 3 4 8 4 13 Q4 17 8 18 V21 H16 V18 Q20 17 20 13 C20 8 17 3 12 3 Z M8 12 L10 14 M16 12 L14 14 M11 18 H13",
        ground: "M2 19 L8 8 L12 14 L16 5 L22 19 Z M6 19 L10 15",
        flying: "M3 15 Q12 14 21 3 Q20 15 9 20 L3 20 M7 15 L14 13 M11 11 L17 9",
        psychic: "M2 12 Q12 1 22 12 Q12 23 2 12 Z M15 12 A3 3 0 1 1 9 12 A3 3 0 1 1 15 12",
        bug: "M9 7 L6 3 M15 7 L18 3 M8 10 Q12 5 16 10 L17 17 Q12 24 7 17 Z M12 9 V20 M4 10 L8 12 M20 10 L16 12 M4 17 L8 16 M20 17 L16 16",
        rock: "M3 14 L8 5 L17 4 L22 13 L17 20 L7 20 Z M8 5 L12 13 L22 13 M12 13 L7 20",
        ghost: "M4 21 V11 A8 8 0 0 1 20 11 V21 L16 18 L12 21 L8 18 Z M8 11 V14 M16 11 V14",
        dragon: "M3 19 L7 9 L13 3 L14 8 L21 11 L17 15 L12 14 L9 21 Z M15 10 H16",
        dark: "M18 3 A9 9 0 1 0 21 17 A8 8 0 0 1 18 3 Z",
        steel: "M12 2 L21 7 V17 L12 22 L3 17 V7 Z M12 8 L16 10 V14 L12 16 L8 14 V10 Z",
        fairy: "M12 2 L15 9 L22 12 L15 15 L12 22 L9 15 L2 12 L9 9 Z",
        normal: "M12 3 A9 9 0 1 1 12 21 A9 9 0 1 1 12 3 Z M8 12 H16"
      };
      var t = String((types && types[0]) || "").toLowerCase();
      var n = document.createElement("span");
      n.className = (cls || "sprite") + " mono" + (Object.prototype.hasOwnProperty.call(paths, t) ? " type-" + t : "");
      n.setAttribute("role", "img");
      n.setAttribute("aria-label", String(name || "Pokemon") + " icon");
      var ns = "http://www.w3.org/2000/svg";
      var svg = document.createElementNS(ns, "svg");
      svg.setAttribute("viewBox", "0 0 24 24");
      svg.setAttribute("aria-hidden", "true");
      var path = document.createElementNS(ns, "path");
      path.setAttribute("d", Object.prototype.hasOwnProperty.call(paths, t) ? paths[t] : "M12 2 L15 9 L22 12 L15 15 L12 22 L9 15 L2 12 L9 9 Z");
      path.setAttribute("fill", "none");
      path.setAttribute("stroke", "currentColor");
      path.setAttribute("stroke-width", "1.8");
      path.setAttribute("stroke-linecap", "round");
      path.setAttribute("stroke-linejoin", "round");
      svg.appendChild(path);
      n.appendChild(svg);
      return n;
    },
    /* <img> walking a chain of Showdown sprite URLs (ani GIF, gen5 PNG, dex PNG):
     * each load error tries the next; the end of the chain is the monogram.
     * Non-Showdown URLs are dropped. Reduced motion puts the static PNGs first. */
    sprite: function (name, urls, types, small) {
      var cls = "sprite" + (small ? " sm" : "");
      var chain = (Array.isArray(urls) ? urls : [urls]).filter(function (u) {
        return typeof u === "string" && u.indexOf(SPRITE_PREFIX) === 0;
      });
      if (reducedMotion()) {
        chain = chain.filter(function (u) { return !/\.gif$/.test(u); }).concat(chain.filter(function (u) { return /\.gif$/.test(u); }));
      }
      if (!chain.length) return window.VGCApp.monogram(name, types, cls);
      var img = document.createElement("img"), i = 0;
      img.className = cls;
      img.alt = String(name || "Pokemon");
      img.loading = "lazy";
      img.decoding = "async";
      img.setAttribute("referrerpolicy", "no-referrer");
      img.addEventListener("error", function () {
        i += 1;
        if (i < chain.length) { img.src = chain[i]; return; }
        if (img.parentNode) img.parentNode.replaceChild(window.VGCApp.monogram(name, types, cls), img);
      });
      img.src = chain[0];
      return img;
    }
  };
})();
