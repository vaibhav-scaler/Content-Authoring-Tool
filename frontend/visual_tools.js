// "Open in new tab" for the diagrams, animations and step-by-step code walkthroughs of a script, on the script page, the shared page and a downloaded web page.
// It adds a small button to each one (and makes a diagram open when it is clicked) and opens it large in its own tab, so it can be shown on a second screen.
// The new tab is built here from trusted markup only. A model-written animation is always put in a sandboxed frame in that tab, exactly as on the page,
// so it never runs with the page's own access.
(function () {
  var STYLE_ID = "visual-tools-style";
  var CSS = ".vt-host{position:relative}.vt-open{position:absolute;top:8px;right:8px;z-index:5;display:inline-flex;align-items:center;gap:5px;padding:4px 10px;border-radius:6px;" +
    "border:1px solid rgba(148,163,184,.55);background:rgba(15,23,42,.78);color:#f8fafc;font:600 12px system-ui,sans-serif;cursor:pointer;opacity:.85}" +
    ".vt-open:hover,.vt-open:focus{opacity:1;outline:2px solid #38bdf8}.ct-head .vt-open{position:static;margin-left:4px;background:transparent;color:inherit}" +
    ".mermaid svg{cursor:zoom-in}@media print{.vt-open{display:none!important}}";

  function esc(s) { return String(s).replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;").replace(/>/g, "&gt;"); }
  function pageColors() {
    var cs = getComputedStyle(document.body);
    return { bg: cs.backgroundColor && cs.backgroundColor !== "rgba(0, 0, 0, 0)" ? cs.backgroundColor : "#ffffff", fg: cs.color || "#0f172a" };
  }
  function shell(title, inner, extra) {
    var c = pageColors();
    return "<!DOCTYPE html><html><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><title>" + esc(title) + "</title>" +
      "<style>html,body{margin:0;min-height:100%;background:" + c.bg + ";color:" + c.fg + ";font-family:system-ui,sans-serif}" + (extra || "") + "</style></head><body>" + inner + "</body></html>";
  }
  function open(html) {
    var w = window.open("about:blank", "_blank");
    if (!w) { alert("The browser blocked the new tab. Allow pop-ups for this site and try again."); return null; }
    w.document.open(); w.document.write(html); w.document.close();
    try { w.opener = null; } catch (e) {}
    return w;
  }
  function caption(host) { var c = host.querySelector(".visual-caption"); return c ? c.textContent.trim() : ""; }

  function openDiagram(host) {
    var svg = host.querySelector(".mermaid svg");
    if (!svg) { alert("The diagram is still being drawn. Try again in a moment."); return; }
    var clone = svg.cloneNode(true);
    clone.querySelectorAll("script").forEach(function (n) { n.remove(); });
    clone.querySelectorAll("*").forEach(function (n) { Array.prototype.slice.call(n.attributes).forEach(function (a) { if (/^on/i.test(a.name)) n.removeAttribute(a.name); }); });
    clone.removeAttribute("width"); clone.removeAttribute("height"); clone.style.maxWidth = "none"; clone.style.width = "100%"; clone.style.height = "auto";
    var cap = caption(host);
    open(shell(cap || "Diagram", "<div style=\"padding:2vh 2vw\">" + clone.outerHTML + (cap ? "<p style=\"text-align:center;opacity:.7;margin:12px 0 0\">" + esc(cap) + "</p>" : "") + "</div>"));
  }
  function openAnimation(host) {
    var frame = host.querySelector("iframe.animation-frame");
    if (!frame) return;
    var doc = frame.getAttribute("srcdoc") || "";
    if (!doc) { alert("This animation has nothing to show."); return; }
    var centre = "<style>html{display:flex!important;min-height:100vh!important;box-sizing:border-box!important;padding:clamp(20px,5vmin,56px)!important;align-items:center;justify-content:center}body{flex:1 1 auto;margin:0;background:transparent!important}</style>";      // in the middle of the tab, not at its top
    var at = doc.toLowerCase().indexOf("</head>");
    doc = at >= 0 ? doc.slice(0, at) + centre + doc.slice(at) : centre + doc;
    open(shell(caption(host) || "Animation",
      "<iframe sandbox=\"allow-scripts\" referrerpolicy=\"no-referrer\" title=\"" + esc(caption(host) || "Animation") + "\" style=\"position:fixed;inset:0;width:100%;height:100%;border:0\" srcdoc=\"" + esc(doc) + "\"></iframe>"));
  }
  function traceScript() {
    var inline = Array.prototype.slice.call(document.scripts).filter(function (s) { return !s.src && /window\.initCodeTrace\s*=/.test(s.textContent); })[0];
    if (inline) return Promise.resolve(inline.textContent);
    var ext = Array.prototype.slice.call(document.scripts).filter(function (s) { return /code_trace\.js/.test(s.src || ""); })[0];
    return ext ? fetch(ext.src).then(function (r) { return r.text(); }) : Promise.reject(new Error("The walkthrough script is not on this page."));
  }
  function openTrace(root) {
    var data = root.getAttribute("data-trace");
    if (!data) return;
    var w = window.open("about:blank", "_blank");                                   // opened now, written once the walkthrough script is read, so a pop-up blocker does not stop it
    if (!w) { alert("The browser blocked the new tab. Allow pop-ups for this site and try again."); return; }
    traceScript().then(function (js) {
      var html = shell("Code walkthrough", "<div style=\"max-width:1100px;margin:0 auto;padding:16px\"><div class=\"code-trace\" data-trace=\"" + esc(data) + "\"></div></div>" +
        "<script>" + js.replace(/<\/script/gi, "<\\/script") + "<\/script><script>initCodeTrace(document)<\/script>");
      w.document.open(); w.document.write(html); w.document.close();
      try { w.opener = null; } catch (e) {}
    }).catch(function (e) { w.close(); alert("Could not open the walkthrough: " + (e.message || e)); });
  }

  function addButton(host, label, onClick, target) {
    var b = document.createElement("button");
    b.type = "button"; b.className = "vt-open"; b.textContent = label || "Open in new tab ↗";
    b.setAttribute("aria-label", "Open this in a new tab");
    b.addEventListener("click", function (ev) { ev.stopPropagation(); onClick(); });
    (target || host).appendChild(b);
  }

  window.initVisualTools = function (scope) {
    if (!document.getElementById(STYLE_ID)) { var st = document.createElement("style"); st.id = STYLE_ID; st.textContent = CSS; document.head.appendChild(st); }
    var root = scope || document;
    root.querySelectorAll(".visual-wrap:not([data-vt]), .visual-container:not([data-vt])").forEach(function (host) {
      var kind = host.querySelector("iframe.animation-frame") ? "animation" : host.querySelector(".mermaid") ? "diagram" : null;
      if (!kind) return;                                                         // an image or an empty box: nothing to open
      host.setAttribute("data-vt", kind); host.classList.add("vt-host");
      var go = function () { return kind === "animation" ? openAnimation(host) : openDiagram(host); };
      addButton(host, kind === "animation" ? "Open animation in new tab ↗" : "Open diagram in new tab ↗", go);
      if (kind === "diagram") host.addEventListener("click", function (ev) { if (ev.target.closest && ev.target.closest("svg")) go(); });
    });
    root.querySelectorAll(".code-trace[data-ready]:not([data-vt])").forEach(function (t) {
      var head = t.querySelector(".ct-head");
      if (!head) return;
      t.setAttribute("data-vt", "trace");
      addButton(t, "Open in new tab ↗", function () { openTrace(t); }, head);
    });
  };
})();
