# Схема базы данных

Карта связей между таблицами из [`backend/app/models/`](../backend/app/models/)
(файл на таблицу; снаружи импортируется как один пакет).
Единственный источник правды — сами модули моделей; этот документ объясняет
**почему** связи устроены именно так, и должен обновляться вместе с ними.

## Диаграмма

```mermaid
erDiagram
    users ||--o{ charts  : "CASCADE"
    users ||--o{ reports : "CASCADE (денормализация)"
    users ||--o{ orders  : "RESTRICT"
    users ||--o{ events  : "SET NULL"
    users ||--o{ pairs   : "CASCADE (инициатор)"
    users ||--o| bot_dialogs : "CASCADE"
    users ||--o{ bot_comment_replies : "CASCADE"
    charts ||--o{ reports : "CASCADE"
    charts ||--o{ orders  : "SET NULL"
    charts ||--o| users   : "SET NULL (своя карта)"
    charts ||--o{ pairs   : "CASCADE (стороны A и B)"
    pairs ||--o{ reports  : "CASCADE"
    pairs ||--o{ orders   : "SET NULL"

    users {
        bigint   id PK
        enum     platform  "tg / vk / web — UQ вместе с external_id"
        varchar  external_id
        varchar  name          "как назвался сам"
        varchar  platform_username
        varchar  source        "канал привлечения, ставится один раз"
        bigint   primary_chart_id FK "своя карта: по ней знак для рассылки"
        varchar  sun_sign      "знак без карты: запасной для рассылки"
        bool     is_tester
        bool     subscribed
        timestamptz vk_messages_allowed_at "разрешил писать от сообщества"
        timestamptz bot_blocked_at "заблокировал бота"
        timestamptz last_seen_at   "не чаще раза в 6 часов"
        timestamptz created_at
        timestamptz deleted_at     "soft-delete: ПД стёрты"
    }

    charts {
        bigint   id PK
        varchar  token UK      "публичный адрес /r/<token>, 24 сл. байта"
        varchar  person_name   "чья карта, необязательно; в промпт НЕ идёт"
        bigint   user_id FK
        timestamp birth_local  "БЕЗ таймзоны — локальные часы"
        bool     time_known    "нет времени → 12:00, домов нет"
        varchar  place_name    "только для показа человеку"
        float    lat
        float    lon
        varchar  tz            "IANA-имя, не смещение"
        varchar  input_hash    "UQ вместе с user_id"
        jsonb    calc          "natal / matrix / eastern"
        varchar  calc_version
        timestamptz created_at
    }

    pairs {
        bigint   id PK
        varchar  token UK      "публичный адрес пары; владельца проверяем"
        bigint   user_id FK    "инициатор, сторона A — его"
        bigint   chart_a_id FK "«моя» карта"
        bigint   chart_b_id FK "nullable: NULL, пока ждём партнёра"
        enum     kind          "romance / family"
        varchar  inviter_label "как назвать инициатора партнёру"
        jsonb    calc          "выход compute_synastry; NULL без стороны B"
        varchar  calc_version  "версия синастрии, своя от charts"
        varchar  invite_token UK "по смыслу пароль, в логи не пишем"
        timestamptz invite_expires_at
        timestamptz invite_used_at "когда партнёр пришёл — мера виральности"
        timestamptz created_at
    }

    reports {
        bigint   id PK
        bigint   chart_id FK "UQ: chart_id + type + prompt_version, WHERE pair_id IS NULL"
        bigint   pair_id FK  "nullable; UQ: pair_id + type + prompt_version"
        bigint   user_id FK  "IDX: user_id + type — лимит бесплатных"
        enum     type
        varchar  prompt_version
        text     text
        varchar  model
        float    temperature
        int      tokens_prompt
        int      tokens_completion
        int      tokens_cached
        timestamptz created_at
    }

    orders {
        bigint   id PK
        varchar  token UK "публичный адрес /pay/<token>"
        bigint   user_id FK
        bigint   chart_id FK "nullable; у парного заказа — карта-якорь"
        bigint   pair_id FK  "nullable: за какую пару заплачено"
        enum     report_type
        int      amount "в КОПЕЙКАХ"
        enum     status "pending/paid/canceled/refunded"
        varchar  provider_payment_id UK "защита от двойного вебхука"
        varchar  confirmation_url
        jsonb    provider_data "сырое уведомление ЮKassa"
        timestamptz created_at
        timestamptz paid_at
        text     draft_text "nullable; черновик VIP/2027, после отправки — отправленный текст/JSON"
        text     draft_candidate "nullable; вариант LLM, ждёт принять/отказаться"
        timestamptz delivered_at "nullable; VIP/2027 отправлен в личку"
        enum     client_gender "nullable; female/male, VIP/2027 — для рода в тексте"
        jsonb    pair_data "nullable; партнёр заказа vip_pair: ref, данные рождения, имя, натал, тизер"
        jsonb    forecast_data "nullable; заказ forecast_2027: is_gift, ref, gift_from, recipient, calc"
        bytea    forecast_pdf "nullable, deferred; байты собранного 10-стр. PDF для forecast_2027"
    }

    events {
        bigint   id PK
        varchar  name    "IDX: name + ts — воронка"
        bigint   user_id FK "nullable; IDX: user_id + ts — путь человека"
        jsonb    props   "БЕЗ персональных данных"
        timestamptz ts
    }

    posts {
        bigint   id PK
        enum     kind          "daily_sky / sign_lines / daily_horoscope / monthly_horoscope / astro_event / заготовки"
        date     target_date   "СУТКИ по Москве, не момент"
        varchar  event_key     "UQ: kind + target_date + event_key + prompt_version"
        varchar  prompt_version
        text     title         "nullable: у гороскопа заголовка нет"
        text     text          "ответ модели как есть (JSON)"
        varchar  model
        float    temperature
        int      tokens_prompt
        int      tokens_completion
        int      tokens_cached
        timestamptz created_at
    }

    bot_dialogs {
        bigint   user_id PK_FK "1:1 с users — шаг FSM бота"
        varchar  state         "idle / natal_date / …"
        jsonb    data          "черновик ввода; уходит CASCADE"
        timestamptz paused_until  "бот молчит на свободный текст; «стоп» владельца"
        timestamptz menu_shown_at "последнее приветствие меню"
        timestamptz updated_at
    }

    bot_events_seen {
        varchar  event_id PK   "id события Callback API"
        timestamptz created_at
    }

    bot_comment_replies {
        bigint   user_id FK    "PK вместе с post_id"
        bigint   post_id       "id поста VK на стене, не наша posts"
        timestamptz created_at
    }
```

`posts` и `bot_events_seen` в диаграмме стоят особняком: связей у них нет
ни с кем. Пост сообщества не принадлежит ни человеку, ни карте; `event_id`
приходит от VK и ни на что у нас не ссылается.

## Связи по одной

| Откуда → куда | Кардинальность | ondelete | Зачем именно так |
|---|---|---|---|
| `charts.user_id` → `users.id` | 1 : N | **CASCADE** | Персональные данные (дата и место рождения) живут только здесь — «удалить мои данные» = снести charts |
| `reports.chart_id` → `charts.id` | 1 : N | **CASCADE** | Текст разбора без карты бессмыслен |
| `reports.user_id` → `users.id` | 1 : N | **CASCADE** | Денормализация ради `COUNT(user_id, type)` — проверка лимита бесплатных без джойна с charts |
| `orders.user_id` → `users.id` | 1 : N | **RESTRICT** | Заказ переживает пользователя: историю платежей стирать нельзя |
| `orders.chart_id` → `charts.id` | 1 : N, nullable | **SET NULL** | Карту человек вправе удалить, заказ — нет. Компромисс: заказ остаётся, но без ссылки на данные рождения |
| `pairs.user_id` → `users.id` | 1 : N | **CASCADE** | Пара принадлежит инициатору; в её `calc` производные от данных рождения обоих |
| `pairs.chart_a_id` → `charts.id` | 1 : N | **CASCADE** | Сторона «я». Удалили карту — пары с ней хранить нельзя, это те же персональные данные |
| `pairs.chart_b_id` → `charts.id` | 1 : N, nullable | **CASCADE** | Сторона «партнёр». NULL, пока не пришёл по инвайту; карта в любом случае принадлежит инициатору |
| `reports.pair_id` → `pairs.id` | 1 : N, nullable | **CASCADE** | Текст парного разбора без пары бессмыслен и содержит данные обоих |
| `orders.pair_id` → `pairs.id` | 1 : N, nullable | **SET NULL** | Та же развилка, что у `orders.chart_id`: пару удалить можно, денежный факт — нет |
| `events.user_id` → `users.id` | 1 : N, nullable | **SET NULL** | Событие обезличивается, но вчерашняя воронка не меняется задним числом. Relationship в ORM намеренно нет: событий тысячи, нужны они агрегатами |
| `bot_dialogs.user_id` → `users.id` | 1 : 1 | **CASCADE** | Шаг FSM и черновик ввода — только про этого человека; удалили пользователя — диалог некому продолжать. PK = `user_id`, отдельного id нет. Relationship в ORM нет, как у events |
| `bot_comment_replies.user_id` → `users.id` | 1 : N | **CASCADE** | Антиспам «уже ответили в комментарии»: без пользователя строка бессмысленна. `post_id` — id поста VK, FK на нашу `posts` нет. **Таблица пустая и кодом не используется**: отвечать под комментарием ключ сообщества не может (ошибка 15 у `wall.createComment`), оставлена на случай ключа с правом «стена» |
| `users.primary_chart_id` → `charts.id` | 1 : 1, nullable | **SET NULL** | Какая из карт — собственная карта человека: по её знаку Солнца идёт рассылка. Удаление карты гасит признак, но не уносит пользователя. Единственный ключ, направленный от `users` наружу, — отсюда цикл в схеме |

## Как это работает в жизни — поток данных

```
1. Первое касание
   бот / Mini App ──► users (platform + external_id)      ──► events "start"

2. Ввод даты рождения
   geo.py + natal.py ──► charts (input_hash, calc JSONB)   ──► events "birth_entered"
   ▲ повтор с теми же данными → UQ (user_id, input_hash) вернёт ту же строку

3. Бесплатный разбор
   COUNT reports WHERE (user_id, type = free_natal) < лимит?
        └─ ищем reports по (chart_id, type, prompt_version)
             ├─ нашли  → отдаём текст, DeepSeek не трогаем
             └─ нет    → LLM ──► reports (+ токены, модель, temperature)

4. Пейволл
   orders (PENDING, token, amount) ──► ссылка site/pay/<token> ──► ЮKassa
                                                                     │
5. Вебхук ЮKassa ──► поиск по provider_payment_id ──► status = PAID, paid_at
                                                                     │
6. Разблокировка ──► reports (full_natal) по order.chart_id + order.report_type
```

Ветка совместимости пристраивается сбоку, шагами 2 и 3 переиспользуя те же
таблицы:

```
2'. Сборка пары
    своя карта + карта партнёра ──► pairs (chart_a_id, chart_b_id, kind)
    ▲ партнёра либо вводит инициатор сам (это обычная строка charts в его
      аккаунте), либо тот приходит по invite_token — тогда chart_b_id
      заполняется одним UPDATE ... WHERE chart_b_id IS NULL

3'. Тизер и платный разбор
    ищем reports по (pair_id, type, prompt_version) — chart_id при этом
    заполнен картой инициатора, но в адресе кеша не участвует
```

## Уникальность и индексы

| Таблица | Ограничение / индекс | Что защищает или ускоряет |
|---|---|---|
| `users` | UQ `(platform, external_id)` | 12345 в Telegram и 12345 во ВКонтакте — разные люди |
| `charts` | UQ `(user_id, input_hash)` | «Посчитай ещё раз» не плодит дубли карт (а с ними — лишние походы в LLM) |
| `charts` | UQ `token` | Ссылка `/r/<token>` на разбор: по соседнему id читалась бы чужая дата и место рождения |
| `reports` | UQ `(chart_id, type, prompt_version)` **WHERE pair_id IS NULL** | Адрес кеша обычного разбора: один текст на карту + продукт + версию промпта |
| `reports` | UQ `(pair_id, type, prompt_version)` **WHERE pair_id IS NOT NULL** | То же для совместимости, где адрес — пара, а не карта. Почему двумя частичными, а не одним общим — ниже, в «Местах, где схема неочевидна» |
| `reports` | IDX `(user_id, type)` | `COUNT` перед каждым разбором — иначе полный проход по таблице |
| `orders` | UQ `token` | Публичная ссылка, которую нельзя подобрать перебором соседнего id |
| `orders` | UQ `provider_payment_id` | ЮKassa повторяет вебхук, пока не получит 200 — защита от двойного зачисления |
| `orders` | IDX `(user_id, status)` | «Мои покупки» и «кто из них платил» |
| `orders` | UQ `(user_id, chart_id, report_type)` **WHERE status='pending' AND pair_id IS NULL** | Ждущий оплаты заказ на товар только один: два одновременных нажатия «купить» иначе заводят два заказа и два платежа в ЮKassa. Частичный намеренно — оплаченных и отменённых на ту же тройку бывает сколько угодно, это история покупок |
| `orders` | UQ `(user_id, pair_id, report_type)` **WHERE status='pending' AND pair_id IS NOT NULL** | То же для пар. Без разделения по `pair_id` два ожидающих заказа на разные пары с общей картой-якорем упирались бы друг в друга, и это выглядело бы как молчащая кнопка «купить» |
| `pairs` | UQ `token`, UQ `invite_token` | Публичный адрес пары и приглашение; второй по смыслу пароль, подбор перебором исключён 24 случайными байтами |
| `pairs` | UQ `(user_id, chart_a_id, chart_b_id, kind)` **WHERE chart_b_id IS NOT NULL** | Дедуп собранной пары. Частичный — незавершённых инвайтов на одну карту законно бывает несколько (позвали двоих). `kind` в ключе, потому что он идёт в промпт: без него смена «романтика» → «работа» молча вернула бы прежний текст из кеша |
| `pairs` | IDX `(user_id)` | Список «мои пары» на экране совместимости |
| `events` | IDX `(name, ts)` | Воронка: сколько раз случилось событие X за неделю |
| `events` | IDX `(user_id, ts)` | Путь одного человека — для поддержки и разбора отвала |
| `posts` | UQ `(kind, target_date, event_key, prompt_version)` | Адрес кеша: повторный прогон генератора не платит DeepSeek за уже написанный текст. Своего индекса под чтение недели нет намеренно — при двухмесячном хранении в таблице порядка сотни строк |
| `bot_dialogs` | PK `user_id` | Один активный диалог на человека: два параллельных FSM не заведёшь |
| `bot_events_seen` | PK `event_id` | Повтор Callback от VK не обрабатывается второй раз (`INSERT … ON CONFLICT DO NOTHING`) |
| `bot_comment_replies` | PK `(user_id, post_id)` | Под одним постом стены — не больше одного ответа-ссылки одному человеку (таблица не используется) |

Внешний ключ в Postgres индекс сам по себе **не** создаёт — те индексы, что нужны, заведены явно.

## Места, где схема неочевидна

**`bot_dialogs.data` может держать черновик даты и города**, пока человек
проходит сценарий «КАРТА», а также данные последней карты (`last`) и
сообщение, на котором человека остановила просьба подписаться (`gate`). Это не архив персональных данных и не второй
`charts`: строка живёт ровно пока нужен шаг FSM и уходит CASCADE вместе с
пользователем. В логи `data` и текст сообщений не пишем — правило из
`CLAUDE.md` и `docs/vk-bot-plan.md`.

**`bot_events_seen` чистится отдельно от диалога.** События Callback не
привязаны к `users`: это защита инфраструктуры от ретраев VK. Старые
`event_id` можно выкидывать (ориентир — старше 7 дней), на разборы и оплату
это не влияет.

**`reports` висит на двух родителях сразу** (`chart_id` и `user_id`). Это не ошибка
нормализации, а осознанный дубль: владельца видно и через `charts`, но самый частый
запрос сервиса — «сколько бесплатных разборов этого типа человек уже получил» — должен
быть одним `COUNT` по индексу `(user_id, type)`, а не джойном на каждое сообщение боту.

**`pairs` — это «расчёт», как `charts`, а не «второй chart_id у отчёта».** Соблазн
был обойтись колонкой `reports.partner_chart_id`, и он ломается о Postgres: два
`NULL` в UNIQUE не равны, поэтому ключ `(chart_id, partner_chart_id, type, version)`
снял бы защиту от дублей **со всех существующих натальных отчётов** — а на ней
держится главное правило «за один текст платим один раз». Отсюда два частичных
индекса вместо одного общего. Расчёту пары вдобавок негде было бы жить:
`charts.calc` дедуплицируется по данным одного человека, `reports` хранит текст.

Отдельная таблица `pair_reports` отвергнута по другой причине: это второй кеш,
второй замок от двойной генерации, второй счётчик дневного потолка и второй
`sections()`. Через полгода одна копия получила бы починку, а вторая нет; вдобавок
`count_generated_last_day()` считает строки `reports` — потолок расходов молча
перестал бы видеть половину трат.

**`reports.chart_id` у парного отчёта остаётся NOT NULL и хранит карту
инициатора.** Это якорь, а не адрес кеша: на нём держатся денормализованный
`user_id`, каскадное удаление и дневной потолок трат. Адрес же — `pair_id`.
Прямое следствие: `has_paid`, не различающий пары, отдал бы купившему «я + Маша»
разбор «я + Лена» бесплатно — карта-якорь та же, тип тот же.

**`pairs.chart_b_id` nullable, а не отдельная таблица `invites`.** Пара без второй
стороны — то же самое, что заказ в статусе `pending`. Приход партнёра тогда
становится одним `UPDATE ... WHERE chart_b_id IS NULL`, и гонка «открыл ссылку в
двух вкладках» закрывается базой, а не кодом. Стороны не нормализуются и не
сортируются: A — «я», B — «партнёр», текст асимметричен («его Сатурн на её Луне»
и наоборот — разные сюжеты), склейка сделала бы стороны неразличимыми.

**`pairs.inviter_label` — не копия `charts.person_name`.** Имя карты человек вводил
про себя и для себя; показать его третьему лицу на анонимном экране приглашения —
утечка персональных данных. Поэтому отдельное поле «как тебя назвать партнёру»,
которое человек заполняет, зная, что его увидят.

**`orders.report_type` и `reports.type` — один и тот же enum `ReportType`**, но связи
между строками нет. Стыковка логическая: после оплаты сервис ищет (или генерирует)
отчёт с этим типом для `order.chart_id` — или для `order.pair_id`, если заказ
парный. Отсюда же грабли: CHECK на этот enum физически существует в **двух**
таблицах, и забытая `orders` молчит до первой продажи пары, то есть до момента
с деньгами в руках (миграция `d7a5c31fb904` правит оба). Работает, пока один
заказ = один отчёт;
под комплект за 890 ₽ понадобится отдельная таблица позиций заказа — денежные данные
должны оставаться проверяемыми внешними ключами, а не свободным JSON.

**VIP-заказ (`report_type = vip_natal`) после оплаты отчёт не генерирует.**
«В работе» — это `status = paid` и `delivered_at IS NULL`, отдельного статуса нет:
`OrderStatus` описывает деньги, а не работу владельца, и смешивать их значит
ломать проверки «оплачено ли». Черновик лежит в `orders.draft_text`, а не в
`reports`: строка `reports` для карты открывает текст в приложении, и черновик
`vip_natal` стал бы виден клиенту до правки. На «Готово» текст уходит в личку и
проставляется `delivered_at`; строки в `reports` нет и после отправки — копию в
приложении отложили (docs/sales-policy.md, шаг 8), отправленный текст остаётся в
`draft_text`. Вариант от DeepSeek, ждущий решения владельца, лежит в
`draft_candidate`: `draft_text` до «Принять» не трогаем, сравнивать надо со
старым. Пол клиента
(`client_gender`) хранится в заказе, а не в `charts`: он нужен только
VIP-промптам (черновик, правка, ответ клиенту), и колонка в `charts`
касалась бы всех карт приложения ради одного сценария.

**Заказ пары из бота (`report_type = vip_pair`) живёт по тем же правилам,
а партнёр — только в `orders.pair_data`.** Ни `users`, ни `charts`, ни
`pairs` под него не заводятся, `pair_id` у такого заказа NULL, `chart_id` —
карта клиента. В `pair_data`: `ref` (откуда человек вошёл в ПАРУ), `date`,
`time`, `time_known`, `place`, `place_known`, `name` и `natal` — посчитанный
натал партнёра той же формы, что `charts.calc["natal"]`; у пришедших через
бесплатный тизер ещё `teaser` — `{text, contacts: {strong, spark}, version}`:
что клиент видел до покупки и по каким контактам написан каждый пункт (идёт
в промпт `vip_pair` и на карточку заказа). Синастрия не
хранится, считается по требованию. Ждущий заказ пары у человека один —
держит его тот же `uq_orders_one_pending` (тройка `user_id, chart_id,
report_type` при `pair_id IS NULL`); новая пара с другим партнёром
переписывает `pair_data` ждущего и сбрасывает черновик. Оплаченность
сверяется по партнёру (дата, время, координаты места), а не по карте
клиента. Колонка JSONB, а не таблица: партнёр — не пользователь и не
адрес кеша, читает его один сервис (`services/vip_pair.py`). Почему тип, а
не флаг на `pair_full`, — [vk-bot-plan.md](vk-bot-plan.md), раздел «ПАРА».

**Личный прогноз на 2027 год (`report_type = forecast_2027`) живёт по тем же
правилам ручной вычитки, а анкета получателя, расчёт и PDF хранятся в заказе.**
Строки в `reports` нет; редактируемый JSON-черновик и вариант от LLM лежат в
`draft_text` и `draft_candidate`. В `orders.forecast_data` (`JSONB`) хранятся
`is_gift`, `ref`, `gift_from`, `recipient` (`name`, `gender`, `date`, `time`,
`time_known`, `place`) и детерминированный расчёт `calc`. Для подарка
(`is_gift = true`) карта получателя **не** пишется в `charts` покупателя
(`chart_id` остаётся `NULL` или прежняя своя карта покупателя): иначе для
нового пользователя `charts.create_chart` записала бы чужую карту в
`users.primary_chart_id` и переключила бы ему знак утренней рассылки. Проверка
«уже оплачено» сверяет ключ получателя из `forecast_data`, чтобы один клиент
мог купить прогноз и себе, и нескольким друзьям в подарок. Готовый 10-страничный
PDF (~300–500 КБ) лежит в `orders.forecast_pdf` (`BYTEA`), потому что у
контейнера `api` нет постоянного volume (пересборка стирает диск), а база
регулярно уходит в бэкапы `deploy/backup-db.sh`. В ORM колонка помечена
`deferred=True`, чтобы списочные `SELECT Order` в админке не тянули PDF в
память. Подробнее — [forecast-2027-plan.md](forecast-2027-plan.md).

**Оценка тестера живёт в `events`, а не в своей таблице** — и джойнится по
`props->>'report_id'`. Ключ именно отчёт, а не пара (карта, тип): оценивают
конкретную редакцию текста, и после бампа `VERSION` старые звёзды не должны
переезжать на новый разбор. Отсюда следствие для админки: события `feedback`,
записанные до появления `report_id` в `props`, в сводку оценок не попадают —
восстанавливать их по (chart_id, type) значит приписывать оценку тексту,
которого человек не видел. Отдельной таблицы нет намеренно: `props` JSONB
избавляет от миграции на каждое новое поле анкеты, а оценок за всю обкатку —
сотни, не миллионы. Персональных данных в `props` по-прежнему нет.

**`users.vk_messages_allowed_at` — единственная копия данных, которых больше
нигде нет.** VK не отдаёт через API список разрешивших писать сообществу
(проверено 2026-08-20, см.
[astro-context.md](astro-context.md), «Контур сообщества VK»): не записали в
момент нажатия — потеряли
навсегда. Поэтому колонка, а не вычисление на лету, и поэтому же откат
миграции `19a9fbdcd7a4` невосстановим. Время, а не флаг, — первая дата
показывает конверсию экрана подписки, ради которой Mini App теперь и
существует. `NULL` значит «не разрешал или отозвал».

Отписка живёт в соседней колонке `subscribed`, и это разделение обязательное:
кнопка «не присылать» гасит её, а `vk_messages_allowed_at` не трогает вовсе —
иначе каждое нажатие уничтожало бы невосстановимую запись. Стереть разрешение
имеют право только настоящие отзывы: событие `message_deny` и ошибка 901 при
отправке. Рассылка проверяет обе колонки сразу
([astro-context.md](astro-context.md), «Контур сообщества VK»).

**`users.primary_chart_id` замыкает цикл `users → charts → users`, и цена
этого — обязательный `foreign_keys` в связях ORM.** Схема цикл переносит
спокойно (колонка nullable), а SQLAlchemy — нет: после второго ключа между
теми же таблицами она перестаёт понимать, по какому строить `User.charts` и
`Chart.user`, и падает `AmbiguousForeignKeysError` на первом же запросе к
пользователю. Лечится указанием `foreign_keys` в обеих связях (проверено
2026-08-25, миграция `b125c0bdeff7`). По той же причине у самой колонки
`relationship` нет вовсе: он потребовал бы `post_update`, то есть лишнего
UPDATE при создании каждой карты, а объект карты в этом месте не нужен —
знак Солнца достаётся запросом из `calc`.

**`users.sun_sign` — второй источник знака, и он всегда младше карты.**
Заполняет его короткий путь «дата → знак» с экрана гороскопа
([astro-context.md](astro-context.md), «Знак для рассылки — без карты»).
Рассылка берёт знак из `primary_chart_id`, а к колонке обращается, только
если карты нет. Поэтому при создании карты колонку не чистят и не
синхронизируют: как только карта появилась, поле перестаёт что-либо значить.
Значения — русские строки из `astro_core.natal.SIGNS_RU`, те же, что лежат в
`calc` и в разборе гороскопа дня: переходник не нужен. Над ними стоит CHECK
на двенадцать значений: для знака с опечаткой рассылка не находит письма и
молча пропускает человека, а база такую строку просто не примет.

**`posts` не связана ни с кем, и это не упущение.** Пост сообщества ничей:
`reports` под него не подходит именно потому, что там `chart_id` и `user_id`
объявлены NOT NULL. Отсюда же отсутствие каскадов — удалять вместе с
пользователем нечего.

**Событие входит в адрес поста наравне с датой.** Первая версия ключа была
`(kind, target_date, prompt_version)`, и она молча запрещала два поста-события
в сутки — то есть устройство базы решало за редактуру, сколько выходит
постов. А дни с двумя разными поводами реальны: 30.06.2026 это и полнолуние,
и вход Юпитера в знак, причём второе бывает раз в год, а первое двенадцать.
`event_key` («solar_eclipse», «ingress:Jupiter», «aspect:Jupiter:Saturn:square»)
собирает `services/content.py`; участники обязательны там, где событий вида
бывает несколько в сутки — Меркурий и Венера входят в знак в один день
регулярно. Ключи проверены на всём 2026 годе: совпадений внутри суток нет.

**`posts.event_key` — пустая строка, а не `NULL`.** У гороскопа дня события
нет, и `NULL` напрашивается сам собой, но в уникальном индексе Postgres два
`NULL` считаются разными значениями: второй гороскоп на ту же дату записался
бы рядом с первым, обойдя защиту от повторной оплаты. Ловушка тихая — ошибка
всплыла бы счётом от DeepSeek, а не падением.

**`posts.target_date` — `date`, а не `timestamptz`**, второе (после
`charts.birth_local`) исключение из правила «все времена в UTC». Пост
адресован суткам по Москве («гороскоп на 23 августа»), а не моменту; хранить
момент значило бы пересчитывать зону при каждом чтении и однажды сдвинуть
пост на сутки — типовая ошибка чужих астропабликов.

**Чего в `posts` нет:** статуса (`draft`/`approved`/`published`) и `vk_post_id`
из первоначального плана. Публикация ручная, через отложку VK — `wall.post`
групповым ключом не вызывается (проверено 2026-08-20), — и факт публикации
это действие человека в окне браузера, заполнять такие колонки нечем.
Появятся вместе с правом `wall`, если его выдадут.

**RESTRICT на `orders` фактически блокирует `DELETE FROM users`.** То есть каскад
`users → charts` сработает только у неплатившего. У платившего сценарий «удалить мои
данные» — это не удаление строки, а:

1. `users.deleted_at = now()`, `name = NULL`, `platform_username = NULL`
   (имя и фамилия из профиля VK), `sun_sign = NULL`;
2. отдельный `DELETE FROM charts WHERE user_id = ...` — уносит все персональные данные
   и каскадом `reports` и `pairs` (а с парами — и парные отчёты). Пары сносятся даже
   тогда, когда удалена всего одна из двух карт: в `pairs.calc` лежат производные от
   даты и места рождения обоих;
3. в заказы этого человека прилетает `chart_id = NULL` и `pair_id = NULL` (SET NULL) —
   сами заказы целы;
4. `UPDATE orders SET pair_data = NULL, forecast_data = NULL, forecast_pdf = NULL,
   draft_text = NULL, draft_candidate = NULL WHERE user_id = ...` — каскады этого
   не сделают: в `pair_data` и `forecast_data` лежат дата, место и имя человека,
   в `draft_text`/`draft_candidate` и `forecast_pdf` — персональный текст и PDF.
   Функции удаления в коде нет, шаг ручной, как и остальные.

Строка `users` остаётся ещё и потому, что регистрации у нас нет: вернувшийся человек
придёт с той же парой `(platform, external_id)` и упёрся бы в конфликт уникальности.
Вернулся — снимаем `deleted_at`.

## Про ORM-связи

У всех relationship стоит `lazy="raise_on_sql"`. Это защита от главной ловушки
async-SQLAlchemy: обычная ленивая связь при первом обращении молча уходит в базу,
а в async это запрещено и падает `MissingGreenlet` где-нибудь в шаблоне ответа.
С этим режимом доступ разрешён, только если связь загружена явно через `selectinload`,
иначе — понятная ошибка сразу.

`passive_deletes=True` означает «за каскад отвечает база, а не Python»: SQLAlchemy
не тянет дочерние строки в память, чтобы гасить их по одной.
