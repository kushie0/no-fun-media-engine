/* Shared by the poster-web and poster-image previews: reads the shows feed and opens a night's details. */
var NF = (function () {
  var NAMES = ["January","February","March","April","May","June","July","August","September","October","November","December"];
  var SHORT = ["Jan.","Feb.","Mar.","Apr.","May","Jun.","Jul.","Aug.","Sep.","Oct.","Nov.","Dec."];
  var DOW = ["Sun","Mon","Tue","Wed","Thu","Fri","Sat"];
  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls;
    if (text != null) e.textContent = text; return e; }
  function pad(n) { return String(n).padStart(2, "0"); }
  function key(d) { return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate()); }
  function day0(s) { return new Date(+s.slice(0, 4), +s.slice(5, 7) - 1, +s.slice(8, 10)); }
  function clock(s) { var h = +s.slice(11, 13), m = s.slice(14, 16), ap = h >= 12 ? "PM" : "AM";
    h = h % 12 || 12; return h + (m === "00" ? "" : ":" + m) + " " + ap; }
  function closed(n) { return /\bclosed\b/i.test(n.title); }
  function tell() { parent.postMessage({ type: "nofun-cal-height", height: document.documentElement.scrollHeight }, "*"); }
  var today;
  try { today = new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York",
          year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date()); }
  catch (e) { today = key(new Date()); }

  // Every day a listing covers. Only closures and listings over 30 hours span days.
  function index(nights) {
    var by = {};
    nights.forEach(function (n) {
      var a = day0(n.start), b = day0(n.end);
      var span = (new Date(n.end) - new Date(n.start)) > 30 * 3600 * 1000;
      if (!span) b = a;
      for (var d = new Date(a); d <= b; d.setDate(d.getDate() + 1)) (by[key(d)] = by[key(d)] || []).push(n);
    });
    return by;
  }
  function load(cb) {
    fetch("../../events.json", { cache: "no-cache" }).then(function (r) { return r.json(); })
      .then(function (d) { cb(d.nights || []); })
      .catch(function () { cb([]); });
  }

  // Details sheet for one day.
  var dlg;
  function sheet() {
    if (dlg) return dlg;
    dlg = el("dialog", "nf-sheet");
    dlg.addEventListener("click", function (e) { if (e.target === dlg) dlg.close(); });
    document.body.appendChild(dlg);
    return dlg;
  }
  function open(k, list) {
    var d = sheet(); d.textContent = "";
    var x = el("button", "nf-x", "×"); x.type = "button"; x.setAttribute("aria-label", "Close");
    x.onclick = function () { d.close(); }; d.appendChild(x);
    var dt = day0(k);
    d.appendChild(el("p", "nf-date", DOW[dt.getDay()] + ", " + NAMES[dt.getMonth()] + " " + dt.getDate()));
    if (!list || !list.length) {
      d.appendChild(el("p", "nf-none", "Nothing is listed on nofuntroy.com for this night."));
    }
    (list || []).forEach(function (n) {
      var box = el("div", "nf-night");
      if (n.image && !closed(n)) { var im = el("img"); im.src = n.image + "?format=750w"; im.alt = "Flyer for " + n.title; box.appendChild(im); }
      box.appendChild(el("h3", null, n.title));
      var meta = closed(n) ? "" : clock(n.start);
      if (n.label && !closed(n)) meta += (meta ? " · " : "") + n.label;
      if (meta) box.appendChild(el("p", "nf-meta", meta));
      var row = el("p", "nf-links");
      if (n.ticket_url) { var t = el("a", "nf-btn", "Tickets"); t.href = n.ticket_url; t.target = "_blank"; t.rel = "noopener"; row.appendChild(t); }
      if (n.page_url) { var p = el("a", "nf-btn ghost", "Details"); p.href = n.page_url; p.target = "_blank"; p.rel = "noopener"; row.appendChild(p); }
      if (row.childNodes.length) box.appendChild(row);
      d.appendChild(box);
    });
    if (d.showModal) d.showModal(); else d.setAttribute("open", "");
  }
  return { NAMES: NAMES, SHORT: SHORT, DOW: DOW, el: el, key: key, day0: day0, clock: clock, closed: closed,
           tell: tell, today: today, index: index, load: load, open: open };
})();
