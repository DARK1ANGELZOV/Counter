"use strict";
/* Shop cabinet: the shop's own key (X-Shop-Key), its own data only. */
const K = { key: sessionStorage.getItem("prilavok_shop_key") || "" };
const sapi = (path, opts = {}) => api(path, { ...opts, headers: { "X-Shop-Key": K.key, ...(opts.headers || {}) } });
const n = (v) => (v == null ? "—" : Number(v).toLocaleString("ru-RU"));
async function load() {
  let me;
  try { me = await sapi("/api/shop/me"); } catch (e) { sessionStorage.removeItem("prilavok_shop_key"); K.key = ""; $("#login").hidden = false; $("#app").hidden = true; if (e.message) toast(e.message, "err"); return; }
  $("#login").hidden = true; $("#app").hidden = false; $("#logout").hidden = false;
  const s = me.shop, w = me.webhook || {};
  $("#title").textContent = s.name;
  $("#badges").innerHTML = (s.payment_mode !== "simulator" ? `<span class="badge b-ai">${s.payment_mode === "yookassa_api" ? "ЮKassa API" : "ЮKassa MCP"}</span>` : `<span class="badge b-sim">демо-оплата</span>`) +
    (s.receipt?.enabled ? ` <span class="badge b-ok">чеки 54-ФЗ</span>` : "");
  $("#kpis").innerHTML = [["Заказов через Прилавок", n(me.orders)], ["Оплачено", n(me.paid)], ["Сумма оплат", rub(me.paid_amount)],
    ["Конверсия заказ → оплата", me.conversion_pct == null ? "—" : me.conversion_pct + "%"], ["Возвраты ждут решения", n(me.refunds_waiting)],
    ["Уведомления ЮKassa", w.count ? `${n(w.count)} · ${esc(w.last_event || "")}` : (s.payment_mode !== "simulator" ? "не приходили" : "—")]]
    .map(([t, v]) => `<div class="kpi"><span>${t}</span><b>${v}</b></div>`).join("");
  renderSub();
  sapi("/api/shop/payment-methods").then(renderMethods).catch(() => { $("#pm").innerHTML = `<p class="muted">Не удалось загрузить способы оплаты.</p>`; });
  sapi("/api/shop/widget").then(renderWidget).catch(() => { $("#widget").innerHTML = `<p class="muted">Не удалось загрузить данные виджета.</p>`; });
  sapi("/api/shop/health").then(renderHealth).catch(() => { $("#health").innerHTML = `<p class="muted">Не удалось посчитать отчёт. Обновите страницу.</p>`; });
  const [dem, rf, ord] = await Promise.all([sapi("/api/shop/demand"), sapi("/api/shop/refunds"), sapi("/api/shop/orders")]);
  $("#demand").innerHTML = dem.length ? `<table class="tbl dem"><thead><tr><th>Товар</th><th>Цена сейчас</th><th>Ждут</th><th>Порог (максимум / медиана)</th><th>Автопокупок</th></tr></thead><tbody>
    ${dem.map((d) => `<tr><td>${esc(d.name)}</td><td class="num">${rub(d.price)}</td><td class="num"><b>${d.buyers}</b> · ${d.units} шт.</td><td class="num">${rub(d.target_max)} / ${rub(d.target_median)}</td><td class="num">${d.auto}</td></tr>`).join("")}</tbody></table>`
    : `<p class="muted">Пока никто не ждёт снижения цены на ваши товары.</p>`;
  $("#refunds").innerHTML = rf.length ? `<table class="tbl"><thead><tr><th>Заказ</th><th>Что</th><th>Сумма</th><th>Причина</th><th>Статус</th><th></th></tr></thead><tbody>
    ${rf.map((r) => `<tr><td>${esc(r.order_id)}</td><td class="small">${r.lines.map((l) => `${esc(l.name)} × ${l.quantity}`).join(", ")}${r.delivery ? " + доставка" : ""}</td><td class="num">${rub(r.amount)}</td>
      <td class="small">${esc(r.reason || "—")}</td><td><span class="badge ${r.status === "succeeded" ? "b-ok" : r.status === "requested" ? "b-warn" : "b-n"}">${esc(r.status_text)}</span></td>
      <td>${r.status === "requested" ? `<button class="btn btn-p btn-sm" data-ok="${r.id}">Одобрить и вернуть</button> <button class="btn btn-g btn-sm" data-no="${r.id}">Отказать</button>` : ""}</td></tr>`).join("")}</tbody></table>`
    : `<p class="muted">Заявок нет.</p>`;
  $("#orders").innerHTML = ord.length ? `<table class="tbl"><thead><tr><th>Заказ</th><th>Товары</th><th>Получение</th><th>Сумма</th><th>Статус</th><th></th></tr></thead><tbody>
    ${ord.map((o) => `<tr><td>${esc(o.order_id)}<div class="muted small">${esc(o.channel || "")}</div></td><td class="small">${o.items.map((i) => `${esc(i.name)} × ${i.quantity}`).join(", ")}</td>
      <td class="small">${o.fulfillment?.type === "delivery" ? "доставка" : "самовывоз"}</td><td class="num">${rub(o.total)}</td><td><span class="badge ${o.status === "paid" ? "b-ok" : "b-n"}">${esc(o.status_text.split(" (")[0])}</span></td>
      <td><button class="btn btn-g btn-sm" data-journal="${esc(o.order_id)}">Журнал</button></td></tr>`).join("")}</tbody></table>`
    : `<p class="muted">Заказов пока нет.</p>`;
}
const pct = (v) => Math.round((v || 0) * 100) + "%";
const when = (t) => t ? new Date(t * 1000).toLocaleDateString("ru-RU") : "";
let PLANS = null;
const day = (t) => t ? new Date(t * 1000).toLocaleDateString("ru-RU", { day: "numeric", month: "long", year: "numeric" }) : "—";
async function renderSub() {
  let s;
  try { [s, PLANS] = await Promise.all([sapi("/api/shop/subscription"), PLANS || api("/api/plans")]); }
  catch (e) { $("#sub").innerHTML = `<p class="muted">Не удалось загрузить подписку.</p>`; return; }
  const left = s.status === "trial" ? `до ${day(s.trial_until)}` : s.status === "active" ? `оплачена до ${day(s.paid_until)}` : "";
  const pct = Math.min(100, Math.round(100 * s.dialogs_used / Math.max(1, s.dialogs_limit)));
  const n = (v) => Number(v).toLocaleString("ru-RU");
  $("#sub").innerHTML = `<div class="subst"><div>${s.plan_name ? `<div class="muted small">${esc(s.status_text)}</div>` : ""}<div class="big">${esc(s.plan_name || s.status_text)}</div><div class="muted small">${esc(left)}</div></div>
      <div class="usage"><div class="small">Диалоги за 30 дней: <b>${n(s.dialogs_used)}</b> из ${n(s.dialogs_limit)}</div><div class="bar ${pct > 90 ? "low" : pct > 70 ? "mid" : "hi"}"><i style="width:${pct}%"></i></div></div></div>
    <div class="pl">${PLANS.plans.map((p) => `<article class="${s.status === "active" && s.plan === p.id ? "cur" : ""}"><b>${esc(p.name)}</b>
        <div class="pr">${n(p.month)} ₽<small> в месяц</small></div><div class="muted small">${n(p.dialogs)} диалогов · за год ${n(p.year)} ₽ (−${PLANS.year_discount_pct}%)</div>
        <div class="row"><button class="btn btn-p btn-sm" data-pay="${p.id}" data-period="month">Оплатить месяц</button><button class="btn btn-s btn-sm" data-pay="${p.id}" data-period="year">Год</button></div></article>`).join("")}</div>
    <p class="demo-note">${esc(s.mode_note)}</p>
    ${s.invoices.length ? `<details style="margin-top:12px"><summary class="small">Счета (${s.invoices.length})</summary><table class="tbl" style="margin-top:8px"><thead><tr><th>Дата</th><th>Тариф</th><th>Сумма</th><th>Статус</th></tr></thead><tbody>
      ${s.invoices.map((i) => `<tr><td>${day(i.created_at)}</td><td>${esc((PLANS.plans.find((p) => p.id === i.plan) || {}).name || i.plan)}, ${i.period === "year" ? "год" : "месяц"}</td><td class="num">${rub(i.amount)}</td>
        <td><span class="badge ${i.status === "paid" ? "b-ok" : i.status === "pending" ? "b-warn" : "b-n"}">${{ paid: "оплачен", pending: "ждёт оплаты", canceled: "отменён" }[i.status] || esc(i.status)}</span></td></tr>`).join("")}</tbody></table></details>` : ""}`;
}
window.addEventListener("focus", () => { if (K.key && !$("#app").hidden) renderSub(); });
function renderWidget(w) {
  $("#widget").innerHTML = `<pre class="snip" id="snipText">${esc(w.snippet)}</pre>
    <div class="row" style="gap:8px;margin:10px 0"><button class="btn btn-p btn-sm" id="copySnip">Скопировать код</button>
      <a class="btn btn-s btn-sm" href="${esc(w.preview_url)}" target="_blank" rel="noopener">Открыть как увидит покупатель</a></div>
    <p class="muted small">Необязательно: <code>data-color="#0070F0"</code> — цвет кнопки, <code>data-label="Помощник"</code> — подпись, <code>data-position="left"</code> — кнопка слева.</p>
    <div class="kpis">${[["Диалогов", n(w.dialogs)], ["Поисков", n(w.searches)], ["Заказов", n(w.orders)], ["Оплачено", n(w.paid)], ["Сумма оплат", rub(w.paid_amount)]]
      .map(([t, v]) => `<div class="kpi"><span>${t}</span><b>${v}</b></div>`).join("")}</div>
    <p class="muted small">${w.dialogs ? `Считаем покупателей, открывавших виджет, с ${when(w.since)}. Это не сравнение с «до»: чтобы измерить прирост, запустите пилот с A/B.` : "Пока виджет никто не открывал."}</p>`;
}
function renderHealth(h) {
  const sc = h.score, cls = sc >= 75 ? "hi" : sc >= 50 ? "mid" : "low";
  const probs = h.problems.map((p) => `<div class="prob"><h4>${esc(p.title)} <span class="pts">${p.points_back ? "+" + p.points_back + " балла" : ""}</span></h4>
      <div class="small">${esc(p.how_to_fix)}</div><div class="muted small" style="margin-top:4px">Затронуто: ${p.count} из ${h.offers} (${pct(p.share)})</div>
      <ul class="small">${p.examples.map((x) => `<li>${esc(x.name)}${x.offer_id ? ` <span class="muted">· ${esc(x.offer_id)}</span>` : ""}</li>`).join("")}</ul></div>`).join("");
  const vis = h.visibility.types.length ? `<table class="tbl"><thead><tr><th>Тип товара</th><th>У вас</th><th>В первой десятке поиска</th></tr></thead><tbody>
      ${h.visibility.types.map((t) => `<tr><td>${esc(t.type)}</td><td class="num">${t.my_offers}</td><td class="num"><b>${t.in_top}</b> из ${t.top} · магазинов в десятке: ${t.shops_in_top}</td></tr>`).join("")}</tbody></table>
      <p class="muted small">Обычный поиск по слову-типу: так же ищет и сайт, и агент. Если ваших товаров в десятке нет — проверьте названия и характеристики.</p>` : `<p class="muted">Недостаточно данных.</p>`;
  const pp = h.price_position || {};
  const price = pp.compared ? `<p>Одинаковых моделей в других магазинах: <b>${pp.compared}</b>. У вас дешевле: <b>${pp.cheaper}</b>, так же: <b>${pp.same}</b>, дороже: <b>${pp.pricier}</b>.</p>
      ${pp.worst?.length ? `<table class="tbl"><thead><tr><th>Товар</th><th>Ваша цена</th><th>Лучшая цена</th><th>Где</th></tr></thead><tbody>${pp.worst.map((x) => `<tr><td>${esc(x.name)}</td><td class="num">${rub(x.my_price)}</td><td class="num">${rub(x.best_price)}</td><td>${esc(x.best_shop)}</td></tr>`).join("")}</tbody></table>` : ""}
      <p class="muted small">${esc(pp.scope || "")}</p>` : `<p class="muted">Точных совпадений моделей в других подключённых магазинах нет — сравнивать не с чем.</p>`;
  const gaps = h.gaps?.length ? `<table class="tbl"><thead><tr><th>Запрос покупателей</th><th>Покупателей</th><th>Поисков</th></tr></thead><tbody>${h.gaps.map((g) => `<tr><td>${esc(g.query)}</td><td class="num">${g.buyers}</td><td class="num">${g.searches}</td></tr>`).join("")}</tbody></table>
      <p class="muted small">Что искали во всех магазинах Прилавка и ничего не нашли (без данных о людях, служебные проверки не считаются). Это ассортимент, который можно добавить.</p>` : `<p class="muted">Пока нет запросов, по которым ничего не нашли.</p>`;
  $("#health").innerHTML = `<div class="score"><div class="big">${sc}<small> / 100</small></div>
      <div style="flex:1;min-width:220px"><div class="bar ${cls}"><i style="width:${sc}%"></i></div><div class="muted small" style="margin-top:6px">${h.offers} товаров в каталоге</div></div></div>
    <details><summary>Как считается оценка</summary><table class="tbl" style="margin-top:8px"><thead><tr><th>Что учитываем</th><th>Баллов</th><th>У вас</th></tr></thead><tbody>
      ${h.formula.map((f) => `<tr><td>${esc(f.what)}</td><td class="num">${f.points}</td><td class="num">${pct(f.covered)}</td></tr>`).join("")}</tbody></table></details>
    <h3 style="margin:16px 0 0">Что исправить</h3>${probs || `<p class="muted">Замечаний нет: по всем проверкам фид полный.</p>`}
    <div class="grid2" style="margin-top:18px"><div><h3 style="margin:0 0 6px">Видимость в поиске</h3>${vis}</div><div><h3 style="margin:0 0 6px">Цена против других магазинов</h3>${price}</div></div>
    <h3 style="margin:18px 0 6px">Спрос без предложения</h3>${gaps}`;
}
const tm = (t) => new Date(t * 1000).toLocaleString("ru-RU", { dateStyle: "short", timeStyle: "medium" });
async function toggleJournal(btn) {
  const tr = btn.closest("tr"), next = tr.nextElementSibling;
  if (next?.classList.contains("jr")) { next.remove(); return; }
  const row = document.createElement("tr"); row.className = "jr"; row.innerHTML = `<td colspan="6"><div class="skel" style="height:60px"></div></td>`; tr.after(row);
  try {
    const j = await sapi(`/api/shop/orders/${encodeURIComponent(btn.dataset.journal)}/journal`);
    row.innerHTML = `<td colspan="6"><div class="prob"><h4>Журнал заказа ${esc(j.order_id)} · ${rub(j.total)} <span class="badge ${j.all_checks_ok ? "b-ok" : "b-warn"}">${j.all_checks_ok ? "все проверки пройдены" : "есть расхождения"}</span></h4>
      <ul class="small">${j.timeline.map((t) => `<li><span class="muted">${tm(t.ts)}</span> — ${esc(t.text)}${t.detail ? ` <span class="muted">(${esc(t.detail)})</span>` : ""}</li>`).join("")}</ul>
      <div style="margin-top:8px">${j.checks.map((c) => `<div class="small">${ic(c.ok ? "check" : "x", c.ok ? "ok" : "bad")} ${esc(c.check)} <span class="muted">— ${esc(c.detail)}</span></div>`).join("")}</div>
      <p class="muted small" style="margin:8px 0 0">${esc(j.note)}</p></div></td>`;
  } catch (err) { row.remove(); toast(err.message, "err"); }
}
document.addEventListener("click", async (e) => {
  const pay = e.target.closest("[data-pay]");
  if (pay) {
    pay.disabled = true;
    try { const r = await sapi("/api/shop/subscription/checkout", { method: "POST", body: JSON.stringify({ plan: pay.dataset.pay, period: pay.dataset.period }) });
      window.open(r.confirmation_url, "_blank", "noopener"); toast("Открыли страницу оплаты. После оплаты вернитесь сюда, подписка обновится сама.", "ok"); }
    catch (err) { toast(err.message, "err"); }
    pay.disabled = false; return;
  }
  if (e.target.closest("[data-journal]")) { toggleJournal(e.target.closest("[data-journal]")); return; }
  if (e.target.closest("#copySnip")) { try { await navigator.clipboard.writeText($("#snipText").textContent); toast("Код скопирован", "ok"); } catch (err) { toast("Не удалось скопировать: выделите код вручную", "warn"); } return; }
  const ok = e.target.closest("[data-ok]"), no = e.target.closest("[data-no]");
  if (!ok && !no) return;
  const id = (ok || no).dataset.ok || (ok || no).dataset.no;
  let note = "";
  if (no) { note = prompt("Причина отказа (покупатель её увидит):") ?? ""; if (note === null) return; }
  else if (!confirm("Вернуть деньги покупателю через вашу ЮKassa?")) return;
  (ok || no).disabled = true;
  try { await sapi(`/api/shop/refunds/${id}/${ok ? "approve" : "reject"}`, { method: "POST", body: JSON.stringify({ note }) }); toast(ok ? "Возврат отправлен в ЮKassa" : "Отказ сохранён", "ok"); }
  catch (err) { toast(err.message, "err"); }
  load();
});
$("#enter").onclick = () => { K.key = $("#key").value.trim(); sessionStorage.setItem("prilavok_shop_key", K.key); load(); };
$("#key").onkeydown = (e) => { if (e.key === "Enter") $("#enter").click(); };
$("#logout").onclick = () => { sessionStorage.removeItem("prilavok_shop_key"); location.reload(); };
if (K.key) load();

/* payment methods the shop's ЮKassa contract has: buyers see them before paying; in API mode they pick one here */
function renderMethods(m) {
  if (m.mode === "simulator") { $("#pmHint").textContent = "Демо-магазин: оплата идёт в симуляторе, способы оплаты не настраиваются."; $("#pm").innerHTML = ""; return; }
  $("#pmHint").textContent = m.choose_on_site
    ? "Подключение по API ЮKassa: покупатель выбирает способ прямо в Прилавке, страница ЮKassa откроется сразу на нём. Отметьте только те способы, что подключены в вашем договоре с ЮKassa."
    : "Подключение через MCP ЮKassa: способ оплаты покупатель выбирает на странице ЮKassa. Отметьте способы из вашего договора, покупатель увидит их до оплаты.";
  $("#pm").innerHTML = `<div class="pm-set">${Object.entries(m.all).map(([k, t]) =>
    `<label class="chk"><input type="checkbox" value="${k}"${m.methods.includes(k) ? " checked" : ""}> ${esc(t)}</label>`).join("")}</div>
    <button class="btn btn-s btn-sm" id="pmSave" style="margin-top:10px">Сохранить способы оплаты</button>`;
  $("#pmSave").onclick = async () => {
    const methods = [...document.querySelectorAll("#pm input:checked")].map((x) => x.value);
    if (!methods.length) return toast("Оставьте хотя бы один способ", "warn");
    try { await sapi("/api/shop/payment-methods", { method: "POST", body: JSON.stringify({ methods }) }); toast("Способы оплаты сохранены", "ok"); }
    catch (e) { toast(e.message, "err"); }
  };
}
