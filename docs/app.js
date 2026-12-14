(function () {
  "use strict";

  var SRC = document.body.getAttribute("data-src") || "data/exhibitions.json";
  var CLOSING_SOON_DAYS = 21;
  var NEW_DAYS = 8;
  var REGIONS = ["London", "South East", "West & Midlands", "East"];
  var PERIODS = ["21st century", "20th century", "Before 1900"];
  var MEDIUMS = ["Painting", "Sculpture", "Photography", "Drawing & print", "Craft & design", "Film & installation", "History & antiquities"];
  var MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  var MONTHS_LONG = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];

  var state = { region: "All", period: "All", medium: "All", travel: 999, q: "" };
  var data = null, galleries = {};

  // Dates are compared as YYYY-MM-DD strings in the visitor's local time.
  function iso(d) { return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0"); }
  var now = new Date();
  var TODAY = iso(now);
  var HORIZON = iso(new Date(now.getFullYear() + 1, now.getMonth(), now.getDate()));
  function addDays(s, n) { var d = new Date(s + "T12:00:00"); d.setDate(d.getDate() + n); return iso(d); }
  function parts(s) { return { y: +s.slice(0, 4), m: +s.slice(5, 7) - 1, d: +s.slice(8, 10) }; }

  function fmtDay(s, withYear) { var p = parts(s); return p.d + " " + MONTHS[p.m] + (withYear ? " " + p.y : ""); }
  function fmtRange(e) {
    if (e.precision === "season" && e.date_text) return e.date_text;
    if (e.precision === "month" && e.start && e.end) {
      var a = parts(e.start), b = parts(e.end);
      return MONTHS_LONG[a.m] + (a.y !== b.y ? " " + a.y : "") + " – " + MONTHS_LONG[b.m] + " " + b.y;
    }
    if (e.start && e.end) {
      var s = parts(e.start), t = parts(e.end);
      return fmtDay(e.start, s.y !== t.y) + " – " + fmtDay(e.end, true);
    }
    if (e.end) return "Until " + fmtDay(e.end, true);
    if (e.start) return (e.start > TODAY ? "Opens " : "From ") + fmtDay(e.start, true);
    return "";
  }

  function status(e) {
    if (e.end && e.end < TODAY) return null;
    if (e.start && e.start > TODAY) return e.start <= HORIZON ? "upcoming" : null;
    if (!e.start && !e.end) return null;
    return "now";
  }

  // Deterministic, muted colour for image placeholders.
  function hue(str) { var h = 0; for (var i = 0; i < str.length; i++) h = (h * 31 + str.charCodeAt(i)) % 360; return h; }
  function placeholder(thumb, e) {
    var g = galleries[e.gallery] || {};
    thumb.innerHTML = "";
    thumb.style.background = "linear-gradient(135deg, hsl(" + hue(e.gallery) + " 28% 38%), hsl(" + ((hue(e.gallery) + 40) % 360) + " 30% 24%))";
    var d = document.createElement("div");
    d.className = "ph";
    d.textContent = g.name || "";
    thumb.appendChild(d);
  }

  function card(e) {
    var g = galleries[e.gallery] || {};
    var node = document.getElementById("card").content.firstElementChild.cloneNode(true);
    node.href = e.url;
    node.querySelector(".artist").textContent = e.artist && e.artist !== e.title ? e.artist : "";
    node.querySelector(".title").textContent = e.title;
    node.querySelector(".where").textContent = [g.name, g.town].filter(Boolean).join(", ");
    node.querySelector(".tags").textContent = (e.medium || []).concat(e.period || []).join(" · ");
    node.querySelector(".dates").textContent = fmtRange(e);
    var badges = node.querySelector(".badges");
    function badge(text, cls) { var b = document.createElement("span"); b.className = "badge" + (cls ? " " + cls : ""); b.textContent = text; badges.appendChild(b); }
    if (status(e) === "now" && e.end && e.end <= addDays(TODAY, CLOSING_SOON_DAYS)) badge("Closing soon");
    if (e.first_seen && e.first_seen >= addDays(TODAY, -NEW_DAYS) && data.exhibitions.some(function (x) { return x.first_seen < e.first_seen; })) badge("New", "new");
    var img = node.querySelector("img");
    var thumb = node.querySelector(".thumb");
    if (e.image) {
      img.src = e.image;
      img.alt = e.title + (g.name ? ", " + g.name : "");
      img.addEventListener("error", function () { placeholder(thumb, e); });
    } else {
      placeholder(thumb, e);
    }
    node.setAttribute("aria-label", [e.artist, e.title, g.name, fmtRange(e)].filter(Boolean).join(" · "));
    return node;
  }

  function matches(e) {
    var g = galleries[e.gallery] || {};
    if (state.region !== "All" && g.region !== state.region) return false;
    if ((g.travel_mins || 0) > state.travel) return false;
    if (state.period !== "All" && (e.period || []).indexOf(state.period) === -1) return false;
    if (state.medium !== "All" && (e.medium || []).indexOf(state.medium) === -1) return false;
    if (state.q) {
      var hay = [e.title, e.artist, g.name, g.town].join(" ").toLowerCase();
      if (state.q.split(/\s+/).some(function (w) { return hay.indexOf(w) === -1; })) return false;
    }
    return true;
  }

  function render() {
    var list = data.exhibitions.filter(matches);
    var cur = list.filter(function (e) { return status(e) === "now"; })
      .sort(function (a, b) { return (a.end || "9999").localeCompare(b.end || "9999") || a.title.localeCompare(b.title); });
    var up = list.filter(function (e) { return status(e) === "upcoming"; })
      .sort(function (a, b) { return a.start.localeCompare(b.start) || a.title.localeCompare(b.title); });

    var nowEl = document.getElementById("now");
    nowEl.innerHTML = "";
    cur.forEach(function (e) { nowEl.appendChild(card(e)); });
    if (!cur.length) nowEl.innerHTML = '<p class="empty">Nothing matches these filters.</p>';
    document.getElementById("now-count").textContent = cur.length + (cur.length === 1 ? " exhibition" : " exhibitions") + ", closing soonest first";

    var upEl = document.getElementById("upcoming");
    upEl.innerHTML = "";
    var lastKey = null, grid = null;
    up.forEach(function (e) {
      var p = parts(e.start), key = p.y + "-" + p.m;
      if (key !== lastKey) {
        var h = document.createElement("h3");
        h.className = "month";
        h.textContent = MONTHS_LONG[p.m] + " " + p.y;
        upEl.appendChild(h);
        grid = document.createElement("div");
        grid.className = "grid";
        upEl.appendChild(grid);
        lastKey = key;
      }
      grid.appendChild(card(e));
    });
    if (!up.length) upEl.innerHTML = '<p class="empty">Nothing matches these filters.</p>';
    document.getElementById("up-count").textContent = up.length + (up.length === 1 ? " exhibition" : " exhibitions") + " in the next 12 months";
  }

  function isDefault() {
    return state.region === "All" && state.period === "All" && state.medium === "All" && state.travel === 999 && !state.q;
  }

  // One row of single-choice chips. Values with no exhibitions are left out; counts cover the whole listing.
  function chipRow(id, key, values, countOf) {
    var el = document.getElementById(id);
    el.innerHTML = "";
    var shown = ["All"].concat(values.filter(function (v) { return countOf(v) > 0; }));
    shown.forEach(function (v) {
      var b = document.createElement("button");
      b.type = "button";
      b.className = "chip";
      b.dataset.value = v;
      b.textContent = v;
      if (v !== "All") {
        var n = document.createElement("span");
        n.className = "n";
        n.textContent = countOf(v);
        b.appendChild(n);
      }
      b.setAttribute("aria-pressed", String(state[key] === v));
      b.addEventListener("click", function () {
        state[key] = v;
        syncChips();
        render();
      });
      el.appendChild(b);
    });
  }

  function syncChips() {
    [["regions", "region"], ["periods", "period"], ["mediums", "medium"]].forEach(function (p) {
      document.getElementById(p[0]).querySelectorAll(".chip").forEach(function (c) {
        c.setAttribute("aria-pressed", String(c.dataset.value === state[p[1]]));
      });
    });
    document.getElementById("reset").hidden = isDefault();
  }

  function chips() {
    var live = data.exhibitions.filter(function (e) { return status(e); });
    function count(fn) { return function (v) { return live.filter(function (e) { return fn(e, v); }).length; }; }
    chipRow("regions", "region", REGIONS, count(function (e, v) { return (galleries[e.gallery] || {}).region === v; }));
    chipRow("periods", "period", PERIODS, count(function (e, v) { return (e.period || []).indexOf(v) !== -1; }));
    chipRow("mediums", "medium", MEDIUMS, count(function (e, v) { return (e.medium || []).indexOf(v) !== -1; }));
    document.getElementById("reset").addEventListener("click", function () {
      state.region = state.period = state.medium = "All";
      state.travel = 999;
      state.q = "";
      document.getElementById("travel").value = "999";
      document.getElementById("q").value = "";
      syncChips();
      render();
    });
  }

  function init(json) {
    data = json;
    data.galleries.forEach(function (g) { galleries[g.id] = g; });
    document.getElementById("gallery-count").textContent = data.galleries.length;
    var d = new Date(data.generated_at);
    document.getElementById("updated").textContent = "Last updated " + d.getDate() + " " + MONTHS_LONG[d.getMonth()] + " " + d.getFullYear() + ".";
    chips();
    document.getElementById("travel").addEventListener("change", function (ev) { state.travel = +ev.target.value; syncChips(); render(); });
    var t;
    document.getElementById("q").addEventListener("input", function (ev) {
      clearTimeout(t);
      t = setTimeout(function () { state.q = ev.target.value.trim().toLowerCase(); syncChips(); render(); }, 120);
    });
    render();
  }

  fetch(SRC, { cache: "no-cache" })
    .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
    .then(init)
    .catch(function () {
      document.getElementById("now").innerHTML = '<p class="empty">Listings could not be loaded. Please try again later.</p>';
      document.getElementById("updated").textContent = "";
    });
})();
