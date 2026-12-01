/* vgc-mcp MCP Apps bridge (spec 2026-01-26). Vanilla JS, no network.
 * JSON-RPC 2.0 over window.parent.postMessage. Data from the host is only ever
 * rendered with textContent / DOM APIs, never as markup. */
(function () {
  "use strict";
  var PROTOCOL = "2026-01-26";
  var host = window.parent && window.parent !== window ? window.parent : null;
  var nextId = 1;
  var pending = {};
  var handlers = {};
  var lastSize = { width: 0, height: 0 };

  function post(msg) {
    if (!host) return;
    try { host.postMessage(msg, "*"); } catch (e) { /* host gone */ }
  }

  function request(method, params) {
    return new Promise(function (resolve, reject) {
      if (!host) { reject(new Error("no host")); return; }
      var id = nextId++;
      pending[id] = { resolve: resolve, reject: reject };
      post({ jsonrpc: "2.0", id: id, method: method, params: params || {} });
      setTimeout(function () {
        if (pending[id]) { delete pending[id]; reject(new Error("timeout: " + method)); }
      }, 30000);
    });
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
      if (m.error) p.reject(m.error); else p.resolve(m.result);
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
        applyTheme(res && res.hostContext);
        notify("ui/notifications/initialized", {});
        watchSize(); // size-changed only after initialized
      }, function () { /* standalone or old host: keep the waiting state */ });
    },
    /* Each call replaces what the model sees about the user's current focus. */
    updateModelContext: function (text, structured) {
      if (!host) return;
      request("ui/update-model-context", {
        content: [{ type: "text", text: text }],
        structuredContent: structured || {}
      }).catch(function () { /* host may not support it */ });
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
    clear: function (node) { while (node.firstChild) node.removeChild(node.firstChild); }
  };
})();
