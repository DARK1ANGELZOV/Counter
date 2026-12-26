"use strict";
/* Service worker: settings, consent, the local list of recently viewed products, the price-check and the picks calls.
   Sent to Prilavok: product name, price and currency; for picks (only on the user's click) also when it was viewed. Page address and site are never sent.
   Recently viewed products stay in this browser (chrome.storage.local). */
const DEFAULTS = { enabled: false, bridge: true, apiBase: "https://counter.techgems.ru", excluded: [] };
const RECENT_MAX = 20;
const CACHE_MS = 30 * 60 * 1000;

// The server address and the test mode can be changed only in a development install (unpacked / temporary add-on).
// A store install always talks to Prilavok: a changed address could otherwise receive the list of viewed products.
const DEV_ORIGINS = ["http://127.0.0.1:18990", "http://localhost:18990"];
let devInstall = null;
async function isDev() {
  if (devInstall === null) { try { devInstall = (await chrome.management.getSelf()).installType === "development"; } catch (e) { devInstall = false; } }
  return devInstall;
}
const getSettings = async () => {
  const s = { ...DEFAULTS, ...(await chrome.storage.local.get("settings")).settings };
  const dev = await isDev();
  if (s.apiBase !== DEFAULTS.apiBase && !(dev && DEV_ORIGINS.includes(s.apiBase))) s.apiBase = DEFAULTS.apiBase;
  if (!dev) s.testMode = false;
  s.dev = dev;
  return s;
};
const setSettings = async (patch) => { const s = { ...(await getSettings()), ...patch }; await chrome.storage.local.set({ settings: s }); return s; };
const getRecent = async () => (await chrome.storage.local.get("recent")).recent || [];

chrome.runtime.onInstalled.addListener((d) => {
  if (d.reason === "install") chrome.tabs.create({ url: chrome.runtime.getURL("options.html?welcome=1") });
});

async function remember(product, domain, url, result) {
  const recent = (await getRecent()).filter((r) => !(r.name === product.name && r.domain === domain));
  recent.unshift({ name: product.name, price: product.price, currency: product.currency, domain, url, ts: Date.now(),
    verdict: result?.verdict?.code || null, saving: result?.verdict?.saving || null });
  await chrome.storage.local.set({ recent: recent.slice(0, RECENT_MAX) });
}

async function check(product, domain, url, tabId) {
  const s = await getSettings();
  if (!s.enabled) return { disabled: true };
  if (s.excluded.includes(domain)) return { excluded: true };
  if (product.currency !== "RUB") {  // nothing to compare with: do not send anything
    return { result: { level: "none", exact: [], similar: null, scope: "Магазины Прилавка продают в рублях.",
      verdict: { code: "unsupported_currency", text: "Цена не в рублях: сравнение не выполняется." } }, apiBase: s.apiBase };
  }
  const key = `c:${product.name}|${product.price}|${product.currency}`;
  const cached = (await chrome.storage.session.get(key))[key];
  let result;
  if (cached && Date.now() - cached.ts < CACHE_MS) result = cached.result;
  else {
    try {
      const r = await fetch(`${s.apiBase.replace(/\/$/, "")}/api/ext/check`, {
        method: "POST", headers: { "Content-Type": "application/json", ...(s.testMode ? { "X-Prilavok-Test": "1" } : {}) },
        body: JSON.stringify({ name: product.name, price: product.price, currency: product.currency }),
      });
      if (r.status === 429) return { error: "Слишком много проверок подряд, попробуйте через минуту" };
      if (!r.ok) return { error: `Прилавок недоступен (код ${r.status})` };
      result = await r.json();
      await chrome.storage.session.set({ [key]: { ts: Date.now(), result } });
    } catch (e) {
      return { error: "Нет связи с Прилавком" };
    }
  }
  await remember(product, domain, url, result);
  if (tabId != null) {
    const v = result.verdict?.code;
    const txt = v === "cheaper_in_prilavok" ? "−" + Math.round(Number(result.verdict.saving)) : v === "cheaper_here" ? "✓" : "";
    chrome.action.setBadgeText({ tabId, text: txt.length > 4 ? txt.slice(0, 4) : txt });
    chrome.action.setBadgeBackgroundColor({ tabId, color: v === "cheaper_in_prilavok" ? "#0070F0" : "#008A68" });
  }
  return { result, apiBase: s.apiBase };
}

/* «Подобрать похожее» in the popup: names, prices and times of the recent products go to Prilavok once, on the click. */
async function picks() {
  const s = await getSettings();
  if (!s.enabled) return { disabled: true };
  const items = (await getRecent()).filter((r) => r.currency === "RUB" && r.price > 0 && String(r.name).length >= 3 && !s.excluded.includes(r.domain)).slice(0, 10)
    .map((r) => ({ name: String(r.name).slice(0, 300), price: Number(r.price), ts: r.ts / 1000 }));
  if (!items.length) return { items: [], apiBase: s.apiBase };
  try {
    const r = await fetch(`${s.apiBase.replace(/\/$/, "")}/api/ext/recs`, { method: "POST",
      headers: { "Content-Type": "application/json", ...(s.testMode ? { "X-Prilavok-Test": "1" } : {}) }, body: JSON.stringify({ items }) });
    if (r.status === 429) return { error: "Слишком много запросов подряд, попробуйте через минуту" };
    if (!r.ok) return { error: `Прилавок недоступен (код ${r.status})` };
    return { items: (await r.json()).for_you, apiBase: s.apiBase };
  } catch (e) { return { error: "Нет связи с Прилавком" }; }
}

// Voice: the microphone works on the Prilavok page (a tab), not inside the extension popup.
async function openVoice() {
  const s = await getSettings();
  chrome.tabs.create({ url: `${s.apiBase.replace(/\/$/, "")}/?voice=1` });
}
chrome.commands?.onCommand.addListener((cmd) => { if (cmd === "ask-enot") openVoice(); });

const ownPage = (sender) => sender.id === chrome.runtime.id && (sender.url || "").startsWith(chrome.runtime.getURL(""));
chrome.runtime.onMessage.addListener((msg, sender, reply) => {
  (async () => {
    if (msg.type === "check") return reply(await check(msg.product, msg.domain, msg.url, sender.tab?.id));
    if (msg.type === "settings") return reply(await getSettings());
    if (msg.type === "voice") { await openVoice(); return reply(true); }
    if (msg.type === "set-settings") {
      if (!ownPage(sender)) return reply(null);  // only the extension's own pages may change settings, never a content script
      return reply(await setSettings(msg.patch || {}));
    }
    if (msg.type === "picks") return reply(ownPage(sender) ? await picks() : null);
    if (msg.type === "recent") return reply(await getRecent());
    if (msg.type === "clear-recent") {
      if (!ownPage(sender)) return reply(null);
      await chrome.storage.local.set({ recent: [] }); await chrome.storage.session.clear(); return reply(true); }
    if (msg.type === "exclude") {
      const s = await getSettings();
      // the site to exclude is the one the request came from, not a name the page could pass
      const domain = ownPage(sender) ? msg.domain : new URL(sender.url || sender.tab?.url || "about:blank").hostname;
      if (!domain) return reply(null);
      return reply(await setSettings({ excluded: [...new Set([...s.excluded, domain])] }));
    }
    reply(null);
  })();
  return true;
});
