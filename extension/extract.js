"use strict";
/* Product detection on a shop page, in order of reliability:
   1) structured data the shop publishes for search engines: schema.org Product (JSON-LD, microdata), Open Graph;
   2) a profile of a large Russian shop (title and price selectors) — best effort, sites change their markup;
   3) the page itself: title from <h1>, the main price chosen among visible prices (size, nearness to the title,
      «price» in class names; old prices, instalments «/мес», bonuses and other products' prices are excluded).
   A page counts as a product only with a buy button («В корзину», «Купить»…), so articles and catalogs are skipped.
   Reads only the page the buyer opened; nothing is sent without the buyer's consent (content.js). */
(function () {
  const num = (v) => {
    if (v == null) return null;
    const s = String(v).replace(/[\s  ]/g, "").replace(/[^\d.,]/g, "");
    if (!s) return null;
    const n = Number(/,\d{1,2}$/.test(s) ? s.replace(/\./g, "").replace(",", ".") : s.replace(/,/g, ""));
    return Number.isFinite(n) && n > 0 ? n : null;
  };
  const text = (el) => (el ? (el.getAttribute("content") || el.textContent || "").trim() : "");
  const isProduct = (t) => [].concat(t || []).some((x) => /(^|\/)Product$/i.test(String(x)));

  function flatten(node, out) {
    if (!node || typeof node !== "object") return out;
    if (Array.isArray(node)) { node.forEach((n) => flatten(n, out)); return out; }
    out.push(node);
    if (node["@graph"]) flatten(node["@graph"], out);
    return out;
  }

  function offerPrice(offers) {
    for (const o of [].concat(offers || [])) {
      if (!o || typeof o !== "object") continue;
      const p = num(o.price ?? o.lowPrice ?? o.priceSpecification?.price);
      if (p) return { price: p, currency: String(o.priceCurrency || o.priceSpecification?.priceCurrency || "").toUpperCase() || null,
        availability: String(o.availability || "").split("/").pop() || null };
    }
    return null;
  }

  function fromJsonLd(doc) {
    for (const s of doc.querySelectorAll('script[type="application/ld+json"]')) {
      let data;
      try { data = JSON.parse(s.textContent); } catch (e) { continue; }
      for (const n of flatten(data, [])) {
        if (!isProduct(n["@type"]) || !n.name) continue;
        const o = offerPrice(n.offers);
        if (!o) continue;
        const brand = typeof n.brand === "string" ? n.brand : n.brand?.name;
        return { name: String(n.name), brand: brand || null, sku: n.sku || n.mpn || null, ...o, source: "json-ld" };
      }
    }
    return null;
  }

  function fromMicrodata(doc) {
    const root = doc.querySelector('[itemtype*="schema.org/Product" i]');
    if (!root) return null;
    const name = text(root.querySelector('[itemprop="name"]'));
    const priceEl = root.querySelector('[itemprop="price"], [itemprop="lowPrice"]');
    const price = num(priceEl?.getAttribute("content") ?? priceEl?.textContent);
    if (!name || !price) return null;
    return { name, price, currency: (text(root.querySelector('[itemprop="priceCurrency"]')) || "").toUpperCase() || null,
      brand: text(root.querySelector('[itemprop="brand"] [itemprop="name"], [itemprop="brand"]')) || null,
      availability: (root.querySelector('[itemprop="availability"]')?.getAttribute("href") || "").split("/").pop() || null,
      source: "microdata" };
  }

  function fromMeta(doc) {
    const m = (p) => doc.querySelector(`meta[property="${p}"], meta[name="${p}"]`)?.getAttribute("content");
    const price = num(m("product:price:amount") || m("og:price:amount"));
    const name = m("og:title");
    const type = (m("og:type") || "").toLowerCase();
    if (!price || !name || (type && !type.includes("product"))) return null;
    return { name, price, currency: (m("product:price:currency") || m("og:price:currency") || "").toUpperCase() || null,
      brand: m("product:brand") || null, availability: m("product:availability") || null, source: "open-graph" };
  }

  /* ---------- 2) profiles of large Russian shops (best effort: selectors are public page markup, may change) */
  const PROFILES = [
    { re: /(^|\.)ozon\.ru$/, name: ["[data-widget='webProductHeading'] h1", "h1"], price: ["[data-widget='webPrice'] span"] },
    { re: /(^|\.)wildberries\.ru$|(^|\.)wb\.ru$/, name: ["h1.product-page__title", "h1"], price: ["ins.price-block__final-price", ".price-block__wallet-price", ".price-block__final-price"] },
    { re: /(^|\.)market\.yandex\.ru$/, name: ["h1[data-auto='productCardTitle']", "h1"], price: ["[data-auto='snippet-price-current']", "[data-auto='price-value']"] },
    { re: /(^|\.)megamarket\.ru$/, name: ["h1.pdp-header__title", "h1"], price: [".pdp-sales-block__price-final", "[itemprop='price']"] },
    { re: /(^|\.)dns-shop\.ru$/, name: [".product-card-top__title", "h1"], price: [".product-buy__price"] },
    { re: /(^|\.)mvideo\.ru$/, name: ["h1"], price: [".price__main-value"] },
    { re: /(^|\.)eldorado\.ru$/, name: ["h1"], price: ["[data-pc='offer_price']", "[class*='price'][class*='current']"] },
    { re: /(^|\.)citilink\.ru$/, name: ["h1"], price: ["[data-meta-price]"], attr: "data-meta-price" },
    { re: /(^|\.)vseinstrumenti\.ru$/, name: ["h1[data-qa='get-product-title']", "h1"], price: ["[data-qa='price-now']"] },
    { re: /(^|\.)leroymerlin\.ru$|(^|\.)lemanapro\.ru$/, name: ["h1"], price: ["[slot='primary-price']", "[data-testid='prices_mf-pdp'] span", "showcase-price-view"] },
    { re: /(^|\.)petrovich\.ru$/, name: ["[data-test='product-title']", "h1"], price: ["[data-test='product-gold-price']", "[data-test='product-retail-price']"] },
    { re: /(^|\.)220-volt\.ru$/, name: ["h1"], price: ["[itemprop='price']", ".product-price__current"] },
    { re: /(^|\.)obi\.ru$/, name: ["h1"], price: ["[data-ui-name='price']", "[class*='Price'][class*='current']"] },
    { re: /(^|\.)lamoda\.ru$/, name: ["h1"], price: ["[class*='x-premium-product-prices__price']", "[class*='price__action']"] },
    { re: /(^|\.)aliexpress\.ru$/, name: ["h1"], price: ["[class*='SnowPrice_SnowPrice__mainM']", "[class*='Price_price']"] },
    { re: /(^|\.)sbermegamarket\.ru$/, name: ["h1"], price: [".pdp-sales-block__price-final"] },
    { re: /(^|\.)technopark\.ru$|(^|\.)holodilnik\.ru$|(^|\.)onlinetrade\.ru$|(^|\.)regard\.ru$/, name: ["h1"], price: ["[itemprop='price']", "[class*='price'][class*='current']", "[class*='price'][class*='main']"] },
    { re: /(^|\.)avito\.ru$/, name: ["h1"], price: ["[itemprop='price']"] },
  ];
  const visible = (el) => { if (!el) return false; const r = el.getBoundingClientRect?.(); return !r || r.width > 0 || r.height > 0; };
  function fromProfile(doc) {
    const host = (doc.location?.hostname || "").replace(/^www\./, "");
    const pr = PROFILES.find((x) => x.re.test(host));
    if (!pr) return null;
    const first = (sels, pick) => { for (const s of sels) { for (const el of doc.querySelectorAll(s)) { const v = pick(el); if (v) return v; } } return null; };
    const name = first(pr.name, (el) => (visible(el) ? el.textContent.replace(/\s+/g, " ").trim() : ""));
    const price = first(pr.price, (el) => (visible(el) ? num(pr.attr ? el.getAttribute(pr.attr) : (el.getAttribute("content") || el.textContent)) : null));
    if (!name || !price) return null;
    return { name, price, currency: "RUB", brand: null, availability: null, source: "site-profile", confidence: "medium" };
  }

  /* ---------- 3) any product page: the main visible price next to the title */
  const BUY = /(в\s*корзину|купить|добавить\s+в\s+корзину|оформить\s+заказ|заказать|в\s+один\s+клик)/i;
  const MONEY = /(\d[\d\s  ]{0,9}(?:[.,]\d{1,2})?)\s*(?:₽|руб\.?|р\.(?!\w))/i;
  const BAD_CTX = /(\/\s*мес|в\s+месяц|мес\.|рассроч|кредит|сплит|долями|бонус|балл|кешбэк|кэшбэк|cashback|скидк[аи]\s+\d|выгода|экономия|доставк|от\s+\d)/i;
  const BAD_CLS = /(old|cross|strike|was|before|prev|crossed|discount-amount|installment|credit|bonus|cashback|recommend|similar|related|carousel|slider|upsell|accessor|bundle|footer|header|menu|cart-total)/i;
  function looksLikeProduct(doc) {
    const h1 = doc.querySelector("h1");
    if (!h1 || h1.textContent.trim().length < 3) return false;
    const buy = [...doc.querySelectorAll("button, a, input[type=submit], [role=button]")]
      .filter((b) => visible(b) && BUY.test((b.textContent || b.value || b.getAttribute("aria-label") || "").slice(0, 60)));
    return buy.length > 0 && buy.length <= 6;  // many «В корзину» = a catalog, not one product
  }
  function fromPage(doc) {
    if (!looksLikeProduct(doc)) return null;
    const h1 = doc.querySelector("h1");
    const name = h1.textContent.replace(/\s+/g, " ").trim();
    const top = h1.getBoundingClientRect?.().top ?? 0;
    const win = doc.defaultView;
    let best = null;
    const walker = doc.createTreeWalker(doc.body, 4 /* NodeFilter.SHOW_TEXT */);
    for (let n = walker.nextNode(), i = 0; n && i < 20000; n = walker.nextNode(), i++) {
      const el = n.parentElement;
      if (!el || /^(SCRIPT|STYLE|NOSCRIPT|OPTION)$/.test(el.tagName)) continue;
      // a price may be split into several elements («6 490» + «₽»): look at the element and its parent
      const box = el.textContent.length < 40 ? el : null;
      const host = box && box.parentElement && box.parentElement.textContent.length < 60 ? box.parentElement : box;
      if (!host) continue;
      const t = host.textContent.replace(/\s+/g, " ").trim();
      const m = t.match(MONEY);
      if (!m) continue;
      const price = num(m[1]);
      if (!price || price < 10 || price > 5e7) continue;
      if (host.closest("del, s, strike") || BAD_CTX.test(t)) continue;
      let cls = "", e = host;
      for (let k = 0; e && k < 6; k++, e = e.parentElement) cls += " " + (e.className?.baseVal ?? e.className ?? "") + " " + (e.id || "");
      if (BAD_CLS.test(cls) && !/(current|actual|final|main|now)/i.test(cls)) continue;
      const st = win?.getComputedStyle ? win.getComputedStyle(host) : null;
      if (st && (st.textDecorationLine || "").includes("line-through")) continue;
      if (!visible(host)) continue;
      const size = st ? parseFloat(st.fontSize) || 14 : 14;
      const y = host.getBoundingClientRect?.().top ?? 0;
      const score = size * 2 + (/price|цен/i.test(cls) ? 12 : 0) + (/(current|actual|final|main|now)/i.test(cls) ? 8 : 0)
        - Math.min(40, Math.abs(y - top) / 25) + (host.closest("main, [role=main], article") ? 4 : 0);
      if (!best || score > best.score) best = { price, score };
    }
    if (!best) return null;
    return { name, price: best.price, currency: "RUB", brand: null, availability: null, source: "page", confidence: "low" };
  }

  function extractProduct(doc) {
    const p = fromJsonLd(doc) || fromMicrodata(doc) || fromMeta(doc) || fromProfile(doc) || fromPage(doc);
    if (!p) return null;
    p.name = p.name.replace(/\s+/g, " ").trim().slice(0, 300);
    if (p.name.length < 3) return null;
    p.currency_assumed = !p.currency;
    p.currency = p.currency === "RUR" ? "RUB" : (p.currency || "RUB");
    return p;
  }

  globalThis.PrilavokExtract = { extractProduct, num, PROFILES };
})();
