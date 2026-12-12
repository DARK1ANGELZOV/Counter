/* Прилавок — виджет ИИ-продавца для сайта магазина.
   Подключение одной строкой:  <script src="https://counter.techgems.ru/widget.js" data-shop="ID_МАГАЗИНА" async></script>
   Необязательно: data-color="#0070F0" (цвет кнопки), data-label="Помощник" (подпись), data-position="left|right".
   Кнопка и окно живут в Shadow DOM: стили сайта их не трогают, а виджет не трогает сайт. Сам диалог — страница Прилавка
   в iframe, привязанная к одному магазину; оплата идёт на странице ЮKassa этого магазина. */
(function () {
  "use strict";
  var s = document.currentScript;
  if (!s || window.__prilavokWidget) return;
  var shop = s.getAttribute("data-shop") || "";
  if (!/^[\w.-]{1,80}$/.test(shop)) return;
  window.__prilavokWidget = true;
  var base = new URL(s.src, location.href).origin;
  var color = /^#[0-9a-fA-F]{3,8}$/.test(s.getAttribute("data-color") || "") ? s.getAttribute("data-color") : "#0070F0";
  var label = (s.getAttribute("data-label") || "Помощник").slice(0, 24);
  var left = s.getAttribute("data-position") === "left";

  var host = document.createElement("div");
  host.setAttribute("data-prilavok-widget", shop);
  host.style.cssText = "position:fixed;z-index:2147483000;bottom:0;" + (left ? "left:0" : "right:0");
  var root = host.attachShadow({ mode: "open" });
  root.innerHTML =
    "<style>" +
    ":host{all:initial}" +
    ".b{position:fixed;bottom:20px;" + (left ? "left" : "right") + ":20px;display:flex;align-items:center;gap:10px;height:56px;padding:0 20px 0 16px;border:0;border-radius:28px;" +
    "background:" + color + ";color:#fff;font:600 15px/1 system-ui,-apple-system,'Segoe UI',Roboto,sans-serif;cursor:pointer;" +
    "box-shadow:0 8px 28px rgba(10,37,64,.28);transition:transform .15s,box-shadow .15s}" +
    ".b:hover{transform:translateY(-2px);box-shadow:0 12px 34px rgba(10,37,64,.34)}" +
    ".b:focus-visible{outline:3px solid #fff;outline-offset:-6px}" +
    ".b svg{width:24px;height:24px;flex:none}" +
    ".p{position:fixed;bottom:88px;" + (left ? "left" : "right") + ":20px;width:400px;height:min(640px,calc(100vh - 110px));display:none;" +
    "border-radius:18px;overflow:hidden;background:#fff;box-shadow:0 18px 60px rgba(10,37,64,.32);border:1px solid rgba(10,37,64,.12)}" +
    ".p.on{display:block}.p iframe{width:100%;height:100%;border:0;display:block}" +
    "@media(max-width:520px){.p{inset:0;width:100%;height:100%;border-radius:0;bottom:0}.b.hide{display:none}}" +
    "@media(prefers-reduced-motion:reduce){.b{transition:none}}" +
    "</style>" +
    '<button class="b" type="button" aria-expanded="false" aria-label="Открыть чат с помощником магазина">' +
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
    '<path d="M4 5.5h16a1.5 1.5 0 0 1 1.5 1.5v9a1.5 1.5 0 0 1-1.5 1.5H10l-4.5 3.5V17.5H4A1.5 1.5 0 0 1 2.5 16V7A1.5 1.5 0 0 1 4 5.5z"/></svg><span></span></button>' +
    '<div class="p" role="dialog" aria-label="Помощник магазина"></div>';
  root.querySelector(".b span").textContent = label;
  var btn = root.querySelector(".b"), panel = root.querySelector(".p"), frame = null;

  function open() {
    if (!frame) {
      frame = document.createElement("iframe");
      frame.title = "Помощник магазина";
      frame.setAttribute("allow", "microphone");
      frame.src = base + "/?shop=" + encodeURIComponent(shop) + "&embed=1";
      panel.appendChild(frame);
    }
    panel.classList.add("on"); btn.classList.add("hide"); btn.setAttribute("aria-expanded", "true");
  }
  function close() { panel.classList.remove("on"); btn.classList.remove("hide"); btn.setAttribute("aria-expanded", "false"); btn.focus(); }
  btn.addEventListener("click", function () { panel.classList.contains("on") ? close() : open(); });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape" && panel.classList.contains("on")) close(); });
  window.addEventListener("message", function (e) {
    if (e.origin === base && e.data && e.data.source === "prilavok-widget" && e.data.type === "close") close();
  });
  window.PrilavokWidget = { open: open, close: close };
  (document.body || document.documentElement).appendChild(host);
})();
