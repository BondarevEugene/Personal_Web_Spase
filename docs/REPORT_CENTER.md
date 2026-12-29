# OmniFactory Reporting Center

Protected internal route `/admin/reports` in the shared operator console.
No database changes, new cloud service, paid API, scheduled delivery or
automatic bookkeeping are needed. The live report reads the existing
authoritative records.

## Catalog

* **Summary**: management KPI comparison, source and access coverage, all
  accessible detailed reports; no total across incompatible books/currencies.
* **Financial**: signed result by book/currency, monthly trends, direction
  breakdown, separate Mini CRM financial statements and the optional product
  marketing receipt API. These sources can overlap; never sum them with the
  accounting register. No invented balances or profit under accounting standards.
* **Accounting**: tax-review classification, current whole-month closure and
  pending issues, payment dates versus allocated tax periods and verified
  operational payments reconciled to the posted register. This is an internal
  control report, not a declaration or formal IFRS statement.
* **Management**: creation cohorts, activity against the previous equal-length
  interval, recorded support/project events, channels, labour and current
  backlog. A current status is never reconstructed for an earlier date.
* **Technical**: actual local audit/release/check history and current observed
  bot and website snapshots. Only the configured platform owner sees
  aggregate customer-cloud/security/role-audit information. No raw logs,
  credentials, PII, historical uptime estimates or fabricated deployment facts.

The period covers inclusive Kyiv local dates (up to 366 days), clipped
to the generation instant for timed events today. Accounting uses posting
calendar dates; tax allocation is explicitly separate. Remote Mini CRM periods
are separate source-defined calendar slices; if unsupported, the source
is marked unknown. Product acquisition receipt reports support up to 90 days
when that API is installed. Current health is a snapshot, not availability over
the selected calendar interval.

## Access and download

All entries require the existing authenticated platform operator. Finance
and accounting additionally require the existing finance role; the summary
omits those tables entirely for others. Book filters do not pretend to
filter global independent source totals. Current customer-cloud aggregate
data requires the exact configured platform owner. There are no customer
identifiers in reports. The user-defined accounting book/direction names
are treated as text, not as formulas.

PDF, Excel XLSX and semicolon CSV are produced on demand, with the generation
timestamp, selected dates, source and methodology. Each export is a new read;
it is not a stored, immutable historical audit snapshot. Excel sheet headers,
types and filters preserve numeric analysis; values above Excel's exact
precision are kept as text to avoid rounding. CSV neutralizes formula-like
strings. PDF repeats identity columns (book/currency/month) in wide table
parts. Extremely large PDF requests require a narrower period or tabular export.

Full ledger line-item CSV and source workflows remain in `/admin/analytics`;
the new report center does not change, copy or re-post payments. There is no
automatic delivery of financial records to email, Telegram or Drive.

## Verification

The tests cover migrated SQLite, actual operator session/roles, real seeded
register posting routes, exact periods, payment reconciliation, current versus
historic scope, CSV/XLSX/PDF same-data output, formula safety and mobile/desktop
navigation. Production source credentials and real finance amounts are not used.

## Decision Room: отчёт для владельца

Первый экран — не количество таблиц. Он сортирует подтверждённые факты по
действиям: требуется решение, проверить, заполнить данные, наблюдение. Каждый
вывод содержит источник, практическое последствие (или проверяемую гипотезу)
и ссылку на существующий рабочий экран. Срез текущих очередей не подменяет
историю выбранного интервала. Экспорт включает те же выводы перед детализацией.
Исходные таблицы сохранены как доказательная часть, никакая проводка или
клиентская запись не меняется.

Методика и границы:
* Экономика: [Shopify profit reports](https://help.shopify.com/en/manual/reports-and-analytics/shopify-reports/report-types/default-reports/profit-reports)
  и [FinOps unit economics](https://www.finops.org/framework/capabilities/unit-economics/).
  Отдельная книга и валюта. Результат проводок = продажи − возвраты − расходы −
  комиссии; не денежный остаток. По Food_Porn используется существующий
  подписанный месячный отчёт стоимости, распределения и результата меню,
  карты желаний и Little Legend. Отслеживаемый заказ не обязательно оплачен;
  непокрытые расходы и локальная оценка AI не становятся подтверждённой прибылью.
  Месячные бюджеты ручных затрат и настроенная точка безубыточности — модель,
  не прогноз фактического спроса.
* Расчёты: [Stripe payout reconciliation](https://docs.stripe.com/reports/payout-reconciliation)
  и [QuickBooks reports](https://quickbooks.intuit.com/ca/reporting/).
  Счета pending сейчас группируются по сроку, остаток после совпадающих
  подтверждённых платежей. Сверка продажи с явными связанными возвратом,
  комиссией и выплатой исключает сторно и не считает отсутствие связи
  банковским долгом. Без банковской выписки нет независимой сверки, остатка,
  фактического cash-flow или прогноза кассового разрыва.
* Маркетинг: [GA4 funnel exploration](https://support.google.com/analytics/answer/13012015)
  и [cohort exploration](https://support.google.com/analytics/answer/9670133).
  CRM: итог одной когорты по текущим статусам; доля побед только среди
  закрытых. События кампаний — не воронка одних и тех же людей. Повторные
  покупатели только при наличии счётчика. Расходы привязываются точным кодом;
  валовая отдача только при одной совпадающей валюте и однозначной книге.
  Не ROI или LTV. CPA не вычисляется при нескольких валютах выручки.
* Проекты: [PMI earned value](https://www.pmi.org/blog/earned-value-management).
  Фактические записанные затраты активного проекта с начала работ против
  полного текущего плана; прогноз завершения использует существующий
  календарь зависимостей и базовую дату. Нет полного плана — нет прогноза;
  число закрытых задач не является освоенным объёмом (EV).
* Техника: [Google SRE monitoring](https://sre.google/sre-book/monitoring-distributed-systems/)
  и [DORA metrics](https://dora.dev/guides/dora-metrics/). Текущий heartbeat,
  HTTP и Railway наблюдения; устаревшее наблюдение не означает сбой.
  Из журналов отдельных наблюдений нельзя получить историю уникальных
  деплоев, p95, uptime, DORA или стоимость завершённого заказа. Отсутствие
  данных о них явно показано, без искусственных процентов и порогов.

Доступ, экспорт, версия источников и ограничения периода сохраняются.
Новые базы/миграции, платные API и фоновые сборщики не требуются.

## Сверка банковского счёта (Cash Control)

`/admin/reports/bank-reconciliation` — отдельный рабочий экран финансовой роли,
доступный из отчётов и регистра. Скачайте шаблон и заполните из выписки **одного**
счёта: дата ISO, уникальный идентификатор строки, signed amount (поступление +
и списание −), валюта. Только UTF-8 CSV, до 256 КБ, 1000 строк, один период до
366 дней, одна из UAH/USD/EUR. Начальный и конечный остаток переносит оператор
из той же выписки; пустой файл с одним заголовком допустим для периода без
движения (это не проверка подлинности). Никакие даты и курсы не угадываются.
Не включайте IBAN, имена, адреса, назначение платежа или другие личные данные.

* Проверка: начальный остаток + поступления − списания = расчётный конечный
  остаток. Показываются разница, оборот и дневной остаток. При ненулевой
  разнице результат предварительный; нулевая разница не доказывает подлинность.
* Единственный совпавший номер документа или явный номер источника, знак,
  сумма и дата (окно ±3 дня внутри периода) дают сильное **предварительное**
  совпадение. Повторные номера CSV запрещены. Одну операцию не подтверждаем
  для разных строк; простое совпадение суммы и даты — только кандидат.
  Сторно и отменённые записи исключаются. Внутренний перевод не имеет знака
  в существующем реестре и никогда не считается сильным совпадением.
* Не нашедшие сильного соответствия строки книги не означают ошибку:
  один регистр может включать несколько счетов и агрегированные выплаты.
  Ничего автоматически не импортируется, не исправляется и не закрывается.
  При необходимости проводится вручную из первичного документа.
* Поддерживаются Excel/CSV с теми же результатами, включая суммы расхождений.
  Повторно выберите исходный файл и формат. Не сохраняются выписка, результаты
  или банковские реквизиты; роль проверяется до тела и при вычислении,
  CSRF и размер ограничены. Нет нового подключения к банку либо внешней передачи.
* Пока нет реестра банковских счетов, подтверждённых сроков обязательств и
  подлинного feed банка, нельзя заявлять общую ликвидность или прогноз кассового
  разрыва. Никакой автоматической налоговой классификации.

Методический ориентир: [QuickBooks — сверка счёта по выписке](https://quickbooks.intuit.com/learn-support/en-global/help-article/statement-reconciliation/reconcile-account-quickbooks-online/L3XzsllsK_ROW_en)
(начальный/конечный остатки и построчное сопоставление). OmniFactory не является
бухгалтерским пакетом и не считает совпадение завершённой сверкой без оператора.

### Order economics (Food_Porn / Little Legend)

The private finance role opens `/admin/reports/order-economics`. It reads
`/internal/omni/v1/order-economics` from the existing configured Food_Porn
finance source with the same timestamped HMAC. Select 1–90 Kyiv calendar days,
maximum 500 orders; the cohort is by creation, with evidence as of the new
query, not payment-period cash flow. All orders in the bounded cohort are
included in the export; opaque references are scoped to the finance key.

Menu and gift cost records are local usage/fallback estimates, with stored
USD/UAH rate (potential fallback). Little Legend shows independently
confirmed writer-job USD receipts and missing reconciliations. Unknown
amounts remain blank; no currency conversion or combined total. Stars are
not UAH. Verified gross receipt is not net settlement. Fees are not part of
the authenticated WayForPay signature fields in our adapter and are not
treated as verified fees; refunds and other overheads are not fully linked.
No accounting register writes, no model calls, no live payment actions.

The optional price scenario uses the maximum recorded AI estimate among at
least five completed, verified UAH orders with nonambiguous logs, plus
operator-entered other unit costs, fee percentage and target contribution
margin. This is a conditional lower price under entered costs, not a tariff
recommendation or complete profit measure. The system does not change prices.

## Эксплуатация и затраты Railway

Экран `/admin/reports/railway` доступен только точному владельцу Nexus и оператору.
Шесть явных first-party сервисов: OmniFactory, Numerology Portal/ Bot, GEN-OS,
Food_Porn, Little Legend. Клиентские BYOC не запрашиваются. Данные запрашиваются
по кнопке, без сохранения, через прежнюю OAuth-связь владельца; при истёкшем
токене или недостаточных правах необходимо обновить подключение (без
автоматического refresh). Перед запросом проверяется принадлежность ресурса
и после запроса повторно проверяется право и связь. Только фиксированные
GraphQL-запросы; сырые журналы, IP, маршруты и payload не извлекаются.

- Измерения по выбранному сервису за календарные 1/3/7 дней Киев: количество
  edge HTTP, 5xx, доля 5xx, p95 по объединённому распределению, error строки,
  почасовой трафик и максимальное наблюдаемое 5-минутное использование
  лимита RAM отдельной реплики. Не называются uptime или число инцидентов.
  Отсутствие HTTP у polling-бота ожидаемо; оценивайте heartbeat и выполнение заказов.
  Ограничение retention, пустая серия, предупреждение и null не считаются нулём.
- История до 100 последних deployment-записей явно ограничена; в отчёт попадают
  только создания за период, статус — актуальный. REMOVED не трактуется как
  ошибка или подтверждение когда-то успешного релиза. Это не DORA.
- **Ориентир** стоимости контейнеров в USD до скидок, не счёт провайдера:
  CPU-секунды × 20 / 2592000; RAM byte-seconds / 2^30 × 10 / 2592000;
  public egress bytes / 2^30 × 0.05. Тарифы списка Railway, 30-дневный месяц,
  дата 28.12.2026. Диск, backup, подписка, кредиты, другие поставщики и
  налоги не включены. При пропуске хотя бы одного из трёх агрегатов итог
  отсутствует. Не считаем стоимость успешного заказа без той же когорты заказов.
- Рабочие ориентиры 1% 5xx, 1 с p95, 80% наблюдаемого лимита RAM — повод
  для диагностики, не договорные SLA; автоматического масштабирования нет.
  Excel/CSV содержат тот же набор измерений, экспорт создаёт новый снимок.

Источники: [GraphQL RailQL](https://docs.railway.com/integrations/api/query-observability-data),
[метрики и ретенция](https://docs.railway.com/observability/railql/data-sources),
[deployment history](https://docs.railway.com/integrations/api/manage-deployments),
[тарифы](https://docs.railway.com/pricing/plans). Живые фиксированные выражения
RailQL проверены посредством Railway API на OmniFactory; авторизованная
производственная OAuth-связь приложения не проверялась при разработке.

### Order quality
Private finance/operator view `/admin/reports/order-quality` uses the
same signed Food_Porn source, date/size limits, and payment verification as
unit economics. It shows an actual nested registration cohort
(new client records -> order created in same period -> verified payment ->
confirmed send) independently of anonymous daily Telegram action counts.
Paid order products have a nested readiness/delivery funnel. Acknowledged
send is not mail read or proof the customer saw the file. Unknown historical
delivery, incomplete event collection and manual retries are marked explicitly.
The review queue uses internal thresholds of 30 min/menu, 2 hours/gift,
48 hours/book after verified payment, not contractual SLA; no deadline
inferred for older collage records. Latency p50 and p90 use measured
payment-to-send records only (shown sample count), not AI generation time.
Gift mutable timestamp isn't used for latency. Exports contain pseudonyms
and counters, never customer/order/provider identifiers. No retry, resend,
payment or ledger write from this report.
