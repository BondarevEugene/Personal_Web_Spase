"""Versioned, public informational legal texts. Not active sales contracts."""
from dataclasses import dataclass

LANGUAGES = ("uk", "ru", "en")
VERSION = "2026-12-28 / 1"
SOURCES = {
    "commerce": ("Закон України № 675-VIII «Про електронну комерцію»", "https://zakon.rada.gov.ua/laws/show/675-19#Text"),
    "data": ("Закон України № 2297-VI «Про захист персональних даних»", "https://zakon.rada.gov.ua/laws/show/2297-17#Text"),
    "ombudsman": ("Уповноважений ВРУ з прав людини — типовий порядок обробки персональних даних", "https://ombudsman.gov.ua/uk/rekomendaciyi-ta-rozyasnennya/tipovij-poryadok-obrobki-personalnih-danih"),
    "civil": ("Цивільний кодекс України", "https://zakon.rada.gov.ua/laws/show/435-15#Text"),
    "consumer": ("Закон України № 1023-XII «Про захист прав споживачів»", "https://zakon.rada.gov.ua/laws/show/1023-12#Text"),
    "gdpr": ("Regulation (EU) 2016/679 — GDPR (where applicable)", "https://eur-lex.europa.eu/eli/reg/2016/679/oj/eng/"),
    "eprivacy": ("Directive 2002/58/EC, Art. 13 (where applicable)", "https://eur-lex.europa.eu/eli/dir/2002/58/oj/eng/"),
}
Text = tuple[str, str, str]


def language(value: str) -> str:
    return value if value in LANGUAGES else "uk"


def localized(values: Text, lang: str) -> str:
    return values[LANGUAGES.index(language(lang))]


@dataclass(frozen=True)
class Section:
    title: Text
    body: Text


@dataclass(frozen=True)
class Document:
    slug: str
    title: Text
    summary: Text
    sections: tuple[Section, ...]
    sources: tuple[str, ...]


NOTICE = (
    "Інформаційна редакція для ознайомлення. Реквізити виконавця, умови продажу й окремі параметри обробки даних ще потребують підтвердження. Цей текст не є чинною платною офертою, договірним акцептом або юридичним висновком. Українська версія основна.",
    "Информационная редакция для ознакомления. Реквизиты исполнителя, условия продажи и отдельные параметры обработки данных ещё требуют подтверждения. Этот текст не является действующей платной офертой, договорным акцептом или юридическим заключением. Украинская версия основная.",
    "Informational edition for review. The operator's identity, commercial conditions and certain data-processing details remain unconfirmed. This text is not an active paid offer, contractual acceptance or a legal opinion. The Ukrainian edition is primary.",
)
UI = {
    "center": ("Правовий центр", "Правовой центр", "Legal center"),
    "lead": ("Документи та межі відповідальності інженерної платформи OmniFactory.", "Документы и границы ответственности инженерной платформы OmniFactory.", "Documents and responsibilities for the OmniFactory engineering platform."),
    "status": ("ІНФОРМАЦІЙНА РЕДАКЦІЯ", "ИНФОРМАЦИОННАЯ РЕДАКЦИЯ", "INFORMATIONAL EDITION"),
    "version": ("Редакція", "Редакция", "Edition"),
    "download": ("Завантажити PDF", "Скачать PDF", "Download PDF"),
    "all": ("Усі документи", "Все документы", "All documents"),
    "sources": ("Правові джерела для перевірки", "Правовые источники для проверки", "Legal sources for review"),
    "site": ("На сайт", "На сайт", "Website"),
    "account": ("Кабінет", "Кабинет", "Account"),
    "support": ("Зв'язок зі студією", "Связь со студией", "Contact the studio"),
    "rights": ("Безпека та дані", "Безопасность и данные", "Account security and data"),
    "trust": ("Центр довіри", "Центр доверия", "Trust center"),
    "skip": ("До змісту", "К содержанию", "Skip to content"),
    "language": ("Мова документів", "Язык документов", "Document language"),
}

DOCUMENTS = (
    Document(
        "terms",
        ("Умови використання", "Условия использования", "Terms of use"),
        ("Публічні матеріали, акаунт, навчання й клієнтський простір.", "Публичные материалы, аккаунт, обучение и клиентское пространство.", "Public materials, accounts, learning and the customer workspace."),
        (
            Section(
                ("Призначення та межі", "Назначение и границы", "Purpose and scope"),
                ("OmniFactory представляє інженерні послуги: розробку CRM, ботів, інтеграцій та автоматизації. Доступні публічні приклади й Академія. Навчальні шаблони та демонстрації не є гарантією результату, атестатом чи консультацією для конкретного проєкту. Запит через форму не підтверджує замовлення.",
                 "OmniFactory представляет инженерные услуги: разработку CRM, ботов, интеграций и автоматизации. Доступны публичные примеры и Академия. Учебные шаблоны и демонстрации не являются гарантией результата, аттестатом или консультацией для конкретного проекта. Запрос через форму не подтверждает заказ.",
                 "OmniFactory presents engineering services for CRM, bots, integrations and automation. Public examples and Academy materials are available. Learning templates and demos are not guarantees, certifications or project-specific advice. A contact form enquiry does not confirm an order."),
            ),
            Section(
                ("Акаунт та допустиме використання", "Аккаунт и допустимое использование", "Account and acceptable use"),
                ("Клієнтський кабінет передбачає акаунт і перевірку прав доступу. Використовуйте лише власний акаунт і матеріали, на які маєте права. Не передавайте паролі, ключі або персональні дані третіх осіб без правової підстави. Не втручайтеся в роботу сервісу, не обходьте обмеження, не запускайте спам, зловмисні сценарії чи довільні дії від імені інших.",
                 "Клиентский кабинет предусматривает аккаунт и проверку прав доступа. Используйте только свой аккаунт и материалы, на которые имеете права. Не передавайте пароли, ключи или персональные данные третьих лиц без правового основания. Не вмешивайтесь в работу сервиса, не обходите ограничения, не запускайте спам, вредоносные сценарии или произвольные действия от имени других.",
                 "The customer workspace uses accounts and access checks. Use only your own account and materials you are entitled to use. Do not share passwords, keys or third-party personal data without a lawful basis. Do not interfere with the service, bypass restrictions, run spam or malicious workflows, or act without authority on behalf of others."),
            ),
            Section(
                ("Проєкти та зміни", "Проекты и изменения", "Projects and changes"),
                ("Вимоги, обсяг, етапи, критерії приймання, права на результат, підтримка, вартість і строки погоджуються окремо. Кабінет може фіксувати версії ТЗ, завдання, коментарі й статуси; ці записи самі собою не є кваліфікованим електронним підписом. Зміни досягнутих домовленостей оформлюються окремо. Публічні сторінки можуть оновлюватися; ця редакція не скасовує чинних підписаних договорів або обов'язкових прав.",
                 "Требования, объём, этапы, критерии приёмки, права на результат, поддержка, стоимость и сроки согласуются отдельно. Кабинет может фиксировать версии ТЗ, задачи, комментарии и статусы; эти записи сами по себе не являются квалифицированной электронной подписью. Изменения достигнутых договорённостей оформляются отдельно. Публичные страницы могут обновляться; эта редакция не отменяет действующих подписанных договоров или обязательных прав.",
                 "Requirements, scope, milestones, acceptance criteria, deliverable rights, support, price and timing are agreed separately. The workspace may record specification versions, tasks, comments and statuses; these records are not themselves qualified electronic signatures. Changes to agreed terms are documented separately. Public pages may change; this edition does not override signed contracts or mandatory rights."),
            ),
        ),
        ("commerce", "civil", "consumer"),
    ),
    Document(
        "privacy",
        ("Політика конфіденційності та дані", "Политика конфиденциальности и данные", "Privacy and data processing"),
        ("Які відомості використовує платформа та що ще потребує затвердження.", "Какие сведения использует платформа и что ещё требует утверждения.", "What the platform handles and what must still be confirmed."),
        (
            Section(
                ("Види даних і цілі", "Виды данных и цели", "Data categories and purposes"),
                ("Форма звернення та акаунт можуть містити ім'я, логін, email, організацію, контактні й проєктні відомості. Кабінет зберігає історію звернень, погоджених версій ТЗ, задач, завантажень, рахунків і статусів платежів, якщо відповідні функції використовуються. Це потрібно для опрацювання запиту, доступу, виконання погоджених завдань і підтримки. Академію можна читати без акаунта.",
                 "Форма обращения и аккаунт могут содержать имя, логин, email, организацию, контактные и проектные сведения. Кабинет хранит историю обращений, согласованных версий ТЗ, задач, загрузок, счетов и статусов платежей, если соответствующие функции используются. Это нужно для обработки запроса, доступа, выполнения согласованных задач и поддержки. Академию можно читать без аккаунта.",
                 "Enquiries and accounts may include name, username, email, organisation, contact and project details. The workspace records enquiries, specification versions, tasks, uploads, invoices and payment statuses when those features are used. These support enquiries, access, agreed work and customer support. Academy reading does not require an account."),
            ),
            Section(
                ("Інтеграції та технічні відомості", "Интеграции и технические сведения", "Integrations and technical information"),
                ("Підключення хмарних і зовнішніх API за вибором клієнта потребують дозволів, конфігурації та окремого визначення того, які дані отримує постачальник. Система може зберігати технічні ідентифікатори, версії налаштувань, журнали запусків, підтвердження й стани помилок. Секрети не варто вставляти в графи, документи, звернення або публічні матеріали. Деякі конектори є лише супроводжуваними або тестовими, а не підключеними.",
                 "Подключение облачных и внешних API по выбору клиента требует разрешений, конфигурации и отдельного определения того, какие данные получает поставщик. Система может хранить технические идентификаторы, версии настроек, журналы запусков, подтверждения и состояния ошибок. Секреты не следует вставлять в графы, документы, обращения или публичные материалы. Некоторые коннекторы представлены только как поддерживаемые или тестовые, а не подключённые.",
                 "Client-selected cloud and external API connections require permissions, configuration and an explicit determination of the data received by each provider. Technical identifiers, configuration versions, run logs, acknowledgements and error states may be stored. Do not put secrets in graphs, documents, enquiries or public material. Some connectors are listed as supported or test-only, not connected."),
            ),
            Section(
                ("Захист, доступ і права", "Защита, доступ и права", "Protection, access and rights"),
                ("Поточний код передбачає хешування паролів, розмежування доступу, перевірку сесій та CSRF, обмеження файлів і окремі права операторів. Це не є незалежною сертифікацією чи гарантією від інцидентів. У кабінеті доступні керування сеансами, вивантаження профілю та запит на видалення; останній не означає миттєве видалення всіх пов'язаних даних. Запити щодо доступу, виправлення, заперечення або видалення розглядаються після перевірки особи й законних підстав. Звернутися можна також до компетентного органу.",
                 "Текущий код предусматривает хеширование паролей, разграничение доступа, проверку сессий и CSRF, ограничения файлов и отдельные права операторов. Это не независимая сертификация или гарантия от инцидентов. В кабинете доступны управление сеансами, выгрузка профиля и запрос удаления; последний не означает мгновенное удаление всех связанных данных. Запросы доступа, исправления, возражения или удаления рассматриваются после проверки личности и законных оснований. Можно также обратиться в компетентный орган.",
                 "Current code provides password hashing, access controls, session and CSRF checks, file limits and distinct operator permissions. These are not independent certification or a guarantee against incidents. Session management, profile export and a deletion-request mechanism are available; a request does not instantly erase all related data. Access, rectification, objection or deletion requests require identity and lawful-basis checks. A competent authority can also be contacted."),
            ),
            Section(
                ("Що ще має бути підтверджено", "Что ещё должно быть подтверждено", "What remains to be confirmed"),
                ("До комерційного запуску необхідно опублікувати перевірену особу володільця, контакти, правові підстави для кожної мети, категорії одержувачів, актуальні строки зберігання та видалення, умови резервного копіювання, договори з постачальниками й міжнародні передачі (за наявності). Цей документ не встановлює неперевірених строків, місць зберігання, переліку фактичних підключень або згоди на будь-яку обробку.",
                 "До коммерческого запуска необходимо опубликовать проверенную личность владельца данных, контакты, правовые основания для каждой цели, категории получателей, актуальные сроки хранения и удаления, условия резервного копирования, договоры с поставщиками и международные передачи (при наличии). Этот документ не устанавливает непроверенные сроки, места хранения, перечень фактических подключений или согласие на любую обработку.",
                 "Before commercial launch, publish the verified controller identity and contacts, lawful bases for each purpose, recipient categories, current retention and deletion periods, backup arrangements, provider agreements and international transfers if applicable. This edition does not invent retention periods, locations, active integrations or blanket consent."),
            ),
        ),
        ("data", "ombudsman", "gdpr"),
    ),
    Document(
        "cookies",
        ("Cookies та локальні налаштування", "Cookies и локальные настройки", "Cookies and local storage"),
        ("Технічні сесії, локальні чернетки та облік переглядів.", "Технические сессии, локальные черновики и учёт просмотров.", "Technical sessions, local drafts and page counting."),
        (
            Section(
                ("Технічні cookies", "Технические cookies", "Technical cookies"),
                ("У поточному коді omni_portal_session забезпечує вхід до кабінету (до 12 годин), omni_portal_csrf захищає зміни форм (до 1 години). Локальне середовище може відрізнятися від HTTPS-розгортання. Вимкнення необхідних cookies може перервати вхід або збереження форм.",
                 "В текущем коде omni_portal_session обеспечивает вход в кабинет (до 12 часов), omni_portal_csrf защищает изменения форм (до 1 часа). Локальная среда может отличаться от HTTPS-развёртывания. Отключение необходимых cookies может прервать вход или сохранение форм.",
                 "In the current code, omni_portal_session supports account login (up to 12 hours); omni_portal_csrf protects form changes (up to one hour). Local environments may differ from HTTPS deployments. Disabling necessary cookies may interrupt login or form submission."),
            ),
            Section(
                ("Чернетки на пристрої", "Черновики на устройстве", "Drafts on the device"),
                ("Конструктори можуть зберігати графи, чернетки й позиції вузлів у localStorage браузера. Це не тотожне збереженню проєкту на сервері. Чернетки можуть залишитися в браузері до очищення або перезапису. На спільному пристрої виходьте з акаунта, очищуйте дані сайту після роботи й не вставляйте секрети в чернетки.",
                 "Конструкторы могут хранить графы, черновики и позиции узлов в localStorage браузера. Это не равнозначно сохранению проекта на сервере. Черновики могут оставаться в браузере до очистки или перезаписи. На общем устройстве выходите из аккаунта, очищайте данные сайта после работы и не вставляйте секреты в черновики.",
                 "Builders may keep graphs, drafts and node positions in browser localStorage. This is not the same as server-side project saving. Drafts can remain until cleared or overwritten. On a shared device, sign out, clear site data after working and do not put secrets in drafts."),
            ),
            Section(
                ("Статистика та вибір", "Статистика и выбор", "Statistics and choice"),
                ("Модуль публічної статистики рахує агреговані перегляди та канали переходу без cookies, IP-адрес чи ідентифікаторів відвідувача в цьому модулі. Інфраструктура або вибрані зовнішні інтеграції можуть мати власні журнали; їх перевіряють окремо. Перед увімкненням необов'язкових трекерів потрібно актуалізувати цю редакцію й отримати належний дозвіл, якщо закон його вимагає. Дані сайту можна видалити в налаштуваннях браузера.",
                 "Модуль публичной статистики считает агрегированные просмотры и каналы перехода без cookies, IP-адресов или идентификаторов посетителя в этом модуле. Инфраструктура или выбранные внешние интеграции могут вести собственные журналы; их проверяют отдельно. Перед включением необязательных трекеров нужно актуализировать эту редакцию и получить надлежащее разрешение, если закон его требует. Данные сайта можно удалить в настройках браузера.",
                 "The public metrics module counts aggregate views and referral channels without cookies, IP addresses or visitor identifiers in that module. Infrastructure or selected integrations may maintain separate logs; those require separate verification. Before enabling non-essential trackers, update this edition and obtain permission where law requires it. You can clear site data in browser settings."),
            ),
        ),
        ("data", "gdpr", "eprivacy"),
    ),
    Document(
        "contact",
        ("Контакти та юридичні реквізити", "Контакты и юридические реквизиты", "Contact and legal identity"),
        ("Канали звернення та відомості, які має підтвердити власник.", "Каналы обращения и сведения, которые должен подтвердить владелец.", "Contact channels and details the owner must verify."),
        (
            Section(
                ("Як звернутися", "Как обратиться", "How to contact us"),
                ("Для запитів щодо проєкту використовуйте форму зв'язку на сторінці студії. Для підтримки зареєстрованих клієнтів доступний розділ звернень у кабінеті. Для питань даних скористайтеся розділом безпеки або зверненням, не надсилаючи пароль, ключ доступу, платіжні реквізити чи копії документів у першому повідомленні.",
                 "Для запросов по проекту используйте форму связи на странице студии. Для поддержки зарегистрированных клиентов доступен раздел обращений в кабинете. По вопросам данных воспользуйтесь разделом безопасности или обращением, не отправляя пароль, ключ доступа, платёжные реквизиты или копии документов в первом сообщении.",
                 "Use the studio contact form for project enquiries. Registered customers can use support requests in their workspace. For data matters, use account security or a support request; do not include passwords, access keys, payment details or identity document copies in an initial message."),
            ),
            Section(
                ("Реквізити ще не підтверджені", "Реквизиты ещё не подтверждены", "Legal details not yet verified"),
                ("Публічна назва платформи не є підтвердженням особи виконавця чи статусу ФОП. Юридичне найменування, правова форма, реєстраційні й податкові номери, адреса та офіційний бізнес-email ще не затверджені для публікації. Потрібно також визначити контакт володільця даних. До підтвердження цих відомостей та правової перевірки не використовуйте цю сторінку як реквізити для оплати чи укладення договору.",
                 "Публичное название платформы не подтверждает личность исполнителя или статус ФЛП. Юридическое наименование, правовая форма, регистрационные и налоговые номера, адрес и официальный бизнес-email ещё не утверждены для публикации. Нужно также определить контакт владельца данных. До подтверждения этих сведений и правовой проверки не используйте эту страницу как реквизиты для оплаты или заключения договора.",
                 "The public platform name does not establish the operator identity or sole-trader status. Legal name, form of business, registration and tax identifiers, address and official business email have not been approved for publication. The data controller contact must also be identified. Do not use this page as payment or contract details before these facts are verified and legally reviewed."),
            ),
        ),
        ("commerce", "data", "ombudsman"),
    ),
    Document(
        "offer",
        ("Оплата, приймання та повернення", "Оплата, приёмка и возврат", "Payment, acceptance and refunds"),
        ("Комерційна оферта не активована; умови майбутнього договору.", "Коммерческая оферта не активирована; условия будущего договора.", "Commercial offer inactive; future contractual conditions."),
        (
            Section(
                ("Статус: оферта не активована", "Статус: оферта не активирована", "Status: commercial offer inactive"),
                ("Ця сторінка не пропонує купівлю за фіксованою ціною й не є чинною публічною офертою. Демонстраційні розрахунки, тарифи, сценарії та попередні рахунки не доводять, що платіж проведено або договір укладено. Для кожного продукту й країни продажу потрібно окремо підтвердити продавця, предмет, ціну, валюту, податки, платіжний канал та умови.",
                 "Эта страница не предлагает покупку по фиксированной цене и не является действующей публичной офертой. Демонстрационные расчёты, тарифы, сценарии и предварительные счета не доказывают, что платёж проведён или договор заключён. Для каждого продукта и страны продажи нужно отдельно подтвердить продавца, предмет, цену, валюту, налоги, платёжный канал и условия.",
                 "This page does not offer a purchase at a fixed price and is not an active public offer. Demo calculations, tariffs, scenarios and preliminary invoices do not establish payment or contract formation. The seller, subject matter, price, currency, tax, payment channel and terms must be confirmed separately for each product and market."),
            ),
            Section(
                ("Приймання розробки", "Приёмка разработки", "Development acceptance"),
                ("У погодженому замовленні мають бути обсяг робіт, етапи, артефакти, критерії готовності та строк перевірки. Зауваження, виправлення і повторне приймання фіксуються відповідно до погодженого процесу. Передавання доступу, репозиторію, документації, прав на код і сервісів не слід вважати автоматичним лише через зміну статусу в кабінеті.",
                 "В согласованном заказе должны быть объём работ, этапы, артефакты, критерии готовности и срок проверки. Замечания, исправления и повторная приёмка фиксируются согласно согласованному процессу. Передачу доступа, репозитория, документации, прав на код и сервисов не следует считать автоматической только из-за изменения статуса в кабинете.",
                 "An agreed order should define scope, milestones, artefacts, acceptance criteria and a review period. Defects, fixes and repeated acceptance should be recorded under the agreed process. Access, repository, documentation, code rights and service handover are not automatic merely because a workspace status changes."),
            ),
            Section(
                ("Скасування та повернення", "Отмена и возврат", "Cancellation and refunds"),
                ("Майбутній договір має передбачати порядок відмови, скасування, усунення недоліків і повернення коштів, включно з розпочатими роботами та переданими результатами. Застосовні обов'язкові права споживача не скасовуються загальним написом про неповернення коштів. Поки умови не затверджені, ця сторінка не встановлює суми, строки, винятки чи автоматичні процедури повернення. Для існуючого замовлення використовуйте погоджений договір і підтримку.",
                 "Будущий договор должен предусматривать порядок отказа, отмены, устранения недостатков и возврата средств, включая начатые работы и переданные результаты. Применимые обязательные права потребителя не отменяются общей надписью о невозврате средств. Пока условия не утверждены, эта страница не устанавливает суммы, сроки, исключения или автоматические процедуры возврата. Для существующего заказа используйте согласованный договор и поддержку.",
                 "Future contracts must describe withdrawal, cancellation, correction of defects and refunds, including work begun and deliverables supplied. Mandatory consumer rights cannot be waived through a blanket no-refunds statement. Until terms are approved, this page specifies no amounts, periods, exclusions or automated refund procedure. For an existing order, refer to the agreed contract and support."),
            ),
        ),
        ("commerce", "civil", "consumer"),
    ),
    Document(
        "confidentiality",
        ("Конфіденційність, NDA, DPA та права на результат", "Конфиденциальность, NDA, DPA и права на результат", "Confidentiality, NDA, DPA and deliverable rights"),
        ("Принципи взаємодії з проєктними матеріалами й сторонніми інтеграціями.", "Принципы работы с проектными материалами и сторонними интеграциями.", "Principles for project material and third-party integrations."),
        (
            Section(
                ("NDA та доступи", "NDA и доступы", "NDA and access"),
                ("Для непублічних проєктів окремо визначають сторони NDA, обсяг конфіденційних даних, допустимих одержувачів, винятки, строк дії, видалення або повернення матеріалів та відповідальність. Клієнтський простір має перевірки належності до організації, але це не підписаний NDA. Не завантажуйте державну, професійну або комерційну таємницю без погодженого режиму.",
                 "Для непубличных проектов отдельно определяют стороны NDA, объём конфиденциальных сведений, допустимых получателей, исключения, срок действия, удаление или возврат материалов и ответственность. Клиентское пространство проверяет принадлежность организации, но это не подписанный NDA. Не загружайте государственную, профессиональную или коммерческую тайну без согласованного режима.",
                 "For non-public projects, separately define NDA parties, confidential information, authorised recipients, exceptions, duration, return or deletion of material and liability. Workspace organisation-level checks are not a signed NDA. Do not upload state, professional or commercial secrets without an agreed treatment regime."),
            ),
            Section(
                ("DPA та сторонні сервіси", "DPA и сторонние сервисы", "DPA and third-party services"),
                ("Якщо студія обробляє дані від імені клієнта, потрібне окреме визначення ролей, документованих інструкцій, категорій даних, заходів захисту, субпідрядників, допомоги з правами суб'єктів, інцидентами та припиненням обробки. Умови хмарних, платіжних, API й AI-постачальників перевіряються для конкретної інтеграції. Наявність кнопки конектора не означає авторизації чи права передавати дані.",
                 "Если студия обрабатывает данные от имени клиента, отдельно определяются роли, документированные инструкции, категории данных, меры защиты, субподрядчики, помощь с правами субъектов, инцидентами и прекращением обработки. Условия облачных, платёжных, API и AI-поставщиков проверяются для конкретной интеграции. Наличие кнопки коннектора не означает авторизации или права передавать данные.",
                 "If the studio processes data on a customer's behalf, define roles, documented instructions, data categories, safeguards, subprocessors, assistance with individual rights, incidents and processing termination separately. Cloud, payment, API and AI provider terms require review for each integration. A connector button does not establish authorisation or permission to transfer data."),
            ),
            Section(
                ("Код, дизайн та матеріали", "Код, дизайн и материалы", "Code, design and material"),
                ("Власність або ліцензії на вихідний код, шаблони, дизайн, документацію, медіа й модулі третіх осіб мають бути описані в погодженому замовленні. Публічна Академія не передає права на всі матеріали чи бренди третіх осіб. Для використання наданих клієнтом текстів, файлів і зображень потрібні належні права. Ця сторінка не є договором NDA/DPA, ліцензією чи відчуженням майнових прав.",
                 "Собственность или лицензии на исходный код, шаблоны, дизайн, документацию, медиа и сторонние модули должны быть описаны в согласованном заказе. Публичная Академия не передаёт права на все материалы или бренды третьих лиц. Для использования предоставленных клиентом текстов, файлов и изображений нужны соответствующие права. Эта страница не является договором NDA/DPA, лицензией или отчуждением имущественных прав.",
                 "Ownership or licences for source code, templates, design, documentation, media and third-party modules must be defined in an agreed order. Public Academy access does not transfer rights to all materials or third-party brands. Customer-provided texts, files and images require appropriate rights. This page is not an NDA/DPA, a licence or an assignment of intellectual property."),
            ),
        ),
        ("civil", "data", "gdpr"),
    ),
    Document(
        "communications",
        ("Повідомлення та вибір зв'язку", "Уведомления и выбор связи", "Communications and preferences"),
        ("Службові повідомлення, добровільні новини та відмова від розсилки.", "Служебные сообщения, добровольные новости и отказ от рассылки.", "Service messages, voluntary news and opting out."),
        (
            Section(
                ("Службові повідомлення", "Служебные сообщения", "Service messages"),
                ("Відповіді на звернення, повідомлення безпеки, відновлення доступу або статус погодженого замовлення мають окрему мету. Надсилання залежить від налаштування каналу, підтвердженого контакту і наявних прав. Звернення до студії не є загальним дозволом на рекламні повідомлення.",
                 "Ответы на обращения, уведомления безопасности, восстановление доступа или статус согласованного заказа имеют отдельную цель. Отправка зависит от настройки канала, подтверждённого контакта и имеющихся прав. Обращение в студию не является общим разрешением на рекламные сообщения.",
                 "Support replies, security messages, access recovery or an agreed order status have separate purposes. Delivery depends on channel configuration, verified contacts and permissions. Contacting the studio is not blanket permission for promotional messages."),
            ),
            Section(
                ("Добровільний вибір та відмова", "Добровольный выбор и отказ", "Voluntary choice and opting out"),
                ("Перед активацією новин або маркетингової розсилки потрібно визначити окремий добровільний вибір каналу, мету та спосіб відмови. Перегляд документа, реєстрація чи порожнє поле не є згодою на розсилку. Якщо такі повідомлення будуть підключені, вони повинні містити простий спосіб відмови; відмовитися можна також через підтримку. Ця редакція не запускає підписок і не стверджує, що канал розсилки налаштовано.",
                 "Перед активацией новостей или маркетинговой рассылки требуется определить отдельный добровольный выбор канала, цель и способ отказа. Просмотр документа, регистрация или пустое поле не являются согласием на рассылку. Если такие сообщения будут подключены, они должны содержать простой способ отказа; отказаться можно также через поддержку. Эта редакция не запускает подписок и не утверждает, что канал рассылки настроен.",
                 "Before enabling news or marketing campaigns, define separate voluntary channel selection, purpose and opt-out. Reading a document, registering or leaving a field blank is not mailing consent. If such messages are enabled, provide a simple opt-out; support can also receive opt-out requests. This edition enables no subscriptions and does not claim that a newsletter channel is configured."),
            ),
        ),
        ("commerce", "data", "gdpr", "eprivacy"),
    ),
)
BY_SLUG = {doc.slug: doc for doc in DOCUMENTS}
