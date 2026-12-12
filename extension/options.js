"use strict";
const send = (m) => new Promise((res) => chrome.runtime.sendMessage(m, res));
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

async function render() {
  const s = await send({ type: "settings" });
  s0 = s;
  if (new URLSearchParams(location.search).get("welcome")) $("#title").textContent = "Добро пожаловать! Включите проверку цен";
  $("#enabled").checked = s.enabled;
  $("#bridge").checked = s.bridge;
  $("#apiBase").value = s.apiBase;
  $("#testMode").checked = !!s.testMode;
  $("#apiShow").textContent = new URL(s.apiBase).host;
  $("#dev").hidden = !s.dev;  // the server address can be changed only in a development install
  $("#excluded").innerHTML = s.excluded.length ? s.excluded.map((d) => `<li class="row"><span>${esc(d)}</span><span class="sp"></span><button class="btn btn-s" data-d="${esc(d)}">Включить снова</button></li>`).join("")
    : `<li class="muted small">Нет.</li>`;
}

let s0 = {};
$("#save").onclick = async () => {
  let api = $("#apiBase").value.trim();
  try { api = new URL(api).origin; } catch (e) { $("#saved").textContent = "Неверный адрес сервера"; return; }
  if (!s0.dev) api = "https://counter.techgems.ru";
  await send({ type: "set-settings", patch: { enabled: $("#enabled").checked, bridge: $("#bridge").checked, apiBase: api, testMode: $("#testMode").checked } });
  $("#saved").textContent = "Сохранено";
  render();
};
$("#clear").onclick = async () => { await send({ type: "clear-recent" }); $("#saved").textContent = "История очищена"; };
$("#excluded").onclick = async (e) => {
  const d = e.target.closest("[data-d]")?.dataset.d; if (!d) return;
  const s = await send({ type: "settings" });
  await send({ type: "set-settings", patch: { excluded: s.excluded.filter((x) => x !== d) } });
  render();
};
render();
