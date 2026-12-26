"use strict";
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const rub = (v) => v == null || v === "" ? "—" : Number(v).toLocaleString("ru-RU", { maximumFractionDigits: 2 }) + " ₽";
async function api(path, opts = {}) {
  const r = await fetch(path, { ...opts, headers: { "Content-Type": "application/json", ...(opts.headers || {}) } });
  let j = {};
  try { j = await r.json(); } catch (e) { /* empty */ }
  if (!r.ok && !("ok" in j)) throw Object.assign(new Error(j.error?.message || j.detail || "Ошибка сети (" + r.status + ")"), { status: r.status });
  return j;
}
function toast(text, kind = "") {
  let box = $(".toasts");
  if (!box) { box = document.createElement("div"); box.className = "toasts"; box.setAttribute("role", "status"); document.body.appendChild(box); }
  const t = document.createElement("div"); t.className = "toast " + kind; t.textContent = text; box.appendChild(t);
  setTimeout(() => t.remove(), 4200);
}
function track(name, props = {}) {
  const session_id = localStorage.getItem("prilavok_sid");
  fetch("/api/events", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name, session_id, props }) }).catch(() => {});
}
function openSheet(id) { $("#scrim").classList.add("on"); $(id).classList.add("on"); $(id).setAttribute("aria-hidden", "false"); setTimeout(() => $(id + " .sheet-h button")?.focus(), 50); }
function closeSheets() { $("#scrim")?.classList.remove("on"); $$(".sheet").forEach((s) => { s.classList.remove("on"); s.setAttribute("aria-hidden", "true"); }); }
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeSheets(); });

/* Shared footer: honest positioning — built for ЮKassa merchants, not an official ЮKassa product.
   Хакатон ЮKassa: команда Double Sigma — в числе победителей (формулировка согласована с командой). Поддержка — наш Telegram-бот. */
const SUPPORT_URL = "https://t.me/counterru_bot";
/* the wording is set by Roskomnadzor order 149 of 06.10.2023: Russian, unchanged in the English version too */
const REC_NOTICE = `<span data-noi18n lang="ru">На информационном ресурсе применяются рекомендательные технологии.</span> <a href="/recommendations" target="_blank" rel="noopener">Правила</a>`;
function renderEco() {
  const el = document.querySelector("footer[data-eco]"); if (!el) return;
  const links = [["/", "Покупки"], ["/extension", "Расширение для браузера"], ["/merchant", "Магазинам"], ["/lab", "Для экспертов"], ["/experiment", "Эксперимент"]];
  const here = location.pathname.replace(/\/+$/, "") || "/";
  el.className = "eco";
  el.innerHTML = `<div class="eco-in">
      <div class="eco-brand"><a class="eco-logo" href="/"><i>П</i>Прилавок</a><span class="eco-sep" aria-hidden="true"></span>
        <span class="eco-award">${ic("trophy", "eco-cup")}<span>Победители <b>хакатона ЮKassa</b></span></span></div>
      <h2>Агентная коммерция <span>для магазинов на ЮKassa</span></h2>
      <p>ИИ-помощники находят товары в каталогах магазинов, а оплата идёт через ЮKassa самого магазина по MCP. Сумму фиксирует магазин, ИИ не может её изменить.</p></div>
    <div class="eco-b">
      <div class="eco-row"><span class="eco-note">Проект хакатона ЮKassa «Агентизация платежей с MCP» · трек «Интегратор» · декабрь 2026</span>
        <nav class="eco-nav" aria-label="Разделы">${links.map(([h, t]) => `<a href="${h}"${h === here ? ' class="on" aria-current="page"' : ""}>${t}</a>`).join("")}</nav></div>
      <div class="eco-row"><span class="eco-copy">© Прилавок, 2026 · Независимый проект, не официальный продукт ЮKassa. ЮKassa — сервис НКО «ЮМани».</span>
        <a class="eco-help" href="${SUPPORT_URL}" target="_blank" rel="noopener">${ic("plane")}Поддержка</a></div>
      <p class="eco-rec">${REC_NOTICE}</p></div>`;
}
document.addEventListener("DOMContentLoaded", renderEco);

/* Иконки Прилавка — свой набор «трафаретная печать»: тёмный контур + жёлтая заливка (цвет искр Енота), сдвинутая на 2 px,
   как краска на ценнике, отпечатанном чуть мимо. Рисованы под этот сайт, inline SVG без шрифтов и сторонних наборов.
   ic(name) → разметка; в статичном HTML пишется <i data-ic="name"></i>, common.js подставляет SVG. */
const ICONS = {
  search: ['<circle cx="10.5" cy="10.5" r="6.3"/>', '<circle cx="10.5" cy="10.5" r="6.3"/><path d="m15.2 15.2 5.3 5.3"/>'],
  pin: ['<path d="M12 21s-6.5-5.8-6.5-11a6.5 6.5 0 0 1 13 0c0 5.2-6.5 11-6.5 11z"/>', '<path d="M12 21s-6.5-5.8-6.5-11a6.5 6.5 0 0 1 13 0c0 5.2-6.5 11-6.5 11z"/><circle cx="12" cy="10" r="2.3"/>'],
  watch: ['<path d="M3.5 12V4.5a1 1 0 0 1 1-1H12l8.4 8.4a1.4 1.4 0 0 1 0 2l-6.5 6.5a1.4 1.4 0 0 1-2 0z"/>',
          '<path d="M3.5 12V4.5a1 1 0 0 1 1-1H12l8.4 8.4a1.4 1.4 0 0 1 0 2l-6.5 6.5a1.4 1.4 0 0 1-2 0z"/><circle cx="7.8" cy="7.8" r="1.3"/><path d="M13 10.5v5.2m-2.1-2.1 2.1 2.1 2.1-2.1"/>'],
  cart: ['<path d="M6 6.5h14.5l-1.7 7.2a1.6 1.6 0 0 1-1.6 1.3H8z"/>', '<path d="M2.5 3.5h2.4l2.4 11.3a1.6 1.6 0 0 0 1.6 1.2h8.3a1.6 1.6 0 0 0 1.6-1.2l1.7-8.3H5.6"/><circle cx="9.5" cy="20" r="1.3"/><circle cx="17" cy="20" r="1.3"/>'],
  lock: ['<rect x="4.5" y="10.5" width="15" height="10" rx="2.6"/>', '<rect x="4.5" y="10.5" width="15" height="10" rx="2.6"/><path d="M8 10.5V8a4 4 0 0 1 8 0v2.5M12 14.5v2.2"/>'],
  box: ['<path d="M12 3 20 7.5v9L12 21l-8-4.5v-9z"/>', '<path d="M12 3 20 7.5v9L12 21l-8-4.5v-9z"/><path d="M4 7.5 12 12l8-4.5M12 12v9M8 5.3l8 4.5"/>'],
  card: ['<rect x="3" y="5.5" width="18" height="13" rx="2.6"/>', '<rect x="3" y="5.5" width="18" height="13" rx="2.6"/><path d="M3 10h18M7 14.5h3.5"/>'],
  basket: ['<path d="M4.3 10h15.4l-1.6 8.3a2 2 0 0 1-2 1.7H7.9a2 2 0 0 1-2-1.7z"/>', '<path d="M4.3 10h15.4l-1.6 8.3a2 2 0 0 1-2 1.7H7.9a2 2 0 0 1-2-1.7zM3 10h18M7.5 10l3-5.5M16.5 10l-3-5.5M10 13.5v3M14 13.5v3"/>'],
  bell: ['<path d="M6 16.5V11a6 6 0 0 1 12 0v5.5l1.6 2H4.4z"/>', '<path d="M6 16.5V11a6 6 0 0 1 12 0v5.5l1.6 2H4.4zM10 21.3h4"/>'],
  puzzle: ['<path d="M4 9a2 2 0 0 1 2-2h3.2a2.6 2.6 0 1 1 5.2 0H17a2 2 0 0 1 2 2v2.4a2.6 2.6 0 1 1 0 5.2V19a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2z"/>', '<path d="M4 9a2 2 0 0 1 2-2h3.2a2.6 2.6 0 1 1 5.2 0H17a2 2 0 0 1 2 2v2.4a2.6 2.6 0 1 1 0 5.2V19a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2z"/>'],
  shop: ['<path d="M3.5 9 5 4.5h14L20.5 9z"/>', '<path d="M3.5 9 5 4.5h14L20.5 9M3.5 9a2.8 2.8 0 0 0 5.7 0 2.8 2.8 0 0 0 5.6 0 2.8 2.8 0 0 0 5.7 0M5 11.7V20h14v-8.3M10 20v-4.5h4V20"/>'],
  team: ['<circle cx="9" cy="8" r="3.5"/>', '<circle cx="9" cy="8" r="3.5"/><path d="M3 19.5c.6-3.3 3-5 6-5s5.4 1.7 6 5M15.5 4.8a3.3 3.3 0 0 1 0 6.4M17.5 14.8c1.9.6 3.1 2.2 3.5 4.7"/>'],
  flask: ['<path d="M7.2 14h9.6l2.7 4.7a1.5 1.5 0 0 1-1.3 2.3H5.8a1.5 1.5 0 0 1-1.3-2.3z"/>', '<path d="M9.5 3.5h5M10 3.5v6l-5.5 9.2A1.5 1.5 0 0 0 5.8 21h12.4a1.5 1.5 0 0 0 1.3-2.3L14 9.5v-6M7.2 14h9.6"/>'],
  shield: ['<path d="M12 3 19.5 6v5.5c0 4.6-3.2 8.2-7.5 9.5-4.3-1.3-7.5-4.9-7.5-9.5V6z"/>', '<path d="M12 3 19.5 6v5.5c0 4.6-3.2 8.2-7.5 9.5-4.3-1.3-7.5-4.9-7.5-9.5V6z"/><path d="m8.8 12 2.2 2.2 4.4-4.4"/>'],
  receipt: ['<path d="M6 3.5h12V21l-2-1.3-2 1.3-2-1.3-2 1.3-2-1.3L6 21z"/>', '<path d="M6 3.5h12V21l-2-1.3-2 1.3-2-1.3-2 1.3-2-1.3L6 21zM9 8h6M9 11.5h6M9 15h3.5"/>'],
  chart: ['<path d="M4 20V13h4v7zm6 0V8h4v12zm6 0V4h4v16z"/>', '<path d="M3 20.5h18M5 20v-6.5h3V20M10.5 20V8.5h3V20M16 20V4.5h3V20"/>'],
  warn: ['<path d="M12 4 21 19.8H3z"/>', '<path d="M10.7 4.6a1.5 1.5 0 0 1 2.6 0l7.6 13.2a1.5 1.5 0 0 1-1.3 2.2H4.4a1.5 1.5 0 0 1-1.3-2.2zM12 9.5V14M12 17h.01"/>'],
  plus: ['', '<path d="M12 5v14M5 12h14"/>'],
  check: ['', '<path d="m5 12.5 4.5 4.5L19 7.5"/>'],
  x: ['', '<path d="M6.5 6.5l11 11M17.5 6.5l-11 11"/>'],
  minus: ['', '<path d="M6 12h12"/>'],
  refund: ['<circle cx="13.5" cy="13.5" r="6.5"/>', '<path d="M4 9.5h9.5a5.5 5.5 0 0 1 0 11H9M7.2 6.3 4 9.5l3.2 3.2"/>'],
  trophy: ['<path d="M7 4h10v5a5 5 0 0 1-10 0z"/>', '<path d="M7 4h10v5a5 5 0 0 1-10 0zM7 6H4v1.5A3.5 3.5 0 0 0 7.5 11M17 6h3v1.5a3.5 3.5 0 0 1-3.5 3.5M12 14v3.5M8.5 20.5h7l-.8-3h-5.4z"/>'],
  plane: ['<path d="M20.5 4 3.5 10.8l6 2.2 2.2 6z"/>', '<path d="M20.5 4 3.5 10.8l6 2.2 2.2 6zM9.5 13 20.5 4"/>'],
  headphones: ['<rect x="3.5" y="13" width="4.5" height="7" rx="1.8"/><rect x="16" y="13" width="4.5" height="7" rx="1.8"/>', '<path d="M3.5 17v-4a8.5 8.5 0 0 1 17 0v4"/><rect x="3.5" y="13" width="4.5" height="7" rx="1.8"/><rect x="16" y="13" width="4.5" height="7" rx="1.8"/>'],
  drill: ['<path d="M5 6h10.5a2 2 0 0 1 2 2v1.5a2 2 0 0 1-2 2H5z"/>', '<path d="M5 6h10.5a2 2 0 0 1 2 2v1.5a2 2 0 0 1-2 2H5zM17.5 7.5h2M19.5 8.75h2M8 11.5l1.5 6.5h4l-1-6.5M8.5 20.5h6"/>'],
  leaf: ['<path d="M5 19C5 10 10 5 20 4c0 10-5 15-14 15z"/>', '<path d="M5 19C5 10 10 5 20 4c0 10-5 15-14 15zM4 20l9-9"/>'],
  sneaker: ['<path d="M3 17.5h18v-1.2c0-1.4-1-2.5-2.4-2.8l-4.6-1L10.5 8H8.2l-.7 1.6L5 9 3 14z"/>', '<path d="M3 17.5h18v-1.2c0-1.4-1-2.5-2.4-2.8l-4.6-1L10.5 8H8.2l-.7 1.6L5 9 3 14zM3 15h18M10 11l1.4-1M11.7 12.2l1.4-1"/>'],
  chip: ['<rect x="7" y="7" width="10" height="10" rx="1.8"/>', '<rect x="7" y="7" width="10" height="10" rx="1.8"/><path d="M10 3.5V7M14 3.5V7M10 17v3.5M14 17v3.5M3.5 10H7M3.5 14H7M17 10h3.5M17 14h3.5"/><rect x="10" y="10" width="4" height="4" rx=".6"/>'],
  info: ['<circle cx="12" cy="12" r="8.5"/>', '<circle cx="12" cy="12" r="8.5"/><path d="M12 11v5.5M12 7.8h.01"/>'],
  wallet: ['<path d="M4 7.5h14.5a1.5 1.5 0 0 1 1.5 1.5v9a1.5 1.5 0 0 1-1.5 1.5h-13A1.5 1.5 0 0 1 4 18z"/>', '<path d="M4 7.5h14.5a1.5 1.5 0 0 1 1.5 1.5v9a1.5 1.5 0 0 1-1.5 1.5h-13A1.5 1.5 0 0 1 4 18V7a2 2 0 0 1 2-2h10v2.5"/><path d="M15.5 13.5h1.5"/>'],
  bank: ['<path d="M4 9.5h16L12 4.5z"/>', '<path d="M4 9.5h16L12 4.5zM6 10v7M10 10v7M14 10v7M18 10v7M3.5 19.5h17"/>'],
  qr: ['<rect x="4" y="4" width="6.5" height="6.5" rx="1"/>', '<rect x="4" y="4" width="6.5" height="6.5" rx="1"/><rect x="13.5" y="4" width="6.5" height="6.5" rx="1"/><rect x="4" y="13.5" width="6.5" height="6.5" rx="1"/><path d="M13.5 13.5h3v3M20 13.5v.01M13.5 20h.01M17 20h3v-3"/>'],
  login: ['<circle cx="12" cy="8.5" r="3.8"/>', '<circle cx="12" cy="8.5" r="3.8"/><path d="M4.5 20.5a7.5 7.5 0 0 1 15 0"/>'],
  mic: ['<rect x="9" y="3" width="6" height="11" rx="3"/>', '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21"/>'],
};
function ic(name, cls = "") {
  const d = ICONS[name]; if (!d) return "";
  return `<svg class="pi ${cls}" viewBox="0 0 24 24" aria-hidden="true" focusable="false">${d[0] ? `<g class="pi-a">${d[0]}</g>` : ""}<g class="pi-s">${d[1]}</g></svg>`;
}
function hydrateIcons(root = document) { root.querySelectorAll("i[data-ic]").forEach((el) => { el.outerHTML = ic(el.dataset.ic, el.className); }); }
if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => hydrateIcons()); else hydrateIcons();
