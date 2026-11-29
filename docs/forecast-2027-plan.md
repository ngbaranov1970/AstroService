# План внедрения продукта «Личный прогноз на 2027 год» (PDF, 10 страниц)

## Цель и контекст

Внедрить в `AstroService` новый платный продукт с ручной вычиткой владельцем — **«Личный прогноз на 2027 год»** (персональный 10-страничный PDF формата A4 `210×297 мм`, mobile-first вёрстка под смартфон и печать в подарок).

Ключевые параметры из технического брифа (`/home/nikolai/Документы/Astro/Гороскоп 2027/handoff_astroservice.md`):
- **Цена и срок:** ранняя цена **490 ₽** (далее **690 ₽** — переключается через `.env` без правки кода), готовность **до 24 часов** после оплаты.
- **Точки входа в VK-боте:** кнопка главного меню `«✨ Прогноз на 2027»`, ссылка меню сообщества `?ref=menu_2027`, кодовое слово `2027` (в личке и комментариях).
- **Витрина в боте:** вместо текстового тизера — 3 картинки-превью (Обложка, «Линия года», «Календарь») + один статичный полноценный 10-страничный PDF-образец на вымышленный женский профиль (например, «Елена · Лев» с обложкой Льва, файл `Образец_Прогноз_2027_Звездочет.pdf`, без штампа «ОБРАЗЕЦ» — отдельный 5-страничный генератор не нужен) + цена и две ветки оформления: **«Для себя»** (с подхватом существующей карты) и **«В подарок»** (данные получателя + опциональная подпись `gift_from` на обложке, доставка PDF в личку заказчику).
- **Производственный цикл:** предоплата ЮKassa на `astrozvezdochet.ru` (`/pay/order/<token>`) → уведомление клиенту и владельцу → генерация и вычитка структурированного JSON-черновика в `/admin/vip/{id}` → сборка и визуальный предпросмотр PDF → отправка PDF-документа в личку VK с бонусом «2–3 вопроса по прогнозу».

---

## Архитектурные решения

### 1. Имя типа в `ReportType` и лимит `VARCHAR(16)`
В [`backend/app/models/order.py`](../backend/app/models/order.py) и [`backend/app/models/report.py`](../backend/app/models/report.py) колонки `report_type` / `type` объявлены с `length=16`. Значение `ReportType.FORECAST_2027 = "forecast_2027"` (13 символов) укладывается в `VARCHAR(16)` без `ALTER COLUMN TYPE` — в миграции достаточно обновить оба `CHECK`-ограничения (`ck_orders_report_type`, `ck_reports_report_type`) по образцу [`d2e7b9a4c6f1_orders_vip_pair.py`](../backend/alembic/versions/d2e7b9a4c6f1_orders_vip_pair.py).

### 2. Изоляция подарочных заказов от `charts` покупателя и витрины оплаты
- В ветке **«Для себя»** создаём/находим `Chart` покупателя через `charts.create_chart` и кладём `order.chart_id = chart.id`.
- В ветке **«В подарок»** **нельзя** вызывать `charts.create_chart(user_id=buyer.id, ...)`: у нового пользователя первая карта автоматически записывается в `users.primary_chart_id` ([`backend/app/services/charts.py`](../backend/app/services/charts.py)) и переключила бы ему знак утренней рассылки на знак именинника. Поэтому все данные получателя, `gift_from` и `calc` хранятся в `orders.forecast_data` (`JSONB`, по аналогии с `orders.pair_data` у `vip_pair`), а `order.chart_id` у подарка остаётся `None` (либо `user.primary_chart_id`, если своя карта уже была).
- Проверка «уже оплачено» (`find_paid`) сверяет ключ получателя `(date, time_known, time, lat, lon)` из `forecast_data`, чтобы клиент мог купить прогноз **и себе, и нескольким друзьям в подарок** подряд.
- На неавторизованной странице `/pay/order/<token>` ([`backend/app/web/templates/pay.html`](../backend/app/web/templates/pay.html)) для подарочного заказа скрываем дату и город рождения третьего лица (152-ФЗ, аналогично `vip_pair`).

### 3. Хранение собранного PDF, исправления прототипов и шрифты в Docker
- **Хранение PDF:** в [`docker-compose.yml`](../docker-compose.yml) у контейнера `api` нет постоянного volume (диск контейнера стирается при каждом `docker compose up -d --build`). Собранный PDF (~300–500 КБ) хранится в `orders.forecast_pdf` (`BYTEA` с `deferred=True` в SQLAlchemy — в списках `/admin/vip` не грузится в память, переживает пересборку контейнера и автоматически попадает в `deploy/backup-db.sh`).
- **Соляр и исторические таймзоны:** в прототипе `calc_2027.py` поиск Соляра зашит на `2–6 августа` и город `Касимов`. При переносе в `astro_core/forecast_2027.py` окно поиска Соляра строится динамически вокруг месяца и дня рождения клиента (`±3..4 суток` с безопасной обработкой `29 февраля` в невисокосном 2027 году), а таймзона момента рождения берётся историческая через `ZoneInfo(tz)`.
- **Перехват `?ref=menu_2027`:** в [`backend/app/chatbot/router.py`](../backend/app/chatbot/router.py) переход по `vk.me/...?ref=menu_2027` с нажатием кнопки VK «Начать» раньше уходил в `_is_reset` и терял `ref`. В Коммите 5 добавляется приоритетный перехват `incoming.ref == "menu_2027"` до обычного приветствия.
- **Шрифты в Docker:** вместо пакета `fonts-noto-extra` (~500 МБ) нужные OFL-начертания `NotoSerifDisplay-*.ttf` и `OpenSans-*.ttf` (~2 МБ) кладутся в [`backend/app/assets/fonts/`](../backend/app/assets/fonts) и регистрируются через `fontconfig` (`fc-cache -f`) в `Dockerfile` — одинаковый перенос строк на хосте и в контейнере.

---

## Архитектура и поток данных

```mermaid
flowchart LR
    subgraph VK["ВКонтакте"]
        U["Клиент в личке VK\n(кнопка / ?ref=menu_2027 / «2027»)"]
        VKDoc["docs.getMessagesUploadServer\n+ messages.send (doc)"]
    end

    subgraph Bot["app/chatbot/ (без импортов app/vk)"]
        Show["Витрина: 3 PNG + 10-стр. PDF-образец"]
        Branch["«Для себя» / «В подарок»\nсбор данных + gift_from"]
    end

    subgraph Core["Сервисы и расчёт"]
        AC["astro_core/forecast_2027.py\n(has_birth_time True/False)"]
        FS["services/forecast_2027.py\nOrder + forecast_data JSONB"]
        Pay["web/routes/pay.py\n/pay/order/<token> + ЮKassa"]
    end

    subgraph Admin["/admin/vip/{id}"]
        LLM["llm/prompts/forecast_2027.py\nPydantic + анти-жаргон"]
        PDF["services/forecast_2027_pdf.py\nSVG → rsvg-convert → gs"]
    end

    U --> Show --> Branch --> AC --> FS --> Pay
    Pay -- "webhook paid" --> Admin
    Admin --> LLM --> PDF --> VKDoc --> U
```

---

## Пошаговый план разработки («1 задача — 1 коммит»)

### Коммит 1. БД, модели и миграция Alembic (`forecast_2027`)

Расширяем перечисление продуктов и таблицу `orders` для хранения входного профиля получателя, `gift_from`, детерминированного расчёта и собранного PDF.

- **[MODIFY] `backend/app/models/report.py`** — добавить `FORECAST_2027 = "forecast_2027"` в `ReportType`.
- **[MODIFY] `backend/app/models/order.py`** — добавить:
  - `forecast_data: Mapped[dict | None] = mapped_column(JSONB)` — `is_gift`, `ref`, `gift_from`, `recipient` (`name`, `gender`, `date`, `time`, `time_known`, `place`) и `calc`;
  - `forecast_pdf: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)` — байты проверенного 10-страничного PDF (не читается при обычных `SELECT Order` в таблицах админки).
  - Редактируемый JSON-черновик текстов и вариант от LLM хранятся в уже существующих `orders.draft_text` и `orders.draft_candidate` (форматированный JSON).
- **[NEW] `backend/alembic/versions/<rev>_orders_forecast_2027.py`** (`down_revision = 'a3f6c9e2b71d'`):
  - `upgrade()`: добавляет `forecast_data` (`JSONB`), `forecast_pdf` (`BYTEA`) и обновляет `CHECK` `ck_orders_report_type` и `ck_reports_report_type`, включая `'forecast_2027'`;
  - `downgrade()`: проверяет отсутствие не-`pending` заказов `'forecast_2027'`, удаляет `pending`-строки, возвращает старый `CHECK` и удаляет обе колонки.
- **[MODIFY] `docs/db-schema.md`** — документировать `forecast_2027`, структуру `orders.forecast_data`, `orders.forecast_pdf` и очистку ПДн при удалении пользователя.
- **Проверка коммита:** `alembic upgrade head` → `alembic downgrade -1` → `alembic upgrade head`, `uv run pytest backend/tests -q`, `uv run ruff check backend`.

---

### Коммит 2. Астроядро `backend/astro_core/forecast_2027.py` и золотые тесты

Переносим прототип `calc_2027.py` в чистое расчётное ядро без зависимостей от БД, FastAPI и VK, с поддержкой исторических таймзон и режима без времени рождения.

- **[NEW] `backend/astro_core/forecast_2027.py`**:
  - `compute_forecast_2027(birth_local, lat, lon, tz, *, city="", has_birth_time=True, year=2027) -> dict`.
  - Историческая таймзона через `ZoneInfo(tz)` → `UTC` → `swe.julday` (при `has_birth_time=False` время нормализуется к `12:00` местных суток).
  - `has_birth_time=True`: полный расчёт `natal` (планеты, `ASC`/`MC`/`DSC`/`IC`, куспиды Placidus), `sky_2027` (станции R/D и ингрессии с `@lru_cache` на год), `eclipses_2027` (с домами и попаданиями в натал), `transits_2027` (точные даты + активные окна медленных планет и Марса), `solar_return_2027` (динамическое окно поиска вокруг даты рождения в `year` с обработкой 29 февраля), `planet_houses_2027`, `monthly_curve_2027`.
  - `has_birth_time=False`: исключены `ASC`, `MC`, дома, `solar_return_2027 = None`, `planet_houses_2027 = None`; добавлен `moon_span` за сутки рождения; для Луны без времени рождения не выдаются ложные точные дни медленных аспектов; `monthly_curve_2027` считается только по планетам.
- **[NEW] `backend/tests/test_forecast_2027_core.py`**:
  - Золотая сверка на профиле `1970-08-04 01:00, Касимов, Europe/Moscow` с эталоном `calc_2027_kasimov_1970.json`;
  - Тесты `has_birth_time=False` (отсутствие `ASC`/`MC`/домов/Соляра);
  - Краевые даты рождения (`2020-02-29`, `01.01`, `31.12`).
- **Проверка коммита:** `uv run pytest backend/tests -q && uv run ruff check backend`.

---

### Коммит 3. PDF-генератор `forecast_2027_pdf`, шрифты, обложка и `Dockerfile`

Превращаем прототип `build_template.py` в потокобезопасный сервис рендера боевого 10-страничного PDF и упаковываем системные зависимости в Docker-образ (генераторы демо-образца и PNG-превью в коде не нужны — статические файлы витрины готовятся отдельно).

- **[NEW] Ассеты шрифтов и обложки**:
  - `backend/app/assets/forecast_2027/covers/leo.jpg` и `default.jpg` (временный fallback для остальных 11 знаков);
  - OFL-шрифты `NotoSerifDisplay` (`Regular`, `Italic`, `Medium`, `MediumItalic`, `SemiBold`, `Bold`) и `OpenSans` (`Regular`, `Medium`, `SemiBold`, `Bold`, `ExtraBold`) + лицензии в `backend/app/assets/fonts/`.
- **[MODIFY] `backend/Dockerfile`** — в рантайм-стадии установить `librsvg2-bin`, `ghostscript`, `fontconfig`, скопировать шрифты в `/usr/local/share/fonts/astro/` и выполнить `fc-cache -f`.
- **[NEW] `backend/app/services/forecast_2027_pdf/`** (пакет с публичным фасадом в `__init__.py` и тематическими подмодулями):
  - Сборка 10 SVG-страниц → `rsvg-convert -f pdf -w 210mm -h 297mm` → `gs -sDEVICE=pdfwrite` во временном каталоге `TemporaryDirectory` (`asyncio.to_thread` с таймаутами).
  - Динамическая Стр. 2: `chart_callouts` (3–4 бейджа с удержанием в границах карточки и адаптивным масштабом кривой) и `overview_pills` (3 плашки под графиком) из данных `profile`.
  - Обложка Стр. 1: скрытие времени при `has_birth_time=False` (`4 августа 1970  ·  Касимов  ·  Лев`), автоподбор кегля длинного имени, слот `gift_from`, выбор обложки по знаку Солнца с fallback на `default.jpg`.
  - Мягкий fallback вместо `assert`: расширенные ступени уменьшения кегля + усечение с `…` при экстремальном переполнении + `check_layout_warnings(profile) -> list[str]` для админки.
- **[NEW] `backend/tests/test_forecast_2027_pdf.py`** — все 4 комбинации `has_birth_time` × `gift_from`, мягкий fallback и предупреждения `check_layout_warnings` на переполненных текстах, интеграционный рендер 10-страничного PDF.
- **Проверка коммита:** `uv run pytest backend/tests -q && uv run ruff check backend`.

---

### Коммит 4. Конфиг LLM, промпт `forecast_2027` (Pydantic-схема) и сравнение моделей

Выносим настройки модели/провайдера 2027 в `.env`, создаём версионируемый промпт со строгой Pydantic-валидацией контракта JSON и подключаем сравнение DeepSeek / Claude / Gemini в CLI.

- **[MODIFY] `backend/app/config.py` и `backend/app/llm/client.py`**:
  - В `Settings`: `forecast_2027_price_rub: int = 490`, `forecast_2027_llm_model: str = "anthropic/claude-opus-5.5"`, опциональные `forecast_2027_llm_base_url: str | None = None` и `forecast_2027_llm_api_key: SecretStr | None = None`.
  - В `llm.chat(...)`: опциональные `base_url` и `api_key` поверх штатной маршрутизации DeepSeek / Polza.ai.
- **[NEW] `backend/app/llm/prompts/forecast_2027.py` и `forecast_2027_edit.py`**:
  - `VERSION = "forecast_2027_v1"`, словарь `MODELS` (Claude, Gemini, DeepSeek + модель из конфига), `MAX_TOKENS = 12000`.
  - Системный промпт: живой русский язык на «ты» по роду `client_gender`, опора строго на расчётные даты 2027 года, полный запрет астрологического жаргона в финальном тексте, запрет упоминать отсутствие времени рождения при `has_birth_time=False`.
  - Pydantic-схема `Forecast2027Content` (проверка структуры и длин всех карточек/календарей) + функция `check_draft` (детектор астрожаргона, оговорок про время и превышения длин). Метаданные обложки заполняет Python-код из заказа.
  - `forecast_2027_edit.py`: точечная правка JSON-черновика по просьбе владельца из админки.
- **[MODIFY] `backend/scripts/compare_models.py`** — поддержка `--prompt forecast_2027` и флага `--render-pdf` для очного сравнения PDF от DeepSeek, Claude и Gemini на одном расчёте.
- **[MODIFY] `backend/tests/test_prompts.py`** — тесты `build_user`, Pydantic-валидации и детектора жаргона.
- **Проверка коммита:** `uv run pytest backend/tests -q && uv run ruff check backend`.

---

### Коммит 5. Отправка документов в `app/vk/`, статичный образец и воронка бота `app/chatbot/`

Добавляем платформенно-независимую передачу документов и превью-картинок из `app/chatbot/`, загрузку PDF в `app/vk/api.py`, статичный 10-страничный PDF-образец и двухветочную воронку заказа («Для себя» / «В подарок»).

- **[MODIFY] `backend/app/chatbot/types.py`, `backend/app/vk/api.py`, `backend/app/vk/bot.py`**:
  - В `chatbot/types.py`: `Document(filename, content, mime_type)` и поля `images: Sequence[bytes] = ()`, `document: Document | None = None` у `Reply` (без импортов `app/vk/`).
  - В `vk/api.py`: `upload_message_doc` (`docs.getMessagesUploadServer` → POST файла → `docs.save` → `"doc{owner_id}_{id}_{access_key}"`).
  - В `vk/bot.py`: сборка `attachment` из нескольких фото и документа (с мягким фолбэком на текст в витрине бота при отсутствии прав `docs`/`photos`).
- **[ASSETS] `backend/app/assets/forecast_2027/demo/`** — готовые статические файлы (подготовленные отдельно, не генерируются кодом): 10-страничный `Образец_Прогноз_2027_Звездочет.pdf` и 3 PNG-превью (Обложка, «Линия года», «Календарь»). Бот просто читает и отправляет их с мягким фолбэком, если каких-то файлов нет.
- **[NEW] `backend/app/chatbot/flows/forecast_2027.py` и `backend/app/services/forecast_2027.py`**:
  - Витрина (`show`): 3 превью + 10-страничный PDF-образец + цена из конфига + срок до 24 ч + кнопки `«✨ Заказать для себя»` и `«🎁 Заказать в подарок»`.
  - «Для себя»: подхват данных из `dialog.data["last"]` или таблицы `charts` (`primary_chart_id` / `list_charts`) → имя для обложки → род обращения → сводка → заказ.
  - «В подарок»: сбор данных получателя (имя, пол, дата, город, время или `[Не знаю]`) + опциональный `gift_from` (`[Без подписи]`) → сводка → заказ.
- **[MODIFY] `states.py`, `texts.py`, `flows/menu.py`, `flows/natal.py`, `router.py`, `vk/comments.py`, `services/events.py`**:
  - Кнопка `«✨ Прогноз на 2027»` в главном меню;
  - Перехват `incoming.ref == "menu_2027"` в `router.handle` (включая кнопку «Начать») и кодовое слово `2027` в личке и комментариях;
  - События воронки `f2027_shown`, `f2027_order_created`, `f2027_paid`, `f2027_delivered` (без ПДн).
- **[NEW] `backend/tests/test_chatbot_forecast_2027.py` и дополнения в `test_vk_bot.py`**.
- **Проверка коммита:** `uv run pytest backend/tests -q && uv run ruff check backend`.

---

### Коммит 6. Оплата ЮKassa (`/pay/order/<token>`, вебхук, уведомления)

Подключаем `ReportType.FORECAST_2027` к боевому платёжному контуру ЮKassa, витрине оплаты и уведомлениям в VK.

- **[MODIFY] `backend/app/services/orders.py`** — `TITLES[ReportType.FORECAST_2027] = "Личный прогноз на 2027 год"`, динамическая цена из `Settings.forecast_2027_price_rub` (с дефолтом `49_000` коп. при запуске тестов без `.env`).
- **[MODIFY] `backend/app/web/routes/pay.py`, `pay.html`, `pay_done.html`**:
  - Добавить `ReportType.FORECAST_2027` в `_ORDER_ONLY_TYPES`;
  - Поддержать заказы с `chart_id=None` (подарочные), `forecast_2027.reopen` и `forecast_2027.find_paid`;
  - Скрывать ПДн третьего лица на публичной странице при `is_gift=True`;
  - Логировать `f2027_paid` и запускать `vip.notify_paid` при зачислении.
- **[MODIFY] `backend/app/services/vip.py`, `backend/app/web/routes/legal.py`, `offer.html`, `pricing.html`**:
  - Включить `FORECAST_2027` в `VIP_TYPES`, добавить `CLIENT_PAID_2027_TEXT` и пометку `(2027)` / `(2027, подарок)` в уведомление владельцу;
  - Отразить услугу и актуальную цену из конфига на страницах `/pricing` и `/offer`.
- **[NEW] `backend/tests/test_forecast_2027_pay.py`**.
- **Проверка коммита:** `uv run pytest backend/tests -q && uv run ruff check backend`.

---

### Коммит 7. Админка `/admin/vip` и отправка готового PDF в личку VK

Встраиваем полный цикл работы астролога с заказом 2027 в `/admin/vip` и `/admin/vip/{id}`: генерация JSON-черновика выбранной моделью, валидация, правка, сборка/предпросмотр PDF и выдача файла в VK с бонусом на вопросы.

- **[NEW] `backend/app/services/forecast_2027_draft.py`**:
  - `make_draft`, `request_edit`, `accept_candidate`, `reject_candidate`, `save_draft`, `build_pdf` — генерация и сохранение JSON-черновика с автоматической пересборкой `orders.forecast_pdf`;
  - `deliver` — загрузка PDF через `vk_api.upload_message_doc` (`Личный_прогноз_2027_<Имя>.pdf`), отправка в личку с бонусом *«Остались 2–3 вопроса по прогнозу? Просто напиши сюда в личку»*, проставление `delivered_at` и события `f2027_delivered` (при сбое загрузки в VK бросает `VipDraftError` и не ставит `delivered_at`).
- **[MODIFY] `backend/app/web/routes/admin.py`, `admin_vip.html`, `admin_vip_order.html`**:
  - Бейджи `2027` и `подарок` в списке `/admin/vip` + ручное создание заказа 2027 в форме админки;
  - Карточка `/admin/vip/{id}`: данные получателя и `gift_from`, выбор модели, **читаемый редактор черновика по разделам/страницам** (обычные текстовые поля для каждой секции с заголовками и счётчиком символов, чтобы вычитывать текст без кавычек и `\n`, плюс свёрнутая вкладка с отформатированным сырым JSON `ensure_ascii=False, indent=2` для копипасты/ручного редактирования; кандидат от `request_edit` тоже показывается читаемо по изменённым секциям), блок проверки жаргона и вёрстки, маршрут `GET /admin/vip/{order_id}/pdf` (кнопка «Открыть PDF (10 стр.)»), кнопка «Готово — отправить PDF в личку».
- **[NEW] `backend/tests/test_forecast_2027_admin.py`**.
- **Проверка коммита:** `uv run pytest backend/tests -q && uv run ruff check backend`.

---

## Проверка и приёмка

1. **Автотесты и линтер после каждого коммита:**
   ```bash
   uv run pytest backend/tests -q
   uv run ruff check backend
   ```
2. **Обратимость миграции (Коммит 1):**
   ```bash
   cd backend && uv run alembic upgrade head && uv run alembic downgrade -1 && uv run alembic upgrade head
   ```
3. **Сравнение LLM-моделей с рендером PDF (Коммит 4):**
   ```bash
   cd backend && uv run python scripts/compare_models.py 1970-08-04 01:00 Касимов --gender male --prompt forecast_2027 --render-pdf
   ```
4. **Боевая проверка перед выкаткой:**
   - `docker compose build api` — проверка `rsvg-convert`, `gs` и шрифтов `Noto Serif Display` + `Open Sans` под пользователем `app`;
   - в настройках ключа сообщества VK (`VK_GROUP_SECURE_KEY`) включены права **«Документы»** и **«Фотографии»**;
   - сквозной тест в личке VK: витрина с образцом → заказ («Для себя» и «В подарок») → оплата → предпросмотр PDF в `/admin/vip/{id}` → доставка документа клиенту.
