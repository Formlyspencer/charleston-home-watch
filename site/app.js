/* Charleston Home Watch: reads data/leaderboard.json and draws the dashboard.
   Favorites, notes and slider settings are stored only in this browser. */
(function () {
  "use strict";
  var CATS = [["neighborhood", "Location"], ["price", "Price & value"], ["yard", "Yard"],
              ["sqft", "Home size"], ["year", "Age"], ["flood", "Flood risk"]];
  var FLAGS = [["new", "New this week"], ["drop", "Price reduced"], ["fav", "Favorites"]];
  var board = null, defaults = null, map = null, layer = null;
  var weights = read("chw.weights", null);
  var mine = read("chw.mine", { fav: {} });
  var view = { sort: "score", hood: "", flood: "", flags: {}, mode: "list", open: {} };

  function read(key, fallback) {
    try { return JSON.parse(localStorage.getItem(key)) || fallback; } catch (e) { return fallback; }
  }
  function write(key, value) {
    try { localStorage.setItem(key, JSON.stringify(value)); } catch (e) { /* private mode */ }
  }
  function $(id) { return document.getElementById(id); }
  function el(tag, props, kids) {
    var node = document.createElement(tag), k;
    for (k in props || {}) {
      if (k === "text") node.textContent = props[k];
      else if (k === "on") node.addEventListener("click", props[k]);
      else if (props[k] !== null && props[k] !== undefined) node.setAttribute(k, props[k]);
    }
    (kids || []).forEach(function (kid) { if (kid) node.appendChild(kid); });
    return node;
  }
  function money(n) { return n == null ? "Unknown" : "$" + Math.round(n).toLocaleString("en-US"); }
  function num(n) { return n == null ? "Unknown" : Number(n).toLocaleString("en-US"); }
  function acres(sq) { return sq == null ? "Lot size unknown" : (sq / 43560).toFixed(2) + " acre lot"; }
  function daysAgo(day) {
    if (!day) return null;
    return Math.floor((Date.now() - new Date(day + "T12:00:00Z").getTime()) / 86400000);
  }
  function when(iso) {
    if (!iso) return "never";
    return new Date(iso).toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
  }
  function lastEvent(h, type, withinDays) {
    var found = null;
    (h.events || []).forEach(function (e) {
      var age = daysAgo(e.date);
      if (e.type === type && age !== null && age <= withinDays) found = e;
    });
    return found;
  }
  function isNew(h) {
    var age = daysAgo(h.listed_date);
    return age !== null && age <= 7;
  }
  function zone(h) { return (h.flood && h.flood.zone) || "Unverified"; }
  /* Corner flag: first seen by the tracker in the last 24 hours and listed within
     the week, or it rejoined the list in the last day. */
  function justAdded(h) {
    var listed = daysAgo(h.listed_date);
    var seen = h.first_seen ? (Date.now() - new Date(h.first_seen).getTime()) / 3600000 : null;
    if (seen !== null && seen <= 24 && listed !== null && listed <= 7) return true;
    return !!(lastEvent(h, "now_qualifies", 1) || lastEvent(h, "back_on_market", 1));
  }
  function onMarket(h) {
    var d = h.days_on_market;
    if (d == null) return null;
    if (d < 60) return d + (d === 1 ? " day" : " days") + " on market";
    return Math.round(d / 30) + " months on market";
  }
  function match(h) {
    var share = board.max ? h.myTotal / board.max : 0;
    if (share >= 0.7) return ["Strong match", "strong"];
    if (share >= 0.5) return ["Good match", "good"];
    return ["Weaker match", "weak"];
  }

  /* Re-score with the family's slider weights. Each category keeps its share of
     its maximum; only the number of points it is worth changes. */
  function rescore() {
    var w = weights || defaults, max = 0;
    CATS.forEach(function (c) { max += Number(w[c[0]]); });
    board.homes.forEach(function (h) {
      var total = 0;
      h.my = {};
      CATS.forEach(function (c) {
        var s = h.scores[c[0]];
        var pts = s.max ? s.points / s.max * w[c[0]] : 0;
        h.my[c[0]] = pts;
        total += pts;
      });
      h.myTotal = Math.round(total * 10) / 10;
    });
    board.max = max;
    board.homes.slice().sort(function (a, b) {
      return b.myTotal - a.myTotal || b.my.yard - a.my.yard || (b.lot_sqft || 0) - (a.lot_sqft || 0) ||
        b.sqft - a.sqft || (b.year_built || 0) - (a.year_built || 0) || a.rank - b.rank;
    }).forEach(function (h, i) { h.myRank = i + 1; });
  }

  function visible() {
    var sorters = {
      score: function (a, b) { return a.myRank - b.myRank; },
      price: function (a, b) { return a.price - b.price; },
      ppsf: function (a, b) { return a.price_per_sqft - b.price_per_sqft; },
      sqft: function (a, b) { return b.sqft - a.sqft; },
      lot: function (a, b) { return (b.lot_sqft || 0) - (a.lot_sqft || 0); },
      year: function (a, b) { return (b.year_built || 0) - (a.year_built || 0); },
      dom: function (a, b) { return (a.days_on_market == null ? 1e9 : a.days_on_market) - (b.days_on_market == null ? 1e9 : b.days_on_market); }
    };
    return board.homes.filter(function (h) {
      if (view.hood && h.neighborhood !== view.hood) return false;
      if (view.flood && zone(h) !== view.flood) return false;
      if (view.flags["new"] && !isNew(h)) return false;
      if (view.flags.drop && !lastEvent(h, "price_drop", 30)) return false;
      if (view.flags.fav && !mine.fav[h.street]) return false;
      return true;
    }).sort(sorters[view.sort]);
  }

  function tags(h) {
    var out = [];
    function add(text, kind) { out.push(el("span", { "class": "tag " + (kind || ""), text: text })); }
    if (isNew(h)) add("New listing", "good");
    if (lastEvent(h, "price_drop", 30)) add("Price reduced", "good");
    if (lastEvent(h, "back_on_market", 30)) add("Back on market", "good");
    if (lastEvent(h, "now_qualifies", 30)) add("Now in budget", "good");
    if (h.tracking === "stale") add("Not seen in latest update", "warn");
    var z = zone(h);
    if (z === "Unverified") add("Flood zone unverified", "warn");
    else if (h.flood.sfha) add("Flood zone " + z, "bad");
    else add("Flood zone " + z);
    if (!h.yard_verified) add("Yard unverified", "warn");
    else add(h.fenced ? "Yard confirmed, fenced" : "Yard confirmed");
    if (h.hoa_fee) add("HOA " + money(h.hoa_fee) + "/mo");
    return out;
  }

  function toggle(bucket, h, label, onLabel) {
    var on = !!mine[bucket][h.street];
    return el("button", { "class": "btn" + (on ? " on" : ""), text: on ? onLabel : label, on: function () {
      if (on) delete mine[bucket][h.street]; else mine[bucket][h.street] = true;
      write("chw.mine", mine);
      draw();
    } });
  }

  function link(text, href) {
    return el("a", { "class": "btn", href: href, target: "_blank", rel: "noopener", text: text });
  }

  function detail(h) {
    var box = el("div", { "class": "detail" });
    box.appendChild(el("h3", { text: "Why it scores " + h.myTotal.toFixed(1) + " out of " + board.max }));
    CATS.forEach(function (c) {
      var w = Number((weights || defaults)[c[0]]), pts = h.my[c[0]];
      var fill = el("u", { style: "width:" + (w ? Math.round(pts / w * 100) : 0) + "%" });
      box.appendChild(el("div", { "class": "bar" }, [
        el("span", { text: c[1] }), el("i", {}, [fill]),
        el("b", { text: pts.toFixed(1) + " / " + w }),
        el("small", { text: h.scores[c[0]].note })
      ]));
    });

    box.appendChild(el("h3", { text: "Details" }));
    var dl = el("dl", { "class": "grid" });
    [["Price per sq ft", money(h.price_per_sqft)], ["Year built", h.year_built || "Unknown"],
     ["Lot", h.lot_sqft == null ? "Unknown" : num(h.lot_sqft) + " sq ft (" + (h.lot_sqft / 43560).toFixed(2) + " ac)"],
     ["HOA", h.hoa_fee ? money(h.hoa_fee) + " per month" : "None reported"],
     ["Listed", h.listed_date || "Unknown"], ["Time on market", h.days_on_market == null ? "Unknown" : h.days_on_market + " days"],
     ["MLS number", h.mls_number || "Unknown"], ["Listing office", h.listing_office || "Unknown"]
    ].forEach(function (row) {
      dl.appendChild(el("div", {}, [el("dt", { text: row[0] }), el("dd", { text: String(row[1]) })]));
    });
    box.appendChild(dl);

    box.appendChild(el("h3", { text: "Location" }));
    var mapBox = el("div", { "class": "gmap" });
    var mapBtn = el("button", { "class": "btn", text: "Show map", on: function () {
      if (mapBox.firstChild) { mapBox.textContent = ""; mapBtn.textContent = "Show map"; return; }
      mapBox.appendChild(el("iframe", { src: "https://maps.google.com/maps?q=" + h.lat + "," + h.lon + "&z=16&output=embed",
        loading: "lazy", title: "Map of " + h.street, referrerpolicy: "no-referrer-when-downgrade" }));
      mapBtn.textContent = "Hide map";
    } });
    box.appendChild(mapBtn);
    box.appendChild(mapBox);

    box.appendChild(el("h3", { text: "Yard" }));
    box.appendChild(el("p", { "class": "note", text: h.yard_verified
      ? "Confirmed by us as a usable private yard" + (h.fenced ? ", fenced." : ".")
      : "Not yet confirmed. The score uses total lot size, which can include marsh or unusable land. Check the aerial view." }));

    box.appendChild(el("h3", { text: "Flood" }));
    var f = h.flood || {}, floodText;
    if (zone(h) === "Unverified") floodText = "FEMA zone not verified yet, so this home gets the minimum flood score for now.";
    else floodText = "FEMA zone " + f.zone + (f.sfha ? ": a Special Flood Hazard Area, where lenders generally require flood insurance."
      : ": outside the Special Flood Hazard Area. Flooding is still possible.") +
      (f.bfe != null ? " Base flood elevation " + f.bfe + " ft." : "") + " Checked " + (f.checked || "") + ".";
    box.appendChild(el("p", { "class": "note", text: floodText }));

    if ((h.price_history || []).length) {
      box.appendChild(el("h3", { text: "Asking price history (since we started tracking)" }));
      var ul = el("ul", { "class": "hist" });
      h.price_history.forEach(function (p) {
        ul.appendChild(el("li", {}, [el("span", { text: p.date }), el("span", { text: money(p.price) })]));
      });
      box.appendChild(ul);
    }

    box.appendChild(el("h3", { text: "Look closer" }));
    var q = encodeURIComponent(h.address);
    box.appendChild(el("div", { "class": "links" }, [
      link("Listing on Zillow", "https://www.zillow.com/homes/" + q + "_rb/"),
      link("Search the MLS number", "https://www.google.com/search?q=" + q + "%20MLS%20" + encodeURIComponent(h.mls_number || "")),
      link("Aerial view", "https://www.google.com/maps/@?api=1&map_action=map&basemap=satellite&zoom=19&center=" + h.lat + "," + h.lon),
      link("FEMA flood map", "https://msc.fema.gov/portal/search?AddressQuery=" + q)
    ]));

    if (h.user_note) box.appendChild(el("p", { "class": "note", text: "Note: " + h.user_note }));
    return box;
  }

  function card(h) {
    var prev = h.original_price && h.original_price > h.price ? h.original_price : null;
    var open = !!view.open[h.street], fresh = justAdded(h), m = match(h);
    var node = el("article", { "class": "card" + (fresh ? " fresh" : ""), id: "home-" + h.rank }, [
      fresh ? el("div", { "class": "newflag", text: "New" }) : null,
      h.photo ? el("img", { "class": "photo", src: h.photo, alt: "Photo of " + h.street, loading: "lazy" }) : null,
      el("div", { "class": "body" }, [
        el("div", { "class": "head" }, [
          el("div", { "class": "rank", text: String(h.myRank), title: "Rank" }),
          el("div", { "class": "title" }, [el("h2", { text: h.street }),
            el("p", { text: h.neighborhood + " · " + (h.city || "") + " " + (h.zip || "") })]),
          el("div", { "class": "match " + m[1], text: m[0] })
        ]),
        el("p", { "class": "price", text: money(h.price) }, []),
        el("p", { "class": "facts" }, [
          el("span", { text: h.beds + " bed" }), el("span", { text: h.baths + " bath" }),
          el("span", { text: num(h.sqft) + " sq ft" }), el("span", { text: acres(h.lot_sqft) }),
          el("span", { text: h.year_built ? "Built " + h.year_built : "Year unknown" }),
          onMarket(h) ? el("span", { text: onMarket(h) }) : null
        ]),
        el("div", { "class": "tags" }, tags(h)),
        el("p", { "class": "why", text: h.why }),
        el("div", { "class": "actions" }, [
          el("button", { "class": "btn main", text: open ? "Hide details" : "Details", on: function () {
            view.open[h.street] = !open; draw();
          } }),
          toggle("fav", h, "☆ Favorite", "★ Favorite")
        ])
      ]),
      open ? detail(h) : null
    ]);
    if (prev) {
      var price = node.querySelector(".price");
      price.appendChild(el("s", { text: money(prev) }));
      price.appendChild(el("em", { text: "down " + money(prev - h.price) }));
    }
    return node;
  }

  function drawMap(homes) {
    if (!window.L) { $("map").textContent = "The map could not load."; return; }
    if (!map) {
      map = L.map("map").setView([32.715, -79.95], 12);
      L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 19, attribution: "&copy; OpenStreetMap contributors" }).addTo(map);
      layer = L.layerGroup().addTo(map);
    }
    layer.clearLayers();
    var points = [];
    homes.forEach(function (h) {
      if (h.lat == null) return;
      var icon = L.divIcon({ className: "", iconSize: [30, 30],
        html: "<div class='pin" + (h.flood && h.flood.sfha ? " sfha" : "") + "' style='width:30px;height:30px'>" + h.myRank + "</div>" });
      var pop = el("div", { "class": "pop" }, [
        el("b", { text: h.street }), el("br"),
        el("span", { text: money(h.price) + " · " + h.beds + " bd · " + num(h.sqft) + " sq ft" }), el("br"),
        el("span", { text: match(h)[0] + " · Flood " + zone(h) }), el("br"),
        el("button", { "class": "btn main", text: "Open details", on: function () {
          view.mode = "list"; view.open[h.street] = true; draw();
          var target = $("home-" + h.rank);
          if (target) target.scrollIntoView({ behavior: "smooth" });
        } })
      ]);
      L.marker([h.lat, h.lon], { icon: icon }).bindPopup(pop).addTo(layer);
      points.push([h.lat, h.lon]);
    });
    setTimeout(function () {
      map.invalidateSize();
      if (points.length) map.fitBounds(points, { padding: [30, 30], maxZoom: 15 });
    }, 0);
  }

  function draw() {
    rescore();
    var homes = visible(), list = $("list");
    $("count").textContent = homes.length + " of " + board.homes.length + " homes shown" +
      (weights ? " · ranked with your custom weights" : "");
    $("view-list").className = view.mode === "list" ? "on" : "";
    $("view-map").className = view.mode === "map" ? "on" : "";
    list.hidden = view.mode !== "list";
    $("mapwrap").hidden = view.mode !== "map";
    list.textContent = "";
    if (view.mode === "map") { drawMap(homes); return; }
    if (!homes.length) {
      list.appendChild(el("p", { "class": "empty", text: board.homes.length
        ? "No homes match these filters." : "No homes currently meet every requirement. This page updates daily." }));
    }
    homes.forEach(function (h) { list.appendChild(card(h)); });
  }

  function setup() {
    var m = board.meta, homes = board.homes, stats = $("stats");
    $("updated").textContent = "Listings last updated " + when(m.last_success) + " · " + (m.source || "");
    if (m.source_ok === false || (m.log || []).length) {
      $("alert").hidden = false;
      $("alert").textContent = m.source_ok === false
        ? "The latest update could not reach the listing source, so this is the last good list (" + when(m.last_success) + ")."
        : "Latest update finished with warnings: " + m.log.length + " lookup(s) failed and will be retried.";
    }
    function stat(value, label) { stats.appendChild(el("div", { "class": "stat" }, [el("b", { text: String(value) }), el("span", { text: label })])); }
    stat(homes.length, "homes match everything");
    stat(homes.filter(isNew).length, "new this week");
    stat(homes.filter(function (h) { return lastEvent(h, "price_drop", 30); }).length, "price cuts, last 30 days");
    stat(m.median_price ? money(m.median_price) : "n/a", "median asking price");

    function options(select, values) {
      values.sort().forEach(function (v) { select.appendChild(el("option", { value: v, text: v })); });
    }
    var hoods = {}, zones = {};
    homes.forEach(function (h) { hoods[h.neighborhood] = 1; zones[zone(h)] = 1; });
    options($("hood"), Object.keys(hoods));
    options($("flood"), Object.keys(zones));
    ["sort", "hood", "flood"].forEach(function (id) {
      $(id).addEventListener("change", function () { view[id] = $(id).value; draw(); });
    });
    FLAGS.forEach(function (f) {
      var chip = el("button", { "class": "chip", text: f[1], on: function () {
        view.flags[f[0]] = !view.flags[f[0]];
        chip.className = "chip" + (view.flags[f[0]] ? " on" : "");
        draw();
      } });
      $("chips").appendChild(chip);
    });
    $("view-list").addEventListener("click", function () { view.mode = "list"; draw(); });
    $("view-map").addEventListener("click", function () { view.mode = "map"; draw(); });

    function sliders() {
      var box = $("sliders"), w = weights || defaults;
      box.textContent = "";
      CATS.forEach(function (c) {
        var out = el("output", { text: String(w[c[0]]) });
        var input = el("input", { type: "range", min: "0", max: "20", step: "1", value: String(w[c[0]]), "aria-label": c[1] });
        input.addEventListener("input", function () {
          weights = weights || JSON.parse(JSON.stringify(defaults));
          weights[c[0]] = Number(input.value);
          out.textContent = input.value;
          write("chw.weights", weights);
          draw();
        });
        box.appendChild(el("div", { "class": "slider" }, [el("span", { text: c[1] }), input, out]));
      });
    }
    sliders();
    $("reset").addEventListener("click", function () {
      weights = null; localStorage.removeItem("chw.weights"); sliders(); draw();
    });

    var c = m.criteria || {};
    $("criteria").textContent = "Showing active detached homes on James Island and Folly Beach, " +
      money(c.price_min) + " to " + money(c.price_max) + ", " + c.beds_min + "+ bedrooms, " + num(c.sqft_min) + "+ sq ft." +
      (m.watching_above_budget ? " Also watching " + m.watching_above_budget + " home(s) priced just above budget for reductions." : "");
    var gone = m.recently_off_market || [];
    if (gone.length) {
      $("gone").appendChild(el("h3", { text: "Recently off the market" }));
      gone.forEach(function (g) {
        $("gone").appendChild(el("div", { text: g.street + " · last asking " + money(g.price) + " · gone " + g.date }));
      });
    }
    draw();
  }

  fetch("data/leaderboard.json", { cache: "no-store" })
    .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
    .then(function (json) { board = json; defaults = json.meta.weights; setup(); })
    .catch(function () {
      $("updated").textContent = "";
      $("list").appendChild(el("p", { "class": "empty", text: "The listing data could not be loaded. Try again in a few minutes." }));
    });
})();
