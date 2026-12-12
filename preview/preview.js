(function () {
  var VARIANT = document.body.dataset.variant;            // style | poster | both
  var NAMES = ["January","February","March","April","May","June","July","August","September","October","November","December"];
  var DOW = ["Sun","Mon","Tue","Wed","Thu","Fri","Sat"];
  var phone = window.matchMedia("(max-width:640px)");
  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls;
    if (text != null) e.textContent = text; return e; }
  function pad(n) { return String(n).padStart(2, "0"); }
  function key(d) { return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate()); }
  function day0(s) { return new Date(+s.slice(0, 4), +s.slice(5, 7) - 1, +s.slice(8, 10)); }
  function clock(s) { var h = +s.slice(11, 13), m = s.slice(14, 16), ap = h >= 12 ? "PM" : "AM";
    h = h % 12 || 12; return h + (m === "00" ? "" : ":" + m) + " " + ap; }
  function link(a, n) { a.href = n.ticket_url || n.page_url; a.target = "_blank"; a.rel = "noopener"; }
  function tell() { parent.postMessage({ type: "nofun-cal-height", height: document.documentElement.scrollHeight }, "*"); }

  // "Series: Band A / Band B" -> kicker "Series", headliner "Band A", rest "Band B"
  function billing(title) {
    var kick = "", t = title, m = t.match(/^(.+?)\s*:\s+(.+)$/) || t.match(/^(.+)\s+-\s+(.+)$/);
    if (m && /vortex|night|nite|show|presents?|anniversary|holiday/i.test(m[1]) && m[2].length > 3) {
      kick = m[1].replace(/\s+-\s+/g, " \u00b7 "); t = m[2];
      var m2 = t.match(/^(?:vhs night)\s*[-:]\s+(.+)$/i); if (m2) { kick += " \u00b7 VHS Night"; t = m2[1]; }
    }
    var acts = t.split(/\s+\/\s+|\s+w\/\s+|\s+\+\s+/).map(function (s) { return s.trim(); }).filter(Boolean);
    return { kick: kick, head: acts[0] || title, rest: acts.slice(1).join(" \u00b7 ") };
  }
  function kind(n) {
    if (/closed/i.test(n.title)) return "closed";
    if (/vcr vortex/i.test(n.title)) return "vcr";
    if (/vinyl|karaoke|open mic/i.test(n.title)) return "bone";
    return "";
  }

  var today;
  try { today = new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York",
          year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date()); }
  catch (e) { today = key(new Date()); }

  var nights = [], byDay = {}, firstM, lastM, cur, selected = null;
  var mode = "flyers";                                    // flyers | names (style and both only)

  function tileFor(n) {
    var useFlyer = n.image && mode === "flyers" && !/closed/i.test(n.title);
    var a = el("a", "tile " + (useFlyer ? "flyer" : "text " + kind(n))); link(a, n); a.title = n.title;
    if (useFlyer) {
      a.style.backgroundImage = 'url("' + n.image + '?format=500w")';
      if (n.label) a.appendChild(el("span", "tag", n.label));
      return a;
    }
    if (kind(n) === "closed") { a.appendChild(el("span", "head1 display", "Closed")); return a; }
    var b = billing(n.title);
    if (b.kick) a.appendChild(el("span", "kick", b.kick));
    a.appendChild(el("span", "head1 display", b.head));
    if (b.rest) a.appendChild(el("span", "rest", b.rest));
    a.appendChild(el("span", "meta", clock(n.start) + (n.label && n.label.length < 12 ? " · " + n.label : "")));
    return a;
  }
  function plainFor(n) {
    var a = el("a", "ev"); link(a, n);
    if (n.image) { var im = el("img"); im.src = n.image + "?format=300w"; im.alt = ""; im.loading = "lazy"; a.appendChild(im); }
    a.appendChild(el("span", "t", clock(n.start))); a.appendChild(el("span", "tt", n.title));
    return a;
  }

  function poster(y, mo) {
    var box = document.getElementById("mposter"); if (!box) return; box.textContent = "";
    var head = el("div", "head");
    head.appendChild(el("span", "venue display", "No Fun"));
    head.appendChild(el("span", "mon display", NAMES[mo] + " " + String(y).slice(2)));
    box.appendChild(head);
    var ol = el("ol");
    nights.filter(function (n) { var d = day0(n.start); return d.getFullYear() === y && d.getMonth() === mo; })
      .forEach(function (n) {
        var d = day0(n.start), li = el("li");
        li.appendChild(el("span", "d display", DOW[d.getDay()] + " " + d.getDate()));
        var b = billing(n.title);
        li.appendChild(el("span", "w display", /closed/i.test(n.title) ? "Closed" : (b.kick ? b.kick + ": " : "") + b.head + (b.rest ? " / " + b.rest.replace(/ · /g, " / ") : "")));
        ol.appendChild(li);
      });
    box.appendChild(ol);
    var f = el("div", "foot"); f.appendChild(el("span", null, "TROY, NY")); f.appendChild(el("span", null, "NOFUNTROY.COM"));
    box.appendChild(f);
  }

  function render() {
    var y = Math.floor(cur / 12), mo = cur % 12;
    poster(y, mo);
    var grid = document.getElementById("grid"); grid.textContent = "";
    var nav = el("div", "mnav");
    var prev = el("button", "navbtn", "‹"), next = el("button", "navbtn", "›");
    prev.setAttribute("aria-label", "Previous month"); next.setAttribute("aria-label", "Next month");
    prev.disabled = cur <= firstM; next.disabled = cur >= lastM;
    prev.onclick = function () { cur--; selected = null; render(); };
    next.onclick = function () { cur++; selected = null; render(); };
    nav.appendChild(prev); nav.appendChild(el("h2", "display", NAMES[mo] + " " + y)); nav.appendChild(next);
    grid.appendChild(nav);
    var cal = el("div", "cal" + (VARIANT === "poster" ? " plain" : ""));
    DOW.forEach(function (d) { cal.appendChild(el("div", "dh", d)); });
    var first = new Date(y, mo, 1), lastDay = new Date(y, mo + 1, 0).getDate();
    var cells = Math.ceil((first.getDay() + lastDay) / 7) * 7, day = new Date(y, mo, 1 - first.getDay()), firstShow = null;
    for (var i = 0; i < cells; i++) {
      var k = key(day), inMonth = day.getMonth() === mo;
      var c = el("div", "cell" + (inMonth ? "" : " out") + (k < today ? " past" : "") + (k === today ? " today" : ""));
      c.dataset.day = k; c.appendChild(el("span", "n", String(day.getDate())));
      var list = inMonth ? (byDay[k] || []) : [];
      list.forEach(function (n) { c.appendChild(VARIANT === "poster" ? plainFor(n) : tileFor(n)); });
      if (list.length) {
        c.className += " has"; if (!firstShow && k >= today) firstShow = k;
        c.addEventListener("click", function () { if (phone.matches) { selected = this.dataset.day; showDay(); } });
      }
      cal.appendChild(c); day.setDate(day.getDate() + 1);
    }
    grid.appendChild(cal);
    grid.appendChild(el("div", "day"));
    if (!selected) selected = firstShow;
    showDay();
  }

  function showDay() {
    var grid = document.getElementById("grid"), box = grid.querySelector(".day");
    grid.querySelectorAll(".cell.sel").forEach(function (c) { c.classList.remove("sel"); });
    box.textContent = ""; if (!selected) return tell();
    var c = grid.querySelector('.cell[data-day="' + selected + '"]'); if (c) c.classList.add("sel");
    var d = day0(selected);
    box.appendChild(el("h3", null, DOW[d.getDay()] + ", " + NAMES[d.getMonth()] + " " + d.getDate()));
    (byDay[selected] || []).forEach(function (n) {
      var r = el("div", "row");
      var im = el("img"); im.alt = ""; if (n.image) im.src = n.image + "?format=300w"; r.appendChild(im);
      var t = el("div"); t.appendChild(el("div", "ttl", n.title));
      t.appendChild(el("div", "sm", clock(n.start) + (n.label ? " · " + n.label : "")));
      var a = el("a", "btn", n.ticket_url ? "Tickets" : "Details"); link(a, n); t.appendChild(a);
      r.appendChild(t); box.appendChild(r);
    });
    tell();
  }

  document.querySelectorAll("[data-mode]").forEach(function (b) {
    b.addEventListener("click", function () {
      mode = b.dataset.mode;
      document.querySelectorAll("[data-mode]").forEach(function (x) { x.setAttribute("aria-pressed", String(x === b)); });
      render();
    });
  });

  fetch("../../events.json?" + Date.now()).then(function (r) { return r.json(); }).then(function (data) {
    nights = data.nights || [];
    lastM = 0;
    nights.forEach(function (n) {
      var s = day0(n.start), multi = (Date.parse(n.end) - Date.parse(n.start)) / 36e5 > 30;
      var e = multi ? day0(n.end) : s;
      for (var d = new Date(s); d <= e; d.setDate(d.getDate() + 1)) (byDay[key(d)] = byDay[key(d)] || []).push(n);
      lastM = Math.max(lastM, e.getFullYear() * 12 + e.getMonth());
    });
    firstM = +today.slice(0, 4) * 12 + (+today.slice(5, 7) - 1);
    if (lastM < firstM) lastM = firstM;
    cur = firstM; render();
  });
  if (window.ResizeObserver) new ResizeObserver(tell).observe(document.body);
})();
