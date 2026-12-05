# Архитектура

```
 Покупатель ─► ИИ-агент покупателя ──(function calling)──┐
               (Claude, наш веб-чат)                      │
 Внешний MCP-клиент (Claude Code, бот магазина) ──MCP──►  │
                                                          ▼
                              ┌──────── Инструменты Прилавка (app/mcp/tools.py) ────────┐
                              │ find_offers · search_products · actualize · quote_delivery │
                              │ checkout · payment_init · payment_finish · order_status    │
                              │ explain_payment_failure · list_shops                       │
                              └───────┬──────────────┬───────────────┬─────────────────────┘
                                      │              │               │
                        Каталог (SQLite FTS5)   Заказы + мандат   Реестр магазинов
                        catalog/importer,search orders/*          merchants/registry
                                      ▲              │               │ (токен магазина зашифрован)
                         YML-фиды магазинов          ▼               ▼
                                         payments/service ──► шлюз ЭТОГО магазина
                                         (журнал попыток,       ├─ YooKassaMCPGateway → mcp.yookassa.ru
                                          восстановление,       └─ SimulatorGateway (только демо, помечен)
                                          вебхук)
                                         payments/recovery («ДоОплата»)
                              audit/logger (маскирование) ─► UI: живой лог, мандат, red team
```

## Модули
| Модуль | Ответственность |
|---|---|
| `app/mcp/merchant_server.py` | Публичный MCP-сервер Прилавка: Streamable HTTP, stateless, Bearer-ключи клиентов, защита от DNS rebinding |
| `app/mcp/tools.py` | Единая реализация инструментов: схемы pydantic с `extra=forbid`, типизированные ошибки, аудит |
| `app/agents/buyer_agent.py` | ИИ-агент покупателя: Claude через Anthropic SDK, ручной цикл tool use, история хранится в SQLite |
| `app/merchants/registry.py`, `verify.py` | Подключение магазинов без кода, проверки, изоляция токенов, приёмка второго магазина |
| `app/catalog/*` | Импорт YML (с защитой от SSRF, на defusedxml), поиск FTS5 с префиксным стеммингом |
| `app/orders/*` | Машина состояний заказа, checkout, мандат (`cart_hash`) |
| `app/payments/gateway.py` | Клиент MCP ЮKassa (JSON-RPC поверх Streamable HTTP, свой код ради контроля и логов) и симулятор |
| `app/payments/service.py` | Денежный путь: payment_init, payment_finish, восстановление после таймаута, вебхуки, удержание |
| `app/payments/recovery.py` | «ДоОплата»: объяснение отказа и безопасные следующие шаги |
| `bench/` | Red Team (100 сценариев), бенчмарк «намерение → оплата» (10 сценариев), скриншоты |

## Машина состояний заказа
`created → payment_pending → paid`
`payment_pending → payment_failed → payment_pending` (повтор, тот же мандат)
`payment_pending → on_hold` (fraud_suspected / country_forbidden) `→ payment_failed`, только по решению человека
`created | payment_failed → price_changed` (нужен новый checkout) · `created | payment_failed → cancelled`

Попытка оплаты: `creating → pending → succeeded | canceled`. Также возможны `unknown` (таймаут, идёт поиск), `failed_to_create` и `mismatch` (сумма не сошлась, тревога).

## Почему так
- **Агрегатор, а не магазин.** Один MCP-эндпоинт на все магазины. При этом заказ и платёж всегда привязаны к одному магазину и его собственному токену ЮKassa.
- **Деньги в коде, а не в модели.** LLM выбирает товары и шаги, но физически не может передать сумму.
- **Свой журнал попыток вместо идемпотентности.** В MCP ЮKassa нет Idempotence-Key.
- **SQLite + FTS5.** Хватает для MVP и десятков тысяч товаров на магазин; при росте заменяется на Postgres или OpenSearch без смены интерфейсов.

## Устройство кода

```
app/
  main.py            сборка приложения: middleware, роутеры, статика, MCP, жизненный цикл
  api/               HTTP-слой по доменам; только разбор запроса, права и вызов домена
    deps.py          кто вызывает (оператор, магазин, сессия покупателя) и как часто
    buyer.py         чат, история, заказы и поручения покупателя (всё фильтруется по buyer_id сессии)
    shop.py          кабинет магазина (X-Shop-Key, только свои данные)
    admin.py         оператор (X-Admin-Token на весь роутер)
    public.py        публичные данные: агрегаты и обезличенные журналы
    webhooks.py      уведомления ЮKassa (проверка источника) и Telegram (секрет вебхука)
    simulator.py · extension.py · voice.py · analytics.py · pages.py · health.py
  catalog/ orders/ payments/ merchants/ agents/ mcp/   доменная логика (не знает про HTTP)
  security/          crypto (Fernet), net (доверенный адрес клиента, сети ЮKassa), ratelimit
  observability.py   JSON-логи, X-Request-ID, access-лог по шаблонам маршрутов
  worker.py          фоновые задачи с пульсом для /readyz
  db.py              SQLite: схема, версионированные миграции, онлайн-бэкап
  config.py          настройки из окружения; проверка конфигурации production при старте
scripts/             deploy.sh (+ remote_deploy.sh), backup.py
deploy/              systemd-юниты, таймер бэкапа, nginx, install.sh
```

Зависимости направлены в одну сторону: `api → домены → db/security`. Домены не импортируют `api`, а один и тот же код инструментов (`mcp/tools.py`) обслуживает веб-чат, внешних MCP-клиентов и Telegram.

## Решения, которые стоит знать

| Решение | Почему | Когда пересмотреть |
|---|---|---|
| Один процесс: веб, MCP и воркер вместе | Поручения и напоминания делят БД и код с вебом, отдельный брокер на MVP не нужен | Больше одного процесса: воркер в отдельный сервис (`PRILAVOK_WORKER=false` у веб-процессов) |
| SQLite (WAL, `synchronous=FULL`) | Одна машина, тысячи заказов в день укладываются с запасом. Журнал попыток оплаты переживает отключение питания | Несколько серверов или конкурентная запись → Postgres: SQL стандартный, интерфейсы `db.connect()/transaction()` те же |
| Защита от дублей — индексы БД, а не код | `one_active_attempt`, `one_active_refund`, атомарный захват поручения `active → firing`: гарантию даёт база, а не порядок вызовов | — |
| Миграции только добавляют | Откат кода не требует отката схемы | Если понадобится удалить колонку: сначала код перестаёт её читать, удаление — следующим релизом |
| Лимиты частоты в памяти процесса | Один процесс за nginx | Несколько процессов → Redis или nginx `limit_req` |
| Публичные журналы обезличены | Страница «Для команды» показывает работу системы, а не чужие заказы | — |

Эксплуатация: [RUNBOOK](RUNBOOK.md).
