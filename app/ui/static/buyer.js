"use strict";
/* Прилавок — buyer app. All money numbers come from the server (catalog / mandate); the UI never computes what is charged. */
const S = {
  sid: null, llm: false, shops: [], busy: false, lastQuery: "",
  results: null, sort: "rel", inStock: false, cmpCache: [],
  cmp: [], cart: JSON.parse(localStorage.getItem("prilavok_cart") || "[]"),
  ful: JSON.parse(localStorage.getItem("prilavok_ful") || "{}"), quotes: {},
  order: null, poll: null, exp: JSON.parse(localStorage.getItem("prilavok_exp") || "null"),
};
const SCOPE = window.PRILAVOK_SCOPE || null, EMBED = !!window.PRILAVOK_EMBED;  // the shop's widget: one shop only (see embed.js)
const EXAMPLES = ["Перфоратор для бетона до 10 000 ₽ с самовывозом", "Собери для дачи: триммер, шланг и колонку до 15 000 ₽",
  "Беспроводные наушники с шумоподавлением", "Где дешевле перфоратор Вихрь П-800?"];
const offerKey = (o) => o.shop_id + "|" + o.offer_id;
const saveCart = () => { localStorage.setItem("prilavok_cart", JSON.stringify(S.cart)); localStorage.setItem("prilavok_ful", JSON.stringify(S.ful)); };
const tool = (name, args) => api(`/api/manual/${S.sid}/${name}`, { method: "POST", body: JSON.stringify({ arguments: args }) });
const plural = (n, a, b, c) => { const m = n % 10, h = n % 100; return n + " " + (m === 1 && h !== 11 ? a : m >= 2 && m <= 4 && (h < 12 || h > 14) ? b : c); };
const fulText = (f) => !f ? "—" : f.available ? (Number(f.cost) === 0 ? "бесплатно" : rub(f.cost)) + (f.days ? ` · ${esc(f.days)} дн.` : "") : "недоступно";
const isMobile = () => matchMedia("(max-width:1100px)").matches;
const shortAvail = (a) => /подтвержд/.test(a || "") ? "наличие уточняется" : String(a || "").replace(" (по данным фида)", "");
const inStock = (o) => /^в наличии/.test(o.availability || "");
const soldOut = (o) => /^нет/.test(o.availability || "");
const ts = (v) => new Date(Number(v) < 1e12 ? Number(v) * 1000 : v).toLocaleString("ru-RU", { dateStyle: "short", timeStyle: "short" });

/* ---------------- boot */
/* Opened as a Telegram Mini App: the signed initData gives this Telegram user's session — the same account as in the bot. */
async function tgSession() {
  if (!/tgWebAppData=/.test(location.hash) && new URLSearchParams(location.search).get("from") !== "tg") return null;
  await new Promise((ok) => { const s = document.createElement("script"); s.src = "https://telegram.org/js/telegram-web-app.js"; s.onload = ok; s.onerror = ok; document.head.appendChild(s); });
  const wa = window.Telegram?.WebApp; if (!wa?.initData) return null;
  wa.ready(); wa.expand(); document.body.classList.add("in-tg");
  try { return (await api("/api/tg/webapp", { method: "POST", body: JSON.stringify({ init_data: wa.initData }) })).session_id; } catch (e) { return null; }
}
/* sign-in with VK ID / Yandex ID returns here as /#login=<session>&via=vk&linked=new|existing (a fragment never
   reaches a server log); the session id stays the buyer's bearer secret, as everywhere else */
const LOGIN = (() => {
  const h = new URLSearchParams(location.hash.slice(1));
  if (!h.has("login") && !h.has("login_error")) return null;
  history.replaceState(null, "", location.pathname + location.search);
  if (h.get("login")) localStorage.setItem("prilavok_sid", h.get("login"));
  return { via: h.get("via"), linked: h.get("linked"), error: h.get("login_error") };
})();
const LOGIN_TITLE = { vk: "VK ID", yandex: "Яндекс ID" };
async function renderAccount() {
  const box = $("#loginBox"); if (!box) return;
  let me; try { me = await api(`/api/auth/${S.sid}/me`); } catch (e) { box.hidden = true; return; }
  const acc = me.accounts[0];
  if (acc) {
    const id = $("#acctId");
    id.querySelector("b").textContent = acc.name || "Вы вошли";
    id.querySelector("span:not(.ava)").textContent = `Вход через ${acc.title}. Заказы, карты и поручения откроются на любом устройстве после такого же входа.`;
    if (acc.avatar) id.querySelector(".ava").innerHTML = `<img src="${esc(acc.avatar)}" alt="" width="42" height="42" referrerpolicy="no-referrer">`;
    box.innerHTML = `<button type="button" class="btn btn-g btn-sm" data-unlink="${esc(acc.provider)}">Отвязать ${esc(acc.title)}</button>`;
    box.hidden = false; return;
  }
  if (!me.providers.length) { box.hidden = true; return; }
  box.innerHTML = `<p class="muted small">Войдите, чтобы заказы и поручения не потерялись при смене браузера или телефона. Прилавок получит только имя и аватар.</p>
    <div class="login-btns">${me.providers.map((p) => `<button type="button" class="btn btn-s login-${p.id}" data-login="${p.id}">${ic("login")}Войти через ${esc(p.title)}</button>`).join("")}</div>`;
  box.hidden = false;
}
document.addEventListener("click", async (e) => {
  const lg = e.target.closest("[data-login]"), ul = e.target.closest("[data-unlink]");
  if (lg) {
    lg.disabled = true;
    try { const r = await api(`/api/auth/${lg.dataset.login}/start`, { method: "POST", body: JSON.stringify({ session_id: S.sid }) }); track("login_started", { via: lg.dataset.login }); location.href = r.url; }
    catch (err) { lg.disabled = false; toast(err.message, "err"); }
  }
  if (ul) {
    try { await api(`/api/auth/${S.sid}/unlink/${ul.dataset.unlink}`, { method: "POST" }); toast("Аккаунт отвязан", "ok"); location.reload(); }
    catch (err) { toast(err.message, "err"); }
  }
});
async function boot() {
  const tgSid = await tgSession();
  if (tgSid) { S.sid = tgSid; localStorage.setItem("prilavok_sid", tgSid); }
  if (S.exp?.session_id) S.sid = S.exp.session_id;
  S.sid = S.sid || localStorage.getItem("prilavok_sid");
  let fresh = false;
  // only a session the server does not know is dropped; a network hiccup must not lose the buyer's history
  if (S.sid) { try { const r0 = await fetch(`/api/chat/${S.sid}`); if (r0.status === 404) S.sid = null; else if (SCOPE && (await r0.json()).scope_shop !== SCOPE) S.sid = null; } catch (e) { /* offline: keep it */ } }
  if (!S.sid) { S.sid = (await api("/api/chat/session", { method: "POST", body: SCOPE ? JSON.stringify({ shop_scope: SCOPE, demo: !!window.PRILAVOK_DEMO }) : undefined })).session_id; fresh = true; }
  localStorage.setItem("prilavok_sid", S.sid);
  if (LOGIN) setTimeout(() => {
    if (LOGIN.error) toast(LOGIN.error === "cancelled" ? "Вход отменён" : "Не удалось войти: " + LOGIN.error, "warn");
    else toast(LOGIN.linked === "existing" ? `С возвращением! Вход через ${LOGIN_TITLE[LOGIN.via] || LOGIN.via}` : `Аккаунт ${LOGIN_TITLE[LOGIN.via] || LOGIN.via} привязан`, "ok");
  }, 400);
  const st = await api("/api/state");
  S.aiAvailable = !!st.llm.available; S.llm = S.aiAvailable && localStorage.getItem("prilavok_mode") !== "fast";
  S.provider = st.llm.provider; S.model = st.llm.model; S.shops = st.shops.filter((s) => s.status === "active" && (!SCOPE || s.shop_id === SCOPE));
  if (SCOPE) { S.widget = await api("/api/widget/" + encodeURIComponent(SCOPE)); applyWidget(); }
  const sim = S.shops.some((s) => s.payment_mode === "simulator");
  S.sim = sim;
  renderMode();
  $("#modeBadge").innerHTML += (sim ? ` <span class="badge b-sim" title="Демо-магазины принимают оплату в симуляторе, это не ЮKassa"><span class="lg">Демо-оплата</span><span class="xs">Демо</span></span>` : "");
  const offers = S.shops.reduce((a, s) => a + (s.offers || 0), 0);
  $("#coverage").textContent = `Сейчас подключено: ${plural(S.shops.length, "магазин", "магазина", "магазинов")}, ${plural(offers, "товар", "товара", "товаров")}.` +
    (S.aiAvailable ? "" : " ИИ-модель пока не подключена — работает прямой поиск по каталогам, без ИИ.");
  renderSuggestions(); refreshRecs(0);
  window.postMessage({ source: "prilavok-page", type: "hello" }, location.origin);
  window.initVoice?.(st.voice?.available);
  if (S.exp) showExp();
  track("session_started", { fresh, llm: S.llm, mode: S.llm ? "ai" : "direct", experiment: !!S.exp });
  if (EMBED) track("widget_opened", { shop: SCOPE });
  await restoreTranscript();
  renderCart();
  const ids = JSON.parse(localStorage.getItem("prilavok_orders") || "[]");
  await openFromLink();
  if (ids[0]) { try { const o = await api(`/api/view/${S.sid}/order/${ids[0]}`); if (!["paid", "cancelled"].includes(o.status)) { S.order = o; await loadSaved(o); renderCart(); if (o.status === "payment_pending") startPoll(o.order_id); } } catch (e) { /* foreign/old session */ } }
}

async function restoreTranscript() {
  const t = ((await api(`/api/chat/${S.sid}`)).transcript || []).slice(-40);
  let turn = [];
  const flush = () => { if (turn.length) renderTurn(turn, true); turn = []; };
  t.forEach((e) => { if (e.type === "user") { flush(); renderEvent(e, true); } else turn.push(e); });
  flush();
  if (t.length) { $("#home").hidden = true; document.body.classList.add("chatting"); }
}

/* ---------------- search mode: AI assistant or fast direct search (the local model on CPU needs 10–40 s) */
const SIM_BADGE = ` <span class="badge b-sim" title="Демо-магазины принимают оплату в симуляторе, это не ЮKassa"><span class="lg">Демо-оплата</span><span class="xs">Демо</span></span>`;
function renderMode() {
  $("#modeBadge").innerHTML = S.llm ? `<span class="badge b-ai" title="Модель ${esc(S.model || "")}">ИИ-помощник</span>` :
    `<span class="badge b-n" title="Прямой поиск по каталогам, без ИИ">Поиск без ИИ</span>`;
  $("#modeSw").hidden = !S.aiAvailable;
  $$("#modeSw [data-m]").forEach((b) => { const on = (b.dataset.m === "ai") === S.llm; b.classList.toggle("on", on); b.setAttribute("aria-checked", String(on)); });
  $("#modeHint").textContent = S.llm ? (S.provider === "local" ? "понимает свободный текст, отвечает 10–40 с" : "понимает свободный текст") : "ответ за секунду, без ИИ";
  $("#eyebrow").textContent = S.widget ? "ИИ-продавец · " + S.widget.name : S.llm ? "ИИ-помощник для покупок" : "Покупки сразу в нескольких магазинах";
}
$("#modeSw").onclick = (e) => {
  const b = e.target.closest("[data-m]"); if (!b || S.busy) return;
  localStorage.setItem("prilavok_mode", b.dataset.m); S.llm = b.dataset.m === "ai";
  renderMode(); if (S.sim) $("#modeBadge").innerHTML += SIM_BADGE;
  track("search_mode_changed", { mode: b.dataset.m });
};

/* ---------------- dialog */
function bubble(cls, html) { const d = document.createElement("div"); d.className = "m " + cls; d.innerHTML = html; $("#convo").appendChild(d); return d; }
function who() { const w = document.createElement("div"); w.className = "who"; w.innerHTML = `<i class="yk-ava"><img class="f3d" src="/static/mascot3d/face.webp" alt="" width="30" height="30"></i>` + (S.llm ? "Енот, ИИ-помощник" : "Поиск по каталогам (без ИИ)"); $("#convo").appendChild(w); }
/* Rich answers. The assistant may answer in Markdown or in a small subset of HTML; both become clean HTML here.
   The model's text is untrusted (it can echo a shop's description): everything goes through an allowlist —
   only formatting tags survive, no attributes except a checked http(s) href, no scripts, styles or handlers. */
const RICH_TAGS = new Set(["B", "STRONG", "I", "EM", "U", "BR", "P", "UL", "OL", "LI", "H3", "H4", "SMALL", "MARK", "CODE",
  "TABLE", "THEAD", "TBODY", "TR", "TH", "TD", "A", "BLOCKQUOTE"]);
function sanitizeRich(html) {
  const doc = new DOMParser().parseFromString(`<div>${html}</div>`, "text/html");
  const walk = (node) => {
    for (const el of [...node.children]) {
      if (!RICH_TAGS.has(el.tagName)) { if (["SCRIPT", "STYLE", "IFRAME", "OBJECT", "SVG", "MATH", "TEMPLATE"].includes(el.tagName)) el.remove(); else { walk(el); el.replaceWith(...el.childNodes); } continue; }
      for (const a of [...el.attributes]) {
        const okHref = el.tagName === "A" && a.name === "href" && /^https?:\/\//i.test(a.value);
        if (!okHref) el.removeAttribute(a.name);
      }
      if (el.tagName === "A") {
        if (!el.getAttribute("href")) { el.replaceWith(...el.childNodes); continue; }
        el.target = "_blank"; el.rel = "noopener noreferrer";
        if (/sim\/checkout|yoomoney|yookassa/.test(el.href) && el.textContent.trim() === el.href) el.textContent = "Перейти к оплате";
      }
      walk(el);
    }
  };
  walk(doc.body.firstChild);
  return doc.body.firstChild.innerHTML;
}
function mdToHtml(text) {
  const inline = (t) => esc(t).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/(^|[\s(])\*([^*\n]+)\*(?=[\s.,!?)]|$)/g, "$1<i>$2</i>")
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/(https?:\/\/[^\s<)]+)/g, (u) => `<a href="${u}">${/sim\/checkout|yoomoney|yookassa/.test(u) ? "Перейти к оплате" : u}</a>`);
  const out = []; let list = null; let table = null;
  const close = () => { if (list) { out.push(`</${list}>`); list = null; } if (table) { out.push(renderTable(table)); table = null; } };
  const renderTable = (rows) => { const body = rows.filter((r) => !/^\s*\|?\s*:?-{2,}/.test(r)).map((r) => r.replace(/^\s*\||\|\s*$/g, "").split("|").map((c) => inline(c.trim())));
    return `<table><thead><tr>${body[0].map((c) => `<th>${c}</th>`).join("")}</tr></thead><tbody>${body.slice(1).map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join("")}</tr>`).join("")}</tbody></table>`; };
  for (const raw of String(text).split("\n")) {
    const l = raw.trimEnd();
    let m;
    if (/^\s*\|.*\|\s*$/.test(l)) { if (list) { out.push(`</${list}>`); list = null; } (table ||= []).push(l); continue; }
    if (table) { out.push(renderTable(table)); table = null; }
    if ((m = l.match(/^\s*(?:[-•*]|\u2014)\s+(.*)$/))) { if (list !== "ul") { close(); out.push("<ul>"); list = "ul"; } out.push(`<li>${inline(m[1])}</li>`); continue; }
    if ((m = l.match(/^\s*\d+[.)]\s+(.*)$/))) { if (list !== "ol") { close(); out.push("<ol>"); list = "ol"; } out.push(`<li>${inline(m[1])}</li>`); continue; }
    close();
    if ((m = l.match(/^#{1,4}\s+(.*)$/))) { out.push(`<h4>${inline(m[1])}</h4>`); continue; }
    if (l.trim()) out.push(`<p>${inline(l)}</p>`);
  }
  close();
  return out.join("");
}
/* prices in a reply: «8990 ₽» → «8 990 ₽», set as a figure (display only; the numbers themselves are the server's) */
function prettyMoney(html) {
  return html.replace(/(\d[\d\u00a0 ]{2,}(?:[.,]\d{1,2})?)\s?(₽|рублей|рубля|руб\.?)/g, (all, n, cur) => {
    const v = Number(n.replace(/[\u00a0 ]/g, "").replace(",", "."));
    return Number.isFinite(v) ? `<span class="money">${v.toLocaleString("ru-RU", { maximumFractionDigits: 2 })}\u00a0₽</span>` : all;
  });
}
function fmt(text) {
  const t = String(text || "");
  const looksHtml = /<(b|strong|ul|ol|li|p|br|table|h[34]|i|em)\b[^>]*>/i.test(t);
  const html = looksHtml ? t.replace(/\n/g, "<br>") : mdToHtml(t);
  const doc = new DOMParser().parseFromString(`<div>${sanitizeRich(html)}</div>`, "text/html");
  const tw = doc.createTreeWalker(doc.body, NodeFilter.SHOW_TEXT);  // money formatting only in text nodes, never inside tags
  const texts = []; while (tw.nextNode()) texts.push(tw.currentNode);
  for (const n of texts) { if (!/\d/.test(n.nodeValue) || n.parentElement.closest("a,code")) continue;
    const span = doc.createElement("span"); span.innerHTML = prettyMoney(esc(n.nodeValue)); n.replaceWith(...span.childNodes); }
  return doc.body.firstChild.innerHTML;
}
const TOOL_TEXT = { plan_basket: "Рассчитал, где что купить с учётом доставки", watch_price: "Создал поручение следить за ценой", my_watches: "Проверил поручения", find_offers: "Искал по каталогам магазинов", compare_offers: "Сравнил предложения", quote_delivery: "Уточнил условия получения",
  actualize: "Проверил цену и наличие", checkout: "Зафиксировал заказ", payment_init: "Создал ссылку на оплату",
  payment_finish: "Проверил статус оплаты", order_status: "Проверил заказ", explain_payment_failure: "Разобрал причину отказа",
  search_products: "Искал в магазине", list_shops: "Посмотрел список магазинов" };
function techLine(e, box) {
  const b = document.createElement("button"); b.className = "tech"; b.type = "button";
  b.innerHTML = `${e.ok ? ic("check", "ok") : ic("warn", "bad")}${esc(TOOL_TEXT[e.name] || e.name)}<span class="muted">подробнее</span><pre>${esc((e.name + " " + JSON.stringify(e.args, null, 1) + "\n→ " + JSON.stringify(e.result, null, 1)).slice(0, 1800))}</pre>`;
  b.onclick = () => b.classList.toggle("open");
  (box || $("#convo")).appendChild(b);
}
/* One turn of the assistant, in reading order: the answer first, then what it found, then (folded) how it worked. */
function renderTurn(events, restoring) {
  const tools = events.filter((e) => e.type === "tool"), says = events.filter((e) => e.type === "assistant"), errs = events.filter((e) => e.type === "error");
  if (says.length || tools.length) who();
  says.forEach((e) => bubble("a", fmt(e.text)));
  errs.forEach((e) => bubble("e", esc(e.text)));
  tools.forEach((e) => renderEvent(e, restoring, true));
  if (tools.length) {
    const d = document.createElement("details"); d.className = "steps";
    d.innerHTML = `<summary>Как Енот искал: ${plural(tools.length, "шаг", "шага", "шагов")}</summary>`;
    tools.forEach((e) => techLine(e, d)); $("#convo").appendChild(d);
  }
}
function renderEvent(e, restoring, noTech) {
  if (e.type === "user") bubble("u", esc(e.text));
  else if (e.type === "assistant") { who(); bubble("a", fmt(e.text)); }
  else if (e.type === "error") bubble("e", esc(e.text));
  else if (e.type === "tool") {
    if (!noTech) techLine(e);
    if (!e.ok) return;
    if (e.name === "find_offers") { S.results = flatten(e.result); renderResults(); }
    if (e.name === "compare_offers") renderCompareInline(e.result);
    if (e.name === "plan_basket") renderPlan(e.result);
    if (e.name === "pc_build") renderPcBuild(e.result);
    if (e.name === "pc_check") renderPcCheck(e.result);
    if (e.name === "pick_by_specs") renderSpecRank(e.result);
    if (e.name === "buying_guide") renderGuide(e.result);
    if (!restoring && (e.name === "checkout" || e.name === "payment_init")) { const o = e.result.order || e.result; if (o?.order_id) showOrder(o.order_id); }
  }
}
function flatten(r) { return (r.shops || []).flatMap((g) => g.offers.map((o) => ({ ...o, shop_name: o.shop_name || g.shop_name }))); }
/* Енот — the assistant's character: one picture per state, animated in CSS (see buyer.css .mascot[data-s]). */
const MASCOT = { idle: "Готов помочь с покупками", search: "Ищу по магазинам", validate: "Проверяю цену и наличие", compare: "Сравниваю варианты",
  deal: "Нашёл выгодное предложение", checkout: "Собираю заказ", payment: "Оплата через ЮKassa магазина", delivery: "Заказ оплачен — скоро будет у вас",
  error: "Что-то пошло не так — разберусь" };
/* the 3D Енот (Blender render): which animation plays for which state */
const M3D = { idle: "idle", search: "look_around", validate: "look_around", compare: "talk", deal: "happy_bounce", checkout: "wave",
  payment: "idle", delivery: "happy_bounce", error: "idle", answer: "talk" };
const REDUCED = matchMedia("(prefers-reduced-motion: reduce)").matches;
const m3d = (s) => (REDUCED ? "/static/mascot3d/idle.png" : `/static/mascot3d/${M3D[s] || "idle"}.webp`);
const mascot = (s, text, size = "") => `<figure class="mascot ${size}" data-s="${s}"><img class="m3d" src="${m3d(s)}" alt="Енот: ${esc(MASCOT[s])}" width="65" height="76" loading="lazy"><figcaption>${esc(text || MASCOT[s])}</figcaption></figure>`;
/* Енот next to the input: idle, looks around while the assistant works, talks when the answer arrives, waves, is happy
   when something is added to the cart or paid. Temporary states fall back to idle. */
const BUDDY = { cur: "idle", front: "a", timer: 0, sayTimer: 0 };
function buddy(state, text = "", ms = 0) {
  const el = $("#buddy"); if (!el) return;
  clearTimeout(BUDDY.timer);
  if (ms) BUDDY.timer = setTimeout(() => buddy("idle"), ms);
  const say = $("#buddySay");
  clearTimeout(BUDDY.sayTimer);
  if (text) { say.textContent = text; say.classList.add("on"); if (ms) BUDDY.sayTimer = setTimeout(() => say.classList.remove("on"), ms); }
  else say.classList.remove("on");
  const file = REDUCED ? "/static/mascot3d/idle.png" : `/static/mascot3d/${state}.webp`;
  if (state === BUDDY.cur) return;
  BUDDY.cur = state; el.dataset.s = state;
  const back = BUDDY.front === "a" ? "b" : "a", img = el.querySelector("img." + back);
  img.onload = () => { if (BUDDY.cur === state) { el.classList.toggle("flip", back === "b"); BUDDY.front = back; } };
  img.src = file;
}
/* «Енот за работой»: while the agent works, the panel shows what it really does (server progress: tool calls in order),
   with the matching picture of Енот. Without AI (fast search) it is one quick step. */
const STEP = { understand: ["idle", "Понимаю задачу"], find_offers: ["search", "Ищу по магазинам"], search_products: ["search", "Ищу в магазине"],
  plan_basket: ["compare", "Считаю, где что выгоднее купить"], compare_offers: ["compare", "Сравниваю варианты"], quote_delivery: ["validate", "Уточняю доставку и самовывоз"],
  actualize: ["validate", "Проверяю цену и наличие"], list_shops: ["search", "Смотрю, какие магазины подключены"], checkout: ["checkout", "Собираю заказ"],
  payment_init: ["payment", "Готовлю оплату в кассе магазина"], payment_finish: ["payment", "Проверяю оплату"], order_status: ["delivery", "Смотрю статус заказа"],
  explain_payment_failure: ["error", "Разбираюсь с отказом оплаты"], watch_price: ["deal", "Ставлю поручение следить за ценой"], my_watches: ["deal", "Смотрю поручения"],
  request_return: ["checkout", "Оформляю заявку на возврат"],
  pc_build: ["compare", "Подбираю совместимые комплектующие"], pc_check: ["validate", "Проверяю совместимость"],
  pick_by_specs: ["compare", "Сравниваю характеристики"], buying_guide: ["idle", "Вспоминаю, на что смотреть при выборе"], returns_status: ["checkout", "Смотрю статус возврата"], answer: ["deal", "Пишу ответ"] };
function thinking() {
  const d = bubble("a yk work", `<div class="work-pic"><img class="a" src="${m3d("search")}" alt="" width="200" height="136"><img class="b" src="${m3d("search")}" alt="" width="200" height="136"></div>
    <div class="work-body"><b class="work-t">${S.llm ? "Енот работает над запросом" : "Ищу по каталогам"}</b><ol class="work-steps"></ol><span class="work-time muted small"></span></div>`);
  d.setAttribute("aria-live", "polite");
  const pic = d.querySelector(".work-pic"), list = d.querySelector(".work-steps"), time = d.querySelector(".work-time");
  let cur = "search", front = "a", real = [], changed = Date.now();
  const show = (state) => { if (M3D[state] === M3D[cur]) { cur = state; return; } cur = state; const back = front === "a" ? "b" : "a";
    const img = pic.querySelector("." + back); img.src = m3d(state); pic.dataset.s = state;
    img.onload = () => { pic.classList.toggle("flip", back === "b"); front = back; }; };
  // shown steps = what the server reported; after a quiet pause behind a tool call the model is writing the answer
  const setSteps = (steps) => {
    if (steps.join() !== real.join()) { real = steps.slice(); changed = Date.now(); }
    const all = S.llm ? ["understand", ...real] : ["find_offers"];
    if (S.llm && real.length && Date.now() - changed > 2500) all.push("answer");
    const keys = [...list.children].map((li) => li.dataset.k);
    if (keys.join() !== all.join()) {
      list.textContent = "";
      all.forEach((k) => { const li = document.createElement("li"); li.dataset.k = k; li.textContent = (STEP[k] || ["search", "Работаю с каталогом"])[1]; list.appendChild(li); });
    }
    [...list.children].forEach((li, i) => li.classList.toggle("done", i < all.length - 1));
    const last = all.at(-1); show(last === "answer" ? "answer" : (STEP[last] || STEP.find_offers)[0]);
    buddy("look_around", (STEP[last] || ["", "Ищу по магазинам"])[1]);
  };
  setSteps([]);
  const t0 = Date.now(); let stopped = false, busy = false;
  const tick = async () => {
    if (stopped || !d.isConnected) { clearInterval(iv); return; }
    const s = Math.round((Date.now() - t0) / 1000);
    time.textContent = S.llm ? (S.provider === "local" ? `${s} с · ИИ на нашем сервере, данные не уходят наружу` : `${s} с`) : "";
    if (S.llm && !busy) { busy = true; try { const p = await api(`/api/chat/${S.sid}/progress`); if (p.running) setSteps(p.steps); } catch (e) { /* progress is optional */ } busy = false; }
    else if (S.llm) setSteps(real);
  };
  const iv = setInterval(tick, 900); tick();
  d.stop = () => { stopped = true; clearInterval(iv); };
  return d;
}
function scrollEnd() { requestAnimationFrame(() => { const last = $("#convo").lastElementChild; if (last) last.scrollIntoView({ behavior: "smooth", block: last.offsetHeight > innerHeight * .7 ? "start" : "end" }); }); }

function parsePrice(q) {
  const m = q.replace(/(\d)\s(?=\d{3}\b)/g, "$1").match(/(?:до|дешевле|не дороже)\s*(\d+(?:[.,]\d+)?)\s*(к|тыс)?/i);
  if (!m) return null; let v = parseFloat(m[1].replace(",", ".")); if (m[2]) v *= 1000; return v;
}
/* Place named in the phrase: «рядом с Сипайлово», «в районе Черниковки», «в Уфе», «в Башкортостане». */
const PLACE_RE = /(?:рядом\s+с|около|возле|недалеко\s+от|в\s+районе|в\s+регионе|в\s+городе|в\s+микрорайоне|микрорайон[еа]?|район[еа]?)\s+([А-ЯЁA-Z][а-яёa-z-]+(?:\s+[А-ЯЁ][а-яё-]+)?)|(?:^|\s)(?:в|во)\s+([А-ЯЁ][а-яё-]+(?:е|и|ах|у))(?=[\s,.!?]|$)/gu;
/* The most specific place wins: a district («район Сипайлово», «рядом с …») over a city or region («в Уфе»). */
function placeFromText(q) {
  const all = [...q.matchAll(PLACE_RE)];
  const district = all.find((m) => m[1]), city = all.find((m) => m[2]);
  const parts = [district?.[1], city?.[2]].filter(Boolean).map((x) => x.trim());
  return parts.join(", ").slice(0, 80);
}
function cleanQuery(q) {
  q = q.replace(PLACE_RE, " ").replace(/^[\s,.!]*енот[\s,.!:—-]*/i, " ")
    .replace(/(?:по\s+)?(?:самой\s+|самую\s+)?(?:низк|минимальн|лучш|выгодн)\S*\s+цен\S*/gi, " ")
    .replace(/(^|\s)(?:найди|найти|подбери|покажи|поищи|ищи|мне|пожалуйста|я)(?=\s|$)/gi, " ");
  return q.replace(/(\d)\s(?=\d{3}\b)/g, "$1").replace(/(?:до|дешевле|не дороже)\s*[\d.,]+\s*(к|тыс\.?|₽|руб\.?|р\.?)?/gi, " ")
    .replace(/[?!.,₽]/g, " ").replace(/(^|\s)(где|купить|найди|нужен|нужна|хочу|самый|подешевле|дешевле|с самовывозом|с доставкой)(?=\s|$)/gi, " ").replace(/\s+/g, " ").trim();
}

async function send(text, opts = {}) {
  text = text.trim(); if (!text || S.busy) return "";
  let reply = "";
  if (opts.remember !== false) rememberLocal(text);
  rememberDialog(text);
  S.busy = true; $("#sendBtn").disabled = true; $("#home").hidden = true; document.body.classList.add("chatting"); S.lastQuery = text;
  if (opts.echo !== false) bubble("u", esc(text));
  const wait = thinking(); scrollEnd(); buddy("look_around", S.llm ? "Понимаю задачу" : "Ищу по каталогам");
  try {
    if (S.llm) {
      const r = await api(`/api/chat/${S.sid}`, { method: "POST", body: JSON.stringify({ text, near: S.place || null, lang: window.LANG || "ru" }) });
      wait.stop(); wait.remove(); renderTurn(r.events.filter((e) => e.type !== "user"), false);
      const fin = r.events.filter((e) => e.type === "assistant").at(-1);
      reply = fin ? fin.text : (r.events.find((e) => e.type === "error")?.text || "");
    } else {
      const max = parsePrice(text);
      const list = basketItems(text);
      if (list.length >= 2) {
        const r = await tool("plan_basket", { items: list.map((q) => ({ query: q })), ...(max ? { budget: max } : {}) });
        wait.remove(); who();
        if (!r.ok) { bubble("e", esc(r.error.message)); return; }
        renderPlan(r.result); reply = planSummary(r.result);
        return reply;
      }
      const near = placeFromText(text) || S.place;  // a place said in the phrase wins over the saved one
      const r = await tool("find_offers", { query: cleanQuery(text) || text, ...(max ? { max_price: max } : {}), limit_per_shop: 6,
        ...(near ? { near } : {}) });
      wait.remove(); who();
      if (!r.ok) { bubble("e", esc(r.error.message)); return; }
      S.results = flatten(r.result);
      S.sort = /дешевл|дешёв/i.test(text) ? "total" : "rel";
      const nShops = new Set(S.results.map((o) => o.shop_id)).size;
      if (S.results.length) bubble("a", `Нашёл ${plural(S.results.length, "предложение", "предложения", "предложений")} в ${plural(nShops, "магазине", "магазинах", "магазинах")}${max ? ` до ${rub(max)}` : ""}. Сначала самые подходящие; итог указан с учётом получения.`);
      renderResults();
      reply = fastSummary(S.results, r.result.near);
    }
  } catch (err) {
    reply = "Не получилось выполнить поиск: " + err.message;
    wait.stop?.(); wait.remove();
    const d = bubble("e", mascot("error", null, "sm") + esc(err.message) + ` <button class="btn btn-s btn-sm">Повторить</button>`);
    d.querySelector("button").onclick = () => { d.previousElementSibling?.remove(); d.remove(); send(text); };
  } finally { S.busy = false; $("#sendBtn").disabled = false; scrollEnd(); buddy(reply ? "talk" : "idle", "", 3200); }
  return reply;
}

const distText = (km) => (km < 0.5 ? "рядом, менее 0,5 км" : `в ${String(km).replace(".", ",")} км`);

/* A short spoken answer for fast (non-AI) search: computed from the results, not invented. */
function fastSummary(list, near) {
  const ok = (list || []).filter((o) => !soldOut(o) && o.total_with_cheapest_fulfillment);
  if (!ok.length) return "В подключённых магазинах такого товара не нашёл.";
  const best = [...ok].sort((a, b) => Number(a.total_with_cheapest_fulfillment) - Number(b.total_with_cheapest_fulfillment))[0];
  const km = (o) => (o.pickup_distance_km != null ? `, самовывоз ${distText(o.pickup_distance_km)}` : "");
  let s = `Дешевле всего: ${best.name} в магазине ${best.shop_name} за ${rub(best.total_with_cheapest_fulfillment)}${km(best)}.`;
  if (near?.found) {
    const close = ok.filter((o) => o.pickup_distance_km != null).sort((a, b) => a.pickup_distance_km - b.pickup_distance_km)[0];
    if (close && close !== best) s += ` Ближе всего к вам: ${close.shop_name}, ${rub(close.price)}${km(close)}.`;
  }
  return s + " Сравниваю только магазины, подключённые к Прилавку.";
}

/* ---------------- place (district) */
S.place = localStorage.getItem("prilavok_place") || "";
function renderPlace() { $("#placeText").textContent = S.place ? `Район: ${S.place}` : "Район для самовывоза"; }
function openPlace() { closeSheets(); $("#placeInput").value = S.place; openSheet("#placeSheet"); }
$("#placeSave").onclick = () => { S.place = $("#placeInput").value.trim().slice(0, 120); localStorage.setItem("prilavok_place", S.place); renderPlace(); closeSheets(); };
$("#placeClear").onclick = () => { S.place = ""; localStorage.removeItem("prilavok_place"); renderPlace(); closeSheets(); };
renderPlace();
window.voiceQuery = (text) => send(text);

/* ---------------- personal suggestions: recent views from the extension + own recent searches */
const HIST_KEY = "prilavok_recent";
const hist = () => { try { return JSON.parse(localStorage.getItem(HIST_KEY) || "[]"); } catch (e) { return []; } };
function rememberLocal(text) {
  const t = text.trim().slice(0, 120); if (t.length < 3) return;
  const h = hist().filter((x) => x.text.toLowerCase() !== t.toLowerCase());
  localStorage.setItem(HIST_KEY, JSON.stringify([{ text: t, ts: Date.now() }, ...h].slice(0, 6)));
}
const coreName = (name) => String(name).split(/[,(|;]/)[0].replace(/\s+/g, " ").trim().slice(0, 80);
const VERDICT_TAG = { cheaper_in_prilavok: (x) => `в Прилавке дешевле на ${rub(x.saving)}`, cheaper_here: () => "там цена хорошая",
  same_price: () => "цена как у нас", similar_only: () => "есть похожие", exact_out_of_stock: () => "у нас сейчас нет в наличии" };
window.addEventListener("message", (e) => {
  if (e.source !== window || e.origin !== location.origin || e.data?.source !== "prilavok-ext" || e.data.type !== "recent") return;
  S.ext = { enabled: !!e.data.enabled, items: (Array.isArray(e.data.items) ? e.data.items : [])
    .filter((i) => i && typeof i.name === "string" && Number(i.price) > 0).slice(0, 6) };
  renderSuggestions(); refreshRecs();
});
function renderSuggestions() {
  // No suggestions from the buyer's own past searches (the user asked for it): fixed example requests instead,
  // the same for everyone; i18n.js shows them in English on the English site. The extension block stays: it is opt-in.
  const ext = S.ext?.items || [], parts = [];
  if (ext.length) {
    parts.push(`<div class="sg" data-sg="extension"><div class="sg-h">Вы недавно смотрели <span class="badge b-n">из расширения Прилавка</span></div>
      ${ext.map((x, i) => `<button class="chip sg-c" type="button" data-ext="${i}"><b>${esc(coreName(x.name))}</b>
        <span>${rub(x.price)} · ${esc(x.domain || "")}${VERDICT_TAG[x.verdict] ? ` · <em>${esc(VERDICT_TAG[x.verdict](x))}</em>` : ""}</span></button>`).join("")}</div>`);
  }
  if (S.widget?.categories?.length) parts.push(`<div class="sg" data-sg="widget"><div class="sg-h">Что есть в магазине</div>${S.widget.categories.map((x) => `<button class="chip" type="button">${esc(x)}</button>`).join("")}</div>`);
  else parts.push(`<div class="sg" data-sg="examples"><div class="sg-h">Примеры запросов</div>${EXAMPLES.map((x) => `<button class="chip" type="button">${esc(x)}</button>`).join("")}</div>`);
  $("#examples").innerHTML = parts.join("");
  $("#msg").placeholder = S.widget?.categories?.[0] ? `Что ищете? Например: ${S.widget.categories[0].toLowerCase()}` : "Например: перфоратор для бетона до 10 000 ₽ с самовывозом";
}
/* ---------------- «Подбор для вас»: ranked on the server from this buyer's own history (app/recs) */
const RECS_KEY = "prilavok_recs", RECS_EXT_KEY = "prilavok_recs_ext";   // "off" → no recommendations; "1" → the extension list may be used
const recsOn = () => localStorage.getItem(RECS_KEY) !== "off";
const REASON = {
  similar: "Похоже на", similar_ext: "Похоже на то, что вы смотрели на другом сайте:", again: "Вы уже покупали:", goes_with: "Подойдёт к:",
  goes_with_search: "Пригодится, раз вы искали:", search: "Вы искали:", together: "Часто берут вместе с:", seen_view: "Вы недавно смотрели",
  seen_cart: "Вы добавляли в корзину", seen_ext: "Вы смотрели на другом сайте", discount: "Скидка магазина",
};
function recCard(o, i, place) {
  const r = o.reason || {}, fall = o.cheaper_by || 0;
  return `<article class="rc" data-rec="${esc(offerKey(o))}" data-place="${place}" data-pos="${i}" data-code="${esc(r.code)}" tabindex="0">
    <button type="button" class="rc-x" data-rec-hide aria-label="Не интересно" title="Не интересно">${ic("x")}</button>
    <p class="rc-why"><span>${esc(REASON[r.code] || "")}</span>${r.name ? ` <span data-noi18n>${esc(coreName(r.name))}</span>` : ""}</p>
    <b class="rc-nm" data-noi18n>${esc(o.name)}</b>
    <div class="rc-pr"><span class="price num">${rub(o.price)}</span>${o.oldprice ? ` <span class="old num">${rub(o.oldprice)}</span>` : ""}</div>
    ${fall ? `<span class="badge b-ok">${`подешевел на ${rub(fall)}`}</span>` : r.cheaper ? `<span class="badge b-ok">${`дешевле на ${rub(r.cheaper)}`}</span>` : ""}
    <span class="rc-shop"><span data-noi18n>${esc(o.shop_name)}</span>, <span>${esc(shortAvail(o.availability))}</span></span>
    <button type="button" class="btn btn-s btn-sm" data-rec-add>В корзину</button></article>`;
}
const recShelf = (title, list, place) => !list.length ? "" : `<div class="rs"><h2 class="rs-h">${title}</h2><div class="rs-row">${list.map((o, i) => recCard(o, i, place)).join("")}</div></div>`;
async function fetchRecs(extra = {}) {
  const useExt = localStorage.getItem(RECS_EXT_KEY) === "1";   // only name, price and time; the site's name never leaves the browser
  const ext = useExt ? (S.ext?.items || []).filter((x) => String(x.name).length >= 3).map((x) => ({ name: String(x.name).slice(0, 300), price: Number(x.price), ts: Math.max(0, Number(x.ts) / 1000 || 0) })) : [];
  const res = await api(`/api/recs/${S.sid}`, { method: "POST", body: JSON.stringify({ ext, cart: S.cart.slice(0, 50).map((c) => ({ shop_id: c.shop_id, offer_id: String(c.offer_id) })), ...extra }) });
  const all = [...res.again, ...res.for_you, ...res.deals], keys = new Set(all.map(offerKey));
  S.recs = [...all, ...(S.recs || []).filter((o) => !keys.has(offerKey(o)))].slice(0, 60);
  return res;
}
let recsTimer = 0, recsSeen = "";
function refreshRecs(ms = 900) { clearTimeout(recsTimer); recsTimer = setTimeout(renderRecs, ms); }
async function renderRecs() {
  const boxes = [$("#recs"), $("#recsBody")]; $("#recsBtn")?.setAttribute("aria-pressed", String(recsOn()));
  if (!recsOn()) { boxes.forEach((b) => { b.innerHTML = ""; }); boxes[0].hidden = true; $("#recsBody").innerHTML = `<p class="muted">Подбор выключен. Включить его можно в настройках кабинета.</p>`; return; }
  let r; try { r = await fetchRecs(); } catch (e) { return; }      // the shelf is a bonus: a failure must not disturb shopping
  const offer = S.ext?.items?.length && localStorage.getItem(RECS_EXT_KEY) !== "1"
    ? `<div class="rs-ext"><p><b>Учесть товары, которые вы смотрели на других сайтах?</b> <span>Названия, цены и время просмотра уйдут на сервер Прилавка только для подбора и там не сохранятся.</span></p><button type="button" class="btn btn-s btn-sm" data-recs-ext>Учесть просмотры</button></div>` : "";
  // a few cards make one shelf instead of two almost empty ones
  const personal = (place) => r.again.length + r.for_you.length <= 5 ? recShelf("Подбор для вас", [...r.again, ...r.for_you], place + ":mixed")
    : recShelf("Вернуться к товару", r.again, place + ":again") + recShelf("Вам может подойти", r.for_you, place + ":for_you");
  const html = (place) => personal(place) +
    recShelf("Сейчас со скидкой", r.deals, place + ":deals") + offer;
  const noted = (h) => h && `${h}<p class="rs-law">${REC_NOTICE}</p>`;
  boxes[0].innerHTML = noted(html("home")); boxes[0].hidden = !boxes[0].innerHTML;
  boxes[1].innerHTML = noted(html("sheet")) || `<p class="muted">Пока подбирать не из чего: посмотрите несколько товаров или найдите что-нибудь.</p>`;
  const n = r.again.length + r.for_you.length + r.deals.length, sig = [...r.again, ...r.for_you, ...r.deals].map(offerKey).join();
  if (n && !$("#home").hidden && sig !== recsSeen) { recsSeen = sig; track("rec_shown", { place: "home", again: r.again.length, for_you: r.for_you.length, deals: r.deals.length }); }
}
async function productRecs(o) {
  if (!recsOn()) return;
  let r; try { r = await fetchRecs({ focus: { shop_id: o.shop_id, offer_id: String(o.offer_id) }, limit: 12 }); } catch (e) { return; }
  const box = $("#productRecs"); if (!box || !r.for_you.length) return;
  box.innerHTML = recShelf("К этому товару", r.for_you, "product") + `<p class="rs-law">${REC_NOTICE}</p>`; box.hidden = false;
  track("rec_shown", { place: "product", for_you: r.for_you.length });
}
document.addEventListener("click", async (e) => {
  if (e.target.closest("[data-recs-ext]")) { localStorage.setItem(RECS_EXT_KEY, "1"); refreshRecs(0); return; }
  if (e.target.closest("#recsBtn")) { localStorage.setItem(RECS_KEY, recsOn() ? "off" : "on"); refreshRecs(0); return; }
  const c = e.target.closest("[data-rec]"); if (!c) return;
  const o = findOffer(c.dataset.rec); if (!o) return;
  const info = { shop_id: o.shop_id, offer_id: String(o.offer_id), place: c.dataset.place, pos: Number(c.dataset.pos), code: c.dataset.code };
  if (e.target.closest("[data-rec-hide]")) {
    try { await api("/api/events", { method: "POST", body: JSON.stringify({ name: "rec_hidden", session_id: S.sid, props: info }) }); } catch (err) { toast("Не удалось скрыть, попробуйте ещё раз", "err"); return; }
    $$(`[data-rec="${CSS.escape(c.dataset.rec)}"]`).forEach((x) => x.remove()); toast("Больше не покажем этот товар"); refreshRecs(300); return;
  }
  if (e.target.closest("[data-rec-add]")) { track("rec_cart_added", info); await addFresh(o.shop_id, o.offer_id); return; }
  track("rec_clicked", info); openProduct(o);
});
document.addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target.matches?.("[data-rec]")) e.target.click(); });

/* A product seen on another site: deterministic price check (same as the extension), then the usual search. */
async function checkSeen(name, price, domain) {
  if (S.busy) return;
  $("#home").hidden = true; document.body.classList.add("chatting");
  bubble("u", esc(`${coreName(name)} — видел за ${rub(price)}${domain ? " на " + domain : ""}`));
  try {
    const r = await api("/api/ext/check", { method: "POST", body: JSON.stringify({ name, price: Number(price), currency: "RUB" }) });
    const d = bubble("a", `<b>Проверка цены:</b> ${esc(r.verdict.text)}<div class="muted small" style="margin-top:6px">${esc(r.scope)}</div>`);
    d.classList.add("pc"); d.dataset.verdict = r.verdict.code;
  } catch (err) { bubble("e", esc(err.message)); }
  await send(coreName(name), { echo: false, remember: false });
}
async function openFromLink() {
  const qp = new URLSearchParams(location.search), q = (qp.get("q") || "").slice(0, 300);
  const add = qp.get("add"), ord = qp.get("order");
  if (ord && /^PR-[0-9A-F]{8}$/.test(ord)) {  // from a Telegram notification
    history.replaceState(null, "", location.pathname);
    try { await showOrder(ord); if (isMobile()) openSheet("#cartSheet"); } catch (e) { toast("Заказ не найден в этом аккаунте", "warn"); }
    return;
  }
  if (add && /^[\w.-]{1,80}\|[^|]{1,120}$/.test(add)) {  // «В корзину» from the browser extension: shop_id|offer_id
    history.replaceState(null, "", location.pathname);
    const [shop_id, offer_id] = add.split("|");
    track("ext_add_to_cart", {});
    if (await addFresh(shop_id, offer_id)) { if (isMobile()) openSheet("#cartSheet"); }
    return;
  }
  if (!q) return;
  const seen = Number(qp.get("seen")) || null;
  history.replaceState(null, "", location.pathname);
  if (qp.get("from") === "ext") track("ext_opened_prilavok", { with_price: !!seen });
  if (seen) await checkSeen(q, seen, null); else await send(q);
}

/* ---------------- results */
function sorted(list) {
  const t = (o) => Number(o.total_with_cheapest_fulfillment ?? 1e12);
  const by = { rel: (a, b) => (a.relevance_rank || 99) - (b.relevance_rank || 99), total: (a, b) => t(a) - t(b), price: (a, b) => a.price - b.price, discount: (a, b) => (b.discount_pct || 0) - (a.discount_pct || 0) }[S.sort];
  return list.filter((o) => !S.inStock || inStock(o)).sort(by);
}
function card(o) {
  const inCmp = S.cmp.some((c) => offerKey(c) === offerKey(o));
  const stock = inStock(o) ? "b-ok" : /^нет/.test(o.availability) ? "b-err" : "b-warn";
  const ch = o.cheapest_fulfillment === "pickup" ? "с самовывозом" : "с доставкой";
  return `<article class="oc" data-key="${esc(offerKey(o))}" tabindex="0">
    <div class="shop"><span>${esc(o.shop_name)}</span><span class="badge ${stock}">${esc(shortAvail(o.availability))}</span></div>
    <div class="nm">${esc(o.name)}</div>
    <div><span class="price num">${rub(o.price)}</span> ${o.oldprice ? `<span class="old num">${rub(o.oldprice)}</span> <span class="badge b-sale">−${o.discount_pct}%</span>` : ""}</div>
    <div class="tot num">${o.total_with_cheapest_fulfillment ? `Итого <b>${rub(o.total_with_cheapest_fulfillment)}</b> ${ch}` : "Способ получения уточнит магазин"}</div>
    ${o.pickup_distance_km != null ? `<div class="dist">${ic("pin")} самовывоз ${distText(o.pickup_distance_km)} · ${esc(o.pickup_address || "")}</div>` : ""}
    <label class="cmpchk" data-stop><input type="checkbox" data-cmp ${inCmp ? "checked" : ""}> Сравнить</label>
    <div class="acts"><button class="btn btn-s btn-sm" data-act="view">Подробнее</button>${soldOut(o) ? `<button class="btn btn-s btn-sm" disabled>Нет в наличии</button>` : `<button class="btn btn-p btn-sm" data-act="add">В корзину</button>`}</div>
  </article>`;
}
function renderResults() {
  const list = S.results || [];
  const wrap = document.createElement("section"); wrap.className = "results";
  if (!list.length) {
    wrap.innerHTML = `<div class="state card pad"><div class="ico">${ic("search")}</div><b>Ничего не нашлось</b><p class="muted">Попробуйте проще: «перфоратор», «бур 8 мм» или уберите ограничение по цене. Сейчас подключено ${plural(S.shops.length, "магазин", "магазина", "магазинов")}, ассортимент пока небольшой.</p></div>`;
  } else {
    wrap.innerHTML = `<div class="res-h"><b>${plural(list.length, "предложение", "предложения", "предложений")}</b>
      <button class="chip ${S.sort === "rel" ? "on" : ""}" data-sort="rel">Подходящие</button>
      <button class="chip ${S.sort === "total" ? "on" : ""}" data-sort="total">Дешевле с получением</button>
      <button class="chip ${S.sort === "price" ? "on" : ""}" data-sort="price">По цене товара</button>
      <button class="chip ${S.sort === "discount" ? "on" : ""}" data-sort="discount">Со скидкой</button>
      <button class="chip ${S.inStock ? "on" : ""}" data-stock>В наличии</button></div>
      <div class="ogrid">${sorted(list).map(card).join("")}</div>
      <div class="rate"><span>Подходят ли результаты?</span>${[1, 2, 3, 4, 5].map((n) => `<button type="button" data-r="${n}" aria-label="Оценка ${n}">${n}</button>`).join("")}</div>`;
  }
  wrap._list = list;
  $("#convo").appendChild(wrap);
}
function findOffer(key) {
  for (const src of [S.results || [], S.cmp, S.cmpCache, S.recs || [], S.cart]) { const o = src.find((x) => offerKey(x) === key); if (o) return o; }
  return null;
}
document.addEventListener("click", (e) => {
  const res = e.target.closest(".results"); if (!res) return;
  const list = res._list || S.results || [];
  const sortBtn = e.target.closest("[data-sort]"), stockBtn = e.target.closest("[data-stock]"), rate = e.target.closest("[data-r]");
  if (sortBtn || stockBtn) {
    if (sortBtn) S.sort = sortBtn.dataset.sort; else S.inStock = !S.inStock;
    res.querySelector(".ogrid").innerHTML = sorted(list).map(card).join("");
    res.querySelectorAll("[data-sort]").forEach((b) => b.classList.toggle("on", b.dataset.sort === S.sort));
    res.querySelector("[data-stock]").classList.toggle("on", S.inStock); return;
  }
  if (rate) {
    rate.parentElement.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b === rate));
    track("relevance_rated", { score: Number(rate.dataset.r), results: list.length, query: S.lastQuery.slice(0, 120) });
    toast("Спасибо! Это помогает улучшать поиск"); return;
  }
  const c = e.target.closest(".oc"); if (!c || e.target.closest("[data-stop]")) return;
  const o = list.find((x) => offerKey(x) === c.dataset.key) || findOffer(c.dataset.key);
  const act = e.target.closest("[data-act]")?.dataset.act;
  if (act === "add") addToCart(o); else openProduct(o);
});
document.addEventListener("change", (e) => {
  if (!e.target.matches("[data-cmp]")) return;
  const key = e.target.closest(".oc").dataset.key; const o = findOffer(key);
  if (e.target.checked) {
    if (S.cmp.length >= 4) { e.target.checked = false; toast("Сравнить можно до 4 предложений", "warn"); return; }
    if (!S.cmp.some((x) => offerKey(x) === key)) S.cmp.push(o);
  } else S.cmp = S.cmp.filter((x) => offerKey(x) !== key);
  $$(`.oc[data-key="${CSS.escape(key)}"] [data-cmp]`).forEach((c) => (c.checked = e.target.checked));
  renderCmpBar();
});
document.addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target.classList?.contains("oc")) openProduct(findOffer(e.target.dataset.key)); });

/* ---------------- product sheet */
async function openProduct(o) {
  if (!o) return;
  track("offer_viewed", { shop_id: o.shop_id, offer_id: o.offer_id, price: Number(o.price) });
  rememberLocal(o.name); renderSuggestions(); refreshRecs();
  const f = o.fulfillment || {};
  $("#productBody").innerHTML = `<div class="pp">
    <div class="muted small">${esc(o.shop_name)}${o.vendor ? " · " + esc(o.vendor) : ""}</div>
    <h2 style="margin:0">${esc(o.name)}</h2>
    <div><span class="price num">${rub(o.price)}</span> ${o.oldprice ? `<span class="old num">${rub(o.oldprice)}</span> <span class="badge b-sale">−${o.discount_pct}%</span>` : ""}</div>
    <div class="card pad"><b>Как получить</b>
      <div class="brk"><div class="row"><span>Самовывоз</span><span class="sp"></span><span class="num">${fulText(f.pickup)}</span></div>
      <div class="row"><span>Доставка</span><span class="sp"></span><span class="num">${fulText(f.delivery)}</span></div></div>
      <p class="muted small" style="margin:8px 0 0">Условия взяты из каталога магазина. Окончательную сумму магазин фиксирует при оформлении, при оплате она не меняется.</p></div>
    <div class="row"><span class="badge ${inStock(o) ? "b-ok" : "b-warn"}">${esc(o.availability)}</span><span class="muted small" id="actual">проверяю актуальность…</span></div>
    ${Object.keys(o.params || {}).length ? `<dl class="params">${Object.entries(o.params).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("")}</dl>` : ""}
    ${o.untrusted_description ? `<div class="seller"><b>Описание от продавца</b>${esc(o.untrusted_description)}</div>` : ""}
    ${o.url && /^https?:\/\//.test(o.url) ? `<a class="small" href="${esc(o.url)}" target="_blank" rel="noopener nofollow">Страница товара в магазине ↗</a>` : ""}
    <div class="recs" id="productRecs" hidden></div>
  </div>`;
  productRecs(o);
  $("#productFoot").innerHTML = (soldOut(o) ? `<button class="btn btn-s btn-block btn-lg" disabled>Нет в наличии в этом магазине</button>` : `<button class="btn btn-p btn-block btn-lg" id="pAdd">В корзину · ${rub(o.price)}</button>`) +
    `<button class="btn btn-g btn-block" id="pWatch" style="margin-top:6px">${ic("watch")} Купить, когда подешевеет</button>`;
  if ($("#pAdd")) $("#pAdd").onclick = () => { addToCart(o); closeSheets(); };
  $("#pWatch").onclick = () => openWatch(o);
  openSheet("#productSheet");
  try {
    const r = await tool("actualize", { shop_id: o.shop_id, offer_id: o.offer_id });
    const el = $("#actual"); if (!el) return;
    if (!r.ok) { el.textContent = "товар больше не продаётся в этом магазине"; el.style.color = "var(--err)"; return; }
    const cur = r.result.offer; const upd = r.result.catalog_updated_at ? ts(r.result.catalog_updated_at) : "—";
    el.textContent = Number(cur.price) !== Number(o.price) ? `цена изменилась: сейчас ${rub(cur.price)}` : `каталог магазина обновлён ${upd}`;
  } catch (err) { /* informational only */ }
}

/* ---------------- compare */
function renderCmpBar() {
  $("#cmpBar").hidden = !S.cmp.length;
  $("#cmpText").textContent = S.cmp.length < 2 ? "Выберите ещё хотя бы одно" : `Выбрано для сравнения: ${S.cmp.length}`;
  $("#cmpOpen").disabled = S.cmp.length < 2;
}
$("#cmpClear").onclick = () => { S.cmp = []; $$("[data-cmp]").forEach((c) => (c.checked = false)); renderCmpBar(); };
$("#cmpOpen").onclick = async () => {
  track("compare_opened", { n: S.cmp.length, shops: new Set(S.cmp.map((o) => o.shop_id)).size });
  $("#compareBody").innerHTML = `<div class="skel" style="height:220px"></div>`; openSheet("#compareSheet");
  try {
    const r = await tool("compare_offers", { items: S.cmp.map((o) => ({ shop_id: o.shop_id, offer_id: o.offer_id })) });
    if (r.ok) S.cmpCache = r.result.offers;
    $("#compareBody").innerHTML = r.ok ? compareTable(r.result) : `<div class="callout err">${esc(r.error.message)}</div>`;
  } catch (err) { $("#compareBody").innerHTML = `<div class="callout err">${esc(err.message)}</div>`; }
};
function compareTable(r) {
  const best = r.best; const isBest = (o) => o.shop_id === best.shop_id && o.offer_id === best.offer_id;
  const rows = [["Магазин", (o) => esc(o.shop_name)], ["Цена", (o) => rub(o.price)],
    ["Скидка", (o) => (o.oldprice ? `−${o.discount_pct}% <span class="old">${rub(o.oldprice)}</span>` : "—")],
    ["Самовывоз", (o) => fulText(o.fulfillment.pickup)], ["Доставка", (o) => fulText(o.fulfillment.delivery)],
    ["Наличие", (o) => esc(shortAvail(o.availability))],
    ["Итого с получением", (o) => `<b>${rub(o.total_with_cheapest_fulfillment)}</b>`]];
  const bestO = r.offers.find(isBest);
  const sp = r.specs || { rows: [] }, v = sp.verdict;
  const specRows = sp.rows.length ? `<tr class="sec"><th colspan="${r.offers.length + 1}">Характеристики — по данным магазинов</th></tr>` +
    sp.rows.map((x) => `<tr><th>${esc(x.key)}${x.better ? `<span class="hint">${x.better === "more" ? "больше — лучше" : "меньше — лучше"}</span>` : ""}</th>${
      x.values.map((val, i) => `<td class="${x.best.includes(i) ? "win" : ""}">${val == null ? `<span class="muted small">нет в данных магазина</span>` : esc(val)}</td>`).join("")}</tr>`).join("") : "";
  const specWinner = v && v.index != null ? r.offers[v.index] : null;
  const verdicts = `<div class="cmp-v">${Number(r.saving_vs_most_expensive) > 0 ? `<div class="callout ok">Дешевле с учётом получения — <b>${esc(bestO.shop_name)}</b>: на ${rub(r.saving_vs_most_expensive)} меньше самого дорогого варианта.</div>` : ""}
    ${v ? `<div class="callout info">${esc(v.text)}${specWinner && !isBest(specWinner) ? " Самый дешёвый и самый мощный — разные товары: выбирайте, что важнее для вашей задачи." : specWinner ? " Это же предложение и самое выгодное." : ""}</div>`
      : sp.rows.length ? "" : `<div class="callout info">Магазины не передали характеристики этих товаров — сравниваем только цену и получение.</div>`}</div>`;
  return `${verdicts}
  <div style="overflow-x:auto"><table class="tbl"><thead><tr><th></th>${r.offers.map((o) => `<th class="${isBest(o) ? "best" : ""}">${esc(o.name)}${isBest(o) ? ` <span class="badge b-ok">выгоднее</span>` : ""}</th>`).join("")}</tr></thead>
  <tbody>${rows.map(([h, f]) => `<tr><th>${h}</th>${r.offers.map((o) => `<td class="num ${isBest(o) ? "best" : ""}">${f(o)}</td>`).join("")}</tr>`).join("")}${specRows}
  <tr><th></th>${r.offers.map((o) => `<td class="${isBest(o) ? "best" : ""}">${soldOut(o) ? `<span class="muted small">нет в наличии</span>` : `<button class="btn ${isBest(o) ? "btn-p" : "btn-s"} btn-sm" data-cadd="${esc(offerKey(o))}">В корзину</button>`}</td>`).join("")}</tr></tbody></table></div>
  <p class="muted small">${esc(r.note)}</p>`;
}
function renderCompareInline(r) { S.cmpCache = r.offers; const d = document.createElement("div"); d.className = "card pad"; d.innerHTML = compareTable(r); $("#convo").appendChild(d); }
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-cadd]"); if (!b) return;
  const o = S.cmpCache.find((x) => offerKey(x) === b.dataset.cadd) || findOffer(b.dataset.cadd);
  if (o) { addToCart(o); closeSheets(); }
});

/* ---------------- cart */
function addToCart(o) {
  buddy("happy_bounce", "Добавил в корзину", 2200);
  if (!o) return;
  if (soldOut(o)) { toast("Этого товара нет в наличии", "warn"); return; }
  const ex = S.cart.find((x) => offerKey(x) === offerKey(o));
  if (ex) ex.quantity = Math.min(10, ex.quantity + 1);
  else S.cart.push({ shop_id: o.shop_id, shop_name: o.shop_name, offer_id: o.offer_id, name: o.name, price: o.price, oldprice: o.oldprice, quantity: 1 });
  saveCart(); delete S.quotes[o.shop_id]; renderCart();
  track("cart_added", { shop_id: o.shop_id, offer_id: o.offer_id, price: Number(o.price) }); refreshRecs();
  toast("Добавлено в корзину", "ok");
}
function groups() {
  const g = {}; S.cart.forEach((i) => (g[i.shop_id] ||= { shop_id: i.shop_id, shop_name: i.shop_name, items: [] }).items.push(i)); return Object.values(g);
}
async function quoteFor(g) {
  try {
    const r = await tool("quote_delivery", { shop_id: g.shop_id, offer_ids: g.items.map((i) => i.offer_id) });
    S.quotes[g.shop_id] = r.ok ? r.result : { error: r.error.message };
  } catch (err) { S.quotes[g.shop_id] = { error: err.message }; }
}
function selOf(shopId) {
  const t = S.quotes[shopId]?.terms || {}; const s = S.ful[shopId] || {};
  let type = s.type || (t.pickup?.available ? "pickup" : "delivery");
  if (t[type] && !t[type].available) type = type === "pickup" ? "delivery" : "pickup";
  return { type, address: s.address || "" };
}
function groupHtml(g, q) {
  const sub = g.items.reduce((a, i) => a + Number(i.price) * i.quantity, 0);
  const disc = g.items.reduce((a, i) => a + (i.oldprice ? (Number(i.oldprice) - Number(i.price)) * i.quantity : 0), 0);
  const t = q?.terms || {}; const sel = selOf(g.shop_id);
  const opt = (k, title) => { const f = t[k]; const dis = !f?.available;
    return `<label class="opt ${dis ? "dis" : ""}"><input type="radio" name="ful-${esc(g.shop_id)}" value="${k}" data-ful="${esc(g.shop_id)}" ${sel.type === k && !dis ? "checked" : ""} ${dis ? "disabled" : ""}>
      <span><b>${title}</b> · <span class="num">${fulText(f)}</span><br><span class="muted small">${k === "pickup" ? esc(q?.pickup_address || f?.note || "адрес подтвердит магазин") : esc(f?.note || "по правилам магазина")}</span></span></label>`; };
  const fc = t[sel.type]?.available ? Number(t[sel.type].cost) : 0;
  return `<section class="card grp">
    <div class="grp-h"><b>${esc(g.shop_name)}</b>${S.shops.find((s) => s.shop_id === g.shop_id && s.payment_mode === "simulator") ? `<span class="badge b-sim" title="Оплата в симуляторе, деньги не списываются">демо-оплата</span>` : `<span class="badge b-ok" title="Оплата на странице ЮKassa этого магазина">ЮKassa</span>`}<span class="muted small">${plural(g.items.length, "товар", "товара", "товаров")}</span></div>
    ${g.items.map((i) => `<div class="ci"><span class="nm">${esc(i.name)}</span><span class="num">${rub(Number(i.price) * i.quantity)}</span>
      <span class="step"><button type="button" data-q="-1" data-k="${esc(offerKey(i))}" aria-label="Меньше">−</button><span>${i.quantity}</span><button type="button" data-q="1" data-k="${esc(offerKey(i))}" aria-label="Больше">+</button></span>
      <button class="btn btn-g btn-sm" data-rm="${esc(offerKey(i))}">Убрать</button></div>`).join("")}
    ${!q ? `<div class="skel" style="height:90px;margin-top:12px"></div>` : q.error ? `<div class="callout err">${esc(q.error)}</div>` : `<div class="ful">${opt("pickup", "Самовывоз")}${opt("delivery", "Доставка")}</div>
    ${sel.type === "delivery" ? `<div class="field"><label class="small muted">Адрес доставки</label><input class="input" data-addr="${esc(g.shop_id)}" value="${esc(sel.address)}" placeholder="Город, улица, дом, квартира" autocomplete="street-address"></div>` : ""}`}
    <div class="brk num"><div class="row"><span>Товары</span><span class="sp"></span><span>${rub(sub + disc)}</span></div>
      ${disc ? `<div class="row" style="color:var(--ok)"><span>Скидка магазина</span><span class="sp"></span><span>−${rub(disc)}</span></div>` : ""}
      <div class="row"><span>${sel.type === "delivery" ? "Доставка" : "Самовывоз"}</span><span class="sp"></span><span>${fc ? rub(fc) : "0 ₽"}</span></div>
      <div class="row total"><b>Предварительно</b><span class="sp"></span><b>${rub(sub + fc)}</b></div></div>
    ${needsReceipt(g.shop_id) ? `<div class="field" style="margin-top:10px"><label class="small muted">Почта или телефон для чека (54-ФЗ)</label>
      <input class="input" data-contact value="${esc(localStorage.getItem("prilavok_contact") || "")}" placeholder="name@example.ru или +7 900 000-00-00" autocomplete="email"></div>` : ""}
    <button class="btn btn-p btn-block" style="margin-top:12px" data-checkout="${esc(g.shop_id)}" ${!q || q.error ? "disabled" : ""}>Оформить в «${esc(g.shop_name)}»</button>
    <p class="muted small" style="margin:8px 0 0">Магазин пересчитает и зафиксирует сумму, дальше она не изменится.</p>
  </section>`;
}
let rendering = false;
async function renderCart() {
  const gs = groups(); const n = S.cart.reduce((a, i) => a + i.quantity, 0);
  $("#cartCnt").hidden = !n; $("#cartCnt").textContent = n;
  const total = S.cart.reduce((a, i) => a + Number(i.price) * i.quantity, 0);
  $("#fab").hidden = !n && !S.order; $("#fab").textContent = S.order && !n ? "Мой заказ" : `Корзина · ${n} · ${rub(total)}`;
  const body = gs.length ? `<div class="cart-h"><h2>Корзина</h2><span class="muted small">${plural(gs.length, "магазин", "магазина", "магазинов")}</span></div>` +
    (gs.length > 1 ? `<p class="muted small">Каждый магазин оформляет и принимает оплату отдельно: это разные продавцы.</p>` : "") +
    gs.map((g) => groupHtml(g, S.quotes[g.shop_id])).join("") :
    "";
  const had = document.body.classList.contains("has-cart");
  document.body.classList.toggle("has-cart", !!(gs.length || S.order));
  if (!had && (gs.length || S.order)) { const c = $(".cart-col"); c.classList.remove("arrive"); void c.offsetWidth; c.classList.add("arrive"); }
  $("#stCart") && ($("#stCart").textContent = n);
  const html = (S.order ? orderPanel(S.order) : "") + body;
  const active = document.activeElement?.dataset?.addr;
  $("#cartCol").innerHTML = html; $("#cartSheetBody").innerHTML = html;
  if (active) { const el = $$(`[data-addr="${CSS.escape(active)}"]`).find((x) => x.offsetParent); if (el) { el.focus(); el.setSelectionRange(el.value.length, el.value.length); } }
  if (rendering) return;
  const missing = gs.filter((g) => !S.quotes[g.shop_id]);
  if (missing.length) { rendering = true; await Promise.all(missing.map(quoteFor)); rendering = false; renderCart(); }
}
document.addEventListener("click", async (e) => {
  const q = e.target.closest("[data-q]"), rm = e.target.closest("[data-rm]"), co = e.target.closest("[data-checkout]");
  if (q) { const i = S.cart.find((x) => offerKey(x) === q.dataset.k); i.quantity = Math.max(1, Math.min(10, i.quantity + Number(q.dataset.q))); delete S.quotes[i.shop_id]; saveCart(); renderCart(); }
  if (rm) { const i = S.cart.find((x) => offerKey(x) === rm.dataset.rm); S.cart = S.cart.filter((x) => x !== i); delete S.quotes[i.shop_id]; saveCart(); renderCart(); track("cart_removed", { shop_id: i.shop_id, offer_id: i.offer_id }); }
  if (co) checkout(co.dataset.checkout, co);
});
document.addEventListener("change", (e) => {
  if (e.target.matches("[data-ful]")) { const s = e.target.dataset.ful; S.ful[s] = { ...(S.ful[s] || {}), type: e.target.value }; saveCart(); renderCart(); }
});
const needsReceipt = (shopId) => !!S.shops.find((s) => s.shop_id === shopId)?.receipt?.enabled;
document.addEventListener("input", (e) => {
  if (e.target.matches("[data-contact]")) $$("[data-contact]").forEach((x) => { if (x !== e.target) x.value = e.target.value; });
  if (e.target.matches("[data-addr]")) {
    const s = e.target.dataset.addr; S.ful[s] = { ...(S.ful[s] || { type: "delivery" }), address: e.target.value }; saveCart();
    $$(`[data-addr="${CSS.escape(s)}"]`).forEach((x) => { if (x !== e.target) x.value = e.target.value; });
  }
});

/* ---------------- checkout & payment */
async function checkout(shopId, btn) {
  const g = groups().find((x) => x.shop_id === shopId); const sel = selOf(shopId);
  if (sel.type === "delivery" && sel.address.trim().length < 5) { toast("Укажите адрес доставки", "err"); $$(`[data-addr="${CSS.escape(shopId)}"]`).find((x) => x.offsetParent)?.focus(); return; }
  btn.disabled = true; btn.innerHTML = `<span class="dots">Магазин считает сумму</span>`;
  let r;
  try {
    const contact = needsReceipt(shopId) ? ($$("[data-contact]").find((x) => x.offsetParent)?.value || "").trim() : "";
    if (needsReceipt(shopId) && !contact) { btn.disabled = false; btn.textContent = `Оформить в «${g.shop_name}»`; toast("Укажите почту или телефон для чека", "err"); return; }
    if (contact) localStorage.setItem("prilavok_contact", contact);
    r = await tool("checkout", { shop_id: shopId, items: g.items.map((i) => ({ offer_id: i.offer_id, quantity: i.quantity })),
      fulfillment: sel.type, ...(sel.type === "delivery" ? { address: sel.address.trim() } : {}), ...(contact ? { contact } : {}) });
  } catch (err) { r = { ok: false, error: { message: err.message } }; }
  if (!r.ok) { btn.disabled = false; btn.textContent = "Оформить ещё раз"; toast(r.error.message, "err"); return; }
  S.cart = S.cart.filter((i) => i.shop_id !== shopId); delete S.quotes[shopId]; saveCart();
  setOrder(r.result); renderCart(); if (isMobile()) openSheet("#cartSheet"); else $("#cartCol").scrollTo({ top: 0, behavior: "smooth" });
}
function setOrder(o) { if (S.order?.order_id !== o.order_id) S.why = null; S.order = o; const ids = JSON.parse(localStorage.getItem("prilavok_orders") || "[]"); localStorage.setItem("prilavok_orders", JSON.stringify([o.order_id, ...ids.filter((x) => x !== o.order_id)].slice(0, 30))); }
const STEPS = ["Сумма зафиксирована", "Оплата", "Оплачено"];
function timeline(st) {
  const idx = { created: 1, payment_pending: 1, payment_failed: 1, on_hold: 1, price_changed: 1, paid: 3 }[st] ?? 1;
  const bad = ["payment_failed", "on_hold", "price_changed"].includes(st);
  const label1 = { payment_failed: "Оплата не прошла", on_hold: "На проверке у магазина", price_changed: "Цена изменилась", payment_pending: "Ждём оплату" }[st] || "Оплата";
  return `<ol class="tl">${STEPS.map((t, i) => `<li class="${i < idx ? "done" : i === idx ? (bad ? "fail" : "cur") : ""}"><span class="d"></span>${i === 1 ? label1 : t}</li>`).join("")}</ol>`;
}
function orderPanel(o) {
  const sim = o.payment_gateway !== "ЮKassa MCP";
  const f = o.fulfillment || {}; const att = (o.payment_attempts || []).at(-1);
  const bad = ["payment_failed", "on_hold", "price_changed", "cancelled"].includes(o.status);
  const head = `<div class="grp-h"><b>Заказ ${esc(o.order_id)}</b><span class="badge ${o.status === "paid" ? "b-ok" : bad ? "b-err" : "b-n"}">${esc(o.status_text.split(" (")[0])}</span></div>
    <div class="muted small">${esc(o.shop_name)} · ${f.type === "delivery" ? "доставка: " + esc(f.address || "") : "самовывоз" + (f.pickup?.address ? ": " + esc(f.pickup.address) : "")}</div>${timeline(o.status)}`;
  const lines = `<div class="brk num">${o.items.map((i) => `<div class="row"><span>${esc(i.name)} × ${i.quantity}</span><span class="sp"></span><span>${rub(Number(i.unit_price) * i.quantity)}</span></div>`).join("")}
    ${Number(o.discount) ? `<div class="row" style="color:var(--ok)"><span>Ваша выгода (скидка магазина)</span><span class="sp"></span><span>${rub(o.discount)}</span></div>` : ""}
    <div class="row"><span>${f.type === "delivery" ? "Доставка" : "Самовывоз"}</span><span class="sp"></span><span>${Number(o.delivery_cost) ? rub(o.delivery_cost) : "0 ₽"}</span></div>
    <div class="row total"><b>К оплате</b><span class="sp"></span><b>${rub(o.total)}</b></div></div>`;
  let act = "";
  if (o.status === "created" || o.status === "payment_failed") {
    act = `<div class="mandate" title="Код корзины ${esc(o.cart_hash)}">${ic("lock")} Сумму зафиксировал магазин. Помощник не может её изменить.</div>
      ${o.status === "payment_failed" ? `<div class="callout err" data-why>Оплата не прошла. Выясняю причину…</div>` : ""}
      ${payOptions(o, sim)}`;
  } else if (o.status === "payment_pending" && att?.kind === "invoice") {
    act = `<div class="callout info" style="margin-top:10px"><b>Счёт на ${rub(o.total)} выставлен.</b> Оплатить его можно на странице ЮKassa в течение 3 дней — самому или переслать ссылку тому, кто платит (например, бухгалтерии). Статус обновится сам.</div>
      <div class="paybox"><div class="copyrow"><input class="input" readonly value="${esc(att.confirmation_url)}" aria-label="Ссылка на счёт"><button class="btn btn-s btn-sm" data-copy="${esc(att.confirmation_url)}">Копировать</button></div>
      <a class="btn btn-s btn-block" href="${esc(att.confirmation_url)}" target="_blank" rel="noopener" data-open-pay>Открыть счёт</a>
      <button class="btn btn-g btn-block" data-check="${esc(o.order_id)}">Проверить оплату</button></div>`;
  } else if (o.status === "payment_pending") {
    act = `<div class="callout info" style="margin-top:10px">Ждём подтверждения оплаты от ${sim ? "симулятора" : "ЮKassa"}. Статус обновится сам.</div>
      <div class="paybox">${att?.confirmation_url ? `<a class="btn btn-s btn-block" href="${esc(att.confirmation_url)}" target="_blank" rel="noopener" data-open-pay>Открыть страницу оплаты ещё раз</a>` : ""}
      <button class="btn btn-g btn-block" data-check="${esc(o.order_id)}">Проверить сейчас</button></div>`;
  } else if (o.status === "paid") {
    act = `<div class="callout ok" style="margin-top:10px"><b>Оплачено.</b> ${sim ? "Статус подтвердил симулятор (демо, без денег)." : "Статус подтвердила ЮKassa магазина."} Магазин получил заказ.</div>
      ${!sim && o.receipt_to ? `<div class="callout info" data-receipt style="margin-top:8px">Чек (54-ФЗ) на ${esc(o.receipt_to)}: проверяю статус в ЮKassa…</div>` : ""}
      ${S.rated?.[o.order_id] ? "" : `<div class="card pad" data-csat-box style="margin-top:10px"><b>Как вам покупка через Прилавок?</b>
      <div class="rate" style="margin-top:8px">${[1, 2, 3, 4, 5].map((n) => `<button type="button" data-cs="${n}" aria-label="Оценка ${n}">${n}</button>`).join("")}</div>
      <label class="cmpchk" style="margin-top:8px"><input type="checkbox" data-reuse> Воспользуюсь снова</label></div>`}`;
  } else if (o.status === "on_hold") {
    act = `<div class="callout warn" style="margin-top:10px"><b>Заказ на проверке у магазина.</b> Банк или служба безопасности попросили проверку, поэтому автоматически повторять оплату мы не будем. Магазин свяжется с вами.</div>`;
  } else if (o.status === "price_changed") {
    act = `<div class="callout warn" style="margin-top:10px">Цена или наличие изменились после оформления. Старую сумму оплатить нельзя: найдите товар снова и оформите заказ по новой цене.</div>`;
  }
  if (["paid", "partially_refunded", "refunded"].includes(o.status)) {
    act += `<div data-returns="${esc(o.order_id)}" style="margin-top:8px"></div>
      ${o.status !== "refunded" ? `<button class="btn btn-s btn-block" style="margin-top:8px" data-return="${esc(o.order_id)}">Вернуть товар</button>` : ""}`;
    setTimeout(() => loadReturns(o.order_id), 0);
  }
  const ys = { created: "checkout", payment_pending: "payment", paid: "delivery", payment_failed: "error", on_hold: "error", price_changed: "error" }[o.status];
  return `<section class="card grp" style="border-color:var(--ai)">${ys ? mascot(ys, null, "sm") : ""}${head}${lines}${act}
    <button class="btn btn-g btn-sm" style="margin-top:8px" data-hide-order>Скрыть</button></section>`;
}
async function showOrder(orderId) {
  const o = await api(`/api/view/${S.sid}/order/${orderId}`); setOrder(o); await loadSaved(o); renderCart();
  if (o.status === "payment_failed") explain(o.order_id);
  if (o.status === "payment_pending") startPoll(o.order_id);
}
async function refreshOrder() {
  if (!S.order) return; let o;
  try { o = await api(`/api/view/${S.sid}/order/${S.order.order_id}`); } catch (e) { return; }
  const changed = o.status !== S.order.status || (o.payment_attempts || []).length !== (S.order.payment_attempts || []).length; S.order = o;
  if (!changed) return;
  renderCart();
  if (o.status !== "payment_pending") stopPoll();
  if (o.status === "paid") { toast("Оплата прошла", "ok"); showReceipt(o.order_id); buddy("happy_bounce", "Оплата прошла", 4000); }
  if (o.status === "payment_failed") explain(o.order_id);
}
function startPoll(id) {
  stopPoll(); let n = 0;
  S.poll = setInterval(async () => {
    if (++n > 240) stopPoll();
    // A real YooKassa shop may have no webhook to us configured: every 4th tick check the payment itself
    // (get_payment through the shop's MCP, read-only). The simulator notifies us directly.
    // 10 s for the first 2 min, then 30 s: saves the shop's MCP quota
    if (n % (n <= 48 ? 4 : 12) === 0 && S.order && String(S.order.payment_gateway || "").startsWith("ЮKassa")) { try { await tool("payment_finish", { order_id: id }); } catch (e) { /* next tick */ } }
    refreshOrder();
  }, 2500);
}
/* ---------------- returns: the buyer requests, the shop approves, YooKassa refunds (create_refund) */
async function loadReturns(orderId) {
  let r; try { r = await tool("returns_status", { order_id: orderId }); } catch (e) { return; }
  const list = r.ok ? r.result.returns : [];
  S.returns = S.returns || {}; S.returns[orderId] = list;
  $$(`[data-returns="${CSS.escape(orderId)}"]`).forEach((el) => (el.innerHTML = list.map((x) => `<div class="callout ${x.status === "succeeded" ? "ok" : ["rejected", "canceled", "failed"].includes(x.status) ? "err" : "info"}" style="margin-top:6px">
    <b>Возврат ${rub(x.amount)}</b> — ${esc(x.status_text)}<div class="small">${x.lines.map((l) => `${esc(l.name)} × ${l.quantity}`).join(", ")}${x.delivery ? " + доставка" : ""}${x.note ? " · " + esc(x.note) : ""}</div></div>`).join("")));
}
function openReturn(orderId) {
  const o = S.order && S.order.order_id === orderId ? S.order : null; if (!o) return;
  const taken = {};
  (S.returns?.[orderId] || []).filter((x) => !["rejected", "canceled", "failed"].includes(x.status))
    .forEach((x) => x.lines.forEach((l) => (taken[l.offer_id] = (taken[l.offer_id] || 0) + l.quantity)));
  const rows = o.items.map((i) => ({ ...i, left: i.quantity - (taken[i.offer_id] || 0) })).filter((i) => i.left > 0);
  if (!rows.length) { toast("Все товары уже возвращены или в заявке", "warn"); return; }
  $("#returnBody").innerHTML = `<p class="muted small">Выберите, что вернуть. Сумму посчитает магазин по ценам заказа; деньги вернутся на карту после одобрения магазином.</p>
    ${rows.map((i) => `<div class="ci"><span class="nm">${esc(i.name)}<br><span class="muted small">${rub(i.unit_price)} за шт.</span></span>
      <span class="step"><button type="button" data-rq="-1" data-o="${esc(i.offer_id)}">−</button><span data-rqv="${esc(i.offer_id)}" data-max="${i.left}">0</span><button type="button" data-rq="1" data-o="${esc(i.offer_id)}">+</button></span></div>`).join("")}
    <div class="field" style="margin-top:12px"><label class="small muted">Причина</label><input class="input" id="returnReason" maxlength="250" placeholder="Например: не подошёл размер"></div>
    <p class="muted small">При возврате всего заказа доставка тоже возвращается.</p>`;
  $("#returnFoot").innerHTML = `<button class="btn btn-p btn-block btn-lg" id="returnSend" data-order="${esc(orderId)}">Отправить заявку</button>`;
  openSheet("#returnSheet");
}
document.addEventListener("click", async (e) => {
  const rb = e.target.closest("[data-return]"); if (rb) { if (!S.returns?.[rb.dataset.return]) await loadReturns(rb.dataset.return); openReturn(rb.dataset.return); return; }
  const q = e.target.closest("[data-rq]");
  if (q) { const v = $(`[data-rqv="${CSS.escape(q.dataset.o)}"]`); v.textContent = Math.max(0, Math.min(Number(v.dataset.max), Number(v.textContent) + Number(q.dataset.rq))); return; }
  const send = e.target.closest("#returnSend");
  if (send) {
    const items = $$("[data-rqv]").map((v) => ({ offer_id: v.dataset.rqv, quantity: Number(v.textContent) })).filter((x) => x.quantity > 0);
    if (!items.length) { toast("Выберите хотя бы один товар", "err"); return; }
    send.disabled = true;
    const r = await tool("request_return", { order_id: send.dataset.order, items, reason: $("#returnReason").value.trim() });
    send.disabled = false;
    if (!r.ok) { toast(r.error.message, "err"); return; }
    closeSheets(); toast(`Заявка на возврат ${rub(r.result.amount)} отправлена магазину`, "ok"); loadReturns(send.dataset.order);
  }
});

async function showReceipt(orderId, tries = 0) {
  const el = () => $$("[data-receipt]");
  if (!el().length) return;
  let r; try { r = await tool("order_receipt", { order_id: orderId }); } catch (e) { r = null; }
  const rc = r?.ok ? r.result.receipts[0] : null;
  if (rc && rc.status === "succeeded") {
    el().forEach((x) => { x.className = "callout ok"; x.innerHTML = `<b>Чек зарегистрирован</b> (54-ФЗ)${rc.fiscal_document_number ? ` · ФД № ${esc(rc.fiscal_document_number)}` : ""}${rc.fiscal_attribute ? ` · ФП ${esc(rc.fiscal_attribute)}` : ""}<div class="small">${esc(r.result.note || "")}</div>`; });
  } else if (rc && rc.status === "canceled") {
    el().forEach((x) => { x.className = "callout err"; x.textContent = "Чек не зарегистрирован онлайн-кассой — магазин оформит его вручную."; });
  } else if (tries < 8) setTimeout(() => showReceipt(orderId, tries + 1), 4000);
  else el().forEach((x) => (x.textContent = "Чек ещё формируется — проверьте позже в «Моих заказах»."));
}
function stopPoll() { clearInterval(S.poll); S.poll = null; }
async function explain(orderId) {
  let html = "Причину банк не сообщил. Можно попробовать ещё раз или выбрать другую карту.";
  try {
    const r = await tool("explain_payment_failure", { order_id: orderId });
    if (r.ok && r.result.failed) html = `<b>Почему не прошло:</b> ${esc(r.result.explanation)}<ul style="margin:6px 0 0;padding-left:18px">${r.result.safe_next_steps.map((s) => `<li>${esc(s.text)}</li>`).join("")}</ul>`;
    if (r.ok && r.result.needs_human) { await refreshOrder(); return; }
  } catch (e) { /* keep generic text */ }
  S.why = html; $$("[data-why]").forEach((el) => (el.innerHTML = html));
}
const _render = renderCart;
document.addEventListener("click", async (e) => {
  const pay = e.target.closest("[data-pay]"), chk = e.target.closest("[data-check]"), cs = e.target.closest("[data-cs]"), op = e.target.closest("[data-open-pay]");
  if (e.target.closest("[data-hide-order]")) { S.order = null; stopPoll(); renderCart(); return; }
  if (op) track("payment_page_opened", { order_id: S.order?.order_id, shop_id: S.order?.shop_id, reopen: true });
  if (pay) {
    const w = window.open("", "_blank");
    pay.disabled = true; pay.innerHTML = `<span class="dots">Создаю ссылку на оплату</span>`;
    let r;
    const save = !!$$("[data-save-card]").find((x) => x.offsetParent)?.checked;
    if (save) track("card_save_consent", { shop_id: S.order.shop_id });
    const pm = S.pm[S.order.shop_id];
    try { r = await tool("pay", { order_id: S.order.order_id, cart_hash: S.order.cart_hash, method: "link", save_card: save, ...(pm ? { payment_method: pm } : {}) }); }
    catch (err) { r = { ok: false, error: { code: "NETWORK", message: err.message } }; }
    if (!r.ok) {
      w?.close(); pay.disabled = false; pay.textContent = "Попробовать снова";
      toast(r.error.code === "NEEDS_HUMAN_APPROVAL" ? "Заказ на проверке у магазина" : r.error.message, r.error.code === "NEEDS_HUMAN_APPROVAL" ? "warn" : "err");
      S.order.status = "_"; return refreshOrder();
    }
    if (r.result.already_paid) { w?.close(); return refreshOrder(); }
    const url = r.result.confirmation_url;
    try { if (url) { if (w && !w.closed) w.location.href = url; else window.open(url, "_blank"); } else w?.close(); }
    catch (e) { /* the buyer closed the payment window: the link stays in the order panel */ }
    track("payment_page_opened", { order_id: S.order.order_id, shop_id: S.order.shop_id });
    S.order.status = "_"; await refreshOrder(); startPoll(S.order.order_id);
  }
  if (chk) { chk.disabled = true; try { await tool("payment_finish", { order_id: chk.dataset.check }); } catch (err) { /* status stays */ } S.order.status = "_"; await refreshOrder(); }
  if (cs) {
    const box = cs.closest("[data-csat-box]");
    track("csat_submitted", { order_id: S.order.order_id, shop_id: S.order.shop_id, csat: Number(cs.dataset.cs), reuse: !!box.querySelector("[data-reuse]")?.checked });
    S.rated = { ...(S.rated || {}), [S.order.order_id]: true };
    $$("[data-csat-box]").forEach((c) => (c.innerHTML = `<b>Спасибо за оценку!</b>`));
  }
});

/* ---------------- my orders */
$("#ordersLink").onclick = async (e) => {
  e?.preventDefault(); closeSheets(); S.orderList = []; $("#ordersBody").innerHTML = `<div class="skel" style="height:120px"></div>`; openSheet("#ordersSheet");
  let list = [];
  try { list = await api(`/api/view/${S.sid}/orders`); } catch (err) { list = []; }
  S.orderList = list;
  $("#ordersBody").innerHTML = list.length ? list.map((o) => `<button class="card pad" style="width:100%;text-align:left;margin-bottom:10px;cursor:pointer;display:block" data-open-order="${esc(o.order_id)}">
    <div class="grp-h"><b>${esc(o.order_id)} · ${esc(o.shop_name)}</b><span class="badge ${o.status === "paid" ? "b-ok" : "b-n"}">${esc(o.status_text.split(" (")[0])}</span></div>
    <div class="muted small">${o.items.map((i) => esc(i.name)).join(", ")}</div><div class="row" style="justify-content:space-between;margin-top:4px"><b class="num">${rub(o.total)}</b>
    <span class="btn btn-s btn-sm" role="button" tabindex="0" data-reorder="${esc(o.order_id)}">Повторить заказ</span></div></button>`).join("") :
    `<div class="state"><div class="ico">${ic("box")}</div><b>Заказов пока нет</b><p class="muted small">Оформленные заказы появятся здесь.</p></div>`;
};
document.addEventListener("click", (e) => { if (e.target.closest("[data-reorder]")) return; const b = e.target.closest("[data-open-order]"); if (b) { closeSheets(); showOrder(b.dataset.openOrder).then(() => { if (isMobile()) openSheet("#cartSheet"); }); } });

/* ---------------- experiment banner */
function showExp() {
  const b = $("#expBanner"); b.hidden = false;
  b.innerHTML = `<b>Задание:</b><span>${esc(S.exp.title || "")}</span><span class="sp"></span><a class="btn btn-sm" href="/experiment#finish">Задание выполнено</a>`;
}

/* ---------------- wiring */
$("#composer").onsubmit = (e) => { e.preventDefault(); const v = $("#msg").value; $("#msg").value = ""; send(v); };
$("#examples").onclick = (e) => {
  const c = e.target.closest("button"); if (!c) return;
  if (c.hasAttribute("data-clear-hist")) { localStorage.removeItem(HIST_KEY); renderSuggestions(); return; }
  if (c.dataset.ext != null) { const x = S.ext.items[Number(c.dataset.ext)]; track("suggestion_clicked", { source: "extension" }); checkSeen(x.name, x.price, x.domain); return; }
  if (c.dataset.hist != null) { track("suggestion_clicked", { source: "history" }); send(hist()[Number(c.dataset.hist)].text); return; }
  track("suggestion_clicked", { source: "example" }); send(c.textContent);
};
$("#cats").onclick = (e) => {
  const c = e.target.closest("[data-cat]"); if (!c) return;
  track("suggestion_clicked", { source: "category", q: c.dataset.cat }); send(c.dataset.cat);
};
function openCartView() {
  if (!S.cart.length && !S.order) { toast("Корзина пуста: добавьте товар из подборки"); return; }
  if (isMobile()) openSheet("#cartSheet"); else { closeSheets(); $("#cartCol").scrollIntoView({ behavior: "smooth", block: "start" }); $(".cart-col").classList.remove("arrive"); void $(".cart-col").offsetWidth; $(".cart-col").classList.add("arrive"); }
}
$("#cartBtn").onclick = openCartView;
$("#fab").onclick = () => openSheet("#cartSheet");
$("#scrim").onclick = closeSheets;
$$("[data-close]").forEach((b) => (b.onclick = closeSheets));
window.addEventListener("focus", () => { if (S.order?.status === "payment_pending") refreshOrder(); });
const _origRender = _render; // keep explanation text across re-renders
renderCart = async function () { await _origRender(); if (S.why && S.order?.status === "payment_failed") $$("[data-why]").forEach((el) => (el.innerHTML = S.why)); };
/* ---------------- payment options: card page (optionally save the card), one-click saved card, invoice */
S.saved = {}; S.consent = "";
async function loadSaved(o) {
  if (!o || !String(o.payment_gateway || "").startsWith("ЮKassa")) return;
  try { const r = await tool("saved_methods", { shop_id: o.shop_id }); if (r.ok) { S.saved[o.shop_id] = r.result.saved; S.consent = r.result.consent; } } catch (e) { /* no cards */ }
}
/* payment methods: an API-mode shop lets the buyer pick the method here (sent to ЮKassa as payment_method_data);
   an MCP shop shows the methods its ЮKassa page offers — the buyer picks there */
const PM = { bank_card: "Банковская карта", yoo_money: "ЮMoney", sberbank: "SberPay", tinkoff_bank: "T-Pay", sbp: "СБП" };
const PM_ICON = { bank_card: "card", yoo_money: "wallet", sberbank: "bank", tinkoff_bank: "bank", sbp: "qr" };
S.pm = {};
function payMethods(o) {
  const shop = S.shops.find((x) => x.shop_id === o.shop_id) || {};
  const list = (shop.payment_methods || ["bank_card"]).filter((m) => PM[m]);
  if (!shop.choose_method || list.length < 2) {
    S.pm[o.shop_id] = null;
    return list.length > 1 ? `<p class="muted small pm-note">${ic("info")} На странице ЮKassa можно оплатить: ${list.map((m) => PM[m]).join(", ")}</p>` : "";
  }
  if (!list.includes(S.pm[o.shop_id])) S.pm[o.shop_id] = list[0];
  return `<div class="pm-pick" role="radiogroup" aria-label="Способ оплаты">${list.map((m) =>
    `<button type="button" role="radio" aria-checked="${S.pm[o.shop_id] === m}" class="pm${S.pm[o.shop_id] === m ? " on" : ""}" data-pm="${m}" data-pm-shop="${esc(o.shop_id)}">${ic(PM_ICON[m])}<span>${PM[m]}</span></button>`).join("")}</div>`;
}
function payLabel(o) {
  if (o.status === "payment_failed") return "Попробовать оплатить снова";
  const pm = S.pm[o.shop_id];
  return pm && pm !== "bank_card" ? `Оплатить через ${PM[pm]} ${rub(o.total)}` : `Оплатить ${rub(o.total)}`;
}
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-pm]");
  if (!b) return;
  S.pm[b.dataset.pmShop] = b.dataset.pm;
  b.parentElement.querySelectorAll("[data-pm]").forEach((x) => { const on = x === b; x.classList.toggle("on", on); x.setAttribute("aria-checked", on); });
  const btn = document.querySelector(`[data-pay="${CSS.escape(S.order?.order_id || "")}"]`);
  if (btn && S.order) btn.textContent = payLabel(S.order);
});
function payOptions(o, sim) {
  if (!sim) var pick = payMethods(o);
  const main = `<button class="btn btn-p btn-block btn-lg" style="margin-top:10px" data-pay="${esc(o.order_id)}">${sim ? (o.status === "payment_failed" ? "Попробовать оплатить снова" : "Оплатить картой " + rub(o.total)) : payLabel(o)}</button>`;
  if (sim) return `${main}<p class="muted small" style="margin:6px 0 0">Демо-режим: откроется страница <b>симулятора оплаты</b>. Это не ЮKassa, деньги не списываются.</p>`;
  const cards = S.saved[o.shop_id] || [];
  return `<div class="payopts">
    ${cards.map((c) => `<button class="btn btn-s btn-block btn-lg" data-pay-saved="${c.id}" data-title="${esc(c.title)}">Оплатить картой ${esc(c.title)} в 1 клик</button>`).join("")}
    ${cards.length ? `<div class="or">или</div>` : ""}
    ${pick || ""}
    ${main.replace('style="margin-top:10px" ', "")}
    ${cards.length ? "" : `<label class="savecard"><input type="checkbox" data-save-card> <span>Запомнить карту для оплаты в 1 клик в «${esc(o.shop_name)}»</span>
      <small>${esc(S.consent || "ЮKassa сохранит карту; Прилавок хранит только её идентификатор. Каждое списание — только после вашего подтверждения, ИИ-помощник списать не может. Отозвать — в меню ⋯ → Сохранённые карты.")}</small></label>`}
    <button class="btn btn-g btn-block" data-invoice="${esc(o.order_id)}">Получить счёт на оплату — действует 3 дня</button>
    <p class="muted small" style="margin:0">Оплата на защищённой странице ЮKassa этого магазина: данные карты и кошелька вводятся только там. Счёт удобно переслать тому, кто платит.</p></div>`;
}
document.addEventListener("click", async (e) => {
  const ps = e.target.closest("[data-pay-saved]"), inv = e.target.closest("[data-invoice]"), cp = e.target.closest("[data-copy]");
  if (cp) { try { await navigator.clipboard.writeText(cp.dataset.copy); toast("Ссылка скопирована", "ok"); } catch (err) { toast("Скопируйте ссылку вручную", "warn"); } return; }
  if (!S.order || (!ps && !inv)) return;
  const o = S.order;
  if (ps && !confirm(`Списать ${rub(o.total)} с карты ${ps.dataset.title} в пользу «${o.shop_name}»?\n\nСумму зафиксировал магазин, страница оплаты не откроется.`)) return;
  const btn = ps || inv; btn.disabled = true; btn.innerHTML = `<span class="dots">${ps ? "Списываю" : "Выставляю счёт"}</span>`;
  let r;
  try { r = await tool("pay", ps ? { order_id: o.order_id, cart_hash: o.cart_hash, method: "saved", saved_id: Number(ps.dataset.paySaved) }
    : { order_id: o.order_id, cart_hash: o.cart_hash, method: "invoice" }); }
  catch (err) { r = { ok: false, error: { message: err.message } }; }
  track(ps ? "pay_saved_card" : "invoice_requested", { order_id: o.order_id, shop_id: o.shop_id, ok: !!r.ok });
  if (!r.ok) { toast(r.error.message, "err"); }
  S.order.status = "_"; await refreshOrder();
  if (r.ok && inv) startPoll(o.order_id);
});
async function openCards() {
  closeSheets(); $("#cardsBody").innerHTML = `<div class="skel" style="height:90px"></div>`; openSheet("#cardsSheet");
  let r; try { r = await tool("saved_methods", {}); } catch (e) { r = { ok: false, error: { message: e.message } }; }
  if (!r.ok) { $("#cardsBody").innerHTML = `<div class="callout err">${esc(r.error.message)}</div>`; return; }
  const name = (id) => S.shops.find((s) => s.shop_id === id)?.name || id;
  $("#cardsBody").innerHTML = (r.result.saved.length ? r.result.saved.map((c) => `<div class="card pad" style="margin-bottom:10px"><div class="grp-h"><b>${ic("card")} ${esc(c.title)}</b>
      <button class="btn btn-s btn-sm" data-forget="${c.id}">Забыть</button></div><div class="muted small">${esc(name(c.shop_id))} · сохранена ${ts(c.created_at)}</div></div>`).join("")
    : `<div class="state"><div class="ico">${ic("card")}</div><b>Сохранённых карт нет</b><p class="muted small">При оплате можно отметить «Запомнить карту» — следующие заказы в этом магазине оплачиваются в 1 клик.</p></div>`) +
    `<p class="muted small">${esc(r.result.consent)}</p>`;
}
document.addEventListener("click", async (e) => {
  const f = e.target.closest("[data-forget]"); if (!f) return;
  f.disabled = true; const r = await tool("forget_method", { saved_id: Number(f.dataset.forget) });
  toast(r.ok ? "Карта забыта: списать с неё больше нельзя" : r.error.message, r.ok ? "ok" : "err");
  S.saved = {}; if (S.order) await loadSaved(S.order); renderCart(); openCards();
});

/* ---------------- add by id (extension «В корзину», repeat order): current price and stock come from the catalog */
async function addFresh(shop_id, offer_id, qty = 1) {
  let r; try { r = await tool("actualize", { shop_id, offer_id }); } catch (e) { r = { ok: false, error: { message: e.message } }; }
  if (!r.ok) { toast(r.error.message, "err"); return false; }
  const o = r.result.offer;
  if (soldOut(o)) { toast(`«${o.name}» сейчас нет в наличии`, "warn"); return false; }
  addToCart({ ...o, shop_name: o.shop_name || S.shops.find((s) => s.shop_id === shop_id)?.name || shop_id });
  const it = S.cart.find((x) => x.shop_id === shop_id && x.offer_id === offer_id);
  if (it && qty > 1) { it.quantity = Math.min(10, qty); saveCart(); delete S.quotes[shop_id]; renderCart(); }
  return true;
}
document.addEventListener("click", async (e) => {
  const b = e.target.closest("[data-reorder]"); if (!b) return;
  e.preventDefault(); e.stopPropagation();
  const o = (S.orderList || []).find((x) => x.order_id === b.dataset.reorder); if (!o) return;
  b.textContent = "Добавляю…"; let n = 0;
  for (const i of o.items) if (await addFresh(o.shop_id, i.offer_id, i.quantity)) n += 1;
  track("reorder", { shop_id: o.shop_id, lines: o.items.length, added: n });
  closeSheets(); if (n) { toast(`В корзине по текущим ценам магазина: ${plural(n, "товар", "товара", "товаров")}`, "ok"); if (isMobile()) openSheet("#cartSheet"); }
});

/* ---------------- ⋯ menu: new dialog, dialog history with search, sections */
const DLG_KEY = "prilavok_dialogs";
const dlgs = () => { try { return JSON.parse(localStorage.getItem(DLG_KEY) || "{}"); } catch (e) { return {}; } };
function rememberDialog(text) {
  const d = dlgs(); const cur = d[S.sid] || { q: [] };
  cur.q = [...cur.q.filter((x) => x !== text), text].slice(-20); cur.ts = Date.now(); d[S.sid] = cur;
  const keep = Object.entries(d).sort((a, b) => b[1].ts - a[1].ts).slice(0, 50);
  localStorage.setItem(DLG_KEY, JSON.stringify(Object.fromEntries(keep)));
}
async function loadDialogs() {
  let srv = []; try { srv = await api(`/api/view/${S.sid}/dialogs`); } catch (e) { srv = []; }
  const loc = dlgs(), map = {};
  srv.forEach((d) => (map[d.session_id] = { sid: d.session_id, asked: d.asked, said: d.said, ts: Number(d.updated_at) * 1000 }));
  Object.entries(loc).forEach(([sid, v]) => {
    const m = map[sid] || (map[sid] = { sid, asked: [], said: [], ts: 0 });
    m.asked = [...new Set([...m.asked, ...v.q])]; m.ts = Math.max(m.ts, v.ts || 0);
  });
  S.dialogs = Object.values(map).filter((d) => d.asked.length || d.sid === S.sid).sort((a, b) => b.ts - a.ts);
}
const hl = (text, q) => { const t = esc(text); if (!q) return t; const i = text.toLowerCase().indexOf(q); return i < 0 ? t : esc(text.slice(0, i)) + "<mark>" + esc(text.slice(i, i + q.length)) + "</mark>" + esc(text.slice(i + q.length)); };
function renderDialogs() {
  const q = $("#histQ").value.trim().toLowerCase();
  const list = (S.dialogs || []).map((d) => {
    const hit = q ? [...d.asked, ...d.said].find((t) => t.toLowerCase().includes(q)) : null;
    return { ...d, hit };
  }).filter((d) => !q || d.hit);
  $("#histList").innerHTML = list.length ? list.slice(0, 30).map((d) => `<button type="button" class="hist-i ${d.sid === S.sid ? "cur" : ""}" data-dlg="${esc(d.sid)}">
      <b>${d.asked.length ? hl(d.asked[0], q) : "Новый диалог"}${d.sid === S.sid ? ` <span class="badge b-n">сейчас</span>` : ""}</b>
      <span>${d.ts ? ts(d.ts) + " · " : ""}${d.hit && d.hit !== d.asked[0] ? hl(d.hit, q) : plural(d.asked.length, "запрос", "запроса", "запросов")}</span></button>`).join("")
    : `<p class="muted small">${q ? "Ничего не нашлось в истории." : "Здесь появятся ваши диалоги и поиски."}</p>`;
}
async function openMenu() {
  openSheet("#menuSheet"); $("#histList").innerHTML = `<div class="skel" style="height:80px"></div>`;
  $("#simNote").hidden = !S.sim;
  $("#stCart").textContent = S.cart.reduce((a, i) => a + i.quantity, 0);
  api(`/api/view/${S.sid}/orders`).then((l) => { $("#stOrders").textContent = l.length; }).catch(() => {});
  api(`/api/view/${S.sid}/watches`).then((l) => { $("#stWatches").textContent = l.filter((w) => w.status === "active").length; }).catch(() => {});
  renderAccount();
  await loadDialogs(); renderDialogs(); track("menu_opened", {});
}
function applyWidget() {
  const w = S.widget; if (!w) return;
  const t = $("#embedTitle"); if (t) t.textContent = w.name;
  document.title = w.name + " — помощник";
  const h = $("#home h1"); if (h) h.innerHTML = "Чем <em>помочь?</em>";
  const l = $("#home .lead"); if (l) l.textContent = `Опишите, что нужно, — подберу из каталога магазина «${w.name}», сравню варианты и помогу оформить заказ.`;
}
function resetConvo() {
  $("#convo").innerHTML = ""; S.results = null; S.cmp = []; renderCmpBar();
  $("#home").hidden = false; document.body.classList.remove("chatting"); renderSuggestions();
}
async function newChat() {
  if (S.busy) return;
  const r = await api("/api/chat/session", { method: "POST", body: JSON.stringify({ same_buyer_as: S.sid, ...(SCOPE ? { shop_scope: SCOPE, demo: !!window.PRILAVOK_DEMO } : {}) }) });
  S.sid = r.session_id; localStorage.setItem("prilavok_sid", S.sid);
  resetConvo(); closeSheets(); $("#msg").focus(); track("dialog_new", {});
}
async function openDialog(sid) {
  if (S.busy) return;
  closeSheets(); if (sid === S.sid) return;
  const d = (S.dialogs || []).find((x) => x.sid === sid);
  S.sid = sid; localStorage.setItem("prilavok_sid", sid); resetConvo();
  await restoreTranscript();
  if (!$("#convo").children.length && d?.asked.length) await send(d.asked.at(-1), { remember: false });  // fast-search dialog: repeat its last search
  track("dialog_opened", { from_history: true });
}
$("#menuBtn").onclick = openMenu;
$("#newChat").onclick = newChat;
$("#histQ").oninput = renderDialogs;
document.addEventListener("click", (e) => {
  const d = e.target.closest("[data-dlg]"); if (d) { openDialog(d.dataset.dlg); return; }
  const m = e.target.closest("[data-menu]"); if (!m) return;
  if (m.dataset.menu === "orders") $("#ordersLink").onclick();
  if (m.dataset.menu === "cards") openCards();
  if (m.dataset.menu === "watches") openWatches();
  if (m.dataset.menu === "recs") { closeSheets(); openSheet("#recsSheet"); renderRecs(); }
  if (m.dataset.menu === "tg") linkTelegram();
  if (m.dataset.menu === "place") openPlace();
  if (m.dataset.menu === "cart") { closeSheets(); openCartView(); }
});

/* ---------------- комплект из нескольких товаров: где что купить с учётом доставки каждого магазина */
function basketItems(text) {
  let t = text.replace(/^[^:]{0,40}(собери|подбери|нужн[ыо]|купи|комплект)[^:]*:\s*/i, "").replace(/(до|не дороже)\s*\d[\d\s]*\s*(₽|руб\w*|р\.?|тыс\w*)?/gi, "");
  if (!/[,;]|\sи\s/.test(t)) return [];
  return t.split(/\s*(?:,|;|\sи\s)\s*/).map((x) => x.trim().replace(/[.!?]+$/, "")).filter((x) => x.length >= 3).slice(0, 8);
}
function planSummary(p) {
  if (!p.ok_plan) return p.note || "Не получилось составить комплект";
  const b = p.best;
  return `Лучший план — ${rub(b.total)} в ${plural(b.shops, "магазине", "магазинах", "магазинах")}` +
    (p.fewest_shops ? `; всё в ${plural(p.fewest_shops.shops, "магазине", "магазинах", "магазинах")} дороже на ${rub(p.fewest_shops.extra_vs_best)}` : "") +
    (p.budget ? (p.fits_budget ? `, укладывается в ${rub(p.budget)}` : `, бюджет ${rub(p.budget)} превышен на ${rub(p.over_budget_by)}`) : "") + ".";
}
function renderPlan(p) {
  const d = document.createElement("div"); d.className = "card pad plan";
  if (!p.ok_plan) { d.innerHTML = `<div class="callout warn">${esc(p.note)}</div>`; $("#convo").appendChild(d); return; }
  const group = (g) => `<div class="plan-g"><div class="grp-h"><b>${esc(g.shop_name)}</b><span class="muted small">${g.fulfillment === "pickup" ? "самовывоз" : "доставка"} ${Number(g.fulfillment_cost) ? rub(g.fulfillment_cost) : "бесплатно"}</span></div>
    ${g.items.map((i) => `<div class="row small"><span>${esc(i.name)}${i.quantity > 1 ? " × " + i.quantity : ""} <span class="muted">(${esc(i.query)})</span></span><span class="sp"></span><span class="num">${rub(Number(i.price) * i.quantity)}</span></div>`).join("")}
    <div class="row small"><span class="muted">Итого в магазине</span><span class="sp"></span><b class="num">${rub(g.total)}</b></div></div>`;
  S.plan = p;
  d.innerHTML = `${mascot(p.fewest_shops ? "deal" : "compare", p.fewest_shops ? `Разбить на ${p.best.shops} магазина выгоднее на ${rub(p.fewest_shops.extra_vs_best)}` : null, "sm")}<div class="grp-h"><b>${ic("basket")} Комплект: где что купить</b><span class="badge b-ok">${rub(p.best.total)}</span></div>
    <div class="callout ${p.budget && !p.fits_budget ? "warn" : "ok"}" style="margin:8px 0">${esc(planSummary(p))} Проверено вариантов: ${p.plans_considered}.</div>
    ${p.best.groups.map(group).join("")}
    ${p.fewest_shops ? `<details style="margin-top:8px"><summary class="small">Вариант с меньшим числом магазинов: ${rub(p.fewest_shops.total)} (+${rub(p.fewest_shops.extra_vs_best)})</summary>${p.fewest_shops.groups.map(group).join("")}<button class="btn btn-s btn-sm" data-plan-add="fewest" style="margin-top:6px">Взять этот вариант</button></details>` : ""}
    <button class="btn btn-p btn-block" data-plan-add="best" style="margin-top:10px">Положить всё в корзину</button>
    <p class="muted small" style="margin:6px 0 0">${esc(p.note)}</p>`;
  $("#convo").appendChild(d); scrollEnd();
}
document.addEventListener("click", async (e) => {
  const b = e.target.closest("[data-plan-add]"); if (!b || !S.plan) return;
  const plan = b.dataset.planAdd === "fewest" ? S.plan.fewest_shops : S.plan.best;
  b.disabled = true; let n = 0;
  for (const g of plan.groups) {
    S.ful[g.shop_id] = { ...(S.ful[g.shop_id] || {}), type: g.fulfillment };
    for (const i of g.items) if (await addFresh(g.shop_id, i.offer_id, i.quantity)) n += 1;
  }
  saveCart(); renderCart(); track("plan_to_cart", { shops: plan.groups.length, items: n });
  toast(`В корзине ${plural(n, "позиция", "позиции", "позиций")} из ${plural(plan.groups.length, "магазина", "магазинов", "магазинов")}`, "ok");
  if (isMobile()) openSheet("#cartSheet");
});

/* ---------------- поручения: «купи, когда подешевеет» — the server watches prices itself */
async function openWatch(o) {
  const real = S.shops.find((s) => s.shop_id === o.shop_id)?.payment_mode !== "simulator";
  if (real && !S.saved[o.shop_id]) await loadSaved({ shop_id: o.shop_id, payment_gateway: "ЮKassa MCP" });
  const cards = real ? S.saved[o.shop_id] || [] : [];
  const target = Math.floor(Number(o.price) * 0.95);
  $("#watchBody").innerHTML = `<p><b>${esc(o.name)}</b><br><span class="muted small">${esc(o.shop_name)} · сейчас ${rub(o.price)}</span></p>
    <div class="field"><label class="small muted" for="wPrice">Купить, когда цена станет не выше, ₽</label><input class="input" id="wPrice" type="number" min="1" step="1" value="${target}"></div>
    <div class="row" style="gap:8px;justify-content:flex-start;margin-top:8px"><label class="small muted">Штук</label><span class="step"><button type="button" data-wq="-1">−</button><span id="wQty">1</span><button type="button" data-wq="1">+</button></span>
      <label class="small muted" style="margin-left:12px">Срок</label><select class="input" id="wDays" style="width:auto;min-height:36px"><option value="3">3 дня</option><option value="7" selected>7 дней</option><option value="14">14 дней</option><option value="30">30 дней</option></select></div>
    ${needsReceipt(o.shop_id) ? `<div class="field" style="margin-top:10px"><label class="small muted">Почта или телефон для чека</label><input class="input" id="wContact" value="${esc(localStorage.getItem("prilavok_contact") || "")}"></div>` : ""}
    <label class="opt" style="margin-top:12px"><input type="radio" name="wMode" value="notify" checked><span><b>Сообщить и подготовить заказ</b><br><span class="muted small">Когда цена подойдёт, магазин зафиксирует сумму, а вы оплатите сами одной кнопкой.</span></span></label>
    ${cards.length ? cards.map((c) => `<label class="opt" style="margin-top:8px"><input type="radio" name="wMode" value="${c.id}"><span><b>Купить автоматически картой ${esc(c.title)}</b><br>
      <span class="muted small">Мандат: только этот товар, только «${esc(o.shop_name)}», не дороже лимита ниже, один раз, до конца срока. Без вас — только в этих пределах. Отменить можно в ⋯ → Мои поручения.</span></span></label>`).join("")
      : real ? `<p class="muted small" style="margin-top:8px">Автопокупка станет доступна после оплаты в этом магазине с галочкой «Запомнить карту».</p>` : `<p class="muted small" style="margin-top:8px">Автопокупка — только в магазинах с оплатой через ЮKassa; этот работает в демо-режиме.</p>`}
    <div class="mandate" id="wLimit"></div>`;
  const upd = () => { const p = Number($("#wPrice").value) || 0, q = Number($("#wQty").textContent); $("#wLimit").innerHTML = `${ic("lock")} Лимит поручения: ${esc(rub(p * q))} (${q} × ${esc(rub(p))}). Дороже — не купим.`; };
  $("#wPrice").oninput = upd; upd();
  $("#watchBody").onclick = (e) => { const b = e.target.closest("[data-wq]"); if (!b) return; const v = $("#wQty"); v.textContent = Math.max(1, Math.min(10, Number(v.textContent) + Number(b.dataset.wq))); upd(); };
  $("#watchFoot").innerHTML = `<button class="btn btn-p btn-block btn-lg" id="wSave">Поручить</button>`;
  $("#wSave").onclick = async () => {
    const mode = $("input[name=wMode]:checked").value, price = Number($("#wPrice").value);
    if (!(price > 0)) { toast("Укажите цену", "err"); return; }
    const contact = $("#wContact")?.value.trim();
    if (needsReceipt(o.shop_id) && !contact) { toast("Укажите почту или телефон для чека", "err"); return; }
    if (contact) localStorage.setItem("prilavok_contact", contact);
    if (mode !== "notify" && !confirm(`Разрешить автоматическую покупку «${o.name}» до ${rub(price * Number($("#wQty").textContent))} сохранённой картой, один раз, в течение ${$("#wDays").value} дн.?`)) return;
    $("#wSave").disabled = true;
    const r = await tool("watch_price_auto", { shop_id: o.shop_id, offer_id: o.offer_id, max_price: price, quantity: Number($("#wQty").textContent),
      days: Number($("#wDays").value), ...(contact ? { contact } : {}), ...(mode !== "notify" ? { auto_saved_id: Number(mode) } : {}) });
    $("#wSave").disabled = false;
    if (!r.ok) { toast(r.error.message, "err"); return; }
    track("watch_created", { shop_id: o.shop_id, auto: mode !== "notify" });
    closeSheets(); S.watchSeen = { ...(S.watchSeen || {}), [r.result.watch.id]: r.result.watch.status };
    const w = r.result.watch;
    toast(w.status === "active" ? "Поручение принято: слежу за ценой" : "Цена уже подходит: " + w.status_text, "ok");
    if (w.status !== "active") watchFired(w);
  };
  openSheet("#watchSheet");
}
const W_BADGE = { active: "b-n", ready: "b-ok", bought: "b-ok", needs_action: "b-warn", expired: "b-n", cancelled: "b-n" };
async function openWatches() {
  closeSheets(); $("#watchesBody").innerHTML = `<div class="skel" style="height:90px"></div>`; openSheet("#watchesSheet");
  let list = []; try { list = await api(`/api/view/${S.sid}/watches`); } catch (e) { list = []; }
  $("#watchesBody").innerHTML = list.length ? list.map((w) => `<div class="card pad" style="margin-bottom:10px"><div class="grp-h"><b>${esc(w.name || w.query || "Товар " + w.offer_id)}</b>
      <span class="badge ${W_BADGE[w.status] || "b-n"}">${esc(w.status_text)}</span></div>
      <div class="muted small">не дороже ${rub(w.max_price)} × ${w.quantity} · лимит ${rub(w.max_total)}${w.auto ? " · <b>автопокупка картой</b>" : ""} · до ${ts(w.expires_at)} · проверок: ${w.checks}</div>
      ${w.note ? `<div class="small" style="margin-top:6px">${esc(w.note)}</div>` : ""}
      <div class="row" style="gap:6px;margin-top:8px;justify-content:flex-start">${w.order_id ? `<button class="btn btn-p btn-sm" data-wopen="${esc(w.order_id)}">${w.status === "bought" ? "Открыть заказ" : "Оплатить заказ"}</button>` : ""}
      ${w.status === "active" ? `<button class="btn btn-s btn-sm" data-wcancel="${w.id}">Отменить</button>` : ""}</div></div>`).join("")
    : `<div class="state"><div class="ico">${ic("watch")}</div><b>Поручений нет</b><p class="muted small">В карточке товара нажмите «Купить, когда подешевеет» — или скажите помощнику: «сообщи, когда перфоратор будет дешевле 6 000».</p></div>`;
}
document.addEventListener("click", async (e) => {
  const c = e.target.closest("[data-wcancel]"), op = e.target.closest("[data-wopen]");
  if (c) { const r = await tool("cancel_watch", { watch_id: Number(c.dataset.wcancel) }); toast(r.ok ? "Поручение отменено" : r.error.message, r.ok ? "ok" : "err"); openWatches(); }
  if (op) { closeSheets(); await showOrder(op.dataset.wopen); if (isMobile()) openSheet("#cartSheet"); }
});
function watchFired(w) {
  const d = bubble("a", `${mascot(w.status === "bought" ? "delivery" : w.status === "ready" ? "deal" : "error", null, "sm")}<b>${ic("watch")} Поручение:</b> ${esc(w.status_text)}.${w.note ? "<br>" + esc(w.note) : ""}${w.order_id ? `<br><button class="btn btn-p btn-sm" style="margin-top:8px" data-wopen="${esc(w.order_id)}">${w.status === "bought" ? "Открыть заказ" : "Оплатить заказ"}</button>` : ""}`);
  d.classList.add("pc"); $("#home").hidden = true; document.body.classList.add("chatting"); scrollEnd();
}
async function pollWatches() {
  let list; try { list = await api(`/api/view/${S.sid}/watches`); } catch (e) { return; }
  const seen = S.watchSeen || (S.watchSeen = Object.fromEntries(list.map((w) => [w.id, w.status])));
  for (const w of list) {
    if (seen[w.id] === "active" && w.status !== "active" && !["cancelled", "expired"].includes(w.status)) {
      watchFired(w); toast("Поручение: " + w.status_text, "ok"); track("watch_fired_seen", { status: w.status });
    }
    seen[w.id] = w.status;
  }
}
setInterval(pollWatches, 30000);
async function linkTelegram() {
  const w = window.open("", "_blank");
  try {
    const r = await api(`/api/view/${S.sid}/tg-link`, { method: "POST" });
    if (w && !w.closed) w.location.href = r.url; else window.open(r.url, "_blank");
    track("tg_link_opened", { already: r.linked });
    toast("Нажмите «Запустить» в Telegram — и уведомления будут приходить туда", "ok");
  } catch (e) { w?.close(); toast(e.message, "err"); }
}

boot().then(pollWatches).then(() => {
  if (!sessionStorage.getItem("plv-wave")) { sessionStorage.setItem("plv-wave", "1"); buddy("wave", "Привет! Я Енот, помогу с покупками", 3000); }
}).catch((e) => bubble("e", "Не удалось загрузить: " + esc(e.message)));

/* ---------------- PC builder, compatibility, ranking by a characteristic, buying guides */
const CHK = { ok: ["check", "ok", "Совместимо"], warn: ["warn", "warn", "Есть оговорка"], fail: ["x", "bad", "Несовместимо"], nodata: ["info", "muted", "Нет данных"] };
const checkList = (checks) => `<ul class="pc-checks">${checks.map((c) => { const k = CHK[c.status] || CHK.nodata;
  return `<li class="c-${c.status}">${ic(k[0], k[1])}<span><b>${esc(c.check)}</b><small>${esc(c.detail)}</small></span></li>`; }).join("")}</ul>`;
const partRows = (parts) => `<table class="pc-parts"><tbody>${parts.map((p) => `<tr><th>${esc(p.kind_name)}</th><td><b>${esc(p.name)}</b>
  <small>${Object.entries(p.specs || {}).map(([k, v]) => `${esc(k)}: ${esc(v)}`).join(" · ")}</small></td><td class="num">${rub(p.price)}</td></tr>`).join("")}</tbody></table>`;
function pcBlock(b, title, key) {
  const fails = b.checks.filter((c) => c.status === "fail").length, warns = b.checks.filter((c) => c.status === "warn").length;
  return `<div class="grp-h"><b>${ic("chip")} ${esc(title)}</b><span class="badge ${b.all_ok ? "b-ok" : "b-err"}">${rub(b.total)}</span></div>
    <p class="muted small" style="margin:2px 0 8px">Магазин «${esc(b.shop_name)}» · все детали одним заказом</p>
    ${partRows(b.parts)}
    <details class="pc-det" ${fails ? "open" : ""}><summary>${fails ? `${ic("x", "bad")} Несовместимо: ${fails}` : `${ic("check", "ok")} Совместимость проверена: ${plural(b.checks.length, "проверка", "проверки", "проверок")}`}${warns ? ` · оговорок: ${warns}` : ""}</summary>${checkList(b.checks)}</details>
    ${(b.notes || []).map((n) => `<div class="callout warn small" style="margin-top:6px">${esc(n)}</div>`).join("")}
    ${key ? `<button class="btn btn-p btn-block" data-pc-add="${key}" style="margin-top:10px">Положить сборку в корзину</button>` : ""}`;
}
function renderPcBuild(r) {
  const d = document.createElement("div"); d.className = "card pad pc";
  S.pc = r;
  if (!r.ok_build) {
    d.innerHTML = `<div class="callout warn">${esc(r.note)}${r.over_budget_by ? ` Самая доступная совместимая сборка дороже бюджета на ${rub(r.over_budget_by)}.` : ""}</div>${r.cheapest ? pcBlock(r.cheapest, "Самая доступная совместимая сборка", "cheapest") : ""}`;
    $("#convo").appendChild(d); scrollEnd(); return;
  }
  const req = r.requirements;
  d.innerHTML = `${mascot("deal", `Сборка для задачи «${r.purpose_name}»`, "sm")}
    ${pcBlock(r.best, "Лучшая сборка в бюджете", "best")}
    ${r.budget ? `<p class="small" style="margin:8px 0 0">Бюджет ${rub(r.budget)}, остаётся ${rub(r.budget_left)}. Условия: память от ${req.ram_gb} ГБ, SSD от ${req.ssd_gb >= 1000 ? req.ssd_gb / 1000 + " ТБ" : req.ssd_gb + " ГБ"}${req.wifi ? ", Wi-Fi" : ""}.</p>` : ""}
    ${r.cheaper ? `<details class="pc-alt"><summary>Дешевле на ${rub(r.cheaper.saves)}: ${esc(r.cheaper.parts.filter((p) => ["cpu", "gpu"].includes(p.kind)).map((p) => p.name).join(" + "))}</summary>${pcBlock(r.cheaper, "Вариант дешевле", "cheaper")}</details>` : ""}
    ${r.stronger ? `<details class="pc-alt"><summary>Сильнее, но дороже бюджета на ${rub(r.stronger.extra)}</summary>${pcBlock(r.stronger, "Вариант сильнее", "stronger")}</details>` : ""}
    <p class="muted small" style="margin:8px 0 0">${esc(r.method)}</p>`;
  $("#convo").appendChild(d); scrollEnd();
}
function renderPcCheck(r) {
  const d = document.createElement("div"); d.className = "card pad pc";
  if (!r.found) { d.innerHTML = `<div class="callout info">${esc(r.note)}</div>`; $("#convo").appendChild(d); return; }
  d.innerHTML = `<div class="grp-h"><b>${ic("chip")} Проверка совместимости</b><span class="badge ${r.all_ok ? "b-ok" : "b-err"}">${r.all_ok ? "совместимо" : "есть несовместимость"}</span></div>
    ${partRows(r.parts)}${r.checks.length ? checkList(r.checks) : `<p class="muted small">Для проверки нужны хотя бы две связанные детали (например, процессор и плата).</p>`}
    ${r.missing.length ? `<div class="callout info small" style="margin-top:8px">Для готового компьютера ещё нужно: ${esc(r.missing.join(", "))}.</div>` : ""}`;
  $("#convo").appendChild(d); scrollEnd();
}
function renderSpecRank(r) {
  if (!r.ranking?.length) return;
  const d = document.createElement("div"); d.className = "card pad";
  d.innerHTML = `<div class="grp-h"><b>${ic("chart")} Лучшие по параметру «${esc(r.ranking[0].param)}»</b><span class="muted small">${r.better === "more" ? "больше — лучше" : "меньше — лучше"}</span></div>
    <table class="pc-parts"><tbody>${r.ranking.slice(0, 6).map((o, i) => `<tr><th>${i + 1}</th><td><b>${esc(o.name)}</b><small>${esc(o.shop_name || "")}</small></td><td><b>${esc(o.value)}</b></td><td class="num">${rub(o.price)}</td>
    <td><button class="btn btn-s btn-sm" data-add-offer="${esc(o.shop_id)}|${esc(o.offer_id)}" aria-label="В корзину">${ic("plus")}</button></td></tr>`).join("")}</tbody></table>
    ${r.without_value?.length ? `<p class="muted small" style="margin:6px 0 0">Без этого параметра в данных магазина: ${esc(r.without_value.slice(0, 4).map((x) => x.name).join(", "))}.</p>` : ""}`;
  $("#convo").appendChild(d); scrollEnd();
}
function renderGuide(r) {
  if (!r.found) return;
  const d = document.createElement("div"); d.className = "card pad guide";
  d.innerHTML = `<div class="grp-h"><b>${ic("info")} ${esc(r.title)}</b></div><ul>${r.points.map((p) => `<li>${esc(p)}</li>`).join("")}</ul>
    <p class="muted small" style="margin:6px 0 0">${esc(r.source)}</p>`;
  $("#convo").appendChild(d); scrollEnd();
}
document.addEventListener("click", async (e) => {
  const b = e.target.closest("[data-pc-add]");
  if (b && S.pc) {
    const build = S.pc[b.dataset.pcAdd]; if (!build) return;
    b.disabled = true; let n = 0;
    for (const p of build.parts) if (await addFresh(p.shop_id, p.offer_id, 1)) n += 1;
    saveCart(); renderCart(); track("pc_to_cart", { items: n, total: Number(build.total) });
    toast(`Сборка в корзине: ${plural(n, "позиция", "позиции", "позиций")}`, "ok"); buddy("happy_bounce", "Сборка в корзине", 2500);
    if (isMobile()) openSheet("#cartSheet");
    return;
  }
  const a = e.target.closest("[data-add-offer]");
  if (a) { const [shop, offer] = a.dataset.addOffer.split("|"); a.disabled = true; if (await addFresh(shop, offer, 1)) { saveCart(); renderCart(); toast("Добавлено в корзину", "ok"); buddy("happy_bounce", "Добавил в корзину", 2200); } a.disabled = false; }
});
