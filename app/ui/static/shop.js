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
  $("#badges").innerHTML = (s.payment_mode === "yookassa_mcp" ? `<span class="badge b-ai">ЮKassa MCP</span>` : `<span class="badge b-sim">демо-оплата</span>`) +
    (s.receipt?.enabled ? ` <span class="badge b-ok">чеки 54-ФЗ</span>` : "");
  $("#kpis").innerHTML = [["Заказов через Прилавок", n(me.orders)], ["Оплачено", n(me.paid)], ["Сумма оплат", rub(me.paid_amount)],
    ["Конверсия заказ → оплата", me.conversion_pct == null ? "—" : me.conversion_pct + "%"], ["Возвраты ждут решения", n(me.refunds_waiting)],
    ["Уведомления ЮKassa", w.count ? `${n(w.count)} · ${esc(w.last_event || "")}` : (s.payment_mode === "yookassa_mcp" ? "не приходили" : "—")]]
    .map(([t, v]) => `<div class="kpi"><span>${t}</span><b>${v}</b></div>`).join("");
  const [dem, rf, ord] = await Promise.all([sapi("/api/shop/demand"), sapi("/api/shop/refunds"), sapi("/api/shop/orders")]);
  $("#demand").innerHTML = dem.length ? `<table class="tbl dem"><thead><tr><th>Товар</th><th>Цена сейчас</th><th>Ждут</th><th>Порог (максимум / медиана)</th><th>Автопокупок</th></tr></thead><tbody>
    ${dem.map((d) => `<tr><td>${esc(d.name)}</td><td class="num">${rub(d.price)}</td><td class="num"><b>${d.buyers}</b> · ${d.units} шт.</td><td class="num">${rub(d.target_max)} / ${rub(d.target_median)}</td><td class="num">${d.auto}</td></tr>`).join("")}</tbody></table>`
    : `<p class="muted">Пока никто не ждёт снижения цены на ваши товары.</p>`;
  $("#refunds").innerHTML = rf.length ? `<table class="tbl"><thead><tr><th>Заказ</th><th>Что</th><th>Сумма</th><th>Причина</th><th>Статус</th><th></th></tr></thead><tbody>
    ${rf.map((r) => `<tr><td>${esc(r.order_id)}</td><td class="small">${r.lines.map((l) => `${esc(l.name)} × ${l.quantity}`).join(", ")}${r.delivery ? " + доставка" : ""}</td><td class="num">${rub(r.amount)}</td>
      <td class="small">${esc(r.reason || "—")}</td><td><span class="badge ${r.status === "succeeded" ? "b-ok" : r.status === "requested" ? "b-warn" : "b-n"}">${esc(r.status_text)}</span></td>
      <td>${r.status === "requested" ? `<button class="btn btn-p btn-sm" data-ok="${r.id}">Одобрить и вернуть</button> <button class="btn btn-g btn-sm" data-no="${r.id}">Отказать</button>` : ""}</td></tr>`).join("")}</tbody></table>`
    : `<p class="muted">Заявок нет.</p>`;
  $("#orders").innerHTML = ord.length ? `<table class="tbl"><thead><tr><th>Заказ</th><th>Товары</th><th>Получение</th><th>Сумма</th><th>Статус</th></tr></thead><tbody>
    ${ord.map((o) => `<tr><td>${esc(o.order_id)}<div class="muted small">${esc(o.channel || "")}</div></td><td class="small">${o.items.map((i) => `${esc(i.name)} × ${i.quantity}`).join(", ")}</td>
      <td class="small">${o.fulfillment?.type === "delivery" ? "доставка" : "самовывоз"}</td><td class="num">${rub(o.total)}</td><td><span class="badge ${o.status === "paid" ? "b-ok" : "b-n"}">${esc(o.status_text.split(" (")[0])}</span></td></tr>`).join("")}</tbody></table>`
    : `<p class="muted">Заказов пока нет.</p>`;
}
document.addEventListener("click", async (e) => {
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
