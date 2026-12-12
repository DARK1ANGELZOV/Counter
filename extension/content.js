"use strict";
/* Runs on every page. Two modes:
   1) on Prilavok itself — a bridge: gives the page the list of recently viewed products (if the user allowed it);
   2) anywhere else — finds a product on the page, asks for a price check and shows a small card. */
(async function () {
  const send = (m) => new Promise((res) => { try { chrome.runtime.sendMessage(m, res); } catch (e) { res(null); } });
  const settings = await send({ type: "settings" });
  if (!settings) return;
  const prilavokOrigin = new URL(settings.apiBase).origin;

  if (location.origin === prilavokOrigin) {
    const post = async () => {
      const s = await send({ type: "settings" });
      const items = s.enabled && s.bridge ? (await send({ type: "recent" })) || [] : [];
      window.postMessage({ source: "prilavok-ext", type: "recent", enabled: !!s.enabled, bridge: !!s.bridge,
        items: items.slice(0, 8).map(({ name, price, currency, domain, ts, verdict, saving }) => ({ name, price, currency, domain, ts, verdict, saving })) },
      location.origin);
    };
    window.addEventListener("message", (e) => {
      if (e.source === window && e.origin === location.origin && e.data?.source === "prilavok-page" && e.data.type === "hello") post();
    });
    post();
    return;
  }

  // Before consent the page is not read at all — not even locally. Same for sites the user excluded.
  if (!settings.enabled || (settings.excluded || []).includes(location.hostname)) {
    chrome.runtime.onMessage.addListener((msg, _s, reply) => { if (msg.type === "get-product") reply(null); });
    return;
  }
  let lastKey = null;
  let current = null;

  async function run() {
    const p = globalThis.PrilavokExtract.extractProduct(document);
    const key = p ? `${location.href}|${p.name}|${p.price}` : null;
    if (key === lastKey) return;
    lastKey = key;
    current = { product: p, state: null };
    removeCard();
    if (!p) return;
    const res = await send({ type: "check", product: p, domain: location.hostname, url: location.href });
    current.state = res;
    if (!res || res.disabled || res.excluded || res.error || !res.result) return;
    const v = res.result.verdict?.code;
    if (["cheaper_in_prilavok", "cheaper_here", "same_price", "similar_only", "exact_out_of_stock"].includes(v)) {
      showCard(p, res.result, res.apiBase);
    }
  }

  function removeCard() { document.getElementById("prilavok-ext-card")?.remove(); }

  function showCard(p, r, apiBase) {
    const mode = settings.testMode ? "open" : "closed"; // open only in automated tests (set in options)
    removeCard();
    const host = document.createElement("div");
    host.id = "prilavok-ext-card";
    host.style.cssText = "all:initial;position:fixed;right:16px;bottom:16px;z-index:2147483647";
    const root = host.attachShadow({ mode });
    const v = r.verdict.code;
    const tone = v === "cheaper_in_prilavok" ? "#0070F0" : v === "cheaper_here" || v === "same_price" ? "#008A68" : "#607590";
    const title = { cheaper_in_prilavok: "Нашли дешевле", cheaper_here: "Здесь хорошая цена", same_price: "Цена как у других",
      similar_only: "Похожие товары", exact_out_of_stock: "Есть, но нет в наличии" }[v];
    root.innerHTML = `<style>
      .c{font:14px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;color:#0A2540;background:#fff;border-radius:16px;width:320px;
         box-shadow:0 12px 40px rgba(10,37,64,.25);border:1px solid #E1E6EC;overflow:hidden}
      .h{display:flex;align-items:center;gap:8px;padding:10px 12px;background:${tone};color:#fff;font-weight:600}
      .h i{width:22px;height:22px;border-radius:6px;background:#fff;color:${tone};display:grid;place-items:center;font-style:normal;font-weight:700}
      .h span{flex:1} .x{all:unset;cursor:pointer;opacity:.85;font-size:18px;line-height:1;padding:0 4px}
      .b{padding:10px 12px} .t{margin:0 0 8px} .s{color:#607590;font-size:12px;margin:6px 0 0}
      .a{display:flex;gap:6px;margin-top:10px} .btn{all:unset;cursor:pointer;flex:1;text-align:center;padding:8px 10px;border-radius:10px;font-weight:600}
      .p{background:#0070F0;color:#fff} .g{background:#EDF0F3;color:#344860;font-size:12px;flex:0 0 auto}</style>
      <div class="c" role="dialog" aria-label="Прилавок: проверка цены">
        <div class="h"><i>П</i><span></span><button class="x" aria-label="Закрыть">×</button></div>
        <div class="b"><p class="t"></p><p class="s"></p>
          <div class="a"><button class="btn p" data-open>Открыть в Прилавке</button><button class="btn g" data-hide>Не на этом сайте</button></div></div></div>`;
    root.querySelector(".h span").textContent = title;
    root.querySelector(".t").textContent = r.verdict.text;
    root.querySelector(".s").textContent = r.scope + (p.currency_assumed ? " Валюта на странице не указана, считаем в рублях." : "") +
      (p.confidence === "low" || p.confidence === "medium" ? " Магазин не разметил товар для поисковиков: название и цену мы прочитали со страницы — сверьте их." : "");
    root.querySelector(".x").onclick = removeCard;
    root.querySelector("[data-hide]").onclick = async () => { await send({ type: "exclude", domain: location.hostname }); removeCard(); };
    root.querySelector("[data-open]").onclick = () => {
      const u = new URL(apiBase);
      u.searchParams.set("q", p.name);
      u.searchParams.set("from", "ext");
      u.searchParams.set("seen", String(p.price));
      window.open(u.toString(), "_blank", "noopener");
    };
    host.dataset.verdict = v;
    document.documentElement.appendChild(host);
  }

  chrome.runtime.onMessage.addListener((msg, _s, reply) => {
    if (msg.type === "get-product") reply(current ? { product: current.product, state: current.state, domain: location.hostname } : null);
  });

  await run();
  // Single-page shops change the product without reloading the page.
  let href = location.href;
  setInterval(() => { if (location.href !== href) { href = location.href; setTimeout(run, 600); } }, 800);
  let pending = 0;  // pages that keep changing their head must not trigger a check on every mutation
  new MutationObserver(() => { if (current?.product || pending) return; pending = setTimeout(() => { pending = 0; run(); }, 600); })
    .observe(document.head || document.documentElement, { childList: true, subtree: true });
})();
