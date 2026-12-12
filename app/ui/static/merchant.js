"use strict";
/* Прилавок — merchant onboarding & diagnostics. Secrets are sent once over HTTPS and never stored in the browser. */
const M = { step: 1, state: null, metrics: null };
const adminTok = () => sessionStorage.getItem("prilavok_admin") || "";
const adminApi = (path, body) => api(path, { method: "POST", headers: { "X-Admin-Token": adminTok() }, body: JSON.stringify(body || {}) });
const pct = (v) => (v == null ? "—" : Math.round(v * 100) + "%");
const ms = (v) => (v == null ? "—" : v < 1000 ? v + " мс" : (v / 1000).toFixed(1) + " с");
const COVER = { availability: "Наличие указано", description: "Есть описание", params: "Есть характеристики", delivery_rules: "Правила доставки", pickup_rules: "Правила самовывоза", discount: "Со скидкой (oldprice)" };

async function boot() {
  M.state = await api("/api/state");
  $("#mcpEp").innerHTML = `MCP-адрес для ИИ-клиентов: <code class="mono">${esc(M.state.mcp_endpoint)}</code>`;
  if (!M.state.simulator_allowed) { $("#simOpt").hidden = true; }
  const base = location.origin;
  $("#demoFeeds").innerHTML = M.state.demo_feeds.length ? `Для пробы: ${M.state.demo_feeds.map((f) => `<button type="button" class="linkbtn" data-feed="${esc(base + "/demo-feeds/" + f)}">${esc(f)}</button>`).join(", ")}` : "";
  renderTokState();
  await renderShops();
}

/* ---------------- wizard */
function go(n) {
  if (n > M.step) {
    if (M.step === 1 && !validate1()) return;
    if (M.step === 2 && n === 3 && !validate2()) return;
  }
  M.step = n;
  $$(".pane").forEach((p) => (p.hidden = Number(p.dataset.pane) !== n));
  $$("#steps li").forEach((li, i) => { li.classList.toggle("on", i + 1 === n); li.classList.toggle("done", i + 1 < n); });
  if (n === 3) renderSummary();
  $(`.pane[data-pane="${n}"] input`)?.focus();
}
function err(el, msg) { toast(msg, "err"); el.focus(); return false; }
function validate1() {
  if ($("#f_name").value.trim().length < 2) return err($("#f_name"), "Укажите название магазина");
  if (!/^https?:\/\/\S+$/.test($("#f_feed").value.trim())) return err($("#f_feed"), "Нужна ссылка на фид, начинающаяся с https://");
  return true;
}
const mode = () => $("input[name=mode]:checked").value;
function validate2() {
  if (mode() === "yookassa_mcp" && $("#f_token").value.trim().length < 8) return err($("#f_token"), "Вставьте MCP-токен ЮKassa");
  if (mode() === "yookassa_api" && !/^\d{3,}$/.test($("#f_k_id").value.trim())) return err($("#f_k_id"), "shopId — это число из кабинета ЮKassa");
  if (mode() === "yookassa_api" && !/^(test|live)_\S{8,}$/.test($("#f_k_secret").value.trim())) return err($("#f_k_secret"), "Секретный ключ начинается с test_ или live_");
  return true;
}
function renderSummary() {
  const tok = $("#f_token").value.trim();
  $("#summary").innerHTML = `<dl class="sumry" style="display:contents">
    <dt>Магазин</dt><dd>${esc($("#f_name").value.trim())}</dd>
    <dt>Фид</dt><dd>${esc($("#f_feed").value.trim())}</dd>
    <dt>Самовывоз</dt><dd>${esc($("#f_pickup").value.trim() || "не указан")}</dd>
    <dt>Оплата</dt><dd>${mode() === "simulator" ? `<span class="badge b-sim">Симулятор, без денег</span>` : mode() === "yookassa_api" ? `API ЮKassa · shopId ${esc($("#f_k_id").value.trim())}` : `ЮKassa MCP · токен …${esc(tok.slice(-4))}`}</dd>
    <dt>Что проверим</dt><dd>${mode() === "yookassa_api" ? "фид доступен → разобран → товары есть → ключ API принят (GET /me) → каталог импортирован" : "фид доступен → разобран → товары есть → MCP отвечает (tools/list) → нужные инструменты есть → каталог импортирован"}</dd></dl>`;
}
document.addEventListener("click", (e) => {
  const nx = e.target.closest("[data-next]"); if (nx) go(Number(nx.dataset.next));
  const fd = e.target.closest("[data-feed]"); if (fd) { $("#f_feed").value = fd.dataset.feed; if (!$("#f_name").value) $("#f_name").focus(); }
});
$$("input[name=mode]").forEach((r) => r.addEventListener("change", () => { $("#mcpFields").hidden = mode() !== "yookassa_mcp"; $("#apiFields").hidden = mode() !== "yookassa_api"; }));

function checklist(list) {
  return `<ul class="chk">${list.map((c) => `<li class="${c.ok ? "" : "bad"}"><span class="ic">${ic(c.ok ? "check" : "x")}</span><span>${esc(c.check)}</span><span class="ms">${c.ms != null ? ms(c.ms) : ""}</span>${c.detail || c.error ? `<span class="d">${esc(c.detail || c.error)}</span>` : ""}</li>`).join("")}</ul>`;
}
$("#connectBtn").onclick = async () => {
  if (!adminTok()) { openSheet("#tokSheet"); toast("Сначала введите ключ оператора", "warn"); return; }
  const btn = $("#connectBtn"); btn.disabled = true; btn.innerHTML = `<span class="dots">Проверяю фид и подключение</span>`;
  $("#connectOut").innerHTML = `<div class="skel" style="height:140px;margin-top:16px"></div>`;
  const body = { name: $("#f_name").value.trim(), feed_url: $("#f_feed").value.trim(), payment_mode: mode(),
    pickup_address: $("#f_pickup").value.trim() || null,
    receipts: mode() !== "simulator" && $("#f_receipts").checked, tax_system_code: Number($("#f_tax").value), vat_code: Number($("#f_vat").value) };
  if (mode() === "yookassa_mcp") Object.assign(body, { mcp_token: $("#f_token").value.trim(), gateway_id: $("#f_gw").value.trim() || null,
    api_shop_id: $("#f_api_id").value.trim() || null, api_secret: $("#f_api_secret").value.trim() || null });
  if (mode() === "yookassa_api") Object.assign(body, { api_shop_id: $("#f_k_id").value.trim(), api_secret: $("#f_k_secret").value.trim() });
  const t0 = performance.now();
  let r;
  try { r = await adminApi("/api/admin/shops", body); } catch (e2) { r = { ok: false, error: { message: e2.message } }; }
  btn.disabled = false; btn.textContent = "Подключить и проверить";
  if (r.ok === false) {
    const checks = r.error.details?.checks || [];
    $("#connectOut").innerHTML = `<div class="callout err"><b>Не получилось подключить.</b> ${esc(r.error.message)}</div>${checks.length ? checklist(checks) : ""}`;
    return;
  }
  ["#f_token", "#f_api_secret"].forEach((s) => ($(s).value = ""));
  const wall = Math.round(performance.now() - t0);
  $("#connectOut").innerHTML = `<div class="callout ok"><b>«${esc(r.name)}» подключён.</b> Товаров: ${r.offers}. Время проверки на сервере: ${ms(r.onboarding_ms)} (вместе с сетью ${ms(wall)}).</div>
    ${r.merchant_key ? `<div class="callout warn" style="margin-top:10px"><b>Ключ кабинета магазина — сохраните сейчас, он показывается один раз:</b>
      <div class="row" style="gap:6px;margin-top:6px;flex-wrap:nowrap"><input class="input mono" readonly value="${esc(r.merchant_key)}" style="min-height:38px;font-size:13px"><button class="btn btn-s btn-sm" data-copy-hook="${esc(r.merchant_key)}">Копировать</button></div>
      <p class="small" style="margin:6px 0 0">С ним магазин входит в <a href="/shop">кабинет</a>: свои заказы, возвраты и спрос покупателей. Хранится только хэш ключа.</p></div>` : ""}
    ${checklist(r.checks)}
    <div class="acts"><button class="btn btn-ai" data-verify="${esc(r.shop_id)}">Проверить изоляцию и тестовый платёж</button><a class="btn btn-s" href="/shop">Кабинет магазина</a><a class="btn btn-s" href="/">Найти свои товары как покупатель</a></div><div data-vout="${esc(r.shop_id)}"></div>`;
  $$("#steps li").forEach((li) => { li.classList.remove("on"); li.classList.add("done"); });
  await renderShops();
};

/* ---------------- shops & diagnostics */
async function renderShops() {
  const [st, mt] = await Promise.all([api("/api/state"), api("/api/metrics").catch(() => null)]);
  M.state = st; M.metrics = mt;
  const per = Object.fromEntries((mt?.per_shop || []).map((s) => [s.shop, s]));
  const shops = st.shops.filter((s) => s.status !== "disabled");
  $("#shops").innerHTML = shops.length ? shops.map((s) => shopCard(s, per[s.name])).join("") :
    `<div class="state card pad"><div class="ico">${ic("shop")}</div><b>Пока нет магазинов</b><p class="muted">Подключите первый магазин выше.</p></div>`;
}
/* HTTP notifications: YooKassa sets them only in the shop's personal account (Интеграция → HTTP-уведомления). */
function webhookBlock(s) {
  const w = s.webhook || {};
  const got = w.count > 0;
  return `<div class="blk" style="margin-top:12px"><h4>HTTP-уведомления ЮKassa ${got ? `<span class="badge b-ok">приходят</span>` : `<span class="badge b-warn">не настроены</span>`}</h4>
    <div class="row" style="gap:6px;flex-wrap:nowrap"><input class="input mono" readonly value="${esc(s.webhook_url)}" aria-label="Адрес для уведомлений" style="min-height:38px;font-size:13px">
      <button class="btn btn-s btn-sm" data-copy-hook="${esc(s.webhook_url)}">Копировать</button></div>
    ${got ? `<p class="small" style="margin:8px 0 0">Получено: ${w.count} · последнее «${esc(w.last_event)}» ${new Date(w.last_ts * 1000).toLocaleString("ru-RU")} с ${esc(w.last_ip)}</p>`
      : `<ol class="small" style="margin:8px 0 0;padding-left:18px"><li>Личный кабинет ЮKassa → <b>Интеграция → HTTP-уведомления</b>.</li><li>Вставьте адрес выше.</li>
        <li>Отметьте события <code>payment.succeeded</code>, <code>payment.canceled</code>, <code>refund.succeeded</code> и сохраните.</li></ol>
        <p class="muted small" style="margin:6px 0 0">Без уведомлений заказы всё равно подтверждаются — Прилавок сам проверяет платёж через get_payment, но позже.</p>`}
    <p class="muted small" style="margin:6px 0 0">Принимаем только с адресов ЮKassa; статус каждого уведомления перепроверяется через MCP.</p></div>`;
}
document.addEventListener("click", async (e) => {
  const b = e.target.closest("[data-copy-hook]"); if (!b) return;
  try { await navigator.clipboard.writeText(b.dataset.copyHook); toast("Адрес скопирован", "ok"); } catch (err) { toast("Скопируйте адрес вручную", "warn"); }
});
function shopCard(s, m) {
  const st = s.import_stats || {}; const cov = st.coverage || {};
  const sim = s.payment_mode === "simulator";
  const rejected = Object.entries(st.rejected || {});
  const rules = (list) => (list && list.length ? list.map((o) => `${Number(o.cost) ? rub(o.cost) : "бесплатно"}${o.days ? ", " + esc(o.days) + " дн." : ""}`).join(" · ") : "нет в фиде");
  return `<article class="card shop">
    <div class="shop-h"><h3>${esc(s.name)}</h3>
      ${s.receipt?.enabled ? `<span class="badge b-ok" title="Сценарий «Платёж и чек одновременно»">чеки 54-ФЗ</span>` : ""}
      <span class="badge ${s.status === "active" ? "b-ok" : "b-err"}">${s.status === "active" ? "работает" : esc(s.status)}</span>
      ${sim ? `<span class="badge b-sim">оплата: симулятор</span>` : `<span class="badge b-ai">оплата: ЮKassa MCP</span>`}
      ${s.token_fingerprint ? `<span class="muted small mono">${esc(s.token_fingerprint)}</span>` : ""}
      <span class="sp"></span><span class="muted small">подключён за ${ms(s.onboarding_ms)}</span></div>
    <div class="sgrid">
      <div class="blk"><h4>Каталог</h4>
        <div class="kv"><span>В фиде</span><b>${st.in_feed ?? "—"}</b><span>Принято</span><b>${st.accepted ?? s.offers}</b><span>Отклонено</span><b>${rejected.reduce((a, [, n]) => a + n, 0)}</b></div>
        ${rejected.length ? `<p class="small" style="color:var(--err);margin:8px 0 0">Отклонены: ${rejected.map(([k, n]) => `${esc(k)} — ${n}`).join(", ")}</p>` : ""}
        <div style="margin-top:12px">${Object.entries(COVER).map(([k, t]) => `<div class="bar"><span class="lbl"><span>${t}</span><span>${pct(cov[k])}</span></span><span class="t"><i class="${(cov[k] ?? 0) < 0.6 && k !== "discount" ? "lo" : ""}" style="width:${Math.round((cov[k] ?? 0) * 100)}%"></i></span></div>`).join("")}</div>
        <p class="muted small" style="margin:6px 0 0">Обновлён: ${s.last_import_at ? new Date(s.last_import_at * 1000).toLocaleString("ru-RU") : "—"}</p></div>
      <div class="blk"><h4>Получение и оплата</h4>
        <div class="kv"><span>Доставка</span><b>${rules(st.shop_delivery)}</b><span>Самовывоз</span><b>${rules(st.shop_pickup)}</b></div>
        <p class="small" style="margin:8px 0">${esc(s.pickup?.address || "")}</p>
        <h4 style="margin-top:12px">Инструменты MCP</h4><div class="tools">${(s.mcp_tools || []).map((t) => `<code>${esc(t)}</code>`).join("") || "—"}</div>
        ${s.api_enrichment ? `<p class="muted small" style="margin:8px 0 0">Причины отказов: read-only API подключён</p>` : `<p class="muted small" style="margin:8px 0 0">Причины отказов: только MCP (API не подключён)</p>`}</div>
      <div class="blk"><h4>Заказы через Прилавок</h4>
        ${m ? `<div class="kv"><span>Заказов</span><b>${m.orders}</b><span>Оплачено</span><b>${m.paid}</b><span>Конверсия заказ → оплата</span><b>${m.conversion_order_to_paid_pct ?? "—"}%</b><span>Сумма оплат</span><b>${rub(m.paid_amount)}</b><span>Неудачных попыток</span><b>${m.failed_attempts}</b><span>Оплачено после отказа</span><b>${m.recovered}</b></div>
        ${sim ? `<p class="muted small" style="margin:8px 0 0">Симулятор: это не деньги, только проверка сценария.</p>` : ""}` : `<p class="muted small">Заказов пока не было.</p>`}</div>
    </div>
    ${sim ? "" : webhookBlock(s)}
    <details style="margin-top:12px"><summary class="small muted" style="cursor:pointer">Шаги подключения</summary>${checklist(s.checks || [])}</details>
    <div class="acts"><button class="btn btn-ai btn-sm" data-verify="${esc(s.shop_id)}">Проверить изоляцию и тестовый платёж</button>
      <button class="btn btn-s btn-sm" data-reimport="${esc(s.shop_id)}">Обновить каталог из фида</button>
      <a class="btn btn-s btn-sm" href="/shop" title="Заказы, возвраты, виджет для сайта, качество фида">Кабинет и виджет</a>
      <button class="btn btn-g btn-sm" data-disable="${esc(s.shop_id)}">Отключить</button></div>
    <div data-vout="${esc(s.shop_id)}"></div>
  </article>`;
}
document.addEventListener("click", async (e) => {
  const v = e.target.closest("[data-verify]"), ri = e.target.closest("[data-reimport]"), di = e.target.closest("[data-disable]");
  if (!(v || ri || di)) return;
  if (!adminTok()) { openSheet("#tokSheet"); toast("Нужен ключ оператора", "warn"); return; }
  const b = v || ri || di; const id = b.dataset.verify || b.dataset.reimport || b.dataset.disable;
  b.disabled = true; const label = b.textContent;
  try {
    if (v) {
      b.innerHTML = `<span class="dots">Проверяю</span>`;
      const r = await adminApi(`/api/admin/shops/${encodeURIComponent(id)}/verify`);
      if (r.ok === false) throw new Error(r.error.message);
      $$(`[data-vout="${CSS.escape(id)}"]`).forEach((el) => (el.innerHTML = `<div class="callout ${r.passed ? "ok" : "err"}"><b>${r.passed ? "Все проверки пройдены" : "Есть проблемы"}</b> · ${ms(r.total_ms)}</div>${checklist(r.checks)}`));
    }
    if (ri) { const r = await adminApi(`/api/admin/shops/${encodeURIComponent(id)}/reimport`); if (r.ok === false) throw new Error(r.error.message); toast(`Каталог обновлён: ${r.offers} товаров`, "ok"); await renderShops(); }
    if (di) { if (!confirm("Отключить магазин? Его товары перестанут находиться, новые заказы не создадутся.")) return; await adminApi(`/api/admin/shops/${encodeURIComponent(id)}/disable`); toast("Магазин отключён"); await renderShops(); }
  } catch (err2) { toast(err2.message, "err"); }
  finally { b.disabled = false; if (v) b.textContent = label; }
});

/* ---------------- operator key */
/* ---------------- refunds (operator) */
const adminGet = (path) => api(path, { headers: { "X-Admin-Token": adminTok() } });
async function renderRefunds() {
  if (!adminTok()) return;
  let reqs = [], orders = [];
  try { [reqs, orders] = await Promise.all([adminGet("/api/admin/refunds"), adminGet("/api/admin/orders")]); }
  catch (e) { $("#refunds").innerHTML = `<p class="muted small">${esc(e.message)}</p>`; return; }
  const open = reqs.filter((r) => r.status === "requested");
  const done = reqs.filter((r) => r.status !== "requested").slice(0, 10);
  const line = (r) => `${r.lines.map((l) => `${esc(l.name)} × ${l.quantity}`).join(", ")}${r.delivery ? " + доставка " + rub(r.delivery) : ""}`;
  $("#refunds").innerHTML = `
    <h4 style="margin:6px 0">Заявки покупателей ${open.length ? `<span class="badge b-warn">${open.length}</span>` : ""}</h4>
    ${open.length ? open.map((r) => `<div class="blk" style="margin-bottom:8px" data-rf="${r.id}"><div class="row"><b>${esc(r.order_id)} · ${esc(r.shop_name)} · ${rub(r.amount)}</b><span class="sp"></span>
      <button class="btn btn-p btn-sm" data-rf-ok="${r.id}">Одобрить и вернуть</button><button class="btn btn-g btn-sm" data-rf-no="${r.id}">Отказать</button></div>
      <div class="small">${line(r)} · причина: «${esc(r.reason || "—")}»</div></div>`).join("") : `<p class="muted small">Новых заявок нет.</p>`}
    <h4 style="margin:14px 0 6px">Оплаченные заказы</h4>
    ${orders.length ? `<div style="overflow-x:auto"><table class="tbl"><thead><tr><th>Заказ</th><th>Магазин</th><th>Сумма</th><th>Статус</th><th></th></tr></thead><tbody>
      ${orders.map((o) => `<tr><td class="mono">${esc(o.order_id)}</td><td>${esc(o.shop_name)}<div class="muted small">${o.payment_gateway === "ЮKassa MCP" ? "ЮKassa" : "симулятор"}</div></td><td class="num">${rub(o.total)}</td>
        <td>${esc(o.status_text.split(" (")[0])}</td><td>${o.status !== "refunded" ? `<button class="btn btn-s btn-sm" data-rf-order="${esc(o.order_id)}">Оформить возврат</button>` : ""}</td></tr>
        <tr hidden data-rf-form="${esc(o.order_id)}"><td colspan="5"><div class="blk">${o.items.map((i) => `<label class="row small" style="justify-content:flex-start;gap:8px;margin:4px 0">
          <input type="number" min="0" max="${i.quantity}" value="0" style="width:64px" class="input" data-rf-q="${esc(i.offer_id)}"> ${esc(i.name)} (куплено ${i.quantity}, ${rub(i.unit_price)})</label>`).join("")}
          <div class="row" style="gap:8px;margin-top:6px"><input class="input" placeholder="Причина" data-rf-reason style="flex:1">
          <button class="btn btn-p btn-sm" data-rf-go="${esc(o.order_id)}">Вернуть выбранное</button><button class="btn btn-s btn-sm" data-rf-all="${esc(o.order_id)}">Вернуть весь остаток</button></div></div></td></tr>`).join("")}
      </tbody></table></div>` : `<p class="muted small">Оплаченных заказов пока нет.</p>`}
    ${done.length ? `<h4 style="margin:14px 0 6px">Последние возвраты</h4>${done.map((r) => `<div class="small" style="margin:4px 0">
      <span class="badge ${r.status === "succeeded" ? "b-ok" : ["rejected", "canceled", "failed"].includes(r.status) ? "b-err" : "b-n"}">${esc(r.status_text)}</span>
      ${esc(r.order_id)} · ${rub(r.amount)} · ${line(r)}${r.refund_id ? ` · <span class="mono">${esc(r.refund_id)}</span> <button class="linkbtn" data-rf-rc="${r.id}">чек</button>` : ""}<span data-rf-rcv="${r.id}"></span></div>`).join("")}` : ""}`;
}
document.addEventListener("click", async (e) => {
  const ok = e.target.closest("[data-rf-ok]"), no = e.target.closest("[data-rf-no]"), ord = e.target.closest("[data-rf-order]");
  const go = e.target.closest("[data-rf-go]"), all = e.target.closest("[data-rf-all]"), rc = e.target.closest("[data-rf-rc]");
  if (!(ok || no || ord || go || all || rc)) return;
  if (ord) { const tr = $(`[data-rf-form="${CSS.escape(ord.dataset.rfOrder)}"]`); tr.hidden = !tr.hidden; return; }
  if (rc) {
    const r = await adminGet(`/api/admin/refunds/${rc.dataset.rfRc}/receipts`);
    const x = r.receipts?.[0];
    $(`[data-rf-rcv="${rc.dataset.rfRc}"]`).textContent = x ? ` · чек ${x.status}${x.fiscal_document_number ? ", ФД № " + x.fiscal_document_number : ""}` : " · чека пока нет";
    return;
  }
  const b = ok || no || go || all; b.disabled = true;
  try {
    if (ok) { const r = await adminApi(`/api/admin/refunds/${ok.dataset.rfOk}/approve`); if (r.ok === false) throw new Error(r.error.message); toast(`Возврат ${rub(r.amount)}: ${r.status_text}`, "ok"); }
    if (no) { const note = prompt("Причина отказа (увидит покупатель)") || ""; const r = await adminApi(`/api/admin/refunds/${no.dataset.rfNo}/reject`, { note }); if (r.ok === false) throw new Error(r.error.message); toast("Заявка отклонена"); }
    if (go || all) {
      const id = (go || all).dataset.rfGo || (go || all).dataset.rfAll; const form = $(`[data-rf-form="${CSS.escape(id)}"]`);
      const items = all ? null : $$("[data-rf-q]", form).map((i) => ({ offer_id: i.dataset.rfQ, quantity: Number(i.value) })).filter((x) => x.quantity > 0);
      if (items && !items.length) throw new Error("Укажите количество хотя бы у одного товара");
      if (!confirm(all ? "Вернуть покупателю весь остаток заказа?" : "Вернуть выбранные товары?")) return;
      const r = await adminApi(`/api/admin/orders/${encodeURIComponent(id)}/refunds`, { items, reason: $("[data-rf-reason]", form).value.trim() });
      if (r.ok === false) throw new Error(r.error.message);
      toast(`Возврат ${rub(r.amount)}: ${r.status_text}`, "ok");
    }
  } catch (err) { toast(err.message, "err"); } finally { b.disabled = false; renderRefunds(); }
});

function renderTokState() { $("#tokState").textContent = adminTok() ? "Ключ сохранён для этой вкладки." : "Ключ не введён."; $("#tokBtn").innerHTML = `<span class="lg">Ключ оператора</span><span class="xs">Ключ</span>${adminTok() ? " " + ic("check", "ok") : ""}`; }
$("#tokBtn").onclick = () => openSheet("#tokSheet");
$("#tokSave").onclick = async () => {
  const v = $("#f_admin").value.trim(); if (!v) return;
  try { await api("/api/admin/check", { method: "POST", headers: { "X-Admin-Token": v } }); }
  catch (e) { toast("Ключ не подошёл", "err"); return; }
  sessionStorage.setItem("prilavok_admin", v); $("#f_admin").value = ""; renderTokState(); renderRefunds(); closeSheets(); toast("Ключ принят", "ok");
};
$("#scrim").onclick = closeSheets; $$("[data-close]").forEach((b) => (b.onclick = closeSheets));
boot().then(renderRefunds).catch((e) => toast(e.message, "err"));
