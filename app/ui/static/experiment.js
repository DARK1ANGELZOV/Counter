"use strict";
/* Within-subject A/B: each participant does one task the usual way (A) and another through Prilavok (B).
   Order is counterbalanced by participant number; both arms stop at the payment page (nobody pays real money). */
const X = { tasks: [], run: JSON.parse(localStorage.getItem("prilavok_exp_run") || "null"), ratings: {} };
const app = () => $("#app");

async function boot() {
  X.tasks = (await api("/api/metrics")).experiment?.tasks || [];
  if (X.run && location.hash === "#finish") return finishView();
  if (X.run && X.run.arm === "A") return armAView();
  setupView();
}

function suggestedArm(pid) { const d = parseInt((pid.match(/\d+/) || ["0"])[0], 10); return d % 2 ? "A" : "B"; }
function setupView() {
  app().innerHTML = `<h1>A/B-эксперимент с участником</h1>
  <p class="muted">Методика: каждый участник выполняет <b>два разных задания</b> — одно привычным способом (A: поисковик и сайты магазинов), другое через Прилавок (B). Порядок чередуется: у нечётных номеров сначала A, у чётных — B. Оба варианта заканчиваются на странице оплаты, платить не нужно.</p>
  <section class="card pad">
    <div class="g2"><div class="field"><label for="pid">Номер участника (псевдоним, без имени)</label><input class="input" id="pid" maxlength="40" placeholder="P01"></div>
    <div class="field"><label for="task">Задание</label><select class="input select" id="task">${X.tasks.map((t) => `<option value="${esc(t.id)}">${esc(t.title)}</option>`).join("")}</select></div></div>
    <div class="field"><label>Вариант</label><div class="arms">
      <label class="arm"><input type="radio" name="arm" value="A" checked><span><b>A — как обычно</b><br><span class="muted small">поисковик, сайты, маркетплейсы</span></span></label>
      <label class="arm"><input type="radio" name="arm" value="B"><span><b>B — через Прилавок</b><br><span class="muted small">помощник на этом сайте</span></span></label></div>
      <p class="muted small" id="hint"></p></div>
    <p class="muted small" id="crit"></p>
    <button class="btn btn-p btn-lg" id="start">Начать — пошёл отсчёт времени</button>
  </section>`;
  const upd = () => {
    const pid = $("#pid").value.trim();
    if (pid) { const s = suggestedArm(pid); $("#hint").textContent = `Для ${pid}: первым идёт вариант ${s}, вторым — ${s === "A" ? "B" : "A"} с другим заданием.`; }
    const t = X.tasks.find((x) => x.id === $("#task").value); $("#crit").textContent = t ? "Критерии правильного выбора (для оценки качества): " + t.criteria : "";
  };
  $("#pid").oninput = () => { const pid = $("#pid").value.trim(); if (pid) $(`input[name=arm][value=${suggestedArm(pid)}]`).checked = true; upd(); };
  $("#task").onchange = upd; upd();
  $("#start").onclick = start;
}

async function start() {
  const participant = $("#pid").value.trim(); if (!participant) { toast("Укажите номер участника", "err"); return; }
  const arm = $("input[name=arm]:checked").value; const task = X.tasks.find((t) => t.id === $("#task").value);
  const r = await api("/api/exp/start", { method: "POST", body: JSON.stringify({ participant, arm, task_id: task.id }) });
  X.run = { run_id: r.task_run_id, arm, participant, task_id: task.id, title: task.title, started: Date.now(), session_id: r.session_id || null };
  localStorage.setItem("prilavok_exp_run", JSON.stringify(X.run));
  if (arm === "B") {
    ["prilavok_cart", "prilavok_ful", "prilavok_orders"].forEach((k) => localStorage.removeItem(k));
    localStorage.setItem("prilavok_sid", r.session_id);
    localStorage.setItem("prilavok_exp", JSON.stringify({ session_id: r.session_id, title: task.title, run_id: r.task_run_id }));
    location.href = "/";
  } else armAView();
}

function armAView() {
  app().innerHTML = `<p class="muted small">Участник ${esc(X.run.participant)} · вариант A — как обычно</p>
  <section class="card pad"><div class="muted small">Задание</div><div class="task">${esc(X.run.title)}</div>
    <ol class="steps"><li>Ищите как привыкли: поисковик, сайты магазинов, маркетплейсы.</li><li>Выберите товар и способ получения.</li><li>Дойдите до страницы оплаты и остановитесь. Платить не нужно.</li></ol></section>
  <section class="card pad row"><div><div class="muted small">Прошло</div><div class="timer" id="tm">0:00</div></div><span class="sp"></span><button class="btn btn-p btn-lg" id="done">Дошёл до оплаты</button></section>
  <p class="muted small">Вкладку можно не закрывать: время считает сервер, от нажатия «Начать» до «Дошёл до оплаты».</p>`;
  const tick = () => { const s = Math.floor((Date.now() - X.run.started) / 1000); const el = $("#tm"); if (el) el.textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; };
  tick(); X.timer = setInterval(tick, 1000);
  $("#done").onclick = () => { clearInterval(X.timer); finishView(); };
}

function rateRow(key, label) {
  return `<div class="field"><label>${label}</label><div class="rate" data-key="${key}">${[1, 2, 3, 4, 5].map((n) => `<button type="button" data-v="${n}">${n}</button>`).join("")}</div></div>`;
}
function finishView() {
  if (!X.run) { setupView(); return; }
  const A = X.run.arm === "A";
  app().innerHTML = `<p class="muted small">Участник ${esc(X.run.participant)} · вариант ${X.run.arm} · ${esc(X.run.title)}</p>
  <section class="card pad"><h2 style="margin-top:0">${A ? "Что вы выбрали?" : "Пара вопросов"}</h2>
  ${A ? `<div class="g2"><div class="field"><label for="r_shop">Магазин</label><input class="input" id="r_shop"></div>
    <div class="field"><label for="r_url">Ссылка на товар</label><input class="input" id="r_url" inputmode="url"></div>
    <div class="field"><label for="r_price">Цена товара, ₽</label><input class="input" id="r_price" type="number" min="0"></div>
    <div class="field"><label for="r_del">Доставка, ₽ (0 — самовывоз)</label><input class="input" id="r_del" type="number" min="0"></div>
    <div class="field"><label for="r_sites">Сколько сайтов открывали</label><input class="input" id="r_sites" type="number" min="0"></div>
    <div class="field"><label for="r_act">Сколько примерно действий (поиски, переходы, фильтры)</label><input class="input" id="r_act" type="number" min="0"></div></div>` :
    `<p class="muted">Время, итоговая сумма и число действий в Прилавке посчитаны автоматически по событиям вашей сессии.</p>`}
  ${rateRow("quality", "Насколько выбранный вариант подходит под задание? (оценивает модератор по критериям)")}
  ${rateRow("csat", "Насколько удобно было покупать?")}
  ${rateRow("reuse", "Насколько вероятно, что вы купите так снова?")}
  <div class="field"><label for="r_note">Комментарий (необязательно)</label><input class="input" id="r_note" maxlength="300"></div>
  <button class="btn btn-p btn-lg" id="save">Сохранить результат</button></section>`;
  $$(".rate").forEach((r) => (r.onclick = (e) => { const b = e.target.closest("button"); if (!b) return; X.ratings[r.dataset.key] = Number(b.dataset.v); r.querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b)); }));
  $("#save").onclick = save;
}

async function save() {
  if (!["quality", "csat", "reuse"].every((k) => X.ratings[k])) { toast("Поставьте все три оценки", "err"); return; }
  const v = (id) => $(id)?.value.trim() || null;
  const report = X.run.arm === "A" ? { shop: v("#r_shop"), url: v("#r_url"), price: v("#r_price"), delivery_cost: v("#r_del"),
    sites_visited: v("#r_sites") ? Number(v("#r_sites")) : null, actions: v("#r_act") ? Number(v("#r_act")) : null, note: v("#r_note") } : { note: v("#r_note") };
  if (X.run.arm === "A" && !report.price) { toast("Укажите цену выбранного товара", "err"); return; }
  await api(`/api/exp/${X.run.run_id}/finish`, { method: "POST", body: JSON.stringify({ report, ratings: X.ratings }) });
  const done = X.run; X.run = null; X.ratings = {};
  ["prilavok_exp_run", "prilavok_exp", "prilavok_sid", "prilavok_cart", "prilavok_ful", "prilavok_orders"].forEach((k) => localStorage.removeItem(k));
  history.replaceState(null, "", "/experiment");
  const next = done.arm === "A" ? "B" : "A";
  app().innerHTML = `<div class="callout ok"><b>Сохранено.</b> Участник ${esc(done.participant)}, вариант ${done.arm}.</div>
    <section class="card pad"><p>Следующий шаг для ${esc(done.participant)}: вариант <b>${next}</b> с <b>другим</b> заданием (не «${esc(done.title)}»).</p>
    <div class="row"><button class="btn btn-p" id="again">Следующее задание</button><a class="btn btn-s" href="/lab">Посмотреть итоги</a></div></section>`;
  $("#again").onclick = () => { setupView(); $("#pid").value = done.participant; $(`input[name=arm][value=${next}]`).checked = true; const o = X.tasks.find((t) => t.id !== done.task_id); if (o) $("#task").value = o.id; $("#task").onchange(); };
}
boot().catch((e) => toast(e.message, "err"));
