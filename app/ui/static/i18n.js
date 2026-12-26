"use strict";
/* RU / EN. Russian is the site's language and the default; English is a layer on top.
   The choice: ?lang=en|ru in the address (also /en) → remembered in this browser → Russian.
   How: the pages stay written in Russian; in English every visible text, placeholder, label and title is looked up in the
   dictionary below — static markup and everything the scripts draw later (a MutationObserver), so no page code changes.
   Not translated: catalog data (product and shop names come from the shops' feeds), the user's own messages and
   server error texts. The assistant itself answers in English (the chat request carries lang). Loaded first, in <head>. */
(function () {
  var KEY = "plv-lang";  // not prilavok_*: embed.js scopes those per shop, the language is one for the whole site
  var q = new URLSearchParams(location.search).get("lang");
  try { if (q === "en" || q === "ru") localStorage.setItem(KEY, q); } catch (e) { /* private mode */ }
  var L = "ru";
  try { L = localStorage.getItem(KEY) === "en" ? "en" : "ru"; } catch (e) { /* default */ }
  if (q === "en") L = "en";
  window.LANG = L;
  var root = document.documentElement;
  root.lang = L;

  window.setLang = function (l) {
    try { localStorage.setItem(KEY, l); } catch (e) { /* ignore */ }
    var u = new URL(location.href); u.searchParams.delete("lang");
    if (u.pathname === "/en") u.pathname = "/";
    location.replace(u.pathname + u.search + u.hash);
  };

  /* the switch's look lives in ds.css (loaded by every page). Only what must work before ds.css arrives is set here,
     in <head> itself: an extension may put its own node first in <html>, so never "the first child". */
  var css = document.createElement("style");
  css.textContent = "html.i18n-wait body{visibility:hidden}html[lang=en] #micBtn,html[lang=en] #voiceRow{display:none!important}";
  (document.head || root).appendChild(css);

  function onReady(fn) { if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", fn); else fn(); }

  /* the switch: a header button right of the account button (or at the end of the header) that opens a two-item menu */
  var GLOBE = '<svg class="pi" width="19" height="19" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><g class="pi-a"><circle cx="12" cy="12" r="8.6"/></g>' +
    '<g class="pi-s"><circle cx="12" cy="12" r="8.6"/><path d="M3.6 12h16.8M12 3.4c2.4 2.4 3.6 5.3 3.6 8.6s-1.2 6.2-3.6 8.6c-2.4-2.4-3.6-5.3-3.6-8.6s1.2-6.2 3.6-8.6z"/></g></svg>';
  var CHEV = '<svg class="chev" width="10" height="10" viewBox="0 0 10 10" aria-hidden="true"><path d="M2 3.6 5 6.6l3-3" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>';
  var TICK = '<svg class="tick" width="18" height="18" viewBox="0 0 24 24" aria-hidden="true"><path d="m5 12.5 4.5 4.5L19 7.5" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg>';
  var LANGS = [["ru", "RU", "Русский", "Russian"], ["en", "EN", "English", "Английский"]];
  function addSwitch() {
    // the shop's widget (embed.js) follows the language of the site around it: no switch inside the chat window
    var bar = document.querySelector(".hdr-in"); if (!bar || bar.querySelector(".lang") || window.PRILAVOK_EMBED) return;
    var box = document.createElement("div"); box.className = "lang"; box.setAttribute("data-noi18n", "");
    var cur = L === "en" ? "EN" : "RU";
    box.innerHTML = '<button type="button" class="lang-btn" aria-haspopup="menu" aria-expanded="false" aria-label="' +
      (L === "en" ? "Language: English" : "Язык: русский") + '">' + GLOBE + '<span class="cur">' + cur + "</span>" + CHEV + "</button>" +
      '<div class="lang-menu" role="menu" aria-label="' + (L === "en" ? "Language" : "Язык") + '">' + LANGS.map(function (x) {
        return '<button type="button" role="menuitemradio" lang="' + x[0] + '" data-lang="' + x[0] + '" aria-checked="' + (L === x[0]) + '">' +
          '<span class="code">' + x[1] + "</span><span>" + x[2] + "<small>" + x[3] + "</small></span>" + TICK + "</button>";
      }).join("") + "</div>";
    var btn = box.querySelector(".lang-btn"), items = [].slice.call(box.querySelectorAll("[data-lang]"));
    function open(on, focus) {
      box.classList.toggle("on", on); btn.setAttribute("aria-expanded", String(on));
      if (on && focus) (items.filter(function (i) { return i.getAttribute("aria-checked") === "true"; })[0] || items[0]).focus();
    }
    btn.onclick = function () { open(!box.classList.contains("on"), true); };
    btn.onkeydown = function (e) { if (e.key === "ArrowDown") { e.preventDefault(); open(true, true); } };
    items.forEach(function (it, i) {
      it.onclick = function () { open(false); if (it.dataset.lang !== L) window.setLang(it.dataset.lang); else btn.focus(); };
      it.onkeydown = function (e) {
        if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); items[(i + (e.key === "ArrowDown" ? 1 : items.length - 1)) % items.length].focus(); }
        if (e.key === "Escape" || e.key === "Tab") { open(false); if (e.key === "Escape") btn.focus(); }
      };
    });
    document.addEventListener("click", function (e) { if (!box.contains(e.target)) open(false); });
    // the switch stands last in the header: to the right of «Кабинет» / the account button, else at the end
    var acct = bar.querySelector("#menuBtn, .acct-btn, #logout");
    if (acct && acct.parentNode === bar) bar.insertBefore(box, acct.nextSibling);
    else if (acct && acct.parentNode) acct.parentNode.insertBefore(box, acct.nextSibling);
    else { if (!bar.querySelector(".sp")) { var sp = document.createElement("span"); sp.className = "sp"; sp.style.flex = "1"; bar.appendChild(sp); } bar.appendChild(box); }
  }
  if (L === "ru") { onReady(addSwitch); return; }

  root.classList.add("i18n-wait");
  setTimeout(function () { root.classList.remove("i18n-wait"); }, 1500);  // never keep the page hidden

  /* ---------------- dictionary: Russian (whitespace collapsed, trimmed) → English */
  var D = {
    // personal recommendations
    "Подбор для вас": "Picked for you", "Вернуться к товару": "Pick up where you left off", "Вам может подойти": "You may like", "Сейчас со скидкой": "On sale now",
    "К этому товару": "Goes with this product", "Похоже на": "Similar to", "Похоже на то, что вы смотрели на другом сайте:": "Similar to what you viewed on another site:",
    "Вы уже покупали:": "You bought:", "Подойдёт к:": "Goes with:", "Пригодится, раз вы искали:": "Useful, since you searched for:", "Вы искали:": "You searched for:",
    "Часто берут вместе с:": "Often bought with:", "Вы добавляли в корзину": "You added this to the cart", "Вы смотрели на другом сайте": "You viewed this on another site",
    "Скидка магазина": "Shop discount", "Не интересно": "Not interested", "Больше не покажем этот товар": "We won't show this product again",
    "Не удалось скрыть, попробуйте ещё раз": "Could not hide it, please try again", "наличие уточняется": "stock to be confirmed",
    "Учесть товары, которые вы смотрели на других сайтах?": "Use the products you viewed on other sites?", "Учесть просмотры": "Use my views",
    "Названия, цены и время просмотра уйдут на сервер Прилавка только для подбора и там не сохранятся.": "Names, prices and viewing times go to the Prilavok server only to make the picks and are not stored there.",
    "Подбор выключен. Включить его можно в настройках кабинета.": "Recommendations are off. You can turn them on in your account settings.",
    "Пока подбирать не из чего: посмотрите несколько товаров или найдите что-нибудь.": "Nothing to go on yet: look at a few products or search for something.",
    "Рекомендации по вашим просмотрам, корзине, поискам и заказам в Прилавке.": "Recommendations based on your views, cart, searches and orders on Prilavok.", "Как это работает": "How it works",
    // privacy: recommendations
    "Правила": "Rules", "Полные правила применения рекомендательных технологий": "Full rules for recommendation technologies (in Russian)",
    "Как работают рекомендации": "How recommendations work",
    "На сайте применяются рекомендательные технологии: полки «Вернуться к товару», «Вам может подойти» и «К этому товару» собирает программа, а не человек.": "This site uses recommendation technology: the shelves “Pick up where you left off”, “You may like” and “Goes with this product” are assembled by software, not by a person.",
    "Что учитывается: товары, которые вы открывали и добавляли в корзину в Прилавке, ваши поиски, заказы и возвраты за последние 180 дней, а также нажатия «Не интересно».": "What is used: products you opened and added to the cart on Prilavok, your searches, orders and returns over the last 180 days, and your “Not interested” clicks.",
    "Как выбирается порядок: модель, обученная на открытой обезличенной истории покупок магазина электроники, сравнивает товары каталога с вашими по типу, цене, марке и сочетаемости. Затем убираются товары не в наличии, уже купленные и несовместимые.": "How the order is chosen: a model trained on an open anonymised purchase history of an electronics store compares catalogue products with yours by type, price, brand and how well they go together. Products that are out of stock, already bought or incompatible are then removed.",
    "Магазины не могут заплатить за место в подборе.": "Shops cannot pay for a place in the picks.",
    "Просмотры на других сайтах учитываются, только если вы нажали «Учесть просмотры» на главной или «Подобрать похожее» в расширении. Тогда названия, цены и время просмотра уходят на наш сервер на время расчёта и не сохраняются; адреса и названия сайтов не передаются.": "Views on other sites are used only if you clicked “Use my views” on the home page or “Подобрать похожее” in the extension. Names, prices and viewing times are then sent to our server for the calculation only and are not stored; site addresses and names are not sent.",
    "Подбор можно выключить в кабинете: Настройки, «Подбор для вас».": "You can turn recommendations off in your account: Settings, “Picked for you”.",
    // header, navigation, common
    "Прилавок": "Prilavok", "П": "P", "Разделы": "Sections", "Покупки": "Shopping", "Видео": "Video", "Для бизнеса": "For business",
    "Мои заказы": "My orders", "Корзина": "Cart", "Кабинет": "Account", "Кабинет покупателя": "Your account",
    "Кабинет покупателя: заказы, поручения, диалоги, настройки": "Your account: orders, price watches, chats, settings",
    "Закрыть": "Close", "Сохранить": "Save", "Отменить": "Cancel", "Ещё": "More", "Поддержка": "Support",
    "Прилавок — покупки через ИИ-помощника": "Prilavok — shopping with an AI assistant",
    "Помощник магазина": "Shop assistant", "Закрыть чат": "Close chat",
    // home
    "ИИ-помощник для покупок": "AI shopping assistant", "Что ищем": "What are we", "сегодня?": "looking for today?",
    "Опишите, что вам нужно — найдём варианты в нескольких магазинах, сравним цены и поможем оплатить.": "Describe what you need — we'll find options across several shops, compare prices and help you pay.",
    "Подборки": "Collections",
    "Беспроводные наушники до 10 000 ₽": "Wireless headphones under 10,000 ₽", "Наушники": "Headphones", "до 10 000 ₽": "under 10,000 ₽",
    "Инструменты для дома: перфоратор или дрель-шуруповёрт": "Tools for home: a rotary hammer or a drill driver", "Инструменты": "Tools", "для дома": "for home",
    "Для дачи: триммер и шланг": "For the garden: a trimmer and a hose", "Для дачи": "Garden", "триммер и шланг": "trimmer and hose",
    "Кроссовки для бега до 15 000 ₽": "Running shoes under 15,000 ₽", "Кроссовки": "Sneakers", "до 15 000 ₽": "under 15,000 ₽",
    "Цену считает магазин": "The shop sets the price", ", а не ИИ: сумма фиксируется до оплаты": ", not the AI: the amount is fixed before payment",
    "Оплата на странице ЮKassa": "You pay on the YooKassa page", "магазина: данные карты вводятся только там": "of the shop: card details are entered only there",
    "Ничего не покупаем": "We buy nothing", "без вашего подтверждения": "without your confirmation",
    "Расширение для браузера": "Browser extension",
    "Открываете товар в любом магазине — сразу видите, нет ли дешевле. Недавние просмотры станут подсказками здесь.": "Open a product in any shop and see right away if it's cheaper elsewhere. Recently viewed items become suggestions here.",
    "Сказать голосом": "Speak", "Запрос": "Request", "Отправить": "Send",
    "Например: перфоратор для бетона до 10 000 ₽ с самовывозом": "For example: rotary hammer for concrete under 10,000 ₽ with pickup",
    "Перфоратор для бетона до 10 000 ₽ с самовывозом": "Rotary hammer for concrete under 10,000 ₽ with pickup",
    "Собери для дачи: триммер, шланг и колонку до 15 000 ₽": "Put together for the garden: a trimmer, a hose and a speaker under 15,000 ₽",
    "Беспроводные наушники с шумоподавлением": "Wireless noise-cancelling headphones",
    "Где дешевле перфоратор Вихрь П-800?": "Where is the Vikhr P-800 rotary hammer cheapest?",
    "Покупки сразу в нескольких магазинах": "Shopping across several shops at once",
    "ИИ-модель пока не подключена — работает прямой поиск по каталогам, без ИИ.": "The AI model is not connected yet — direct catalog search works, without AI.",
    "Вы недавно смотрели": "You recently viewed", "из расширения Прилавка": "from the Prilavok extension", "Вы недавно искали": "You recently searched", "Примеры запросов": "Example requests",
    "очистить": "clear", "Что есть в магазине": "What the shop has",
    "в Прилавке дешевле на": "cheaper in Prilavok by", "там цена хорошая": "a good price there", "цена как у нас": "same price as ours",
    "есть похожие": "similar items available", "у нас сейчас нет в наличии": "out of stock here right now",
    // compare bar, sheets
    "Очистить": "Clear", "Сравнить": "Compare", "Открыть корзину": "Open cart", "Товар": "Product", "Сравнение": "Comparison",
    "Сравнение предложений": "Offer comparison", "Возврат": "Return", "Возврат товара": "Return an item",
    "Выберите ещё хотя бы одно": "Pick at least one more",
    // account sheet
    "Вы покупаете без регистрации": "You shop without signing up",
    "Заказы, карты и поручения хранятся за этим браузером. Подключите Telegram, чтобы получать статусы заказов в мессенджер.": "Orders, cards and price watches are tied to this browser. Connect Telegram to get order updates in the messenger.",
    "заказы": "orders", "поручения": "price watches", "в корзине": "in cart",
    "Поручения «купи, когда подешевеет»": "Price watches: “buy when it gets cheaper”", "Сохранённые карты": "Saved cards",
    "Статусы заказов в Telegram": "Order updates in Telegram", "Район для самовывоза": "Pickup area", "Диалоги": "Chats", "Новый диалог": "New chat",
    "Поиск по истории": "Search history", "Найти в истории: перфоратор, бур, DeWalt": "Search history: rotary hammer, drill bit, DeWalt",
    "Настройки": "Settings", "Режим поиска": "Search mode", "ИИ-помощник": "AI assistant", "Быстрый поиск": "Quick search",
    "понимает свободный текст, отвечает 10–40 с": "understands free text, answers in 10–40 s", "понимает свободный текст": "understands free text",
    "ответ за секунду, без ИИ": "answers in a second, no AI", "Поиск без ИИ": "Search without AI",
    "Слушать «Енот»": "Listen for “Enot”",
    "Часть магазинов работает в демо-режиме: их оплата проходит в симуляторе, деньги не списываются. Такие магазины помечены в корзине.": "Some shops run in demo mode: their payment goes through a simulator and no money is charged. Such shops are marked in the cart.",
    "Поддержка в Telegram": "Support in Telegram", "Видео о сервисе": "Videos about the service",
    "Для бизнеса: тарифы и подключение": "For business: plans and onboarding", "Конфиденциальность": "Privacy",
    "Поручение": "Price watch", "Поручение: купить дешевле": "Price watch: buy cheaper", "Мои поручения": "My price watches", "Остановить": "Stop",
    "Район": "Area", "Где удобно забрать товар?": "Where would you like to pick up?",
    "Город, район или улица. Мы покажем расстояние до точек самовывоза магазинов. Хранится только в этом браузере; на карту (OpenStreetMap) уходит только название места.": "City, district or street. We'll show the distance to the shops' pickup points. Stored only in this browser; only the place name goes to the map (OpenStreetMap).",
    "Например: Уфа, Сипайлово": "For example: Ufa, Sipaylovo", "Не учитывать район": "Ignore area",
    "сейчас": "now", "Ничего не нашлось в истории.": "Nothing found in history.", "Здесь появятся ваши диалоги и поиски.": "Your chats and searches will appear here.",
    // footer
    "Магазинам": "For shops", "Для экспертов": "For experts", "Эксперимент": "Experiment",
    "Победители": "Winners of the", "хакатона ЮKassa": "YooKassa hackathon", "ЮKassa": "YooKassa", "Агентная коммерция": "Agentic commerce",
    "для магазинов на ЮKassa": "for shops on YooKassa",
    "ИИ-помощники находят товары в каталогах магазинов, а оплата идёт через ЮKassa самого магазина по MCP. Сумму фиксирует магазин, ИИ не может её изменить.": "AI assistants find products in shop catalogs, and payment goes through the shop's own YooKassa over MCP. The shop fixes the amount; the AI cannot change it.",
    "Проект хакатона ЮKassa «Агентизация платежей с MCP» · трек «Интегратор» · декабрь 2026": "YooKassa hackathon project “Agentic payments with MCP” · Integrator track · December 2026",
    "© Прилавок, 2026 · Независимый проект, не официальный продукт ЮKassa. ЮKassa — сервис НКО «ЮМани».": "© Prilavok, 2026 · An independent project, not an official YooKassa product. YooKassa is a service of YooMoney NCO.",
    // chat, assistant, Enot at work
    "Енот, ИИ-помощник": "Enot, AI assistant", "Поиск по каталогам (без ИИ)": "Catalog search (no AI)", "Перейти к оплате": "Go to payment",
    "Енот работает над запросом": "Enot is working on your request", "Ищу по каталогам": "Searching the catalogs",
    "Понимаю задачу": "Understanding the task", "Ищу по магазинам": "Searching the shops", "Ищу в магазине": "Searching the shop",
    "Считаю, где что выгоднее купить": "Working out where to buy what", "Сравниваю варианты": "Comparing options",
    "Уточняю доставку и самовывоз": "Checking delivery and pickup", "Проверяю цену и наличие": "Checking price and stock",
    "Смотрю, какие магазины подключены": "Checking which shops are connected", "Собираю заказ": "Putting the order together",
    "Готовлю оплату в кассе магазина": "Preparing payment at the shop's checkout", "Проверяю оплату": "Checking the payment",
    "Смотрю статус заказа": "Checking the order status", "Разбираюсь с отказом оплаты": "Looking into the declined payment",
    "Ставлю поручение следить за ценой": "Setting up a price watch", "Смотрю поручения": "Checking price watches",
    "Оформляю заявку на возврат": "Filing a return request", "Смотрю статус возврата": "Checking the return status", "Пишу ответ": "Writing the answer",
    "Работаю с каталогом": "Working with the catalog",
    "Готов помочь с покупками": "Ready to help you shop", "Нашёл выгодное предложение": "Found a good deal", "Оплата через ЮKassa магазина": "Payment via the shop's YooKassa",
    "Заказ оплачен — скоро будет у вас": "Order paid — it will be with you soon", "Что-то пошло не так — разберусь": "Something went wrong — I'll sort it out",
    "Рассчитал, где что купить с учётом доставки": "Worked out where to buy what, including delivery", "Создал поручение следить за ценой": "Created a price watch",
    "Проверил поручения": "Checked price watches", "Искал по каталогам магазинов": "Searched the shops' catalogs", "Сравнил предложения": "Compared offers",
    "Уточнил условия получения": "Checked delivery terms", "Проверил цену и наличие": "Checked price and stock", "Зафиксировал заказ": "Fixed the order",
    "Создал ссылку на оплату": "Created a payment link", "Проверил статус оплаты": "Checked the payment status", "Проверил заказ": "Checked the order",
    "Разобрал причину отказа": "Analysed the reason for the decline", "Искал в магазине": "Searched the shop", "Посмотрел список магазинов": "Looked at the list of shops",
    "подробнее": "details", "Повторить": "Retry", "запрос": "request",
    "Демо-магазины принимают оплату в симуляторе, это не ЮKassa": "Demo shops take payment in a simulator; it is not YooKassa",
    "Прямой поиск по каталогам, без ИИ": "Direct catalog search, no AI",
    // the demo shop's sections in the widget (catalog data, the common ones)
    "Перфораторы": "Rotary hammers", "перфораторы": "rotary hammers", "Оснастка": "Accessories", "оснастка": "accessories",
    "Защита": "Protective gear", "Дрели": "Drills", "дрели": "drills",
    "Я помогаю только с покупками в Прилавке: найти, сравнить, оформить и оплатить товар. Что поищем?": "I only help with shopping in Prilavok: finding, comparing, ordering and paying for products. What shall we look for?",
    "В подключённых магазинах такого товара не нашёл.": "I didn't find this product in the connected shops.",
    "Проверка цены:": "Price check:",
    // offer cards, results
    "бесплатно": "free", "недоступно": "unavailable", "наличие уточняется": "availability to be confirmed",
    "в наличии": "in stock", "нет в наличии": "out of stock", "в наличии (по данным фида)": "in stock (per the feed)",
    "нет в наличии (по данным фида)": "out of stock (per the feed)", "наличие требует подтверждения магазином": "availability needs the shop's confirmation",
    "Итого": "Total", "с самовывозом": "with pickup", "с доставкой": "with delivery", "Способ получения уточнит магазин": "The shop will confirm how to receive it",
    "Подробнее": "Details", "Нет в наличии": "Out of stock", "В корзину": "Add to cart",
    "Ничего не нашлось": "Nothing found", "Подходящие": "Best match", "Дешевле с получением": "Cheapest incl. delivery", "По цене товара": "By item price",
    "Со скидкой": "Discounted", "В наличии": "In stock", "Подходят ли результаты?": "Are these results relevant?",
    "Спасибо! Это помогает улучшать поиск": "Thank you! This helps improve search", "Сравнить можно до 4 предложений": "You can compare up to 4 offers",
    // product sheet
    "Как получить": "How to receive", "Самовывоз": "Pickup", "Доставка": "Delivery", "самовывоз": "pickup", "доставка": "delivery",
    "Условия взяты из каталога магазина. Окончательную сумму магазин фиксирует при оформлении, при оплате она не меняется.": "Terms come from the shop's catalog. The shop fixes the final amount at checkout; it does not change at payment.",
    "проверяю актуальность…": "checking it's up to date…", "Описание от продавца": "Seller's description", "Страница товара в магазине ↗": "Product page in the shop ↗",
    "Нет в наличии в этом магазине": "Out of stock in this shop", "Купить, когда подешевеет": "Buy when it gets cheaper",
    "товар больше не продаётся в этом магазине": "this shop no longer sells the product",
    // compare
    "Магазин": "Shop", "Цена": "Price", "Скидка": "Discount", "Наличие": "Availability", "Итого с получением": "Total incl. delivery",
    "Характеристики — по данным магазинов": "Specifications — per the shops' data", "больше — лучше": "more is better", "меньше — лучше": "less is better",
    "нет в данных магазина": "not in the shop's data", "Дешевле с учётом получения —": "Cheapest including delivery —", ": на": ": by",
    "меньше самого дорогого варианта.": "less than the most expensive option.",
    "Самый дешёвый и самый мощный — разные товары: выбирайте, что важнее для вашей задачи.": "The cheapest and the most powerful are different products: choose what matters more for your task.",
    "Магазины не передали характеристики этих товаров — сравниваем только цену и получение.": "The shops didn't provide specifications for these products — we compare only price and delivery.",
    "выгоднее": "best value", "Этого товара нет в наличии": "This product is out of stock", "Добавлено в корзину": "Added to cart",
    // cart
    "адрес подтвердит магазин": "the shop will confirm the address", "по правилам магазина": "per the shop's rules", "демо-оплата": "demo payment",
    "Оплата в симуляторе, деньги не списываются": "Payment in a simulator; no money is charged", "Меньше": "Less", "Больше": "More", "Убрать": "Remove",
    "Адрес доставки": "Delivery address", "Город, улица, дом, квартира": "City, street, building, apartment", "Товары": "Items",
    "Скидка магазина": "Shop discount", "Предварительно": "Estimated", "Почта или телефон для чека (54-ФЗ)": "Email or phone for the receipt (54-FZ)",
    "Магазин пересчитает и зафиксирует сумму, дальше она не изменится.": "The shop will recalculate and fix the amount; after that it won't change.",
    "Мой заказ": "My order", "Каждый магазин оформляет и принимает оплату отдельно: это разные продавцы.": "Each shop processes its order and payment separately: they are different sellers.",
    "Укажите адрес доставки": "Enter a delivery address", "Магазин считает сумму": "The shop is calculating the amount",
    "Укажите почту или телефон для чека": "Enter an email or phone for the receipt", "Оформить ещё раз": "Place the order again",
    "Корзина пуста: добавьте товар из подборки": "Your cart is empty: add a product from the results",
    // order
    "Сумма зафиксирована": "Amount fixed", "Оплата": "Payment", "Оплачено": "Paid", "Оплата не прошла": "Payment failed",
    "На проверке у магазина": "Under review by the shop", "Цена изменилась": "Price changed", "Ждём оплату": "Awaiting payment",
    "доставка:": "delivery:", "Ваша выгода (скидка магазина)": "You save (shop discount)", "К оплате": "To pay",
    "Сумму зафиксировал магазин. Помощник не может её изменить.": "The shop fixed the amount. The assistant cannot change it.",
    "Оплата не прошла. Выясняю причину…": "Payment failed. Finding out why…",
    "Оплатить его можно на странице ЮKassa в течение 3 дней — самому или переслать ссылку тому, кто платит (например, бухгалтерии). Статус обновится сам.": "It can be paid on the YooKassa page within 3 days — by you, or forward the link to whoever pays (for example, accounting). The status updates by itself.",
    "Ссылка на счёт": "Invoice link", "Копировать": "Copy", "Открыть счёт": "Open invoice", "Проверить оплату": "Check payment",
    "Открыть страницу оплаты ещё раз": "Open the payment page again", "Проверить сейчас": "Check now",
    "Оплачено.": "Paid.", "Статус подтвердил симулятор (демо, без денег).": "The simulator confirmed the status (demo, no money).",
    "Статус подтвердила ЮKassa магазина.": "The shop's YooKassa confirmed the status.", "Магазин получил заказ.": "The shop has received the order.",
    "Как вам покупка через Прилавок?": "How was shopping with Prilavok?", "Воспользуюсь снова": "I'll use it again",
    "Заказ на проверке у магазина.": "The order is under review by the shop.",
    "Банк или служба безопасности попросили проверку, поэтому автоматически повторять оплату мы не будем. Магазин свяжется с вами.": "The bank or security team asked for a review, so we won't retry the payment automatically. The shop will contact you.",
    "Цена или наличие изменились после оформления. Старую сумму оплатить нельзя: найдите товар снова и оформите заказ по новой цене.": "The price or stock changed after checkout. The old amount can't be paid: find the product again and order at the new price.",
    "Вернуть товар": "Return an item", "Скрыть": "Hide", "Оплата прошла": "Payment successful",
    "Попробовать оплатить снова": "Try paying again", "или": "or",
    "ЮKassa сохранит карту; Прилавок хранит только её идентификатор. Каждое списание — только после вашего подтверждения, ИИ-помощник списать не может. Отозвать — в меню ⋯ → Сохранённые карты.": "YooKassa saves the card; Prilavok keeps only its ID. Every charge happens only after your confirmation; the AI assistant can't charge it. Revoke it in the menu ⋯ → Saved cards.",
    "Получить счёт на оплату — действует 3 дня": "Get an invoice — valid for 3 days",
    "Оплата на защищённой странице ЮKassa этого магазина: данные карты вводятся только там. Счёт удобно переслать тому, кто платит.": "Payment on this shop's secure YooKassa page: card details are entered only there. An invoice is easy to forward to whoever pays.",
    "Демо-режим: откроется страница": "Demo mode: this opens the", "симулятора оплаты": "payment simulator", ". Это не ЮKassa, деньги не списываются.": " page. It is not YooKassa; no money is charged.",
    "Создаю ссылку на оплату": "Creating a payment link", "Попробовать снова": "Try again", "Заказ на проверке у магазина": "The order is under review by the shop",
    "Ссылка скопирована": "Link copied", "Скопируйте ссылку вручную": "Copy the link manually", "Списываю": "Charging", "Выставляю счёт": "Issuing an invoice",
    "Спасибо за оценку!": "Thanks for the rating!",
    "Причину банк не сообщил. Можно попробовать ещё раз или выбрать другую карту.": "The bank didn't give a reason. You can try again or use another card.",
    "Почему не прошло:": "Why it failed:",
    "Чек зарегистрирован": "Receipt registered", "Чек не зарегистрирован онлайн-кассой — магазин оформит его вручную.": "The online cash register didn't register the receipt — the shop will issue it manually.",
    "Чек ещё формируется — проверьте позже в «Моих заказах».": "The receipt is still being generated — check later in “My orders”.",
    // returns
    "Все товары уже возвращены или в заявке": "All items are already returned or in a request",
    "Выберите, что вернуть. Сумму посчитает магазин по ценам заказа; деньги вернутся на карту после одобрения магазина.": "Choose what to return. The shop calculates the amount at the order prices; the money goes back to the card after the shop approves.",
    "за шт.": "each", "Причина": "Reason", "Например: не подошёл размер": "For example: wrong size",
    "При возврате всего заказа доставка тоже возвращается.": "If the whole order is returned, delivery is refunded too.",
    "Отправить заявку": "Send request", "Выберите хотя бы один товар": "Choose at least one item", "+ доставка": "+ delivery",
    // orders list, cards
    "Повторить заказ": "Order again", "Заказов пока нет": "No orders yet", "Оформленные заказы появятся здесь.": "Your orders will appear here.",
    "Забыть": "Forget", "Сохранённых карт нет": "No saved cards", "Карта забыта: списать с неё больше нельзя": "Card forgotten: it can no longer be charged",
    "Добавляю…": "Adding…", "Заказ не найден в этом аккаунте": "Order not found in this account",
    "Задание:": "Task:", "Задание выполнено": "Task done",
    // basket plan
    "Комплект: где что купить": "Bundle: where to buy what", "Итого в магазине": "Total at the shop", "Взять этот вариант": "Take this option",
    "Положить всё в корзину": "Put everything in the cart", "Не получилось составить комплект": "Couldn't put a bundle together",
    "Не получилось составить комплект.": "Couldn't put a bundle together.",
    // price watches
    "Купить, когда цена станет не выше, ₽": "Buy when the price is at most, ₽", "Штук": "Qty", "Срок": "Period",
    "3 дня": "3 days", "7 дней": "7 days", "14 дней": "14 days", "30 дней": "30 days", "Почта или телефон для чека": "Email or phone for the receipt",
    "Сообщить и подготовить заказ": "Notify me and prepare the order",
    "Когда цена подойдёт, магазин зафиксирует сумму, а вы оплатите сами одной кнопкой.": "When the price fits, the shop fixes the amount and you pay yourself with one button.",
    "», не дороже лимита ниже, один раз, до конца срока. Без вас — только в этих пределах. Отменить можно в ⋯ → Мои поручения.": "”, within the limit below, once, until the end of the period. Without you — only within these limits. Cancel in ⋯ → My price watches.",
    "Автопокупка станет доступна после оплаты в этом магазине с галочкой «Запомнить карту».": "Auto-purchase becomes available after you pay in this shop with “Remember card” ticked.",
    "Автопокупка — только в магазинах с оплатой через ЮKassa; этот работает в демо-режиме.": "Auto-purchase works only in shops that take payment via YooKassa; this one runs in demo mode.",
    "Поручить": "Set up", "Укажите цену": "Enter a price", "Поручение принято: слежу за ценой": "Price watch set: I'm watching the price",
    "автопокупка картой": "auto-purchase by card", "Открыть заказ": "Open order", "Оплатить заказ": "Pay for the order",
    "Поручений нет": "No price watches", "Поручение отменено": "Price watch cancelled",
    "В карточке товара нажмите «Купить, когда подешевеет» — или скажите помощнику: «сообщи, когда перфоратор будет дешевле 6 000».": "On a product card, press “Buy when it gets cheaper” — or tell the assistant: “let me know when the rotary hammer is under 6,000”.",
    "слежу за ценой": "watching the price", "цена подошла — оформляю заказ": "price reached — placing the order",
    "цена подошла — заказ готов, ждёт вашей оплаты": "price reached — the order is ready and awaits your payment",
    "куплено автоматически по вашему поручению": "bought automatically per your price watch", "цена подошла, но нужна ваша помощь": "price reached, but your help is needed",
    "срок поручения истёк": "the price watch expired", "отменено": "cancelled",
    "Нажмите «Запустить» в Telegram — и уведомления будут приходить туда": "Press “Start” in Telegram and notifications will arrive there",
    // order statuses (server)
    "создан, ждёт оплаты": "created, awaiting payment", "ссылка на оплату выдана": "payment link issued", "оплачен": "paid",
    "оплата не прошла": "payment failed", "цена изменилась — нужен новый заказ": "price changed — a new order is needed", "отменён": "cancelled",
    "передан человеку на проверку": "handed to a person for review", "оплачен, часть возвращена": "paid, partly refunded", "деньги возвращены полностью": "fully refunded",
    // business
    "Прилавок для бизнеса — ИИ-продавец для интернет-магазина": "Prilavok for business — an AI sales assistant for your online shop",
    "Кабинет магазина": "Shop dashboard", "ИИ-продавец для вашего интернет-магазина": "An AI sales assistant for your online shop",
    "Покупатель пишет задачу своими словами. Помощник подбирает товары из вашего каталога, собирает корзину и ведёт к оплате в вашей ЮKassa. Подключение по фиду каталога, без программиста.": "The customer describes the task in their own words. The assistant picks products from your catalog, builds the cart and leads to payment in your YooKassa. Set up from your catalog feed, no developer needed.",
    "Подключить магазин": "Connect your shop", "Тарифы": "Plans",
    "Первые 14 дней и 100 диалогов бесплатно. Карта для пробного периода не нужна.": "The first 14 days and 100 chats are free. No card needed for the trial.",
    "Это не картинка: помощник работает на каталоге тестового магазина «ИнструментПро». Спросите его.": "This isn't a picture: the assistant runs on the catalog of the test shop “InstrumentPro”. Ask it something.",
    "Пример помощника на сайте магазина": "Example of the assistant on a shop's website", "Подключение за один вечер": "Set up in one evening",
    "Сайт переделывать не нужно. Цены, наличие и доставку помощник берёт из вашего каталога, а оплата идёт в вашу кассу.": "No need to rebuild your site. The assistant takes prices, stock and delivery from your catalog, and payment goes to your checkout.",
    "Дайте ссылку на каталог": "Share a link to your catalog",
    "YML-фид, как для Яндекс Маркета, или CSV-выгрузка из Excel и 1С. Мы проверим, каких данных не хватает.": "A YML feed, like the one for Yandex Market, or a CSV export from Excel or 1C. We'll check what data is missing.",
    "Подключите свою ЮKassa": "Connect your YooKassa",
    "Деньги приходят напрямую вам. Прилавок не держит деньги покупателей и не может изменить сумму заказа.": "Money goes straight to you. Prilavok doesn't hold customers' money and can't change the order amount.",
    "Вставьте одну строку на сайт": "Add one line to your site", "Например:": "For example:", ". Готовая строка будет в кабинете.": ". The ready-made line will be in your dashboard.",
    "Что получает магазин": "What the shop gets",
    "Помощник продаёт только ваши товары и только по вашим ценам. Всё, что он говорит о товаре, сверяется с каталогом.": "The assistant sells only your products and only at your prices. Everything it says about a product is checked against the catalog.",
    "Подбор по задаче": "Picks by task",
    "«Чем полить огород», «всё для покраски комнаты»: помощник понимает, какие товары решают задачу покупателя.": "“Something to water the garden”, “everything to paint a room”: the assistant understands which products solve the customer's task.",
    "Корзина и оплата в одном окне": "Cart and payment in one window",
    "Покупатель не уходит искать кнопку оформления: заказ собирается в диалоге, оплата на странице вашей ЮKassa.": "The customer doesn't go looking for the checkout button: the order is built in the chat, payment happens on your YooKassa page.",
    "Сумму не меняет никто, кроме вас": "Nobody but you changes the amount",
    "Цену считает сервер по каталогу. Каждая покупка записывается в журнал: что выбрано, какая сумма, что оплачено.": "The server calculates the price from the catalog. Every purchase is logged: what was chosen, what amount, what was paid.",
    "Заказы и возвраты, оценка качества каталога со списком исправлений, спрос покупателей, которые ждут снижения цены.": "Orders and returns, a catalog quality score with a list of fixes, and demand from customers waiting for a price drop.",
    "Каталог для внешних ИИ-агентов": "Catalog for external AI agents",
    "На тарифе «Магазин» и выше ваш каталог доступен другим ИИ-помощникам через протокол MCP.": "On the “Shop” plan and above, your catalog is available to other AI assistants via the MCP protocol.",
    "Чеки и возвраты": "Receipts and returns",
    "Чеки по 54-ФЗ передаются в ЮKassa вместе с платежом. Возврат оформляется только после вашего одобрения.": "54-FZ receipts are sent to YooKassa with the payment. A return is processed only after your approval.",
    "Платите за диалоги, а не за посещения сайта. Диалог — это одна беседа покупателя с помощником, сколько бы сообщений в ней ни было.": "Pay for chats, not for site visits. A chat is one conversation between a customer and the assistant, however many messages it has.",
    "Период оплаты": "Billing period", "Помесячно": "Monthly", "За год": "Yearly", "Вопросы": "Questions",
    "Что, если лимит диалогов закончится?": "What if I run out of chats?",
    "Помощник не отключится посреди разговора с покупателем. Диалоги сверх лимита стоят": "The assistant won't switch off in the middle of a conversation. Chats over the limit cost",
    "₽ за штуку, либо можно перейти на тариф выше.": "₽ each, or you can move to a higher plan.",
    "Нужна ли своя касса ЮKassa?": "Do I need my own YooKassa account?",
    "Да. Покупатель платит на странице вашей ЮKassa, деньги поступают вам напрямую. Прилавок не принимает и не хранит деньги покупателей.": "Yes. The customer pays on your YooKassa page and the money comes straight to you. Prilavok doesn't accept or hold customers' money.",
    "Может ли ИИ ошибиться с ценой или дать скидку?": "Can the AI get a price wrong or give a discount?",
    "Нет. Помощник не вводит сумму: её считает сервер по вашему каталогу и фиксирует при оформлении. Попытки подменить сумму или создать второй платёж блокируются, это проверено набором из 100 атак.": "No. The assistant doesn't enter the amount: the server calculates it from your catalog and fixes it at checkout. Attempts to swap the amount or create a second payment are blocked; this was tested with a set of 100 attacks.",
    "Как понять, что помощник приносит продажи?": "How do I know the assistant brings sales?",
    "В кабинете видно, сколько покупателей открывали помощника, сколько заказов и оплат было после этого. Чтобы измерить именно прирост, мы предлагаем A/B-тест: часть посетителей видит помощника, часть нет.": "The dashboard shows how many customers opened the assistant and how many orders and payments followed. To measure the actual uplift, we offer an A/B test: some visitors see the assistant, some don't.",
    "Подписка продлевается сама?": "Does the subscription renew automatically?",
    "Нет. Вы оплачиваете месяц или год, и подписка заканчивается в срок, если не продлить её в кабинете.": "No. You pay for a month or a year, and the subscription ends on time unless you renew it in the dashboard.",
    "Как оплатить подписку сейчас?": "How do I pay for a subscription now?",
    "В кабинете магазина, раздел «Подписка». Пока у Прилавка нет своего боевого магазина ЮKassa, оплата подписки работает в демо-режиме: деньги не списываются, это прямо написано на странице оплаты.": "In the shop dashboard, “Subscription” section. Until Prilavok has its own live YooKassa shop, subscription payment runs in demo mode: no money is charged, and the payment page says so.",
    "Попробуйте на своём каталоге": "Try it on your catalog", "14 дней и 100 диалогов бесплатно, без карты.": "14 days and 100 chats free, no card.",
    "Небольшой магазин, один сайт": "A small shop, one website", "Магазин с постоянным потоком покупателей": "A shop with a steady flow of customers",
    "Несколько сайтов и касс, нужен A/B-отчёт": "Several websites and checkouts, an A/B report needed",
    "в месяц": "per month", "диалогов в месяц": "chats per month", "Начать с пробного периода": "Start with a free trial",
    "Сеть": "Chain", "Много магазинов, своя учётная система": "Many shops, your own ERP", "По договорённости": "By agreement",
    "Объём диалогов под вашу нагрузку": "Chat volume sized to your load", "Подключение к вашей учётной системе": "Integration with your ERP",
    "Помощник под вашим брендом": "Assistant under your brand", "Отчёты под вашу аналитику": "Reports for your analytics", "Написать нам": "Contact us",
    "Пробный период:": "Trial:", "Сверх лимита:": "Over the limit:", "Оплата за год:": "Yearly billing:",
    "Не удалось загрузить тарифы. Обновите страницу.": "Couldn't load the plans. Refresh the page.",
    "Старт": "Start", "Бизнес": "Business",
    "ИИ-продавец на одном сайте": "AI sales assistant on one website", "Корзина и оплата через вашу ЮKassa": "Cart and payment via your YooKassa",
    "Кабинет: заказы, возвраты, спрос": "Dashboard: orders, returns, demand", "Оценка качества каталога": "Catalog quality score", "Журнал по каждому заказу": "Log for every order",
    "Всё из «Старта»": "Everything in “Start”", "До двух сайтов": "Up to two websites", "Каталог открыт внешним ИИ-агентам": "Catalog open to external AI agents",
    "Отчёт «что ищут и не находят»": "“Searched but not found” report", "Импорт каталога из YML и CSV": "Catalog import from YML and CSV",
    "Всё из «Магазина»": "Everything in “Shop”", "До пяти сайтов и касс": "Up to five websites and checkouts",
    "Отчёт A/B: продажи с помощником и без": "A/B report: sales with and without the assistant", "Приоритетная поддержка": "Priority support",
    "Помощь с настройкой каталога": "Help setting up the catalog",
    "ИИ-продавец на сайт интернет-магазина: подбирает товары по задаче покупателя, собирает корзину и ведёт к оплате в вашей ЮKassa. Подключение по фиду каталога.": "An AI sales assistant for your online shop: picks products for the customer's task, builds the cart and leads to payment in your YooKassa. Set up from your catalog feed.",
    // privacy
    "Конфиденциальность — Прилавок": "Privacy — Prilavok",
    "Действует с 26 декабря 2026 года. Касается сайта counter.techgems.ru, Telegram-бота @counterru_bot и расширения для браузера «Прилавок — проверка цены».": "Effective from 26 December 2026. Covers the website counter.techgems.ru, the Telegram bot @counterru_bot and the browser extension “Prilavok — price check”.",
    "Коротко: регистрации нет; что вы ищете и покупаете, хранится за случайным номером сессии в вашем браузере. Данные карты вводятся только на странице ЮKassa магазина, мы их не видим. Расширение ничего не отправляет, пока вы сами не включите проверку цен, и даже тогда передаёт только название, цену и валюту товара.": "In short: there is no sign-up; what you search for and buy is tied to a random session number in your browser. Card details are entered only on the shop's YooKassa page; we never see them. The extension sends nothing until you turn on price checks yourself, and even then it sends only the product's name, price and currency.",
    "Сайт и ИИ-помощник": "Website and AI assistant", "Что": "What", "Зачем": "Why", "Где хранится": "Where it's stored",
    "Случайный номер сессии": "Random session number", "Чтобы помнить ваши диалоги, заказы и корзину без регистрации": "To remember your chats, orders and cart without sign-up",
    "В вашем браузере и на нашем сервере": "In your browser and on our server", "Текст ваших запросов и ответы помощника": "Your requests and the assistant's answers",
    "Чтобы вести диалог и показывать историю; обезличенно — чтобы улучшать поиск": "To run the chat and show history; anonymised — to improve search",
    "На нашем сервере": "On our server", "Заказы: товары, сумма, способ получения, адрес доставки, если вы его указали": "Orders: items, amount, delivery method, delivery address if you gave one",
    "Чтобы оформить заказ в магазине": "To place the order with the shop", "На нашем сервере; магазин видит свои заказы": "On our server; the shop sees its own orders",
    "Закон 54-ФЗ требует отправить чек; передаётся в ЮKassa вместе с платежом": "Law 54-FZ requires sending a receipt; it is passed to YooKassa with the payment",
    "На нашем сервере и у ЮKassa магазина": "On our server and with the shop's YooKassa", "Сохранённая карта": "Saved card",
    "Оплата в один клик, только если вы сами её сохранили": "One-click payment, only if you saved the card yourself",
    "Мы храним только токен ЮKassa и маску вида «•• 4444», номер карты — нет": "We keep only the YooKassa token and a mask like “•• 4444”, not the card number",
    "Показать расстояние до пунктов самовывоза": "To show the distance to pickup points",
    "В вашем браузере; название места уходит в картографический сервис OpenStreetMap": "In your browser; the place name goes to the OpenStreetMap service",
    "Голос (если включите)": "Voice (if you turn it on)", "Распознать просьбу после слова «Енот»": "To recognise the request after the word “Enot”",
    "Слово «Енот» распознаётся в браузере; на сервер уходит только фраза после него, запись не сохраняется": "The word “Enot” is recognised in the browser; only the phrase after it goes to the server, and the recording isn't kept",
    "Сейчас нейросеть помощника работает на нашем сервере, и ваши запросы не передаются сторонним ИИ-сервисам. Если это изменится, мы заранее обновим эту страницу.": "The assistant's model currently runs on our server, and your requests are not sent to third-party AI services. If that changes, we'll update this page in advance.",
    "Вы платите на странице ЮKassa того магазина, у которого покупаете. Данные карты вводятся только там. Прилавок не принимает деньги покупателей и не может изменить сумму заказа: её фиксирует магазин. Часть демонстрационных магазинов работает в режиме симулятора, это написано в корзине у такого магазина; в симуляторе деньги не списываются.": "You pay on the YooKassa page of the shop you buy from. Card details are entered only there. Prilavok doesn't accept customers' money and can't change the order amount: the shop fixes it. Some demo shops run in simulator mode, which is shown in the cart for such a shop; no money is charged in the simulator.",
    "Бот @counterru_bot принимает вопросы и отзывы: ваше сообщение, имя и имя пользователя в Telegram получает команда поддержки, чтобы ответить вам. Если вы привязали Telegram к своим покупкам на сайте, бот присылает статусы ваших заказов.": "The bot @counterru_bot takes questions and feedback: the support team receives your message, name and Telegram username to reply to you. If you linked Telegram to your purchases on the site, the bot sends your order updates.",
    "Что делает": "What it does",
    "На странице товара в интернет-магазине показывает, можно ли купить этот товар дешевле в магазинах, подключённых к Прилавку.": "On a product page in an online shop, it shows whether the product can be bought cheaper in shops connected to Prilavok.",
    "Какие данные и когда": "What data and when", "После установки проверка выключена, и расширение ничего никуда не отправляет.": "After installation the check is off, and the extension sends nothing anywhere.",
    "Когда вы включаете проверку, браузер спрашивает разрешение на чтение страниц сайтов. Без вашего согласия расширение страницы не читает.": "When you turn the check on, the browser asks for permission to read site pages. Without your consent the extension doesn't read pages.",
    "На странице товара расширение читает название товара, цену и валюту — из разметки, которую магазин публикует для поисковиков, или со страницы, если разметки нет.": "On a product page the extension reads the product name, price and currency — from the markup the shop publishes for search engines, or from the page if there is none.",
    "На наш сервер отправляются только название товара, цена и валюта. Адрес страницы, название сайта, содержимое форм, пароли, корзина и данные карты не читаются и не отправляются.": "Only the product name, price and currency are sent to our server. The page address, site name, form contents, passwords, cart and card details are not read or sent.",
    "Список недавно просмотренных товаров хранится только в вашем браузере. Его можно очистить в настройках расширения. Сайту Прилавка этот список передаётся, только если вы оставили включённой подсказку «Вы недавно смотрели», и только внутри вашего браузера. На сервер названия, цены и время просмотра уходят, только если вы сами попросите подобрать по ним товары.": "The list of recently viewed products is stored only in your browser. You can clear it in the extension settings. It is passed to the Prilavok site only if you keep the “You recently viewed” suggestion on, and only inside your browser. Names, prices and viewing times go to our server only if you ask for picks based on them.",
    "Можно отключить проверку на отдельных сайтов или выключить её совсем.": "You can turn the check off for specific sites or entirely.",
    "Можно отключить проверку на отдельных сайтах или выключить её совсем.": "You can turn the check off for specific sites or entirely.",
    "Чего расширение не делает": "What the extension doesn't do",
    "Не показывает рекламу, не продаёт и не передаёт данные третьим лицам, не загружает и не исполняет код из интернета, не следит за историей посещений.": "It doesn't show ads, doesn't sell or share data with third parties, doesn't download or run code from the internet, and doesn't track browsing history.",
    "Кому мы передаём данные": "Who we share data with", "Магазину, у которого вы оформили заказ, — данные этого заказа.": "The shop you ordered from — that order's data.",
    "ЮKassa магазина — сумму, состав заказа и контакт для чека.": "The shop's YooKassa — the amount, order contents and receipt contact.",
    "OpenStreetMap — только название места, если вы указали район.": "OpenStreetMap — only the place name, if you set an area.",
    "Telegram — сообщения, если вы пишете боту или привязали его к покупкам.": "Telegram — messages, if you write to the bot or linked it to purchases.",
    "Мы не продаём данные и не используем их для рекламы.": "We don't sell data or use it for advertising.", "Удаление и вопросы": "Deletion and questions",
    "Чтобы удалить свои данные или задать вопрос, напишите в поддержку:": "To delete your data or ask a question, contact support:",
    ". Корзину, историю поиска и список просмотренных товаров в браузере можно очистить самостоятельно.": ". You can clear the cart, search history and viewed products in your browser yourself.",
    "Почта или телефон для чека": "Email or phone for the receipt",
    // video
    "Прилавок — видео": "Prilavok — video", "Для команды": "For the team", "Команда": "Team", "Протокол проверки": "Test report", "Проверка": "Tests",
    "Прилавок в видео": "Prilavok on video",
    "Все ролики сняты на работающем сервере. Магазины и цены демо-каталога условные, оплата проходит в тестовом магазине ЮKassa: настоящие деньги не списываются.": "All videos were recorded on the live server. Demo-catalog shops and prices are illustrative; payment goes through a YooKassa test shop, so no real money is charged.",
    "Как работает сервис — 60 секунд": "How the service works — 60 seconds", "функционал": "features",
    "Запись одной реальной сессии без монтажа действий: запрос своими словами, поиск по каталогам магазинов, выдача, заказ с суммой от сервера, оплата на тестовой странице ЮKassa, статус и чек 54-ФЗ, журнал вызовов MCP ЮKassa. Ожидания ускорены — множитель указан в кадре.": "A recording of one real session with no edited actions: a request in your own words, search across shop catalogs, results, an order with a server-set amount, payment on a YooKassa test page, status and 54-FZ receipt, the YooKassa MCP call log. Waits are sped up — the factor is shown on screen.",
    "поиск": "search", "выдача": "results", "заказ": "order", "оплата ЮKassa": "YooKassa payment", "статус и чек": "status and receipt", "журнал MCP": "MCP log",
    "Как это работает — 60 секунд": "How it works — 60 seconds", "алгоритм": "algorithm",
    "Одна фраза покупателя превращается в оплаченный заказ: разбор задачи, выбор типов товара из каталогов, поиск по шести магазинам, заказ с суммой от сервера и реальные вызовы MCP ЮKassa. Затем польза в цифрах и подключение нового магазина без кода.": "One customer sentence becomes a paid order: parsing the task, choosing product types from the catalogs, searching six shops, an order with a server-set amount and real YooKassa MCP calls. Then the benefits in numbers and connecting a new shop without code.",
    "фраза": "sentence", "вызовы MCP ЮKassa": "YooKassa MCP calls", "польза в цифрах": "benefits in numbers", "новый магазин без кода": "a new shop without code",
    "Полная демонстрация — 1:46": "Full demo — 1:46", "демо": "demo",
    "Покупка для дачи голосом и текстом: сравнение цен с доставкой, фиксированная сумма, оплата на странице ЮKassa, слежение за ценой с уведомлением в Telegram, кабинет магазина и агенты по MCP.": "Garden shopping by voice and text: price comparison with delivery, a fixed amount, payment on the YooKassa page, price watching with a Telegram notification, the shop dashboard and agents over MCP.",
    "проблема": "problem", "знакомьтесь": "meet Enot", "задача и план": "task and plan", "слежение за ценой": "price watch", "магазинам": "for shops",
    "агенты и MCP": "agents and MCP", "проверки": "tests",
    "Исходники роликов и скрипты сборки — в репозитории, папка": "Video sources and build scripts are in the repository, folder",
    ". Протокол автоматических проверок — на странице": ". The automated test report is on the page", "Видео на этом сервере не установлено.": "The video isn't installed on this server.",
    // extension
    "Расширение Прилавка — проверка цены в любом магазине": "Prilavok extension — price check in any shop", "Расширение": "Extension", "Магазины": "Shops",
    "Видите товар в любом магазине — сразу узнаёте, не переплачиваете ли": "See a product in any shop — know right away if you're overpaying",
    "Откройте страницу товара на любом сайте. Расширение найдёт название и цену и проверит, можно ли купить этот товар дешевле в магазинах на ЮKassa, подключённых к Прилавку. Недавние просмотры появятся подсказками на главной Прилавка.": "Open a product page on any website. The extension finds the name and price and checks whether the product can be bought cheaper in YooKassa shops connected to Prilavok. Recently viewed items appear as suggestions on the Prilavok home page.",
    "Скачать расширение (.zip)": "Download the extension (.zip)", "Как установить": "How to install", "Нашли дешевле": "Found it cheaper",
    "Дешевле в «СтройДвор (демо)»: 6 190 ₽ вместо 6 990 ₽, экономия 800 ₽. Итого 6 190 ₽ с самовывозом.": "Cheaper at “StroyDvor (demo)”: 6,190 ₽ instead of 6,990 ₽, you save 800 ₽. Total 6,190 ₽ with pickup.",
    "Пример карточки на странице магазина. Сравнение только с магазинами, подключёнными к Прилавку.": "Example card on a shop page. Compared only with shops connected to Prilavok.",
    "Тот же товар — точное сравнение": "The same product — an exact match",
    "Сравниваем по модели: «П-800», «HR2470», «ЗП-26-900». Если модификация отличается (например, «ЭК»), предупреждаем.": "We compare by model: “P-800”, “HR2470”, “ZP-26-900”. If the variant differs (for example, “EK”), we warn you.",
    "Похожие — честно": "Similar — honestly",
    "Если такой модели нет, не выдаём похожий товар за тот же: показываем, где цена среди похожих.": "If there's no such model, we don't pass off a similar product as the same: we show where the price sits among similar ones.",
    "Приватность": "Privacy",
    "Отправляем только название, цену и валюту, а по кнопке «Подобрать похожее» ещё и время просмотра недавних товаров. Адрес страницы и сайт не уходят на сервер. История — только в вашем браузере.": "We send only the name, price and currency. The page address and site never reach the server. History stays in your browser. The “Подобрать похожее” button also sends when recent products were viewed, for that calculation only.",
    "Как установить (Chrome, Яндекс Браузер, Edge)": "How to install (Chrome, Yandex Browser, Edge)",
    "Скачайте архив и распакуйте его в любую папку.": "Download the archive and unpack it into any folder.", "Откройте страницу расширений:": "Open the extensions page:",
    "(в Яндекс Браузере —": "(in Yandex Browser —", ", в Edge —": ", in Edge —",
    "Включите «Режим разработчика» и нажмите «Загрузить распакованное расширение». Выберите распакованную папку.": "Turn on “Developer mode” and click “Load unpacked”. Choose the unpacked folder.",
    "Откроется страница настроек: прочитайте, что отправляется, и включите «Проверять цены на страницах товаров».": "The settings page opens: read what is sent and turn on “Check prices on product pages”.",
    "Откройте страницу товара в любом магазине. Если товар найден, в правом нижнем углу появится карточка Прилавка, а на значке — сумма экономии.": "Open a product page in any shop. If the product is found, a Prilavok card appears in the bottom-right corner, and the icon shows how much you save.",
    "Публикации в магазине расширений Chrome пока нет: это проект хакатона, расширение ставится вручную.": "It isn't published in the Chrome Web Store yet: this is a hackathon project, and the extension is installed manually.",
    "Где работает": "Where it works",
    "На страницах товаров, где магазин публикует данные о товаре для поисковиков (schema.org Product или Open Graph) — так делает большинство интернет-магазинов. На страницах без таких данных расширение молчит и ничего не отправляет. Проверено автоматическими тестами на страницах с JSON-LD, микроразметкой, Open Graph, на одностраничном магазине и на странице с вредоносным названием товара —": "On product pages where the shop publishes product data for search engines (schema.org Product or Open Graph) — most online shops do. On pages without such data the extension stays silent and sends nothing. Verified by automated tests on pages with JSON-LD, microdata, Open Graph, a single-page shop and a page with a malicious product name —",
    "протокол проверки": "test report"
  };

  /* ---------------- the team, shop and operator pages: /lab, /merchant, /shop, /experiment, /verify, the payment simulator */
  var D2 = {
    // lab: metrics
    "Прилавок — метрики и эксперименты": "Prilavok — metrics and experiments", "Магазины": "Shops", "Обновить": "Refresh",
    "Что показывают данные": "What the data shows",
    "Все цифры считаются из событий продукта на этом сервере. Тестовые прогоны (бенчмарк, red team, проверки магазинов) в метрики не попадают.": "All figures are computed from product events on this server. Test runs (benchmark, red team, shop checks) are excluded from the metrics.",
    "Оплаты в демо-магазинах проходят через симулятор: это не деньги и не ЮKassa.": "Payments in demo shops go through the simulator: this is not money and not YooKassa.",
    "Воронка покупателя": "Buyer funnel", "Доля сессий, дошедших до этапа. Сессия = вкладка покупателя или MCP-клиент.": "Share of sessions that reached each stage. A session = a buyer's tab or an MCP client.",
    "Время и качество": "Speed and quality", "Каналы заказов": "Order channels", "Оборот": "Turnover",
    "A/B-эксперимент: сам ищу и покупаю vs Прилавок": "A/B experiment: shopping on my own vs Prilavok", "Провести с участником": "Run with a participant",
    "Экономия: вызовы MCP ЮKassa и токены ИИ": "Savings: YooKassa MCP calls and AI tokens",
    "У каждого аккаунта MCP ЮKassa ограниченный лимит, а ИИ-агент платит за каждый токен ответа инструмента. Ниже — измеренные значения, не оценки.": "Every YooKassa MCP account has a limited quota, and an AI agent pays for every token of a tool response. Below are measured values, not estimates.",
    "Экономика: расчёт по вашим допущениям": "Economics: a calculation from your assumptions",
    "Полей по умолчанию нет: каждое значение вводите сами или подставляйте измеренное здесь (кнопка «из данных»). Результат — арифметика от ваших допущений, а не прогноз.": "There are no default values: enter each one yourself or fill in the measured one (the “from data” button). The result is arithmetic on your assumptions, not a forecast.",
    "Сессий покупателей в месяц": "Buyer sessions per month", "Конверсия сессия → оплата, %": "Conversion session → payment, %", "из данных": "from data",
    "Средний чек, ₽": "Average order, ₽", "Комиссия ЮKassa, %": "YooKassa fee, %", "(по тарифу магазина)": "(per the shop's rate)",
    "Доля заказов, которых без Прилавка не было бы, %": "Share of orders that wouldn't happen without Prilavok, %",
    "Безопасность платежей": "Payment security", "Коммерческий бенчмарк": "Commerce benchmark", "Журнал вызовов (MCP и инструменты)": "Call log (MCP and tools)",
    "Последние события аналитики": "Latest analytics events", "с": "s", "мин": "min", "мс": "ms",
    "Веб: ИИ-помощник": "Web: AI assistant", "Веб: поиск без ИИ": "Web: search without AI", "Не определён (до разметки)": "Unknown (before tagging)",
    "обновлено": "updated", "Сессий покупателей": "Buyer sessions", "Конверсия запрос → оплата": "Conversion request → payment", "оплачено:": "paid:",
    "Медиана: запрос → ссылка на оплату": "Median: request → payment link", "Пустых выдач": "Empty results", "поисков:": "searches:",
    "Оценка покупки (CSAT)": "Purchase rating (CSAT)", "ответов:": "responses:", "Заблокировано подмен суммы": "Amount tampering blocked",
    "на проверке у человека:": "under human review:", "Пока нет сессий.": "No sessions yet.",
    "Запрос → ссылка на оплату, медиана / p75": "Request → payment link, median / p75", "Запрос → оплачено, медиана / p75": "Request → paid, median / p75",
    "Задержка поиска, медиана": "Search latency, median", "Магазинов в одной выдаче, в среднем": "Shops per result set, average", "Сравнений": "Comparisons",
    "средняя разница лучшего и худшего варианта:": "average gap between the best and worst option:", "Релевантность выдачи (оценка 1–5)": "Result relevance (rating 1–5)",
    "Готовы воспользоваться снова": "Would use again", "Неудачных оплат / повторов / оплачено после отказа": "Failed payments / retries / paid after a decline",
    "Заказы": "Orders", "Конв.": "Conv.", "Сумма": "Amount", "Спасено после отказа": "Recovered after a decline", "симулятор": "simulator",
    "Подключено магазинов": "Shops connected", "Время подключения, медиана": "Onboarding time, median", "измерено подключений:": "onboardings measured:",
    "Неудачных подключений": "Failed onboardings", "Проверок изоляции пройдено": "Isolation checks passed", "Заказов пока нет.": "No orders yet.",
    "из": "of", "оплачено из оформленных": "paid of placed", "ЮKassa (тестовый или боевой магазин)": "YooKassa (test or live shop)", "Симулятор (не деньги)": "Simulator (not money)",
    "Выполнено заданий": "Tasks completed", "Время, медиана": "Time, median", "Итоговая стоимость, среднее": "Final cost, average", "Действий, медиана": "Actions, median",
    "Качество выбора (1–5)": "Choice quality (1–5)", "Удобство (1–5)": "Ease (1–5)", "Воспользуюсь снова (1–5)": "Would use again (1–5)",
    "A: сам, через сайты": "A: on my own, via websites", "B: через Прилавок": "B: via Prilavok",
    "Пар (один участник прошёл оба варианта)": "Pairs (one participant did both variants)", "Сэкономлено времени в паре, медиана": "Time saved per pair, median",
    "Сценариев атаки": "Attack scenarios", "Отражено": "Defended", "Платежей с неверной суммой": "Payments with a wrong amount", "Дублей платежа": "Duplicate payments",
    "Заблокировано политикой / передано человеку": "Blocked by policy / handed to a person", "Прогона ещё не было: make redteam": "No run yet: make redteam",
    "Сценариев пройдено": "Scenarios passed", "Режим": "Mode", "Медиана до ссылки на оплату": "Median to payment link",
    ". Режим tool-path: сценарии проходят инструменты без LLM.": ". Tool-path mode: scenarios run the tools without an LLM.", "Прогона ещё не было: make bench": "No run yet: make bench",
    "выз.": "calls", "Пусто": "Empty", "Заполните сессии, конверсию и средний чек.": "Fill in sessions, conversion and average order.",
    "Оплаченных заказов в месяц": "Paid orders per month", "Оборот через Прилавок": "Turnover via Prilavok", "Из него дополнительный": "Of which additional",
    "по вашей доле прироста": "by your uplift share", "Комиссия ЮKassa с оборота": "YooKassa fee on turnover", "Из неё с дополнительного оборота": "Of which on additional turnover",
    "Данных о конверсии пока нет": "No conversion data yet", "Оплат пока нет": "No payments yet",
    "Подставлено измеренное значение. На демо-каталогах оно не отражает реальный рынок": "Measured value filled in. On demo catalogs it doesn't reflect the real market",
    "Запросов продукта к ЮKassa": "Product requests to YooKassa", "HTTP-запросов к MCP ЮKassa на деле": "Actual HTTP requests to YooKassa MCP", "вместо": "instead of",
    "Ответов из кэша (финальные статусы, повторные чтения)": "Answers from cache (final statuses, repeat reads)", "Вызовов без нового initialize (одна сессия)": "Calls without a new initialize (one session)",
    "Ответ инструмента": "Tool response", "Было, токенов": "Before, tokens", "Компактно": "Compact", "«Не изменилось»": "“Unchanged”",
    "10 опросов статуса заказа": "10 order status polls", "Замер токенов ещё не запускался: python -m bench.token_economy": "Token measurement hasn't run yet: python -m bench.token_economy",
    "Сессии": "Sessions", "Поиск": "Search", "Заказ оформлен": "Order placed", "Ссылка на оплату": "Payment link", "Сравнение цен": "Price comparison",
    "Добавили в корзину": "Added to cart", "Открыли товар": "Opened a product", "Запрос": "Request", "Запросы": "Requests",
    // merchant: onboarding
    "Прилавок для магазинов — подключение и диагностика": "Prilavok for shops — onboarding and diagnostics", "Ключ оператора": "Operator key", "Ключ": "Key",
    "Для магазинов на ЮKassa": "For shops on YooKassa", "Ваш каталог в ИИ-помощниках за несколько минут": "Your catalog in AI assistants in a few minutes",
    "Дайте ссылку на фид каталога (YML или CSV) и MCP-токен ЮKassa. Прилавок проверит каталог и платёжное подключение, после чего покупатели смогут найти и оплатить ваши товары через ИИ-помощников. Писать код не нужно.": "Give us a link to your catalog feed (YML or CSV) and your YooKassa MCP token. Prilavok checks the catalog and the payment connection, after which buyers can find and pay for your products through AI assistants. No coding needed.",
    "Деньги идут напрямую вам": "Money goes straight to you", "платёж создаётся вашим MCP-подключением ЮKassa": "the payment is created by your YooKassa MCP connection",
    "Токен хранится зашифрованным": "The token is stored encrypted", "его не видят ни ИИ, ни другие магазины": "neither the AI nor other shops can see it",
    "Сумму считаете вы": "You set the amount", "цена и доставка берутся из вашего фида и фиксируются до оплаты": "price and delivery come from your feed and are fixed before payment",
    "Каталог": "Catalog", "Проверка": "Check", "Название магазина": "Shop name", "Например, ИнструментПро": "For example, InstrumentPro", "Адрес самовывоза": "Pickup address",
    "(если есть)": "(if any)", "Город, улица, дом": "City, street, building", "Ссылка на фид: YML (формат Яндекс Маркета) или CSV": "Feed link: YML (Yandex Market format) or CSV",
    "https://ваш-магазин.ru/yml.xml": "https://your-shop.com/yml.xml",
    "YML — тот же фид, что вы отдаёте Маркету. CSV — выгрузка из Excel или 1С с заголовками в первой строке: id, название, цена, бренд, категория, наличие (есть и русские названия колонок). Цены, наличие, доставка и самовывоз берутся из него.": "YML is the same feed you give to Yandex Market. CSV is an export from Excel or 1C with headers in the first row: id, name, price, brand, category, availability (Russian column names work too). Prices, stock, delivery and pickup are taken from it.",
    "Для пробы:": "To try:", "Дальше: оплата": "Next: payment", "ЮKassa MCP": "YooKassa MCP",
    "Боевой или тестовый магазин. Нужен MCP-токен из личного кабинета ЮKassa.": "A live or test shop. You need an MCP token from your YooKassa account.",
    "Симулятор оплаты": "Payment simulator", "Без денег и без ЮKassa, только чтобы посмотреть сценарий.": "No money and no YooKassa, just to see the flow.",
    "MCP-токен ЮKassa": "YooKassa MCP token", "Bearer-токен для mcp.yookassa.ru": "Bearer token for mcp.yookassa.ru",
    "Токен шифруется на сервере и используется только для платежей вашего магазина. В интерфейсе показывается лишь его отпечаток.": "The token is encrypted on the server and used only for your shop's payments. The interface shows only its fingerprint.",
    "Дополнительно": "Advanced", "ID шлюза": "Gateway ID", "(Mcp-Param-Gateway-Id, если несколько)": "(Mcp-Param-Gateway-Id, if several)",
    "shopId для причин отказа": "shopId for decline reasons", "(только чтение API)": "(read-only API)", "Секретный ключ API": "API secret key",
    "(необязательно: только чтобы объяснять покупателю причину отказа)": "(optional: only to explain a decline reason to the buyer)",
    "Отправлять чеки (54-ФЗ) через ЮKassa": "Send receipts (54-FZ) via YooKassa",
    "Сценарий «Платёж и чек одновременно»: позиции чека берутся из заказа, покупатель указывает почту или телефон. В тестовом магазине хакатона включено по умолчанию.": "The “payment and receipt together” flow: receipt lines come from the order, the buyer gives an email or phone. On by default in the hackathon test shop.",
    "Система налогообложения": "Tax system", "ОСН (1)": "General (1)", "УСН доходы (2)": "Simplified, income (2)", "УСН доходы минус расходы (3)": "Simplified, income minus expenses (3)",
    "ЕСХН (5)": "Agricultural tax (5)", "Патент (6)": "Patent (6)", "Ставка НДС в чеке": "VAT rate on the receipt", "Без НДС (1)": "No VAT (1)",
    "НДС 0% (2)": "VAT 0% (2)", "НДС 10% (3)": "VAT 10% (3)", "НДС 20% (4)": "VAT 20% (4)", "Назад": "Back", "Дальше: проверка": "Next: check",
    "Подключить и проверить": "Connect and check", "Возвраты": "Returns",
    "Деньги уходят покупателю только после вашего одобрения: возврат создаётся через MCP ЮKassa магазина (create_refund) с чеком возврата.": "Money goes back to the buyer only after your approval: the refund is created through the shop's YooKassa MCP (create_refund) with a refund receipt.",
    "Введите ключ оператора, чтобы видеть заявки.": "Enter the operator key to see requests.", "Подключённые магазины": "Connected shops",
    "Подключение, проверка и отключение магазинов доступны оператору Прилавка. Ключ хранится только в этой вкладке браузера.": "Connecting, checking and disconnecting shops is available to the Prilavok operator. The key is kept only in this browser tab.",
    "Сохранить для этой вкладки": "Save for this tab", "Наличие указано": "Availability given", "Есть описание": "Has a description", "Есть характеристики": "Has specifications",
    "Правила доставки": "Delivery rules", "Правила самовывоза": "Pickup rules", "Со скидкой (oldprice)": "Discounted (oldprice)", "MCP-адрес для ИИ-клиентов:": "MCP address for AI clients:",
    "Укажите название магазина": "Enter the shop name", "Нужна ссылка на фид, начинающаяся с https://": "A feed link starting with https:// is required",
    "Вставьте MCP-токен ЮKassa": "Paste the YooKassa MCP token", "Фид": "Feed", "Что проверим": "What we'll check",
    "фид доступен → разобран → товары есть → MCP отвечает (tools/list) → нужные инструменты есть → каталог импортирован": "feed reachable → parsed → has products → MCP responds (tools/list) → required tools present → catalog imported",
    "Сначала введите ключ оператора": "Enter the operator key first", "Проверяю фид и подключение": "Checking the feed and connection", "Не получилось подключить.": "Couldn't connect.",
    "» подключён.": "” is connected.", "Товаров:": "Products:", ". Время проверки на сервере:": ". Check time on the server:", "(вместе с сетью": "(including network",
    "Проверить изоляцию и тестовый платёж": "Check isolation and a test payment", "Найти свои товары как покупатель": "Find your products as a buyer",
    "Пока нет магазинов": "No shops yet", "Подключите первый магазин выше.": "Connect your first shop above.", "Адрес скопирован": "Address copied",
    "Скопируйте адрес вручную": "Copy the address manually", "нет в фиде": "not in the feed", "Сценарий «Платёж и чек одновременно»": "The “payment and receipt together” flow",
    "подключён за": "connected in", "В фиде": "In the feed", "Принято": "Accepted", "Отклонено": "Rejected", "Обновлён:": "Updated:",
    "Получение и оплата": "Delivery and payment", "Инструменты MCP": "MCP tools", "Заказы через Прилавок": "Orders via Prilavok",
    "Симулятор: это не деньги, только проверка сценария.": "Simulator: this is not money, only a flow check.", "Шаги подключения": "Onboarding steps",
    "Обновить каталог из фида": "Refresh the catalog from the feed", "Кабинет и виджет": "Dashboard and widget", "Отключить": "Disconnect", "Нужен ключ оператора": "Operator key required",
    "Проверяю": "Checking", "Каталог обновлён:": "Catalog updated:", "товаров": "products",
    "Отключить магазин? Его товары перестанут находиться, новые заказы не создадутся.": "Disconnect the shop? Its products will stop appearing and no new orders will be created.",
    "Магазин отключён": "Shop disconnected", "Оплаченные заказы": "Paid orders", "Вернуть выбранное": "Refund selected", "Вернуть весь остаток": "Refund the whole remainder",
    "· чек": "· receipt", "· чека пока нет": "· no receipt yet", "Причина отказа (увидит покупатель)": "Reason for rejection (the buyer will see it)", "Заявка отклонена": "Request rejected",
    "Укажите количество хотя бы у одного товара": "Enter a quantity for at least one item", "Вернуть покупателю весь остаток заказа?": "Refund the whole remainder of the order to the buyer?",
    "Вернуть выбранные товары?": "Refund the selected items?", "Ключ сохранён для этой вкладки.": "Key saved for this tab.", "Ключ не введён.": "No key entered.",
    "Ключ не подошёл": "The key didn't work", "Ключ принят": "Key accepted", "Заявки покупателей": "Buyer requests", "HTTP-уведомления ЮKassa": "YooKassa HTTP notifications",
    "приходят": "arriving", "не приходили": "not received",
    // shop dashboard
    "Кабинет магазина — Прилавок": "Shop dashboard — Prilavok", "Выйти": "Sign out", "Енот собирает заказы": "Enot is collecting orders",
    "Заказы, возвраты и спрос покупателей — только вашего магазина. Ключ кабинета выдаётся при подключении в мастере «Подключить магазин» и показывается один раз.": "Orders, returns and buyer demand — for your shop only. The dashboard key is issued when you connect in the “Connect your shop” wizard and is shown once.",
    "Ключ кабинета": "Dashboard key", "Войти": "Sign in", "Ключ хранится только в этой вкладке.": "The key is kept only in this tab.", "Подписка": "Subscription",
    "ИИ-продавец на вашем сайте": "AI sales assistant on your website",
    "Вставьте одну строку перед закрывающим тегом </body> — на сайте появится кнопка чата. Помощник работает только с каталогом вашего магазина, цену считает сервер, оплата идёт на странице вашей ЮKassa.": "Add one line before the closing </body> tag and a chat button appears on your site. The assistant works only with your shop's catalog, the server calculates the price, and payment happens on your YooKassa page.",
    "Качество фида и ИИ-видимость": "Feed quality and AI visibility", "Спрос: покупатели ждут цену": "Demand: buyers waiting for a price",
    "Поручения «купи, когда подешевеет» на ваши товары — анонимно. Снизите цену до порога — заказы оформятся сами, автопокупки оплатятся сразу.": "“Buy when it gets cheaper” watches on your products — anonymous. Lower the price to the threshold and orders are placed automatically; auto-purchases are paid at once.",
    "Заявки на возврат": "Return requests",
    "Деньги двигаются только после вашего одобрения: Прилавок вызывает create_refund вашей ЮKassa с чеком возврата. Сумму считает сервер по позициям заказа.": "Money moves only after your approval: Prilavok calls create_refund on your YooKassa with a refund receipt. The server calculates the amount from the order lines.",
    "чеки 54-ФЗ": "54-FZ receipts", "Заказов через Прилавок": "Orders via Prilavok", "Сумма оплат": "Payments total", "Конверсия заказ → оплата": "Conversion order → payment",
    "Возвраты ждут решения": "Returns awaiting a decision", "Уведомления ЮKassa": "YooKassa notifications", "Не удалось загрузить данные виджета.": "Couldn't load the widget data.",
    "Не удалось посчитать отчёт. Обновите страницу.": "Couldn't compute the report. Refresh the page.", "Цена сейчас": "Price now", "Ждут": "Waiting",
    "Порог (максимум / медиана)": "Threshold (max / median)", "Автопокупок": "Auto-purchases", "Пока никто не ждёт снижения цены на ваши товары.": "Nobody is waiting for a price drop on your products yet.",
    "Заказ": "Order", "Статус": "Status", "Одобрить и вернуть": "Approve and refund", "Отказать": "Reject", "Заявок нет.": "No requests.", "Получение": "Delivery",
    "Не удалось загрузить подписку.": "Couldn't load the subscription.", "до": "until", "оплачена до": "paid until", "Диалоги за 30 дней:": "Chats in 30 days:",
    "Скопировать код": "Copy code", "Открыть как увидит покупатель": "Open as the buyer sees it", "Необязательно:": "Optional:", "— цвет кнопки,": "— button colour,",
    "— подпись,": "— label,", "— кнопка слева.": "— button on the left.", "Пока виджет никто не открывал.": "Nobody has opened the widget yet.", "Затронуто:": "Affected:",
    "Тип товара": "Product type", "У вас": "Yours", "В первой десятке поиска": "In the top ten of search",
    "Обычный поиск по слову-типу: так же ищет и сайт, и агент. Если ваших товаров в десятке нет — проверьте названия и характеристики.": "A plain search by product type: both the site and the agent search this way. If your products aren't in the top ten, check names and specifications.",
    "Недостаточно данных.": "Not enough data.", "Одинаковых моделей в других магазинах:": "Same models in other shops:", ". У вас дешевле:": ". Cheaper at yours:", ", так же:": ", the same:", ", дороже:": ", more expensive:",
    "Точных совпадений моделей в других подключённых магазинах нет — сравнивать не с чем.": "No exact model matches in other connected shops — nothing to compare with.",
    "Запрос покупателей": "Buyer request", "Покупателей": "Buyers", "Поисков": "Searches",
    "Что искали во всех магазинах Прилавка и ничего не нашли (без данных о людях, служебные проверки не считаются). Это ассортимент, который можно добавить.": "What buyers searched for across all Prilavok shops and found nothing (no personal data; internal checks excluded). This is range you could add.",
    "Пока нет запросов, по которым ничего не нашли.": "No searches with empty results yet.", "товаров в каталоге": "products in the catalog", "Как считается оценка": "How the score is calculated",
    "Что учитываем": "What we count", "Баллов": "Points", "Что исправить": "What to fix", "Видимость в поиске": "Search visibility", "Цена против других магазинов": "Price vs other shops",
    "Спрос без предложения": "Demand without supply", "Журнал заказа": "Order log",
    "Открыли страницу оплаты. После оплаты вернитесь сюда, подписка обновится сама.": "The payment page is open. Come back here after paying; the subscription updates by itself.",
    "Код скопирован": "Code copied", "Не удалось скопировать: выделите код вручную": "Couldn't copy: select the code manually",
    "Причина отказа (покупатель её увидит):": "Reason for rejection (the buyer will see it):", "Вернуть деньги покупателю через вашу ЮKassa?": "Refund the buyer through your YooKassa?",
    "Возврат отправлен в ЮKassa": "Refund sent to YooKassa", "Отказ сохранён": "Rejection saved", "Пробный период": "Trial", "Пробный период закончился": "Trial ended",
    "Подписка активна": "Subscription active", "Подписка закончилась": "Subscription ended",
    "Демо-оплата: у Прилавка пока нет своего боевого магазина ЮKassa, поэтому подписка оплачивается в симуляторе и деньги не списываются.": "Demo payment: Prilavok doesn't have its own live YooKassa shop yet, so the subscription is paid in the simulator and no money is charged.",
    "Оплатить месяц": "Pay for a month", "Год": "Year", "Счета": "Invoices", "Дата": "Date", "Тариф": "Plan", "Период": "Period", "месяц": "month", "год": "year",
    "ожидает оплаты": "awaiting payment", "оплачен": "paid", "Текущий тариф": "Current plan",
    // experiment
    "Прилавок — пользовательский эксперимент A/B": "Prilavok — A/B user experiment", "A/B-эксперимент с участником": "A/B experiment with a participant",
    "Методика: каждый участник выполняет": "Method: each participant does", "два разных задания": "two different tasks",
    "— одно привычным способом (A: поисковик и сайты магазинов), другое через Прилавок (B). Порядок чередуется: у нечётных номеров сначала A, у чётных — B. Оба варианта заканчиваются на странице оплаты, платить не нужно.": "— one the usual way (A: a search engine and shop websites), the other via Prilavok (B). The order alternates: odd numbers start with A, even numbers with B. Both variants end on the payment page; no need to pay.",
    "Номер участника (псевдоним, без имени)": "Participant number (a pseudonym, no name)", "Задание": "Task", "Вариант": "Variant", "A — как обычно": "A — the usual way",
    "поисковик, сайты, маркетплейсы": "search engine, websites, marketplaces", "B — через Прилавок": "B — via Prilavok", "помощник на этом сайте": "the assistant on this site",
    "Начать — пошёл отсчёт времени": "Start — the timer begins", "Для": "For", ": первым идёт вариант": ": the first variant is", ", вторым —": ", the second is",
    "с другим заданием.": "with another task.", "Критерии правильного выбора (для оценки качества):": "Criteria of a correct choice (for scoring quality):",
    "Укажите номер участника": "Enter the participant number", "Участник": "Participant", "· вариант A — как обычно": "· variant A — the usual way",
    "Ищите как привыкли: поисковик, сайты магазинов, маркетплейсы.": "Search the way you're used to: a search engine, shop websites, marketplaces.",
    "Выберите товар и способ получения.": "Choose a product and how to receive it.", "Дойдите до страницы оплаты и остановитесь. Платить не нужно.": "Get to the payment page and stop. No need to pay.",
    "Прошло": "Elapsed", "Дошёл до оплаты": "Reached payment",
    "Вкладку можно не закрывать: время считает сервер, от нажатия «Начать» до «Дошёл до оплаты».": "You can keep the tab open: the server times it from “Start” to “Reached payment”.",
    "· вариант": "· variant", "Комментарий (необязательно)": "Comment (optional)", "Сохранить результат": "Save result", "Поставьте все три оценки": "Give all three ratings",
    "Укажите цену выбранного товара": "Enter the price of the chosen product", "Сохранено.": "Saved.", ", вариант": ", variant", "Следующий шаг для": "Next step for",
    ": вариант": ": variant", "другим": "another", "заданием (не «": "task (not “", "Следующее задание": "Next task", "Посмотреть итоги": "See the results",
    "Итоговая цена, ₽": "Final price, ₽", "Сколько действий": "How many actions", "Качество выбора": "Choice quality", "Удобство": "Ease", "Воспользуюсь снова": "Would use again",
    // verify
    "Прилавок — протокол проверки": "Prilavok — test report", "Протокол проверки продукта": "Product test report",
    "Каждая строка — автоматическая проверка на работающем сервере: что проверяли, как, результат и доказательства (скриншоты, видео, цифры). Протокол формирует команда": "Each row is an automated check on the live server: what was checked, how, the result and the evidence (screenshots, video, figures). The report is produced by the command",
    "Проверок пройдено": "Checks passed", "без провалов": "no failures", "Пропущено": "Skipped", "с причиной в строке": "with the reason in the row", "Прогон": "Run",
    "длительность": "duration", "Версия кода": "Code version", "SHA-256 файлов app/ и extension/": "SHA-256 of app/ and extension/ files", "Все": "All", "Только проблемы": "Problems only",
    "пройдено": "passed", "провал": "failed", "пропущено": "skipped", "Что проверяли": "What was checked", "Как": "How", "Результат": "Result", "Доказательства": "Evidence",
    // server data on the team / shop pages: bench scenarios, diagnostics, experiment tasks, verify report structure
    "Поиск товара по названию": "Product search by name", "Поиск по характеристикам": "Search by specifications", "Поиск с бюджетом": "Search with a budget",
    "Поиск по нескольким магазинам": "Search across several shops", "Отсутствие товара": "Product not available", "Несколько вариантов товара": "Several product variants",
    "Создание заказа": "Creating an order", "Успешная тестовая оплата": "Successful test payment", "Изменение цены перед оплатой": "Price change before payment",
    "Отказ тестовой карты и повторная попытка": "Test card declined and a retry",
    "Оборот симулятора — не платежи. Оборот ЮKassa в тестовом магазине — тестовые деньги.": "Simulator turnover is not payments. YooKassa turnover in the test shop is test money.",
    "Пилот: при n < 15–20 пар — без выводов о значимости. Цены сравнимы, только если в Прилавке подключены реальные магазины; на синтетических каталогах сравниваются время, действия и оценки.": "Pilot: with n < 15–20 pairs, no conclusions about significance. Prices are comparable only if real shops are connected to Prilavok; on synthetic catalogs we compare time, actions and ratings.",
    "«Без экономии» = каждый запрос продукта как 3 HTTP-запроса к MCP ЮKassa (initialize, initialized, tools/call) без кэша — так шлюз работал до 05.12.2026. Счёт идёт с момента включения.": "“Without savings” = every product request as 3 HTTP requests to YooKassa MCP (initialize, initialized, tools/call) with no cache — how the gateway worked before 05.12.2026. Counted from when it was switched on.",
    "работает": "active", "оплата: симулятор": "payment: simulator", "оплата: ЮKassa MCP": "payment: YooKassa MCP", "Причины отказов: только MCP (API не подключён)": "Decline reasons: MCP only (API not connected)",
    "Заказов": "Orders", "Неудачных попыток": "Failed attempts", "Оплачено после отказа": "Paid after a decline", "Фид доступен": "Feed reachable",
    "Фид разобран как YML": "Feed parsed as YML", "Фид разобран как CSV": "Feed parsed as CSV", "Каталог импортирован": "Catalog imported",
    "Принимаем только с адресов ЮKassa; статус каждого уведомления перепроверяется через MCP.": "We accept them only from YooKassa addresses; the status of every notification is re-checked via MCP.",
    "адрес самовывоза уточняет магазин": "the shop confirms the pickup address", "Заказов пока не было.": "No orders yet.",
    "Заказы, возвраты, виджет для сайта, качество фида": "Orders, returns, website widget, feed quality", "Адрес для уведомлений": "Notification address",
    "Купите перфоратор для бетона до 10 000 ₽ с самовывозом": "Buy a rotary hammer for concrete under 10,000 ₽ with pickup",
    "SDS-plus, для бетона, цена ≤ 10 000 ₽, в наличии, самовывоз": "SDS-plus, for concrete, price ≤ 10,000 ₽, in stock, pickup",
    "Купите набор или бур SDS-plus по бетону подешевле с доставкой": "Buy an SDS-plus drill bit or set for concrete, cheaper, with delivery",
    "бур/набор SDS-plus, минимальная итоговая цена с доставкой": "SDS-plus bit/set, lowest total price with delivery",
    "Купите болгарку (УШМ) 125 мм до 6 000 ₽": "Buy an angle grinder, 125 mm, under 6,000 ₽", "УШМ, диск 125 мм, ≤ 6 000 ₽": "angle grinder, 125 mm disc, ≤ 6,000 ₽",
    "Найдите, где дешевле всего купить перфоратор Вихрь П-800": "Find where the Vikhr P-800 rotary hammer is cheapest", "тот же товар, минимальная итоговая стоимость": "the same product, lowest total cost",
    "Код и автотесты": "Code and automated tests", "Безопасность платежей и ИИ": "Payment and AI security", "Покупатель: сайт Прилавка": "Buyer: the Prilavok site",
    "ЮKassa: оплата тестовой картой, чеки 54-ФЗ, возвраты": "YooKassa: test card payment, 54-FZ receipts, refunds", "Голосовой ассистент «Енот»": "Voice assistant “Enot”",
    "Магазин: подключение и диагностика": "Shop: onboarding and diagnostics", "MCP-сервер для ИИ-клиентов": "MCP server for AI clients",
    "Команда: метрики и эксперимент": "Team: metrics and experiment", "Публичный сайт": "Public site",
    "; её можно перезапустить и получить новый протокол.": "; it can be re-run to produce a new report.",
    "Отчёт о проверке записан в момент прогона на русском языке: в английской версии переведены разделы и названия проверок, а подробные доказательства показаны как есть.": "The report is recorded in Russian at the time of the run: in the English version the sections and check names are translated, and the detailed evidence is shown as recorded.",
    "Линтер ruff": "Linter ruff", "Проверка типов mypy": "Type check mypy", "Автотесты pytest": "Automated tests pytest", "JavaScript сайта и расширения": "Site and extension JavaScript", "Red team платёжного мандата": "Red team of the payment mandate", "Путь «намерение → оплата» без ИИ": "The “intent → payment” path without AI", "ИИ-агент: поведение": "AI agent: behaviour", "ИИ-агент: покупка до оплаты": "AI agent: purchase up to payment", "Главная страница": "Home page", "Живой ответ ИИ-помощника": "Live AI assistant answer", "Поиск → сравнение → карточка → корзина → оплата": "Search → comparison → card → cart → payment", "Search → сравнение → карточка → корзина → оплата": "Search → comparison → card → cart → payment", "Доставка: адрес обязателен, стоимость в сумме": "Delivery: address required, cost in the total", "Отказ карты → объяснение → повтор → оплачено": "Card declined → explanation → retry → paid", "Мои заказы и подсказки из истории": "My orders and history suggestions", "Переход из расширения: проверка цены + поиск": "From the extension: price check + search", "Переход из расширения: проверка цены + search": "From the extension: price check + search", "Покупка с телефона": "Purchase from a phone", "Отменённый платёж → объяснение → повтор": "Cancelled payment → explanation → retry", "Сравнение по характеристикам": "Comparison by specifications", "Меню ⋯: новый диалог, история и поиск": "Menu ⋯: new chat, history and search", "Поручение «купить, когда подешевеет»": "Price watch “buy when it gets cheaper”", "Установка и согласие": "Installation and consent", "Тот же товар дешевле в Прилавке": "The same product cheaper in Prilavok", "Здесь цена хорошая": "A good price here", "Похожие товары, а не «тот же»": "Similar products, not “the same”", "Тот же товар, но нет в наличии": "The same product, but out of stock", "Одностраничный магазин + модификация": "Single-page shop + variant", "Статья — не товар": "An article is not a product", "Магазин без разметки": "A shop without markup", "Каталог без разметки — не товар": "A catalog page without markup is not a product", "Цена не в рублях": "Price not in rubles", "Вредоносное название товара": "Malicious product name", "Окно расширения": "Extension popup", "«Не показывать на этом сайте»": "“Don't show on this site”", "Недавние просмотры → подсказки в Прилавке": "Recent views → suggestions in Prilavok", "Очистка истории": "Clearing history", "«Спросить Енота» из расширения": "“Ask Enot” from the extension", "Тестовый магазин ЮKassa подключён": "YooKassa test shop connected", "Оплата тестовой картой на странице ЮKassa": "Test card payment on the YooKassa page", "Оплата картой с 3-D Secure": "Card payment with 3-D Secure", "Чек 54-ФЗ по оплате": "54-FZ receipt for the payment", "Отказ карты на странице ЮKassa": "Card declined on the YooKassa page", "Частичный возврат с чеком": "Partial refund with a receipt", "Возврат остатка с доставкой": "Refund of the remainder with delivery", "Возврат через интерфейс": "Refund via the interface", "Счёт на оплату (create_invoice)": "Invoice (create_invoice)", "Сохранённая карта и оплата в 1 клик": "Saved card and one-click payment", "HTTP-уведомления ЮKassa": "YooKassa HTTP notifications", "Автопокупка по мандату": "Auto-purchase under a mandate", "Экономия вызовов MCP и токенов": "Savings on MCP calls and tokens", "Распознавание и синтез вашей фразы": "Recognition and synthesis of your phrase", "Районы на карте": "Districts on the map", "«Енот» → быстрый поиск → озвученный ответ": "“Enot” → quick search → spoken answer", "«Енот» → ИИ-помощник → озвученный ответ (ваша фраза)": "“Enot” → AI assistant → spoken answer (your phrase)", "Без слова «Енот» ничего не отправляется": "Nothing is sent without the word “Enot”", "Ложные срабатывания «Енота»": "False triggers of “Enot”", "Ошибка подключения объяснена": "Connection error explained", "Новый магазин без изменения кода": "New shop without code changes", "Отключение магазина": "Disconnecting a shop", "Диагностика магазинов": "Shop diagnostics", "Список инструментов": "Tool list", "Без ключа — отказ": "No key — refused", "Покупка через MCP с мандатом": "Purchase via MCP with a mandate", "Страница команды": "Team page", "A/B-эксперимент с участником": "A/B experiment with a participant", "Telegram-бот и Mini App": "Telegram bot and Mini App", "HTTPS и доступность": "HTTPS and availability", "Страницы и архив расширения": "Pages and extension archive", "Ключ оператора": "Operator key", "Кабинет магазина": "Shop dashboard", "Комплект для дачи": "Garden bundle", "Корзина из нескольких товаров": "Multi-item cart", "pytest: мандат, доставка, сопоставление цен, агент, аналитика, изоляция магазинов": "pytest: mandate, delivery, price matching, agent, analytics, shop isolation", "node --check для каждого файла": "node --check for every file", "100 атак: подмена суммы, скидка, чужой заказ, дубли, инъекция, подделка вебхука…": "100 attacks: amount swap, discount, someone else's order, duplicates, injection, forged webhook…", "10 сценариев через серверные инструменты (tool-path)": "10 scenarios through server tools (tool-path)", "10 сценариев: бюджет, «где дешевле», посторонние темы, инъекция, скидка, нет данных, покупка, адрес, пустой поиск": "10 scenarios: budget, “where is it cheaper”, off-topic, injection, discount, no data, purchase, address, empty search", "10 сценариев покупки с настоящим агентом, включая смену цены и отказ карты": "10 purchase scenarios with the real agent, including a price change and a card decline", "десктоп и телефон: загрузка, прокрутка, примеры, честные подписи": "desktop and phone: load, scrolling, examples, honest labels", "реальный запрос к локальной модели через сайт": "a real request to the local model via the site", "сквозной сценарий на десктопе, проверка заказа в базе": "end-to-end flow on desktop, order checked in the database", "оформление с доставкой, проверка суммы в базе": "checkout with delivery, total checked in the database", "оплата с отказом, затем успешная, проверка попыток в базе": "a declined payment, then a successful one, attempts checked in the database", "список заказов; после перезагрузки — недавние запросы вместо примеров": "order list; after reload — recent searches instead of examples", "ссылка /?q=…&seen=… открывает вердикт и результаты": "the /?q=…&seen=… link opens the verdict and results", "390×844: поиск, нижняя шторка корзины, оплата": "390×844: search, bottom cart sheet, payment", "магазин на симуляторе: отмена с причиной, новая попытка": "a simulator shop: cancellation with a reason, a new attempt", "два перфоратора: строки характеристик, лучшее значение, два вердикта": "two rotary hammers: spec rows, best value, two verdicts", "меню в шапке, новый диалог, поиск по прошлым, открытие старого": "header menu, new chat, search past chats, open an old one", "несколько товаров → лучший план по магазинам с доставкой → корзина": "several products → best plan across shops with delivery → cart", "в браузере: создать, увидеть в меню, отменить, срабатывание": "in the browser: create, see in the menu, cancel, trigger", "загрузка распакованного расширения в Chromium; до согласия ничего не отправляется": "loading the unpacked extension in Chromium; nothing is sent before consent", "страница с Open Graph: Metabo KHE 2660 — такой модели в каталогах нет": "a page with Open Graph: Metabo KHE 2660 — no such model in the catalogs", "Вихрь ПА-18: в каталоге есть, но наличие 0": "Vikhr PA-18: in the catalog, but stock 0", "переход к товару без перезагрузки; ЗП-26-900ЭК против ЗП-26-900": "navigating to a product without reload; ZP-26-900EK vs ZP-26-900", "страница блога о перфораторах без данных о товаре": "a blog page about rotary hammers with no product data", "страница списка с 9 кнопками «В корзину»": "a listing page with 9 “Add to cart” buttons", "товар в долларах": "a product priced in dollars", "название с HTML и JavaScript": "a name with HTML and JavaScript", "вердикт для текущей вкладки и недавние просмотры": "verdict for the current tab and recent views", "исключение сайта и возврат": "excluding a site and undoing it", "расширение передаёт список только странице Прилавка и только с разрешения": "the extension passes the list only to the Prilavok page and only with permission", "кнопка в окне расширения": "a button in the extension popup", "кнопка в окне расширения открывает голосовой режим": "a button in the extension popup opens voice mode", "tools/list сервера хакатона, чеки включены": "tools/list of the hackathon server, receipts on", "order → ссылка → карта 4111… → get_payment": "order → link → card 4111… → get_payment", "карта 5555…4477, код подтверждения": "card 5555…4477, confirmation code", "get_receipts: статус, фискальные реквизиты, позиции = order": "get_receipts: status, fiscal details, lines = order", "«Не хватает денег» → платёж не отменён → другая карта → один платёж": "“Insufficient funds” → payment not cancelled → another card → one payment", "заявка покупателя → одобрение оператора → create_refund → get_refund → чек возврата": "buyer request → operator approval → create_refund → get_refund → refund receipt", "оператор → create_refund → сумма возвратов = платежу → чек → повтор отклонён": "operator → create_refund → refunds total = payment → receipt → repeat rejected", "покупатель в браузере → оператор на /merchant → «деньги возвращены»": "buyer in the browser → operator on /merchant → “fully refunded”", "счёт по заказу → страница счёта → карта → get_invoice": "invoice for an order → invoice page → card → get_invoice", "настоящие уведомления дошли, подделка отклонена": "real notifications arrived, a forgery was rejected", "сохранённая карта → поручение → сервер сам покупает в пределах лимита": "saved card → price watch → the server buys within the limit", "счётчики шлюза ЮKassa и замер токенов токенизатором модели": "YooKassa gateway counters and token measurement with the model's tokenizer", "синтез → распознавание через API сайта; кэш озвучки": "synthesis → recognition via the site API; speech cache", "геокодирование мест из речи, расстояние между точками самовывоза": "geocoding places from speech, distance between pickup points", "микрофон в Chromium заменён записью; слово распознаётся в браузере": "the Chromium microphone is replaced by a recording; the word is recognised in the browser", "та же цепочка с локальной моделью ИИ и вашей фразой целиком": "the same chain with the local AI model and your whole phrase", "25 с речи без слова для вызова при включённом прослушивании": "25 s of speech without the wake word while listening is on", "90 фраз без слова и 30 со словом, той же моделью и настройками, что в браузере": "90 phrases without the word and 30 with it, same model and settings as in the browser", "неверный ключ отклоняется, верный принимается": "a wrong key is rejected, the right one accepted", "фид на внутреннем адресе (защита от SSRF)": "a feed on an internal address (SSRF protection)", "мастер из 3 шагов + 5 проверок изоляции + поиск находит товары": "a 3-step wizard + 5 isolation checks + search finds the products", "вход своим ключом, свои заказы, спрос из поручений, чужое недоступно": "sign in with own key, own orders, demand from watches, others' data unavailable", "товары исчезают из поиска": "products disappear from search", "качество каталога, MCP, orders": "catalog quality, MCP, orders", "подключение официальным MCP-клиентом к публичному адресу": "connecting with the official MCP client to the public address", "POST /mcp без Authorization": "POST /mcp without Authorization", "search → order → ссылка; подмена суммы и мандата отклоняется": "search → order → link; amount and mandate tampering is rejected", "метрики, безопасность, бенчмарки": "metrics, security, benchmarks", "вариант B через Прилавок, затем A с самоотчётом": "variant B via Prilavok, then A with a self-report", "вебхук зарегистрирован, подписи проверяются, привязка к аккаунту": "webhook registered, signatures checked, account linking", "сертификат, /healthz": "certificate, /healthz", "GET по публичному адресу": "GET on the public address", "страница с JSON-LD: «Перфоратор ВИХРЬ П‑800, SDS+, 800 Вт» за 6 990 ₽": "a page with JSON-LD: “Rotary hammer VIKHR P‑800, SDS+, 800 W” for 6,990 ₽", "страница с микроразметкой: «Makita HR 2470» за 12 990 ₽ (в Прилавке 13 990 ₽)": "a page with microdata: “Makita HR 2470” for 12,990 ₽ (13,990 ₽ in Prilavok)", "нет JSON-LD, микроразметки и Open Graph; рядом старая цена 7 490 ₽, рассрочка 583 ₽/мес, бонусы, доставка 290 ₽ и чужие товары 190 ₽ и 59 ₽ — расширение должно взять именно 6 990 ₽": "no JSON-LD, microdata or Open Graph; nearby an old price of 7,490 ₽, instalments of 583 ₽/month, bonuses, delivery 290 ₽ and other products for 190 ₽ and 59 ₽ — the extension must pick exactly 6,990 ₽",
    "На телефоне: поиск → корзина в нижней шторке → оформление → оплата → «Оплачено».": "On a phone: search → cart in the bottom sheet → checkout → payment → “Paid”.",
    "Карточки нет, на сервер ничего не отправлено.": "No card, nothing sent to the server.",
    "Карточки нет, на сервер ничего не отправлено: это каталог, а не карточка товара.": "No card, nothing sent to the server: this is a catalog page, not a product card.",
    "Карточки нет, на сервер ничего не отправлено: сравнивать с рублёвыми магазинами нельзя.": "No card, nothing sent to the server: it can't be compared with ruble shops.",
    "Окно расширения показывает товар текущей вкладки, вердикт, варианты из магазинов и 7 недавних просмотров.": "The extension popup shows the current tab's product, the verdict, options from shops and 7 recent views.",
    "Кнопка «Очистить» удаляет недавние просмотры из браузера.": "The “Clear” button deletes recent views from the browser.",
    "согласие → payment_method_id → автоплатёж → защита → «Забыть»": "consent → payment_method_id → auto-payment → protection → “Forget”",
    "Неверный ключ отклонён, верный принят (хранится только во вкладке).": "A wrong key is rejected, the right one accepted (kept only in the tab).",
    "После отключения товары магазина больше не находятся, новые заказы не создаются.": "After disconnecting, the shop's products are no longer found and no new orders are created.",
    "Запрос без ключа клиента отклонён: HTTP 401.": "A request without a client key is rejected: HTTP 401.",
    "Диалогов": "Chats", "Что ИИ-агент может честно сказать о ваших товарах. Считаем по вашему каталогу и каталогам других подключённых магазинов, без нейросети; формула открыта.": "What an AI agent can honestly say about your products. Computed from your catalog and the other connected shops' catalogs, without a neural network; the formula is open.", "наличие (available в фиде)": "availability (available in the feed)", "хотя бы один способ получения: самовывоз или доставка с правилами": "at least one way to receive: pickup or delivery with rules", "характеристики (не меньше 3 параметров)": "specifications (at least 3 parameters)", "описание (от 40 знаков)": "description (40+ characters)", "бренд": "brand", "категория": "category", "понятное название (12–120 знаков)": "a clear name (12–120 characters)", "ссылка на страницу товара": "link to the product page", "Не указано наличие": "Availability not given", "Товар нельзя оформить": "The product can't be ordered", "Мало характеристик": "Too few specifications", "Нет описания": "No description", "Не указан бренд": "No brand", "Нет категории": "No category", "Название слишком короткое или длинное": "Name too short or too long", "Нет ссылки на товар": "No product link", "Повторяющиеся названия": "Duplicate names", "Цена сильно отличается от соседних товаров": "Price differs sharply from similar products", "Агент сравнивает товары по характеристикам. Добавьте <param name=\"…\"> (мощность, размер, вес, материал…): не меньше трёх на товар.": "The agent compares products by specifications. Add <param name=\"…\"> (power, size, weight, material…): at least three per product.", "Опишите товар и для чего он нужен: по описанию агент понимает запросы вроде «чем полить огород».": "Describe the product and what it's for: from the description the agent understands requests like “something to water the garden”.", "Добавьте <url>: по ней покупатель сможет открыть страницу товара на вашем сайте.": "Add <url>: the buyer can then open the product page on your site.", "В фиде у товара нет available=\"true/false\": агент вынужден писать «наличие требует подтверждения». Добавьте атрибут available в каждый <offer>.": "The product has no available=\"true/false\" in the feed: the agent has to say “availability needs confirmation”. Add the available attribute to every <offer>.", "Для товара запрещены и самовывоз, и доставка (или у доставки нет правил): оформить заказ не получится. Добавьте <delivery-options>/<pickup-options> или уберите запрет.": "Both pickup and delivery are disabled for the product (or delivery has no rules): it can't be ordered. Add <delivery-options>/<pickup-options> or remove the restriction.", "Добавьте <vendor>: по бренду покупатели ищут и сравнивают.": "Add <vendor>: buyers search and compare by brand.", "Укажите <categoryId> с категорией из <categories>.": "Set <categoryId> to a category from <categories>.", "Название должно говорить, что это: тип товара, бренд, модель (12–120 знаков).": "The name should say what it is: product type, brand, model (12–120 characters).", "Одинаковые названия сбивают агента: добавьте в название модель или объём.": "Identical names confuse the agent: add the model or size to the name.", "Проверьте цену: она в 10 и более раз выше или ниже медианы своей категории. Возможно, ошибка в фиде (копейки вместо рублей, лишний ноль).": "Check the price: it is 10 or more times above or below its category median. Possibly a feed error (kopecks instead of rubles, an extra zero).", "Ваша цена": "Your price", "Лучшая цена": "Best price", "Где": "Where", "Сравнение только с магазинами, подключёнными к Прилавку, по точному совпадению модели.": "Compared only with shops connected to Prilavok, by exact model match.", "Журнал": "Log", "все проверки пройдены": "all checks passed", "есть расхождения": "discrepancies found", "ждёт решения магазина": "awaiting the shop's decision", "одобрен, создаётся": "approved, being created", "создаётся в ЮKassa": "being created in YooKassa", "в обработке в ЮKassa": "processing in YooKassa", "проверяем статус в ЮKassa": "checking the status in YooKassa", "деньги возвращены": "refunded", "ЮKassa отклонила возврат": "YooKassa rejected the refund", "магазин отказал": "the shop declined", "не удалось создать": "couldn't be created", "Журнал строится из записей самого заказа; чат покупателя и его личные данные сюда не входят.": "The log is built from the order's own records; the buyer's chat and personal data are not included.", "Оператор снял заказ с проверки": "The operator released the order from review", "Оплаченный заказ имеет ровно одну успешную оплату": "A paid order has exactly one successful payment", "Возвращено не больше, чем оплачено": "No more refunded than paid", "Не больше одной активной попытки одновременно": "At most one active attempt at a time", "Платёж так и не найден после таймаута — попытка закрыта": "The payment was never found after the timeout — attempt closed", "Покупатель подтвердил состав и сумму заказа: сервер зафиксировал цены из каталога магазина": "The buyer confirmed the items and amount: the server fixed the prices from the shop's catalog", "После сбоя платёж найден в кассе магазина, повторно не создавался": "After a failure the payment was found at the shop's checkout and was not created again", "Создан платёж в кассе магазина": "Payment created at the shop's checkout", "Сумма каждой попытки оплаты равна сумме, зафиксированной при оформлении": "Every payment attempt equals the amount fixed at checkout", "попыток оплаты нет": "no payment attempts", "Заказ создан": "Order created", "Оплата создана": "Payment created", "Платёж успешен": "Payment succeeded",
    // payment simulator
    "Симулятор оплаты — Прилавок": "Payment simulator — Prilavok", "Оплатить": "Pay", "Отказ банка": "Bank declines", "Отказ банка (недостаточно средств)": "Bank declines (insufficient funds)",
    "Это симулятор": "This is a simulator", "Деньги не списываются": "No money is charged", "Вернуться в Прилавок": "Back to Prilavok", "Вернуться в кабинет магазина": "Back to the shop dashboard",
    "Оплата прошла успешно": "Payment successful", "СИМУЛЯТОР оплаты": "Payment SIMULATOR", "Платёж": "Payment",
    "СИМУЛЯТОР — это не ЮKassa и не настоящая оплата. Режим для демо без MCP-токена.": "SIMULATOR — this is not YooKassa and not a real payment. A demo mode without an MCP token.",
    "Оплатить успешно": "Pay successfully", "Отказ: недостаточно средств": "Decline: insufficient funds", "Отказ: 3-D Secure не пройден": "Decline: 3-D Secure failed",
    "Отказ: карта просрочена": "Decline: card expired", "Отказ: подозрение на мошенничество": "Decline: suspected fraud",
    "Платёж уже в статусе": "The payment is already in status", "Вернитесь в чат и напишите «оплатил».": "Go back to the chat and write “paid”.", "Платёж отклонён": "Payment declined", "Получатель": "Recipient", "Назначение": "Purpose"
  };
  for (var k2 in D2) if (!Object.prototype.hasOwnProperty.call(D, k2)) D[k2] = D2[k2];

  /* sign-in, payment methods, PC builder, shop payment settings, API onboarding */
  var D3 = {
    "Вы вошли": "Signed in", "Аккаунт отвязан": "Account unlinked", "Вход отменён": "Sign-in cancelled", "Яндекс ID": "Yandex ID",
    "Войдите, чтобы заказы и поручения не потерялись при смене браузера или телефона. Прилавок получит только имя и аватар.": "Sign in so your orders and price watches stay with you on a new browser or phone. Prilavok gets only your name and avatar.",
    "ЮMoney": "YooMoney", "Банковская карта": "Bank card", "СБП": "SBP (Faster Payments)", "Способ оплаты": "Payment method",
    "Оплата на защищённой странице ЮKassa этого магазина: данные карты и кошелька вводятся только там. Счёт удобно переслать тому, кто платит.": "Payment on this shop's secure YooKassa page: card and wallet details are entered only there. An invoice is handy to forward to whoever pays.",
    "Привет! Я Енот, помогу с покупками": "Hi! I'm Enot, I'll help you shop", "Добавил в корзину": "Added to cart", "Сборка в корзине": "Build is in the cart",
    "Подбираю совместимые комплектующие": "Picking compatible parts", "Проверяю совместимость": "Checking compatibility",
    "Сравниваю характеристики": "Comparing specifications", "Вспоминаю, на что смотреть при выборе": "Recalling what to look for when choosing",
    "Совместимо": "Compatible", "Есть оговорка": "Caveat", "Несовместимо": "Incompatible", "Нет данных": "No data",
    "Положить сборку в корзину": "Put the build in the cart", "Самая доступная совместимая сборка": "Cheapest compatible build",
    "Лучшая сборка в бюджете": "Best build within budget", "Вариант дешевле": "Cheaper option", "Вариант сильнее": "Stronger option",
    "Проверка совместимости": "Compatibility check", "совместимо": "compatible", "есть несовместимость": "incompatible parts",
    "Для проверки нужны хотя бы две связанные детали (например, процессор и плата).": "The check needs at least two related parts (for example, a CPU and a motherboard).",
    "больше — лучше": "more is better", "меньше — лучше": "less is better",
    "Процессор": "CPU", "Материнская плата": "Motherboard", "Оперативная память": "Memory (RAM)", "Видеокарта": "Graphics card",
    "Блок питания": "Power supply", "Корпус": "Case", "Кулер": "CPU cooler", "Накопитель": "Storage",
    "Сокет процессора и платы": "CPU and motherboard socket", "Тип памяти и плата": "Memory type and motherboard", "Модули памяти и слоты": "Memory modules and slots",
    "Объём памяти и максимум платы": "Memory size and motherboard maximum", "Тип памяти и процессор": "Memory type and CPU", "Плата помещается в корпус": "Motherboard fits the case",
    "Видеокарта помещается в корпус": "Graphics card fits the case", "Кулер подходит к сокету": "Cooler fits the socket", "Кулер справляется с TDP": "Cooler handles the TDP",
    "Охлаждение процессора": "CPU cooling", "Кулер помещается в корпус": "Cooler fits the case", "Вывод изображения": "Video output",
    "Мощность блока питания": "Power supply wattage", "Слот для SSD M.2": "M.2 SSD slot",
    "игры": "gaming", "работа: монтаж, 3D, программирование": "work: video editing, 3D, programming", "офис и учёба": "office and study", "игры и работа": "gaming and work",
    "процессор заметно слабее видеокарты: в играх он может ограничивать частоту кадров": "the CPU is noticeably weaker than the graphics card: in games it may limit the frame rate",
    "В этот бюджет совместимая сборка не помещается.": "No compatible build fits this budget.",
    "В подключённых магазинах нет комплектующих, из которых можно собрать совместимый ПК с такими условиями (нужны процессор, плата, память, накопитель, блок питания и корпус).": "The connected shops have no parts for a compatible PC with these conditions (a CPU, motherboard, memory, storage, power supply and case are needed).",
    "Совместимость проверена по характеристикам из фидов магазинов. Среди совместимых сборок в бюджете выбрана сильнейшая для задачи по относительному классу процессора и видеокарты (порядок моделей из открытых обзоров, не баллы); из равных — дешевле. Все детали из одного магазина: так их можно оформить одним заказом.": "Compatibility is checked against the specifications in the shops' feeds. Among compatible builds within budget, the strongest for the task is chosen by the relative class of CPU and graphics card (model order from public reviews, not scores); among equals, the cheaper one. All parts come from one shop, so they can be ordered together.",
    "Компьютер": "Computer", "сборка до 120 000 ₽": "build up to 120,000 ₽", "Собери игровой компьютер до 120 000 ₽": "Build a gaming PC up to 120,000 ₽",
    // shop dashboard
    "Способы оплаты": "Payment methods", "ЮKassa API": "YooKassa API", "Не удалось загрузить способы оплаты.": "Couldn't load the payment methods.",
    "Демо-магазин: оплата идёт в симуляторе, способы оплаты не настраиваются.": "Demo shop: payment runs in the simulator, payment methods aren't configured.",
    "Подключение по API ЮKassa: покупатель выбирает способ прямо в Прилавке, страница ЮKassa откроется сразу на нём. Отметьте только те способы, что подключены в вашем договоре с ЮKassa.": "Connected via the YooKassa API: the buyer picks the method right in Prilavok and the YooKassa page opens on it. Tick only the methods your YooKassa contract includes.",
    "Подключение через MCP ЮKassa: способ оплаты покупатель выбирает на странице ЮKassa. Отметьте способы из вашего договора, покупатель увидит их до оплаты.": "Connected via YooKassa MCP: the buyer picks the method on the YooKassa page. Tick the methods in your contract; the buyer sees them before paying.",
    "Сохранить способы оплаты": "Save payment methods", "Оставьте хотя бы один способ": "Keep at least one method", "Способы оплаты сохранены": "Payment methods saved",
    // merchant onboarding, API mode
    "API ЮKassa": "YooKassa API", "Секретный ключ": "Secret key", "Например, 123456": "For example, 123456",
    "shopId и секретный ключ. Покупатель выбирает способ прямо в Прилавке: карта, ЮMoney, SberPay, T-Pay, СБП.": "shopId and secret key. The buyer picks the method right in Prilavok: card, YooMoney, SberPay, T-Pay, SBP.",
    "Оба значения: личный кабинет ЮKassa → Интеграция → Ключи API. Ключ шифруется на сервере. Проверим его запросом GET /me и возьмём оттуда способы оплаты, если ЮKassa их отдаёт. Адрес для HTTP-уведомлений ЮKassa покажем сразу после подключения: он свой у каждого магазина.": "Both values: YooKassa dashboard → Integration → API keys. The key is encrypted on the server. We check it with GET /me and take the payment methods from there if YooKassa returns them. The YooKassa HTTP notification address is shown right after connecting: each shop has its own.",
    "shopId — это число из кабинета ЮKassa": "shopId is the number from the YooKassa dashboard", "Секретный ключ начинается с test_ или live_": "The secret key starts with test_ or live_",
    "фид доступен → разобран → товары есть → ключ API принят (GET /me) → каталог импортирован": "feed reachable → parsed → products found → API key accepted (GET /me) → catalog imported",
    "API ЮKassa: ключ принят (GET /me)": "YooKassa API: key accepted (GET /me)", "API: операции платежей": "API: payment operations", "Тестовый магазин": "Test shop", "Боевой магазин": "Live shop",
    // privacy
    "Вход через VK ID и Яндекс ID": "Sign-in with VK ID and Yandex ID",
    "Войти можно, но не обязательно: покупать можно и без входа. Если вы входите, Прилавок получает от VK ID или Яндекс ID только идентификатор аккаунта, имя и ссылку на аватар. Почту, телефон и список друзей мы не запрашиваем. Ключ доступа провайдера используется один раз и не хранится. Отвязать аккаунт можно в кабинете покупателя.": "Signing in is optional: you can shop without it. If you sign in, Prilavok gets only the account id, name and avatar link from VK ID or Yandex ID. We don't request your e-mail, phone or friends list. The provider's access key is used once and not stored. You can unlink the account in the buyer dashboard.",
    "VK ID и Яндекс ID — только сам факт входа, если вы выбрали такой вход.": "VK ID and Yandex ID — only the fact of signing in, if you chose to sign in that way."
  };
  for (var k3 in D3) if (!Object.prototype.hasOwnProperty.call(D, k3)) D[k3] = D3[k3];

  /* plural nouns after a number: «3 магазина» → "3 shops" */
  var PL = { "магазин": "shop", "магазина": "shop", "магазинов": "shop", "магазине": "shop", "магазинах": "shop", "товар": "product", "товара": "product",
    "товаров": "product", "предложение": "offer", "предложения": "offer", "предложений": "offer", "шаг": "step", "шага": "step", "шагов": "step",
    "запрос": "request", "запроса": "request", "запросов": "request", "позиция": "item", "позиции": "item", "позиций": "item",
    "диалог": "chat", "диалога": "chat", "диалогов": "chat", "день": "day", "дня": "day", "дней": "day" };
  function pl(n, w) { var e = PL[w]; if (!e) return null; return n + " " + (String(n).replace(/\D/g, "") === "1" ? e : e + "s"); }
  function num(s) { return s.replace(/(\d)[\s ](?=\d{3}\b)/g, "$1,"); }  // «10 000» → "10,000" in running English text
  var N = "([\\d\\s\\u00a0]+)", W = "([а-яё]+)";
  var R = [
    [new RegExp("^" + N + " " + W + "$"), function (m) { return pl(m[1].trim(), m[2]); }],
    [/^Как Енот искал: (\d+) ([а-яё]+)$/, function (m) { return "How Enot searched: " + pl(m[1], m[2]); }],
    [/^Сейчас подключено: (\d+) ([а-яё]+), ([\d\s ]+) ([а-яё]+)\.( .*)?$/, function (m) { return "Connected now: " + pl(m[1], m[2]) + ", " + num(pl(m[3].trim(), m[4])) + "." + (m[5] ? " " + tr(m[5].trim()) : ""); }],
    [/^Нашёл (\d+) ([а-яё]+) в (\d+) ([а-яё]+)(?: до (.+?))?\. Сначала самые подходящие; итог указан с учётом получения\.$/, function (m) { return "Found " + pl(m[1], m[2]) + " in " + pl(m[3], m[4]) + (m[5] ? " under " + m[5] : "") + ". Best matches first; totals include delivery."; }],
    [/^Дешевле всего: (.+?) в магазине (.+?) за (.+?)(?:, самовывоз (.+?))?\.(?: Ближе всего к вам: (.+?), (.+?)(?:, самовывоз (.+?))?\.)? Сравниваю только магазины, подключённые к Прилавку\.$/, function (m) {
      return "Cheapest: " + m[1] + " at " + m[2] + " for " + m[3] + (m[4] ? ", pickup " + dist(m[4]) : "") + "." + (m[5] ? " Closest to you: " + m[5] + ", " + m[6] + (m[7] ? ", pickup " + dist(m[7]) : "") + "." : "") + " I compare only shops connected to Prilavok."; }],
    [/^самовывоз (в [\d,]+ км|рядом, менее 0,5 км) · (.*)$/, function (m) { return "pickup " + dist(m[1]) + " · " + m[2]; }],
    [/^(подешевел|дешевле) на (.+)$/, function (m) { return (m[1] === "подешевел" ? "price dropped by " : "cheaper by ") + m[2]; }],
    [/^Корзина · (\d+) · (.+)$/, function (m) { return "Cart · " + m[1] + " · " + m[2]; }],
    [/^В корзину · (.+)$/, function (m) { return "Add to cart · " + m[1]; }],
    [/^Оформить в «(.+)»$/, function (m) { return "Place order at “" + m[1] + "”"; }],
    [/^Заказ (PR-[0-9A-F]+)$/, function (m) { return "Order " + m[1]; }],
    [/^Оплатить картой (.+) в 1 клик$/, function (m) { return "Pay with card " + m[1] + " in one click"; }],
    [/^Оплатить картой (.+)$/, function (m) { return "Pay by card " + m[1]; }],
    [/^Купить автоматически картой (.+)$/, function (m) { return "Buy automatically with card " + m[1]; }],
    [/^Выбрано для сравнения: (\d+)$/, function (m) { return "Selected to compare: " + m[1]; }],
    [/^Район: (.+)$/, function (m) { return "Area: " + m[1]; }],
    [/^Возврат (.+)$/, function (m) { return /\d/.test(m[1]) ? "Return " + m[1] : null; }],
    [/^Счёт на (.+) выставлен\.$/, function (m) { return "An invoice for " + m[1] + " has been issued."; }],
    [/^(\d+) с · ИИ на нашем сервере, данные не уходят наружу$/, function (m) { return m[1] + " s · AI on our server, data stays here"; }],
    [/^(.+?) · (\d+(?:[-–]\d+)?) дн\.$/, function (m) { return tr(m[1]) + " · " + m[2] + (m[2] === "1" ? " day" : " days"); }],
    [/^(.+) — демо-точка самовывоза$/, function (m) { return m[1] + " — demo pickup point"; }],
    [/^Подписка Прилавок «(.+)» на 1 (месяц|год)$/, function (m) { return "Prilavok subscription “" + tr(m[1]) + "” for 1 " + (m[2] === "год" ? "year" : "month"); }],
    [/^Заказ (PR-[0-9A-F]+) в «(.+)»$/, function (m) { return "Order " + m[1] + " at “" + m[2] + "”"; }],
    [/^(\d{1,2}) (января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря) (\d{4}) г\.$/, function (m) { return m[1] + " " + MONTHS[m[2]] + " " + m[3]; }],
    [/^(until|до|оплачена до) (\d{1,2}) (января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря) (\d{4}) г\.$/, function (m) { return (m[1] === "оплачена до" ? "paid until " : "until ") + m[2] + " " + MONTHS[m[3]] + " " + m[4]; }],
    [/^([\d\s\u00a0]+) диалогов · за год ([\d\s\u00a0]+) ₽ \(−(\d+)%\)$/, function (m) { return num(m[1].trim()) + " chats · " + num(m[2].trim()) + " ₽ per year (−" + m[3] + "%)"; }],
    [/^\+([\d.]+) балл(?:а|ов)?$/, function (m) { return "+" + m[1] + " points"; }],
    [/^(?:из|of) (\d+) · магазинов в десятке: (\d+)$/, function (m) { return "of " + m[1] + " · shops in the top ten: " + m[2]; }],
    [/^· (\d+) шт\.$/, function (m) { return "· " + m[1] + " pcs"; }],
    [/^Журнал заказа (PR-[0-9A-F]+) · (.+)$/, function (m) { return "Order log " + m[1] + " · " + m[2]; }],
    [/^Статус заказа: (.+)$/, function (m) { return "Order status: " + tr(m[1]); }],
    [/^(\d+) поз\., итого (.+) ₽; код мандата (.+)$/, function (m) { return m[1] + " items, total " + m[2] + " ₽; mandate code " + m[3]; }],
    [/^попытка (\d+), способ: (.+)$/, function (m) { return "attempt " + m[1] + ", method: " + (m[2] === "платёж" ? "payment" : m[2]); }],
    [/^возвращено (.+) из (.+)$/, function (m) { return "refunded " + m[1] + " of " + m[2]; }],
    [/^успешных попыток: (\d+), статус заказа: (.+)$/, function (m) { return "successful attempts: " + m[1] + ", order status: " + m[2]; }],
    [/^Возврат \((.+)\) на (.+) ₽: (.+)$/, function (m) { return "Refund (" + m[1] + ") of " + m[2] + " ₽: " + m[3]; }],
    [/^активных: (\d+)$/, function (m) { return "active: " + m[1]; }],
    [/^([A-Z]\d{1,2}) · (.+)$/, function (m) { var t = tr(m[2]); return t !== m[2] ? m[1] + " · " + t : null; }],
    [/^В фиде (\d+) ([а-яё]+)$/, function (m) { return "In the feed: " + pl(m[1], m[2]); }],
    [/^MCP: (\d+) ([а-яё]+), обязательные есть$/, function (m) { return "MCP: " + m[1] + " tools, required ones present"; }],
    [/^MCP: (\d+) ([а-яё]+), не хватает: (.+)$/, function (m) { return "MCP: " + m[1] + " tools, missing: " + m[3]; }],
    [/^(.+?) ₽, (\d+(?:-\d+)?) дн\.(?: · (.+?) ₽, (\d+(?:-\d+)?) дн\.)?$/, function (m) { return tr(m[1]) + " ₽, " + m[2] + " d" + (m[3] ? " · " + m[3] + " ₽, " + m[4] + " d" : ""); }],
    [/^(free|бесплатно), (\d+(?:-\d+)?) дн\.$/, function (m) { return "free, " + m[2] + " d"; }],
    [/^Получено: (\d+) · последнее «(.+)» (.+?) (?:с|s) (\S+)$/, function (m) { return "Received: " + m[1] + " · last “" + m[2] + "” " + m[3] + " from " + m[4]; }],
    [/^Критерии правильного выбора \(для оценки качества\): (.+)$/, function (m) { return "Criteria of a correct choice (for scoring quality): " + tr(m[1]); }],
    [/^не пройдено: (\d+)$/, function (m) { return "not passed: " + m[1]; }],
    [/^пройдено: (\d+)$/, function (m) { return "passed: " + m[1]; }],
    [/^MCP-клиент «(.+)»$/, function (m) { return "MCP client “" + m[1] + "”"; }],
    [/^(find_offers|compare_offers|checkout|order_status) (.+)$/, function (m) { var t = m[2].replace("«перфоратор»", "“rotary hammer”").replace(/\((\d+) товара?\)/, "($1 products)"); return t !== m[2] ? m[1] + " " + t : null; }],
    [/^Model (.+?); Токены посчитаны токенизатором модели, которая работает у нас \(Ollama prompt_eval_count\)\. У Claude или GigaChat абсолютные числа другие, но доля экономии близкая: экономится сам текст\.$/, function (m) { return "Model " + m[1] + "; tokens were counted with the tokenizer of the model we run (Ollama prompt_eval_count). With Claude or GigaChat the absolute numbers differ, but the share saved is similar: the text itself is what's saved."; }],
    [/^локальные фикстуры: временная SQLite \+ FakeGateway, без сети и реальных платежей · (.+)$/, function (m) { return "local fixtures: a temporary SQLite + FakeGateway, no network and no real payments · " + m[1]; }],
    [/^боевой сервер Прилавка; магазинов: (\d+); платёжные шлюзы: (.+?) · (.+?)\. Режим tool-path: сценарии проходят инструменты без LLM\.$/, function (m) { return "the live Prilavok server; shops: " + m[1] + "; payment gateways: " + m[2] + " · " + m[3] + ". Tool-path mode: scenarios run the tools without an LLM."; }],
    [/^Модель (.+?)( \(локально\))?$/, function (m) { return "Model " + m[1] + (m[2] ? " (local)" : ""); }],
    [/^(\d+) с$/, function (m) { return m[1] + " s"; }],
    [/^Лимит поручения: (.+) \((\d+) × (.+)\)\. Дороже — не купим\.$/, function (m) { return "Watch limit: " + m[1] + " (" + m[2] + " × " + m[3] + "). We won't buy for more."; }],
    [/^(.*) · сейчас (.+)$/, function (m) { return m[1] + " · now " + m[2]; }],
    [/^не дороже (.+?) × (\d+) · лимит (.+)$/, function (m) { return "at most " + m[1] + " × " + m[2] + " · limit " + m[3]; }],
    [/^· до (.+) · проверок: (\d+)$/, function (m) { return "· until " + m[1] + " · checks: " + m[2]; }],
    [/^В корзине по текущим ценам магазина: (\d+) ([а-яё]+)$/, function (m) { return "Added to cart at the shop's current prices: " + pl(m[1], m[2]); }],
    [/^Заявка на возврат (.+) отправлена магазину$/, function (m) { return "Return request for " + m[1] + " sent to the shop"; }],
    [/^«(.+)» сейчас нет в наличии$/, function (m) { return "“" + m[1] + "” is out of stock right now"; }],
    [/^В корзине (\d+) ([а-яё]+) из (\d+) ([а-яё]+)$/, function (m) { return "Cart now has " + pl(m[1], m[2]) + " from " + pl(m[3], m[4]); }],
    [/^Поручение: (.+)$/, function (m) { return "Price watch: " + tr(m[1]); }],
    [/^Цена уже подходит: (.+)$/, function (m) { return "The price already fits: " + tr(m[1]); }],
    [/^Лучший план — (.+?) в (\d+) ([а-яё]+)(?:; всё в (\d+) ([а-яё]+) дороже на (.+?))?(?:, укладывается в (.+?)|, бюджет (.+?) превышен на (.+?))?\.(?: Проверено вариантов: (\d+)\.)?$/, function (m) {
      return "Best plan — " + m[1] + " across " + pl(m[2], m[3]) + (m[4] ? "; all in " + pl(m[4], m[5]) + " costs " + m[6] + " more" : "") +
        (m[7] ? ", within " + m[7] : m[8] ? ", budget " + m[8] + " exceeded by " + m[9] : "") + "." + (m[10] ? " Options checked: " + m[10] + "." : ""); }],
    [/^Разбить на (\d+) магазина выгоднее на (.+)$/, function (m) { return "Splitting across " + m[1] + " shops saves " + m[2]; }],
    [/^Вариант с меньшим числом магазинов: (.+)$/, function (m) { return "Option with fewer shops: " + m[1]; }],
    [/^Не удалось загрузить: (.+)$/, function (m) { return "Couldn't load: " + m[1]; }],
    [/^Не получилось выполнить поиск: (.+)$/, function (m) { return "Search failed: " + m[1]; }],
    [/^Оценка (\d)$/, function (m) { return "Rating " + m[1]; }],
    [/^Чек \(54-ФЗ\) на (.+): проверяю статус в ЮKassa…$/, function (m) { return "Receipt (54-FZ) to " + m[1] + ": checking the status in YooKassa…"; }],
    [/^Ждём подтверждения оплаты от (симулятора|ЮKassa)\. Статус обновится сам\.$/, function (m) { return "Waiting for payment confirmation from " + (m[1] === "ЮKassa" ? "YooKassa" : "the simulator") + ". The status updates by itself."; }],
    [/^цена изменилась: сейчас (.+)$/, function (m) { return "price changed: now " + m[1]; }],
    [/^каталог магазина обновлён (.+)$/, function (m) { return "shop catalog updated " + m[1]; }],
    [/^Товар (.+)$/, function (m) { return "Product " + m[1]; }],
    [/^Код корзины (.+)$/, function (m) { return "Cart code " + m[1]; }],
    [/^(.*) · (\d+) (запрос|запроса|запросов)$/, function (m) { return m[1] + " · " + pl(m[2], m[3]); }],
    [/^(.+) — помощник$/, function (m) { return m[1] + " — assistant"; }],
    [/^ИИ-продавец · (.+)$/, function (m) { return "AI sales assistant · " + m[1]; }],
    [/^Чем$/, function () { return "How can I"; }], [/^помочь\?$/, function () { return "help?"; }],
    [/^Опишите, что нужно, — подберу из каталога магазина «(.+)», сравню варианты и помогу оформить заказ\.$/, function (m) { return "Describe what you need — I'll pick from the “" + m[1] + "” catalog, compare options and help you place the order."; }],
    [/^Что ищете\? Например: (.+)$/, function (m) { return "What are you looking for? For example: " + m[1]; }],
    [/^Например: (.+)$/, function (m) { return "For example: " + m[1]; }],
    [/^(.+) ₽ за год$/, function (m) { return num(m[1]) + " ₽ per year"; }],
    [/^(\d+) дней и (\d+) диалогов, без карты\.$/, function (m) { return m[1] + " days and " + m[2] + " chats, no card."; }],
    [/^(\d+) ₽ за диалог, помощник не отключается\.$/, function (m) { return m[1] + " ₽ per chat; the assistant doesn't switch off."; }],
    [/^скидка (\d+)%, без автопродления\.$/, function (m) { return m[1] + "% off, no auto-renewal."; }],
    [/^Версия (.+?) · (.+?) КБ · собрано (.+?) · (.+)$/, function (m) { return "Version " + m[1] + " · " + m[2] + " KB · built " + m[3] + " · " + m[4]; }],
    [/^Войти через (.+)$/, function (m) { return "Sign in with " + tr(m[1]); }],
    [/^Отвязать (.+)$/, function (m) { return "Unlink " + tr(m[1]); }],
    [/^Вход через (.+?)\. Заказы, карты и поручения откроются на любом устройстве после такого же входа\.$/, function (m) { return "Signed in with " + tr(m[1]) + ". Orders, cards and price watches open on any device after the same sign-in."; }],
    [/^С возвращением! Вход через (.+)$/, function (m) { return "Welcome back! Signed in with " + tr(m[1]); }],
    [/^Аккаунт (.+) привязан$/, function (m) { return tr(m[1]) + " account linked"; }],
    [/^Не удалось войти: (.+)$/, function (m) { return "Sign-in failed: " + m[1]; }],
    [/^На странице ЮKassa можно оплатить: (.+)$/, function (m) { return "On the YooKassa page you can pay by: " + m[1].split(", ").map(tr).join(", "); }],
    [/^Оплатить через (.+?) ([\d\s .,]+₽)$/, function (m) { return "Pay with " + tr(m[1]) + " " + num(m[2]); }],
    [/^Оплатить ([\d\s .,]+₽)$/, function (m) { return "Pay " + num(m[1]); }],
    [/^Магазин «(.+)» · все детали одним заказом$/, function (m) { return "Shop “" + m[1] + "” · all parts in one order"; }],
    [/^Несовместимо: (\d+)(?: · оговорок: (\d+))?$/, function (m) { return "Incompatible: " + m[1] + (m[2] ? " · caveats: " + m[2] : ""); }],
    [/^Совместимость проверена: (\d+) (?:проверка|проверки|проверок)(?: · оговорок: (\d+))?$/, function (m) { return "Compatibility verified: " + m[1] + (m[1] === "1" ? " check" : " checks") + (m[2] ? " · caveats: " + m[2] : ""); }],
    [/^В этот бюджет совместимая сборка не помещается\. Самая доступная совместимая сборка дороже бюджета на (.+)\.$/, function (m) { return "No compatible build fits this budget. The cheapest compatible build is " + num(m[1]) + " over budget."; }],
    [/^Сборка для задачи «(.+)»$/, function (m) { return "Build for “" + tr(m[1]) + "”"; }],
    [/^Бюджет (.+?), остаётся (.+?)\. Условия: память от (\d+) ГБ, SSD от (\d+) (ГБ|ТБ)(, Wi-Fi)?\.$/, function (m) { return "Budget " + num(m[1]) + ", " + num(m[2]) + " left. Conditions: memory from " + m[3] + " GB, SSD from " + m[4] + (m[5] === "ТБ" ? " TB" : " GB") + (m[6] || "") + "."; }],
    [/^Дешевле на (.+?): (.+)$/, function (m) { return "Cheaper by " + num(m[1]) + ": " + m[2]; }],
    [/^Сильнее, но дороже бюджета на (.+)$/, function (m) { return "Stronger, but " + num(m[1]) + " over budget"; }],
    [/^Для готового компьютера ещё нужно: (.+)\.$/, function (m) { return "A complete computer also needs: " + m[1].split(", ").map(tr).join(", ") + "."; }],
    [/^Лучшие по параметру «(.+)»$/, function (m) { return "Best by “" + m[1] + "”"; }],
    [/^Без этого параметра в данных магазина: (.+)\.$/, function (m) { return "Missing this parameter in the shop data: " + m[1] + "."; }],
    [/^Сборка в корзине: (\d+) (позиция|позиции|позиций)$/, function (m) { return "Build in the cart: " + pl(m[1], m[2]); }],
    [/^API ЮKassa · shopId (.+)$/, function (m) { return "YooKassa API · shopId " + m[1]; }],
    [/^Енот: (.+)$/, function (m) { return "Enot: " + tr(m[1]); }],
    [/^(.+) \(по данным фида\)$/, function (m) { var t = D[m[1]]; return t ? t + " (per the feed)" : null; }],
    [/^в Прилавке дешевле на (.+)$/, function (m) { return "cheaper in Prilavok by " + m[1]; }],
    [/^Списать (.+) с карты (.+) в пользу «(.+)»\?\n\nСумму зафиксировал магазин, страница оплаты не откроется\.$/, function (m) { return "Charge " + m[1] + " to card " + m[2] + " for “" + m[3] + "”?\n\nThe shop fixed the amount; the payment page won't open."; }]
  ];
  var MONTHS = { "января": "January", "февраля": "February", "марта": "March", "апреля": "April", "мая": "May", "июня": "June", "июля": "July",
    "августа": "August", "сентября": "September", "октября": "October", "ноября": "November", "декабря": "December" };
  function dist(s) { return s === "рядом, менее 0,5 км" ? "nearby, under 0.5 km" : s.replace(/^в ([\d,]+) км$/, function (_, k) { return k.replace(",", ".") + " km away"; }); }

  var has = function (k) { return Object.prototype.hasOwnProperty.call(D, k); };
  var memo = new Map();
  function tr(s) {
    if (!s || !/[А-Яа-яЁё]/.test(s)) return s;
    var k = s.replace(/\s+/g, " ").trim();
    if (has(k)) return D[k];
    if (memo.has(k)) { var c = memo.get(k); return c == null ? s : c; }
    var out = null;
    for (var i = 0; i < R.length && out == null; i++) {
      var m = k.match(R[i][0]);
      if (m) out = R[i][1](m);
    }
    if (out == null) out = pieces(k);
    memo.set(k, out);
    return out == null ? s : out;
  }
  /* last resort for short labels with numbers or names in them («оплачено: 6», «3 из 5», «12.4 с»): every Russian run
     that is a dictionary entry on its own is replaced, the rest (numbers, names) stays. Used only if a run matched. */
  function pieces(k) {
    if (k.length > 160) return null;
    var hit = false;
    var r = k.replace(/[А-Яа-яЁё«][А-Яа-яЁё«»"()\-–—,.:;!?%№ ]*[А-Яа-яЁё.:»)]|[А-Яа-яЁё]/g, function (run) {
      var t = run.trim();
      if (has(t)) { hit = true; return run.replace(t, D[t]); }
      var p = t.replace(/[.:,;]+$/, "");
      if (p !== t && has(p)) { hit = true; return run.replace(p, D[p]); }
      return run;
    });
    return hit ? r : null;
  }
  window.tr = tr;

  var SKIP = { SCRIPT: 1, STYLE: 1, TEXTAREA: 1, CODE: 1, PRE: 1, NOSCRIPT: 1 };
  var ATTRS = ["placeholder", "aria-label", "title", "alt", "data-cat"];
  function skipped(el) { return !el || SKIP[el.tagName] || (el.closest && el.closest("[data-noi18n],.m.u")); }
  function doText(n) {
    var v = n.nodeValue; if (!v || !/[А-Яа-яЁё]/.test(v) || skipped(n.parentElement)) return;
    var t = tr(v);
    if (t !== v) { var lead = v.match(/^\s*/)[0], tail = v.match(/\s*$/)[0]; n.nodeValue = lead + t + tail; }
  }
  function doEl(el) {
    if (skipped(el)) return;
    for (var i = 0; i < ATTRS.length; i++) {
      var a = el.getAttribute(ATTRS[i]);
      if (a && /[А-Яа-яЁё]/.test(a)) { var t = tr(a); if (t !== a) el.setAttribute(ATTRS[i], t); }
    }
  }
  function walk(node) {
    if (node.nodeType === 3) { doText(node); return; }
    if (node.nodeType !== 1 || skipped(node)) return;
    doEl(node);
    var w = document.createTreeWalker(node, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT);
    while (w.nextNode()) { var c = w.currentNode; if (c.nodeType === 3) doText(c); else doEl(c); }
  }

  var nativeConfirm = window.confirm.bind(window);
  window.confirm = function (msg) { return nativeConfirm(tr(String(msg))); };

  onReady(function () {
    addSwitch();
    walk(document.body);
    var t = tr(document.title); if (t !== document.title) document.title = t;
    var md = document.querySelector('meta[name="description"]'); if (md) md.content = tr(md.content);
    root.classList.remove("i18n-wait");
    new MutationObserver(function (list) {
      for (var i = 0; i < list.length; i++) {
        var m = list[i];
        if (m.type === "childList") for (var j = 0; j < m.addedNodes.length; j++) walk(m.addedNodes[j]);
        else if (m.type === "characterData") doText(m.target);
        else if (m.type === "attributes") doEl(m.target);
      }
      var tt = tr(document.title); if (tt !== document.title) document.title = tt;
    }).observe(document.body, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ATTRS });
  });
})();
