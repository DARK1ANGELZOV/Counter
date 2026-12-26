"use strict";
const send = (m) => new Promise((res) => chrome.runtime.sendMessage(m, res));
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const rub = (v) => Number(v).toLocaleString("ru-RU", { maximumFractionDigits: 0 }) + " ₽";
const TONE = { cheaper_in_prilavok: "v-better", cheaper_here: "v-good", same_price: "v-good" };
const TAG = { cheaper_in_prilavok: ["t-better", "дешевле в Прилавке"], cheaper_here: ["t-good", "хорошая цена"],
  same_price: ["t-good", "цена как у других"], similar_only: ["t-n", "есть похожие"], no_match: ["t-n", "не найдено"],
  exact_out_of_stock: ["t-n", "нет в наличии"] };

async function tabId() {
  const q = new URLSearchParams(location.search).get("tab"); // tests open the popup as a page and pass the tab id
  if (q) return Number(q);
  const [t] = await chrome.tabs.query({ active: true, currentWindow: true });
  return t?.id;
}

async function renderNow() {
  const s = await send({ type: "settings" });
  const el = document.getElementById("now");
  if (!s.enabled) {
    el.innerHTML = `<div class="card"><b>Проверка цен выключена</b><p class="muted small">Включите, чтобы на странице товара видеть, можно ли купить его дешевле в магазинах Прилавка.</p>
      <a class="btn btn-p" href="options.html?welcome=1" target="_blank">Включить</a></div>`;
    return;
  }
  const id = await tabId();
  let info = null;
  try { info = id != null ? await chrome.tabs.sendMessage(id, { type: "get-product" }) : null; } catch (e) { info = null; }
  if (!info?.product) {
    el.innerHTML = `<div class="card"><b>На этой странице товар не найден</b><p class="muted small">Откройте страницу товара в любом интернет-магазине. Мы читаем только данные о товаре, которые магазин публикует для поисковиков.</p></div>`;
    return;
  }
  const p = info.product, st = info.state || {};
  let body;
  if (st.error) body = `<div class="verdict v-neutral">${esc(st.error)}</div>`;
  else if (st.excluded) body = `<div class="verdict v-neutral">Проверка на этом сайте выключена в настройках.</div>`;
  else if (!st.result) body = `<div class="verdict v-neutral">Проверяем…</div>`;
  else {
    const r = st.result, v = r.verdict.code;
    const u = new URL(st.apiBase); u.searchParams.set("q", p.name); u.searchParams.set("from", "ext"); u.searchParams.set("seen", p.price);
    const list = (r.exact.length ? r.exact : r.similar?.cheapest || []).slice(0, 3)
      .map((o) => `<li><b>${esc(o.name)}</b><span class="muted small">${esc(o.shop_name)} · ${rub(o.price)} · ${esc(o.availability)}</span></li>`).join("");
    body = `<div class="verdict ${TONE[v] || "v-neutral"}" data-verdict="${esc(v)}">${esc(r.verdict.text)}</div>
      ${list ? `<ul class="recent" style="margin-top:8px">${list}</ul>` : ""}
      <p class="muted small">${esc(r.scope)}${p.currency_assumed ? " Валюта на странице не указана, считаем в рублях." : ""}${p.confidence ? " Цена прочитана со страницы (магазин не разметил товар) — сверьте." : ""}</p>
      ${addLink(st.apiBase, r)}<a class="btn ${addLink(st.apiBase, r) ? "btn-s" : "btn-p"}" id="open" href="${esc(u.toString())}" target="_blank">Открыть в Прилавке</a>`;
  }
  el.innerHTML = `<div class="card"><div class="muted small">${esc(info.domain)}</div><b>${esc(p.name)}</b>
    <div style="font-size:18px;font-weight:700;margin-top:4px">${rub(p.price)} <span class="muted small">${esc(p.currency)}</span></div>${body}</div>`;
}

/* An exact in-stock match in a Prilavok shop that is cheaper or the same price: one click puts it in the Prilavok cart. */
function addLink(apiBase, r) {
  const o = (r.exact || []).find((x) => x.in_stock && !x.variant);
  if (!o || !["cheaper_in_prilavok", "same_price"].includes(r.verdict?.code)) return "";
  const u = new URL(apiBase); u.searchParams.set("add", `${o.shop_id}|${o.offer_id}`); u.searchParams.set("from", "ext");
  return `<a class="btn btn-p" id="add" href="${esc(u.toString())}" target="_blank">В корзину Прилавка — ${rub(o.price)}</a>`;
}

async function renderRecent() {
  const items = await send({ type: "recent" }), s = await send({ type: "settings" });
  document.getElementById("picksBox").hidden = !(s.enabled && items.length);
  document.getElementById("recent").innerHTML = items.length ? items.map((r) => {
    const [cls, label] = TAG[r.verdict] || ["t-n", "не проверено"];
    return `<li><b>${esc(r.name)}</b><span class="muted small">${esc(r.domain)} · ${rub(r.price)} <span class="tag ${cls}">${label}${r.verdict === "cheaper_in_prilavok" ? " на " + rub(r.saving) : ""}</span></span></li>`;
  }).join("") : `<li class="muted small">Пока пусто.</li>`;
}

/* Recommendations by the recently viewed products: only on this click, see the note under the button. */
async function showPicks() {
  const btn = document.getElementById("picks"), list = document.getElementById("picksList");
  btn.disabled = true; btn.textContent = "Подбираем…";
  const r = await send({ type: "picks" });
  btn.disabled = false; btn.textContent = "Подобрать ещё раз";
  if (!r || r.error) { list.innerHTML = `<li class="muted small">${esc(r?.error || "Не получилось подобрать")}</li>`; return; }
  const why = (o) => o.reason?.name && { similar_ext: "Похоже на: ", goes_with: "Подойдёт к: " }[o.reason.code] ? ({ similar_ext: "Похоже на: ", goes_with: "Подойдёт к: " })[o.reason.code] + o.reason.name : "";
  list.innerHTML = (r.items || []).map((o) => {
    const u = new URL(r.apiBase); u.searchParams.set("add", `${o.shop_id}|${o.offer_id}`); u.searchParams.set("from", "ext");
    return `<li><b>${esc(o.name)}</b><span class="muted small">${rub(o.price)}, ${esc(o.shop_name)}, ${esc(o.availability)}</span>
      ${why(o) ? `<span class="muted small">${esc(why(o))}</span>` : ""}<a class="small" href="${esc(u.toString())}" target="_blank">Добавить в корзину Прилавка</a></li>`;
  }).join("") || `<li class="muted small">В магазинах Прилавка пока нет подходящих товаров.</li>`;
}
document.getElementById("picks").onclick = showPicks;

document.getElementById("voice").onclick = async () => { await send({ type: "voice" }); window.close(); };
document.getElementById("clear").onclick = async () => { await send({ type: "clear-recent" }); document.getElementById("picksList").innerHTML = ""; renderRecent(); };
renderNow();
renderRecent();
