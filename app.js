(function () {
  "use strict";

  var STALE_DAYS = 14;
  var WORKFLOWS = [
    { status: "Active", name: "CVO DS Open_Active", short: "Active" },
    { status: "Pending Customer", name: "CVO DS Open_PC", short: "PC" },
    { status: "Solution Proposed", name: "CVO Data Services_SP", short: "SP" },
  ];
  var KNOWN_GEOS = ["Americas", "EMEA", "APAC"];
  var SERIES_VARS = ["--c1", "--c2", "--c3"];
  var SERIES_TEXT = ["--on-c1", "--on-c2", "--on-c3"];

  var state = { view: "All", data: null, refresh: null, share: null, key: "" };
  var POLL_MS = 60 * 1000;

  // ---------- helpers ----------
  function el(tag, attrs) {
    var node = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (k) {
        var v = attrs[k];
        if (v === null || v === undefined || v === false) return;
        if (k === "class") node.className = v;
        else if (k === "onclick") node.addEventListener("click", v);
        else node.setAttribute(k, v === true ? "" : v);
      });
    }
    for (var i = 2; i < arguments.length; i++) append(node, arguments[i]);
    return node;
  }
  function append(node, child) {
    if (child === null || child === undefined || child === false) return;
    if (Array.isArray(child)) return child.forEach(function (c) { append(node, c); });
    node.appendChild(typeof child === "string" || typeof child === "number" ? document.createTextNode(String(child)) : child);
  }
  function svg(tag, attrs) {
    var node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    Object.keys(attrs || {}).forEach(function (k) { node.setAttribute(k, attrs[k]); });
    for (var i = 2; i < arguments.length; i++) {
      var c = arguments[i];
      if (c === null || c === undefined) continue;
      node.appendChild(typeof c === "string" ? document.createTextNode(c) : c);
    }
    return node;
  }

  var cases = [];
  function byStatus(s) { return cases.filter(function (c) { return c.status === s; }); }
  function count(pred) { return cases.filter(pred).length; }
  function custDays(c) { return c.custHrs === null ? null : Math.floor(c.custHrs / 24); }
  function isStale(c) { var d = custDays(c); return d !== null && d >= STALE_DAYS; }
  function shortName(n) { return n.replace(/ (Inc|Ltd|Corp|AG|BV)\.?$/i, ""); }
  function names(list) { return list.map(function (c) { return shortName(c.customer); }).join(", "); }

  function flags(c) {
    var f = [];
    if (c.top100) f.push("Top100");
    if (c.strategic) f.push("Strategic");
    if (c.cpe) f.push("CPE");
    if (c.du) f.push("Data unavail.");
    if (c.upgrade) f.push("Upgrade");
    return f.length ? f.join(", ") : "-";
  }

  function bugHref(ref, meta) {
    if (/^(CONTAP|CPE|NOC)-\d+$/.test(ref)) return meta.jiraBase + ref;
    if (/^BXPDEVOPS-\d+$/.test(ref)) return meta.atlassianCloudBase + ref;
    return null; // e.g. NTAP-... security advisory ids are not Jira issues
  }

  // ---------- components ----------
  function stat(value, label, tone) {
    return el("div", { class: "stat " + (tone || "") },
      el("div", { class: "value" }, String(value)),
      el("div", { class: "label" }, label));
  }

  function callout(tone, title, body) {
    return el("div", { class: "callout " + tone },
      el("div", { class: "title" }, title),
      el("div", { class: "body" }, body));
  }

  // Stacked column chart as inline SVG.
  function stackedChart(categories, seriesNames, data) {
    var W = 360, H = 230, ml = 34, mr = 8, mt = 10, mb = 38;
    var pw = W - ml - mr, ph = H - mt - mb;
    var totals = categories.map(function (_, ci) {
      return data.reduce(function (s, row) { return s + row[ci]; }, 0);
    });
    var max = Math.max.apply(null, totals.concat([1]));
    var step = max <= 5 ? 1 : max <= 10 ? 2 : max <= 20 ? 5 : 10;
    var top = Math.ceil(max / step) * step;
    var y = function (v) { return mt + ph - (v / top) * ph; };

    var root = svg("svg", { viewBox: "0 0 " + W + " " + H, role: "img", "aria-label": "Stacked bar chart of open cases" });
    for (var t = 0; t <= top; t += step) {
      root.appendChild(svg("line", { class: t === 0 ? "axis" : "grid", x1: ml, x2: W - mr, y1: y(t), y2: y(t) }));
      root.appendChild(svg("text", { x: ml - 6, y: y(t) + 4, "text-anchor": "end" }, String(t)));
    }
    var slot = pw / categories.length, bw = Math.min(46, slot * 0.6);
    categories.forEach(function (cat, ci) {
      var x = ml + slot * ci + (slot - bw) / 2, acc = 0;
      data.forEach(function (row, si) {
        var v = row[ci];
        if (!v) return;
        var y0 = y(acc + v), h = y(acc) - y0;
        var rect = svg("rect", { x: x, y: y0, width: bw, height: h, rx: 2, style: "fill:var(" + SERIES_VARS[si] + ")" },
          svg("title", {}, seriesNames[si] + " · " + cat + ": " + v));
        root.appendChild(rect);
        if (h >= 14) {
          root.appendChild(svg("text", { class: "seg-label", x: x + bw / 2, y: y0 + h / 2 + 4, "text-anchor": "middle", style: "fill:var(" + SERIES_TEXT[si] + ")" }, String(v)));
        }
        acc += v;
      });
      root.appendChild(svg("text", { x: x + bw / 2, y: H - mb + 15, "text-anchor": "middle" }, cat));
    });
    root.appendChild(svg("text", { x: 10, y: mt + ph / 2, "text-anchor": "middle", transform: "rotate(-90 10 " + (mt + ph / 2) + ")" }, "Open cases"));
    return root;
  }

  function chartBlock(title, caption, categories, dataFn) {
    var data = WORKFLOWS.map(function (w) {
      return categories.map(function (cat) { return dataFn(w, cat); });
    });
    return el("div", { class: "chart stack gap-8" },
      el("h2", null, title),
      stackedChart(categories, WORKFLOWS.map(function (w) { return w.name; }), data),
      el("div", { class: "small tertiary" }, caption));
  }

  // One bar per status, coloured like the workflow legend: Active, Pending Customer, Solution Proposed.
  function statusChartBlock(countFor) {
    var categories = WORKFLOWS.map(function (w) { return w.status; });
    var data = WORKFLOWS.map(function (w, si) {
      return categories.map(function (_, ci) { return ci === si ? countFor(w.status) : 0; });
    });
    return el("div", { class: "chart stack gap-8" },
      el("h2", null, "Cases by status"),
      stackedChart(categories, WORKFLOWS.map(function (w) { return w.name; }), data),
      el("div", { class: "small tertiary" }, "Y axis: open cases · X axis: case status"));
  }

  function legend() {
    return el("div", { class: "legend" }, WORKFLOWS.map(function (w, i) {
      return el("span", null, el("i", { style: "background:var(" + SERIES_VARS[i] + ")" }), w.name);
    }));
  }

  // The status line is a short version; clicking it opens a pop-up with the full text from Insights.
  function statusCell(c, meta) {
    var td = el("td", {
      class: "now clickable",
      tabindex: "0",
      role: "button",
      title: "Click for the full status",
      onclick: function () { openDetails(c, meta); },
    }, c.now);
    td.addEventListener("keydown", function (e) {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openDetails(c, meta); }
    });
    return td;
  }

  var detailsEl = null;
  var detailsKey = null;
  function closeDetails() {
    if (detailsEl && detailsEl.parentNode) detailsEl.parentNode.removeChild(detailsEl);
    detailsEl = null;
    if (detailsKey) { document.removeEventListener("keydown", detailsKey); detailsKey = null; }
  }
  function openDetails(c, meta) {
    closeDetails();
    var d = c.details || null;
    var sections = d
      ? [["Current status", d.nextSteps]].filter(function (s) { return s[1]; })
      : [];
    var body = sections.length
      ? sections.map(function (s) {
          return el("div", { class: "stack gap-4" },
            el("div", { class: "semibold" }, s[0]),
            el("div", { class: "detail-text" }, s[1]));
        })
      : [el("div", { class: "detail-text" }, c.now),
         el("div", { class: "small tertiary" }, "The full text is not loaded yet. It appears after the next refresh from Insights.")];

    var closeBtn = el("button", { class: "pill", type: "button", onclick: closeDetails }, "Close");
    var box = el("div", { class: "modal", role: "dialog", "aria-modal": "true", "aria-label": "Full status for case " + c.id },
      el("div", { class: "modal-head" },
        el("div", { class: "stack gap-4" },
          el("h2", null, c.customer),
          el("div", { class: "small muted" },
            el("a", { href: meta.smartsolveBase + c.id, target: "_blank", rel: "noopener" }, String(c.id)),
            " · " + c.status + " · P" + c.pri + " · " + c.owner)),
        closeBtn),
      el("div", { class: "modal-body stack gap-12" }, body));
    detailsEl = el("div", { class: "modal-backdrop", onclick: function (e) { if (e.target === detailsEl) closeDetails(); } }, box);
    document.body.appendChild(detailsEl);
    detailsKey = function (e) { if (e.key === "Escape") closeDetails(); };
    document.addEventListener("keydown", detailsKey);
    closeBtn.focus();
  }

  function caseTable(list, meta) {
    var sorted = list.slice().sort(function (a, b) { return a.pri - b.pri || b.age - a.age; });
    var heads = [
      ["Case", ""], ["Customer", ""], ["Current status", ""], ["Pri", ""], ["Owner (geo)", ""],
      ["Age (d)", "num"], ["In status (d)", "num"], ["Cust. silent (d)", "num"],
      ["AI sentiment / urgency", ""], ["Flags", ""], ["Bug / CPE refs", ""],
    ];
    var thead = el("thead", null, el("tr", null, heads.map(function (h) { return el("th", { class: h[1] }, h[0]); })));
    var tbody = el("tbody", { class: "striped" }, sorted.map(function (c) {
      var d = custDays(c);
      var tone = c.du ? "danger" : isStale(c) ? "warning" : "";
      var tip = c.du ? "Data unavailability reported" : isStale(c) ? "No customer reply for " + STALE_DAYS + "+ days" : "";
      var refs = c.refs.length
        ? c.refs.map(function (r, i) {
            var href = bugHref(r, meta);
            return el("span", null, i > 0 ? ", " : "", href ? el("a", { href: href, target: "_blank", rel: "noopener" }, r) : r);
          })
        : "-";
      return el("tr", null,
        el("td", { class: "nowrap" }, el("span", { class: "dot " + tone, title: tip }),
          el("a", { href: meta.smartsolveBase + c.id, target: "_blank", rel: "noopener", title: "Open in SmartSolve CM" }, String(c.id))),
        el("td", null, c.customer),
        statusCell(c, meta),
        el("td", { class: "nowrap" }, "P" + c.pri),
        el("td", null, c.owner + " (" + c.geo + ")"),
        el("td", { class: "num" }, String(c.age)),
        el("td", { class: "num" }, String(c.inStatus)),
        el("td", { class: "num" }, d === null ? "none" : String(d)),
        el("td", { class: "nowrap" }, c.sentiment + " / " + c.urgency),
        el("td", null, flags(c)),
        el("td", null, refs));
    }));
    return el("div", { class: "table-wrap" }, el("table", null, thead, tbody));
  }

  function ownerTable() {
    var owners = [];
    cases.forEach(function (c) { if (owners.indexOf(c.owner) < 0) owners.push(c.owner); });
    var rows = owners.map(function (o) {
      var mine = cases.filter(function (c) { return c.owner === o; });
      var n = function (s) { return mine.filter(function (c) { return c.status === s; }).length; };
      return { o: o, geo: mine[0].geo, a: n("Active"), pc: n("Pending Customer"), sp: n("Solution Proposed"), n: mine.length };
    }).sort(function (x, y) { return y.n - x.n || x.o.localeCompare(y.o); });
    var heads = [["Owner", ""], ["Geo", ""], ["Active", "num"], ["Pending Customer", "num"], ["Solution Proposed", "num"], ["Total", "num"]];
    return el("div", { class: "table-wrap" }, el("table", null,
      el("thead", null, el("tr", null, heads.map(function (h) { return el("th", { class: h[1] }, h[0]); }))),
      el("tbody", { class: "striped" }, rows.map(function (r) {
        return el("tr", null, el("td", null, r.o), el("td", null, r.geo),
          el("td", { class: "num" }, String(r.a)), el("td", { class: "num" }, String(r.pc)),
          el("td", { class: "num" }, String(r.sp)), el("td", { class: "num" }, String(r.n)));
      }))));
  }

  // ---------- page ----------
  function render() {
    var data = state.data, meta = data.meta;
    cases = data.cases;
    var app = document.getElementById("app");
    app.textContent = "";

    var total = cases.length;
    var staleSP = byStatus("Solution Proposed").filter(isStale);
    var stalePC = byStatus("Pending Customer").filter(isStale);
    var noReplyPC = byStatus("Pending Customer").filter(function (c) { return c.custHrs === null; });
    var longSP = byStatus("Solution Proposed").filter(function (c) { return c.inStatus >= 60; });
    var duCases = cases.filter(function (c) { return c.du; });
    var keyAccounts = cases.filter(function (c) { return c.top100 || c.strategic; });

    var ageBuckets = [
      ["0-15", function (a) { return a <= 15; }],
      ["15-30", function (a) { return a > 15 && a <= 30; }],
      ["30-60", function (a) { return a > 30 && a <= 60; }],
      ["60+", function (a) { return a > 60; }],
    ];

    var refreshOn = !!(state.refresh && state.refresh.enabled);
    var when = meta.refreshedAt
      ? new Date(meta.refreshedAt).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })
      : new Date(meta.snapshot + "T00:00:00").toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
    var refreshText = refreshOn
      ? "Auto-refresh every " + state.refresh.intervalMinutes + " min · data from " + when
      : "Snapshot " + when + " · auto-refresh is off";
    var refreshErr = refreshOn && state.refresh.lastError
      ? " · last refresh failed (" + state.refresh.lastError + "), still showing the earlier data"
      : "";

    app.appendChild(el("div", { class: "stack gap-4" },
      el("div", { class: "titlerow" },
        el("h1", null, "CVO Data Services: case status"),
        themeButton()),
      el("div", { class: "small muted" },
        "Source: " + meta.source + " · " + refreshText,
        refreshErr ? el("span", { class: "err" }, refreshErr) : null,
        " · the three workflows are the Active, Pending Customer and Solution Proposed statuses")));

    var pris = [];
    cases.forEach(function (c) { if (pris.indexOf(c.pri) < 0) pris.push(c.pri); });
    pris.sort(function (a, b) { return a - b; });
    var priLabel = function (p) { return p ? "P" + p : "No priority"; };
    var geos = KNOWN_GEOS.slice();
    cases.forEach(function (c) { if (geos.indexOf(c.geo) < 0) geos.push(c.geo); });

    app.appendChild(el("div", { class: "stats" },
      stat(total, "Open cases"),
      stat(byStatus("Active").length, "CVO DS Open_Active"),
      stat(byStatus("Pending Customer").length, "CVO DS Open_PC"),
      stat(byStatus("Solution Proposed").length, "CVO Data Services_SP"),
      el("div", { class: "vr" }),
      stat(count(function (c) { return c.pri >= 1 && c.pri <= 2; }), "P1/P2 cases", "warning"),
      stat(duCases.length, "Data unavailability", "danger"),
      stat(staleSP.length + stalePC.length, "No customer reply " + STALE_DAYS + "+ d", "warning")));

    app.appendChild(el("div", { class: "stack gap-8" },
      el("div", { class: "charts" },
        statusChartBlock(function (s) { return byStatus(s).length; }),
        chartBlock("Cases by geo", "Y axis: open cases · X axis: case contact geo", geos, function (w, g) {
          return count(function (c) { return c.status === w.status && c.geo === g; });
        }),
        chartBlock("Case age", "Y axis: open cases · X axis: days since case created", ageBuckets.map(function (b) { return b[0]; }), function (w, label) {
          var f = ageBuckets.filter(function (b) { return b[0] === label; })[0][1];
          return count(function (c) { return c.status === w.status && f(c.age); });
        })),
      legend()));

    var longNotes = []
      .concat(longSP.map(function (c) { return c.customer + " has been in SP for " + c.inStatus + " d"; }))
      .concat(stalePC.map(function (c) { return c.customer + " (PC) has had no customer reply for " + custDays(c) + " d"; }))
      .concat(noReplyPC.map(function (c) { return c.customer + " (PC) has never replied"; }));

    app.appendChild(el("div", { class: "stack gap-10" },
      el("h2", null, "Needs attention"),
      el("div", { class: "callouts" },
        callout("warning", "Solution Proposed, customer silent " + STALE_DAYS + "+ days (" + staleSP.length + ")",
          names(staleSP) + ". Follow up for confirmation or move toward closure."),
        callout("danger", "Data unavailability reported (" + duCases.length + ")",
          duCases.map(function (c) { return shortName(c.customer) + " (" + (c.status === "Pending Customer" ? "PC" : "SP") + ", P" + c.pri + ")"; }).join(", ") + "."),
        callout("info", "Top100 / strategic accounts open (" + keyAccounts.length + ")", names(keyAccounts) + "."),
        callout("", "Long-running or unresponsive", longNotes.join("; ") + "."))));

    var toolbar = el("div", { class: "toolbar" },
      el("h2", null, "Cases by workflow"),
      el("div", { class: "spacer" }),
      pill("All (" + total + ")", "All"),
      WORKFLOWS.map(function (w) { return pill(w.name + " (" + byStatus(w.status).length + ")", w.status); }));

    var tables = WORKFLOWS
      .filter(function (w) { return state.view === "All" || state.view === w.status; })
      .map(function (w) {
        var list = byStatus(w.status);
        return el("div", { class: "stack gap-8" },
          el("div", { class: "semibold" }, w.name + " · " + list.length + (list.length === 1 ? " case" : " cases")),
          caseTable(list, meta));
      });

    app.appendChild(el("div", { class: "stack gap-12" },
      toolbar,
      el("div", { class: "small tertiary" },
        "Case numbers open the case in SmartSolve CM. CONTAP, CPE and NOC refs open in Ngage Jira; BXPDEVOPS opens in netapp.atlassian.net. " +
        "NTAP-… ids are security advisories, not Jira issues, so they stay plain text. " +
        "Current status is the first sentence of the next steps in the latest Insights case summary. Age and In status are days. " +
        "Cust. silent is days since the customer last responded. Row marker: red = data unavailability, amber = no customer reply for " +
        STALE_DAYS + "+ days. Sorted by priority, then age."),
      tables));

    app.appendChild(el("div", { class: "stack gap-8" }, el("h2", null, "Owner workload"), ownerTable()));

    app.appendChild(el("div", { class: "footer" },
      el("div", null, refreshOn
        ? "Data comes from NetApp Insights and refreshes automatically every " + state.refresh.intervalMinutes + " min. This page re-checks every minute."
        : "Data is the last snapshot saved in cases.json. Start the server with INSIGHTS_API_KEY set to refresh it automatically."),
      shareText()));
  }

  // How other machines reach this server. The .local name survives IP changes; the IP is the fallback.
  function shareText() {
    var sh = state.share;
    if (!sh || !sh.lan || !(sh.name || sh.ip)) return null;
    var parts = [];
    if (sh.name) parts.push("http://" + sh.name + ":" + sh.port + "/");
    if (sh.ip) parts.push("http://" + sh.ip + ":" + sh.port + "/");
    return el("div", null, "Share this dashboard: " + parts.join(" or ") +
      ". The server follows this Mac's address automatically when DHCP changes it; the .local name stays the same.");
  }

  // Theme toggle: dark (default) -> light -> auto (follow the OS). Saved per browser.
  function currentTheme() {
    var t = null;
    try { t = localStorage.getItem("cvo-theme"); } catch (e) {}
    return t === "light" || t === "auto" ? t : "dark";
  }
  function applyTheme(t) {
    var root = document.documentElement;
    if (t === "dark" || t === "light") root.setAttribute("data-theme", t);
    else root.removeAttribute("data-theme");
    try { localStorage.setItem("cvo-theme", t); } catch (e) {}
  }
  function themeButton() {
    var t = currentTheme();
    var next = { dark: "light", light: "auto", auto: "dark" }[t];
    var label = { dark: "Theme: dark", light: "Theme: light", auto: "Theme: auto" }[t];
    return el("button", {
      class: "pill",
      type: "button",
      title: "Switch to " + next,
      onclick: function () { applyTheme(next); render(); },
    }, label);
  }

  function pill(label, view) {
    return el("button", {
      class: "pill" + (state.view === view ? " active" : ""),
      type: "button",
      onclick: function () { state.view = view; render(); },
    }, label);
  }

  // Load the data and the refresh status; re-render only when something meaningful changed.
  function load() {
    return Promise.all([
      fetch("cases.json", { cache: "no-store" }).then(function (r) {
        if (!r.ok) throw new Error("cases.json: HTTP " + r.status);
        return r.text();
      }),
      fetch("refresh-status", { cache: "no-store" })
        .then(function (r) { return r.ok ? r.json() : null; })
        .catch(function () { return null; }),
      fetch("share-info", { cache: "no-store" })
        .then(function (r) { return r.ok ? r.json() : null; })
        .catch(function () { return null; }),
    ]).then(function (res) {
      var rs = res[1], sh = res[2];
      var key = res[0] + "|" + JSON.stringify(rs && [rs.enabled, rs.intervalMinutes, rs.lastSuccess, rs.lastError]) +
        "|" + JSON.stringify(sh && [sh.lan, sh.ip, sh.name]);
      if (key === state.key) return;
      state.key = key;
      state.data = JSON.parse(res[0]);
      state.refresh = rs;
      state.share = sh;
      render();
    });
  }

  load().catch(function (err) {
    document.getElementById("app").textContent = "Could not load cases.json: " + err.message;
  });
  // Later polls fail quietly and keep whatever is on screen; the next poll retries.
  setInterval(function () { load().catch(function () {}); }, POLL_MS);
})();
