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
  var lastSize = { width: 0, height: 0 };
  var SPRITE_PREFIX = "https://play.pokemonshowdown.com/sprites/";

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
      else if (data) handlers.onResult(data);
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
      }).then(function () { return true; }, function () { return false; /* host may not support it */ });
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
    /* Type-coloured initials badge; used when there is no sprite or it fails. */
    monogram: function (name, types, cls) {
      var words = String(name || "?").split(/[\s-]+/).filter(Boolean);
      var text = words.length > 1 ? words[0].charAt(0) + words[1].charAt(0) : (words[0] || "?").slice(0, 2);
      var t = String((types && types[0]) || "").toLowerCase().replace(/[^a-z]/g, "");
      var n = document.createElement("span");
      n.className = (cls || "sprite") + " mono" + (t ? " type-" + t : "");
      n.setAttribute("role", "img");
      n.setAttribute("aria-label", String(name || "Pokemon"));
      n.textContent = text.charAt(0).toUpperCase() + text.slice(1);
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
