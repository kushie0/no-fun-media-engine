(function () {
  var el = NF.el, key = NF.key, day0 = NF.day0;
  var DOWL = ["Sun.","Mon.","Tue.","Wed.","Thu.","Fri.","Sat."];
  var phone = window.matchMedia("(max-width:600px)");
  var nights = [], byDay = {}, months = [], cur = 0;

  // Title -> poster lines: series lines, the headliner, then the rest of the bill.
  function lines(title) {
    var out = [], t = title.replace(/\s*\((?:19|20)\d\d\)/g, "");
    var m = t.match(/^(.+?)\s*:\s+(.+)$/) || t.match(/^(.+?)\s+-\s+(.+)$/);
    if (m && /vortex|night|nite|presents?|anniversary|annual|holiday|fest/i.test(m[1]) && m[2].length > 3) {
      m[1].split(/\s+-\s+/).forEach(function (s) { out.push(["k", s]); });
      t = m[2];
      var m2 = t.match(/^(vhs night)\s*[-:]\s+(.+)$/i); if (m2) { out.push(["k", m2[1]]); t = m2[2]; }
    }
    var parts = t.split(/(\s+\/\s+|\s+w\/\s+|\s+\+\s+)/), first = true, joiner = "";
    parts.forEach(function (p) {
      if (/^\s+(\/|w\/|\+)\s+$/.test(p)) { joiner = p.trim(); return; }
      p = p.trim(); if (!p) return;
      if (first) { out.push(["h", p]); first = false; }
      else if (joiner === "w/") out.push(["w", "w/ " + p]);
      else if (joiner === "+") out.push(["r", "+ " + p]);
      else out.push(["r", p]);
    });
    return out;
  }

  function fit(box) {
    if (phone.matches) { box.style.fontSize = ""; return; }
    var w = box.parentNode.clientWidth, hi = Math.max(10, w * 0.15), lo = 5, size = hi;
    box.style.fontSize = size + "px";
    if (box.scrollHeight <= box.clientHeight + 1 && box.scrollWidth <= box.clientWidth + 1) return;
    for (var i = 0; i < 10; i++) {
      size = (hi + lo) / 2; box.style.fontSize = size + "px";
      if (box.scrollHeight <= box.clientHeight + 1 && box.scrollWidth <= box.clientWidth + 1) lo = size; else hi = size;
    }
    box.style.fontSize = lo + "px";
  }
  function fitMonth() {
    var h = document.getElementById("month"); h.style.fontSize = "";
    var size = parseFloat(getComputedStyle(h).fontSize);
    while (h.scrollWidth > h.clientWidth + 1 && size > 12) { size -= 1; h.style.fontSize = size + "px"; }
  }
  function fitAll() { fitMonth(); Array.prototype.forEach.call(document.querySelectorAll(".txt"), fit); NF.tell(); }

  function draw() {
    var y = months[cur][0], mo = months[cur][1];
    document.getElementById("month").textContent = NF.NAMES[mo];
    document.getElementById("mlabel").textContent = NF.NAMES[mo] + " " + y;
    document.getElementById("prev").disabled = cur === 0;
    document.getElementById("next").disabled = cur === months.length - 1;
    var cal = document.getElementById("cal"); cal.textContent = "";
    DOWL.forEach(function (d) { cal.appendChild(el("div", "dow", d)); });

    var first = new Date(y, mo, 1), start = new Date(first); start.setDate(1 - first.getDay());
    var last = new Date(y, mo + 1, 0), end = new Date(last); end.setDate(last.getDate() + (6 - last.getDay()));
    var days = []; for (var d = new Date(start); d <= end; d.setDate(d.getDate() + 1)) days.push(new Date(d));

    for (var i = 0; i < days.length; i++) {
      var dt = days[i], k = key(dt), list = byDay[k] || [], inM = dt.getMonth() === mo;
      var shut = list.filter(NF.closed)[0];
      // A closure over several days in the same week row becomes one black block.
      if (shut && (new Date(shut.end) - new Date(shut.start)) > 30 * 3600 * 1000) {
        var j = i; while (j + 1 < days.length && days[j + 1].getDay() !== 0 && (byDay[key(days[j + 1])] || []).indexOf(shut) >= 0) j++;
        var a = day0(shut.start), b = day0(shut.end);
        var blk = el("div", "block go"); blk.style.gridColumn = "span " + (j - i + 1);
        blk.appendChild(el("span", "bd", NF.SHORT[a.getMonth()].replace(".", "") + " " + a.getDate() + "–" +
          (b.getMonth() !== a.getMonth() ? NF.SHORT[b.getMonth()].replace(".", "") + " " : "") + b.getDate()));
        blk.appendChild(el("span", "bt", shut.title));
        blk.tabIndex = 0; blk.setAttribute("role", "button");
        (function (k2, l2) { blk.onclick = function () { NF.open(k2, l2); }; })(k, [shut]);
        cal.appendChild(blk); i = j; continue;
      }
      var c = el("div", "cell" + (inM ? "" : " out") + (list.length ? " go" : " empty") + (shut ? " shut" : ""));
      var when = el("div", "when");
      when.appendChild(el("span", "wday", DOWL[dt.getDay()]));
      var num = el("span", "num");
      if (!inM || dt.getDate() === 1) { num.appendChild(el("small", null, NF.SHORT[dt.getMonth()] + " ")); }
      num.appendChild(document.createTextNode(dt.getDate()));
      when.appendChild(num); c.appendChild(when);
      if (list.length) {
        var txt = el("div", "txt");
        list.forEach(function (n, x) {
          if (x) txt.appendChild(el("span", "w", "•"));
          if (NF.closed(n)) { txt.appendChild(el("span", "h", "Closed")); return; }
          lines(n.title).forEach(function (l) { txt.appendChild(el("span", l[0], l[1])); });
        });
        c.appendChild(txt);
        c.tabIndex = 0; c.setAttribute("role", "button"); c.setAttribute("aria-label", list.map(function (n) { return n.title; }).join("; "));
        (function (k2, l2) { c.onclick = function () { NF.open(k2, l2); };
          c.onkeydown = function (e) { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); NF.open(k2, l2); } }; })(k, list);
      }
      cal.appendChild(c);
    }
    fitAll();
  }

  NF.load(function (list) {
    nights = list; byDay = NF.index(nights);
    var t = NF.day0(NF.today), y = t.getFullYear(), mo = t.getMonth();
    var lastD = nights.reduce(function (m, n) { var d = day0(n.start); return d > m ? d : m; }, t);
    while (y < lastD.getFullYear() || (y === lastD.getFullYear() && mo <= lastD.getMonth())) {
      months.push([y, mo]); mo++; if (mo > 11) { mo = 0; y++; }
    }
    if (!months.length) months.push([t.getFullYear(), t.getMonth()]);
    document.getElementById("prev").onclick = function () { if (cur > 0) { cur--; draw(); } };
    document.getElementById("next").onclick = function () { if (cur < months.length - 1) { cur++; draw(); } };
    draw();
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(fitAll);
    var rt; window.addEventListener("resize", function () { clearTimeout(rt); rt = setTimeout(fitAll, 120); });
  });
})();
