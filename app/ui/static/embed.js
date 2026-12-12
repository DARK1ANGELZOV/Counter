"use strict";
/* The page opened by the shop's widget (/?shop=ID&embed=1): the dialog is bound to that one shop. Runs before every other script.
   Storage keys of the site (prilavok_*) get a per-shop suffix, so a visitor's widget dialog and cart never mix with the main site. */
(function () {
  var q = new URLSearchParams(location.search), shop = q.get("shop") || "";
  if (!/^[\w.-]{1,80}$/.test(shop)) return;
  window.PRILAVOK_SCOPE = shop;
  window.PRILAVOK_EMBED = q.get("embed") === "1";
  window.PRILAVOK_DEMO = q.get("demo") === "1";  // the live demo on /business: its dialogs never count for the shop
  var sfx = "__" + shop, P = "prilavok_", S = Storage.prototype, g = S.getItem, s = S.setItem, r = S.removeItem;
  var k = function (x) { return typeof x === "string" && x.indexOf(P) === 0 ? x + sfx : x; };
  S.getItem = function (x) { return g.call(this, k(x)); };
  S.setItem = function (x, v) { return s.call(this, k(x), v); };
  S.removeItem = function (x) { return r.call(this, k(x)); };
  if (!window.PRILAVOK_EMBED) return;
  document.documentElement.classList.add("embed");
  document.addEventListener("DOMContentLoaded", function () {
    document.body.classList.add("embed");
    var bar = document.querySelector(".hdr-in"); if (!bar) return;
    var t = document.createElement("b"); t.id = "embedTitle"; t.textContent = "Помощник магазина"; bar.insertBefore(t, bar.firstChild);
    if (window.PRILAVOK_DEMO) return;  // the demo on /business is a page section, there is nothing to close
    var x = document.createElement("button"); x.type = "button"; x.className = "icon-btn"; x.id = "embedClose"; x.setAttribute("aria-label", "Закрыть чат");
    x.innerHTML = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M6 6l12 12M18 6 6 18"/></svg>';
    x.onclick = function () { parent.postMessage({ source: "prilavok-widget", type: "close" }, "*"); };
    bar.appendChild(x);
  });
})();
