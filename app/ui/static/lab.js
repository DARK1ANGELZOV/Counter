"use strict";
/* Прилавок — team dashboard. Reads only measured data; the economics block uses only user-entered assumptions. */
const L = { m: null, auditAfter: 0 };
const n = (v, d = "—") => (v == null || Number.isNaN(v) ? d : v);
const sec = (v) => (v == null ? "—" : v < 60 ? `${Number(v).toFixed(1)} с` : `${(v / 60).toFixed(1)} мин`);
const time = (ts) => new Date(ts * 1000).toLocaleTimeString("ru-RU");
const kpi = (title, val, sub) => `<div class="kpi"><span>${title}</span><b class="num">${val}</b>${sub ? `<span>${sub}</span>` : ""}</div>`;
const kv = (rows) => `<div class="kv">${rows.map(([k, v, s]) => `<span>${k}</span><b>${v}</b>${s ? `<span class="sub">${s}</span>` : ""}`).join("")}</div>`;
const CH = { web_agent: "Веб: ИИ-помощник", web_ui: "Веб: поиск без ИИ", unknown: "Не определён (до разметки)" };
const chName = (c) => CH[c] || (c.startsWith("mcp:") ? `MCP-клиент «${c.slice(4)}»` : c);

async function load() {
  const [m, bench] = await Promise.all([api("/api/metrics"), api("/api/bench")]);
  L.m = m;
  $("#upd").textContent = "обновлено " + new Date().toLocaleTimeString("ru-RU");
  const paid = (m.per_shop || []).reduce((a, s) => a + s.paid, 0);
  const paidSum = (m.per_shop || []).reduce((a, s) => a + Number(s.paid_amount), 0);
  L.avgCheck = paid ? paidSum / paid : null;
  const sessions = m.funnel?.[0]?.sessions || 0;
  $("#kpis").innerHTML = [
    kpi("Сессий покупателей", sessions),
    kpi("Конверсия запрос → оплата", m.conversion_query_to_paid_pct != null ? m.conversion_query_to_paid_pct + "%" : "—", `оплачено: ${paid}`),
    kpi("Медиана: запрос → ссылка на оплату", sec(m.time_to_payment_link_s?.median), `n = ${n(m.time_to_payment_link_s?.n, 0)}`),
    kpi("Пустых выдач", m.search?.empty_rate_pct != null ? m.search.empty_rate_pct + "%" : "—", `поисков: ${n(m.search?.count, 0)}`),
    kpi("Оценка покупки (CSAT)", m.satisfaction?.csat_avg != null ? Number(m.satisfaction.csat_avg).toFixed(1) + " / 5" : "—", `ответов: ${n(m.satisfaction?.n, 0)}`),
    kpi("Заблокировано подмен суммы", n(m.safety?.mandate_blocked, 0), `на проверке у человека: ${n(m.safety?.on_hold, 0)}`),
  ].join("");
  const max = Math.max(1, ...(m.funnel || []).map((f) => f.sessions));
  $("#funnel").innerHTML = (m.funnel || []).map((f) => `<div class="fn"><span>${esc(f.stage)}</span><span class="t"><i style="width:${(f.sessions / max) * 100}%"></i></span><b>${f.sessions} · ${f.pct_of_start}%</b></div>`).join("") || `<p class="empty">Пока нет сессий.</p>`;
  const sat = m.satisfaction || {};
  $("#times").innerHTML = kv([
    ["Запрос → ссылка на оплату, медиана / p75", `${sec(m.time_to_payment_link_s?.median)} / ${sec(m.time_to_payment_link_s?.p75)}`],
    ["Запрос → оплачено, медиана / p75", `${sec(m.time_to_paid_s?.median)} / ${sec(m.time_to_paid_s?.p75)}`],
    ["Задержка поиска, медиана", m.search?.median_latency_ms != null ? m.search.median_latency_ms + " мс" : "—"],
    ["Магазинов в одной выдаче, в среднем", n(m.search?.avg_shops_in_results)],
    ["Сравнений", n(m.comparison?.count, 0), m.comparison?.avg_saving_rub != null ? `средняя разница лучшего и худшего варианта: ${rub(m.comparison.avg_saving_rub)}` : ""],
    ["Релевантность выдачи (оценка 1–5)", sat.relevance_avg != null ? `${Number(sat.relevance_avg).toFixed(1)} (n=${sat.relevance_n})` : "—"],
    ["Готовы воспользоваться снова", sat.reuse_avg != null && sat.n ? Math.round(sat.reuse_avg * 100) + "%" : "—"],
    ["Неудачных оплат / повторов / оплачено после отказа", `${n(m.recovery?.payment_failed, 0)} / ${n(m.recovery?.retries, 0)} / ${n(m.recovery?.paid_after_failure, 0)}`],
  ]);
  $("#perShop").innerHTML = (m.per_shop || []).length ? `<div class="tbl-wrap"><table class="tbl"><thead><tr><th>Магазин</th><th>Оплата</th><th>Заказы</th><th>Оплачено</th><th>Конв.</th><th>Сумма</th><th>Спасено после отказа</th></tr></thead><tbody>
    ${m.per_shop.map((s) => `<tr><td>${esc(s.shop)}</td><td>${s.gateway === "simulator" ? `<span class="badge b-sim">симулятор</span>` : `<span class="badge b-ai">ЮKassa</span>`}</td><td class="num">${s.orders}</td><td class="num">${s.paid}</td><td class="num">${n(s.conversion_order_to_paid_pct)}%</td><td class="num">${rub(s.paid_amount)}</td><td class="num">${s.recovered}</td></tr>`).join("")}</tbody></table></div>
    ${kv([["Подключено магазинов", n(m.shops?.connected, 0)], ["Время подключения, медиана", m.shops?.onboarding_ms?.median != null ? sec(m.shops.onboarding_ms.median / 1000) : "—", `измерено подключений: ${n(m.shops?.onboarding_ms?.n, 0)}`], ["Неудачных подключений", n(m.shops?.connect_failed, 0)], ["Проверок изоляции пройдено", `${n(m.shops?.verify_passed, 0)} из ${n(m.shops?.verify_runs, 0)}`]])}` : `<p class="empty">Заказов пока нет.</p>`;
  const pc = Object.entries(m.per_channel || {});
  $("#perChannel").innerHTML = pc.length ? kv(pc.map(([c, v]) => [chName(c), `${v.paid} из ${v.orders}`, "оплачено из оформленных"])) : `<p class="empty">Заказов пока нет.</p>`;
  const t = m.turnover || {};
  $("#turnover").innerHTML = kv([["ЮKassa (тестовый или боевой магазин)", rub(t.yookassa_test_or_live)], ["Симулятор (не деньги)", rub(t.simulator)]]) + `<p class="muted small">${esc(t.note || "")}</p>`;
  renderExp(m.experiment);
  renderBench(bench);
  calc();
}

function renderExp(e) {
  if (!e) { $("#exp").innerHTML = ""; return; }
  const col = (a) => [a.n, sec(a.median_duration_s), a.mean_total_cost != null ? rub(a.mean_total_cost) : "—", n(a.median_actions), a.quality_avg != null ? Number(a.quality_avg).toFixed(1) : "—", a.csat_avg != null ? Number(a.csat_avg).toFixed(1) : "—", a.reuse_avg != null ? Number(a.reuse_avg).toFixed(1) : "—"];
  const A = col(e.A), B = col(e.B);
  const rows = ["Выполнено заданий", "Время, медиана", "Итоговая стоимость, среднее", "Действий, медиана", "Качество выбора (1–5)", "Удобство (1–5)", "Воспользуюсь снова (1–5)"];
  $("#exp").innerHTML = `<div class="tbl-wrap"><table class="tbl"><thead><tr><th></th><th>A: сам, через сайты</th><th>B: через Прилавок</th></tr></thead><tbody>
    ${rows.map((r, i) => `<tr><th>${r}</th><td class="num">${A[i]}</td><td class="num">${B[i]}</td></tr>`).join("")}</tbody></table></div>
    ${kv([["Пар (один участник прошёл оба варианта)", n(e.paired?.n_pairs, 0)], ["Сэкономлено времени в паре, медиана", sec(e.paired?.median_time_saved_s)]])}
    <p class="callout warn small" style="margin-top:10px">${esc(e.caveat)}</p>`;
}

function renderBench(b) {
  const r = b.mandate_redteam;
  $("#redteam").innerHTML = r ? kv([["Сценариев атаки", r.scenarios], ["Отражено", `${r.defended} из ${r.scenarios}`], ["Платежей с неверной суммой", r.wrong_amount_payments], ["Дублей платежа", r.duplicate_payments], ["Заблокировано политикой / передано человеку", `${r.blocked_by_policy} / ${r.escalated_to_human}`]]) +
    `<p class="muted small">${esc(r.environment)} · ${esc(r.date_utc)}</p>` : `<p class="empty">Прогона ещё не было: make redteam</p>`;
  const c = b.commerce_benchmark;
  $("#bench").innerHTML = c ? kv([["Сценариев пройдено", `${c.passed} из ${c.total}`], ["Режим", esc(c.mode)], ["Медиана до ссылки на оплату", sec(c.median_s_to_link)]]) +
    `<div class="tbl-wrap" style="margin-top:10px"><table class="tbl"><tbody>${(c.scenarios || []).map((s) => `<tr><td>${s.passed ? ic("check", "ok") : ic("x", "bad")}</td><td>${esc(s.title)}</td><td class="num">${s.tool_calls} выз.</td></tr>`).join("")}</tbody></table></div>
    <p class="muted small">${esc(c.environment)} · ${esc(c.date_utc)}. Режим tool-path: сценарии проходят инструменты без LLM.</p>` : `<p class="empty">Прогона ещё не было: make bench</p>`;
}

async function loadLogs() {
  const [a, e] = await Promise.all([api(`/api/audit?after=0`), api("/api/events/recent")]);
  $("#audit").innerHTML = a.slice(-80).reverse().map((x) => `<div class="${/^[A-Z_]+$/.test(String(x.status)) ? "er" : ""}"><span>${time(x.ts)}</span><span class="src">${esc(String(x.source).toUpperCase())}</span><span>${esc(x.tool || x.kind)} → ${esc(x.status)}${x.duration_ms != null ? ` · ${x.duration_ms} мс` : ""}</span></div>`).join("") || `<p class="empty">Пусто</p>`;
  $("#events").innerHTML = e.slice(0, 80).map((x) => `<div><span>${time(x.ts)}</span><span class="src">${esc(x.name)}</span><span>${esc([x.channel, x.shop_id, x.order_id].filter(Boolean).join(" · "))}</span></div>`).join("") || `<p class="empty">Пусто</p>`;
}

/* economics: assumptions only */
const val = (id) => { const v = $(id).value; return v === "" ? null : Number(v); };
function calc() {
  const s = val("#c_sessions"), c = val("#c_conv"), ch = val("#c_check"), fee = val("#c_fee"), inc = val("#c_incr");
  if ([s, c, ch].some((x) => x == null)) { $("#calcOut").innerHTML = `<p class="empty">Заполните сессии, конверсию и средний чек.</p>`; return; }
  const orders = s * c / 100, gmv = orders * ch;
  const out = [kpi("Оплаченных заказов в месяц", Math.round(orders).toLocaleString("ru-RU")), kpi("Оборот через Прилавок", rub(Math.round(gmv)))];
  if (inc != null) out.push(kpi("Из него дополнительный", rub(Math.round(gmv * inc / 100)), "по вашей доле прироста"));
  if (fee != null) out.push(kpi("Комиссия ЮKassa с оборота", rub(Math.round(gmv * fee / 100))), ...(inc != null ? [kpi("Из неё с дополнительного оборота", rub(Math.round(gmv * inc / 100 * fee / 100)))] : []));
  $("#calcOut").innerHTML = out.join("");
}
$$(".calc input").forEach((i) => i.addEventListener("input", calc));
document.addEventListener("click", (e) => {
  const f = e.target.closest("[data-fill]"); if (!f || !L.m) return;
  if (f.dataset.fill === "conv") { if (L.m.conversion_query_to_paid_pct == null) return toast("Данных о конверсии пока нет", "warn"); $("#c_conv").value = L.m.conversion_query_to_paid_pct; }
  if (f.dataset.fill === "check") { if (L.avgCheck == null) return toast("Оплат пока нет", "warn"); $("#c_check").value = Math.round(L.avgCheck); }
  toast("Подставлено измеренное значение. На демо-каталогах оно не отражает реальный рынок", "warn"); calc();
});
async function loadEco() {
  const e = await api("/api/economy"); const t = e.mcp.total, k = e.tokens;
  const n = (v) => (v == null ? "—" : Number(v).toLocaleString("ru-RU"));
  $("#eco").innerHTML = `<div class="kv" style="grid-template-columns:auto 1fr">
      <span>Запросов продукта к ЮKassa</span><b>${n(t.tool_calls + t.cache_hits)}</b>
      <span>HTTP-запросов к MCP ЮKassa на деле</span><b>${n(t.http_requests)} вместо ${n(t.naive_http_requests)} (−${t.saved_pct ?? 0}%)</b>
      <span>Ответов из кэша (финальные статусы, повторные чтения)</span><b>${n(t.cache_hits)} (${t.cache_hit_pct ?? 0}%)</b>
      <span>Вызовов без нового initialize (одна сессия)</span><b>${n(t.sessions_reused)}</b></div>
    <p class="muted small">${esc(e.mcp.note)}</p>
    ${k ? `<table class="tbl" style="margin-top:10px"><thead><tr><th>Ответ инструмента</th><th>Было, токенов</th><th>Компактно</th><th>«Не изменилось»</th></tr></thead><tbody>
      ${k.rows.map((r) => `<tr><td>${esc(r.tool)}</td><td class="num">${n(r.tokens_before)}</td><td class="num">${n(r.tokens_after)} (−${Math.round(100 - 100 * r.tokens_after / r.tokens_before)}%)</td><td class="num">${n(r.tokens_unchanged)}</td></tr>`).join("")}
      <tr><th>10 опросов статуса заказа</th><td class="num">${n(k.polling_10x_order_status.before)}</td><td class="num" colspan="2"><b>${n(k.polling_10x_order_status.after)}</b> (−${Math.round(100 - 100 * k.polling_10x_order_status.after / k.polling_10x_order_status.before)}%)</td></tr></tbody></table>
      <p class="muted small">Модель ${esc(k.model)}; ${esc(k.note)}</p>` : `<p class="muted small">Замер токенов ещё не запускался: python -m bench.token_economy</p>`}`;
}
$("#refresh").onclick = () => { load(); loadLogs(); loadEco(); };
load().catch((e) => toast(e.message, "err")); loadLogs().catch(() => {}); loadEco().catch(() => {});
