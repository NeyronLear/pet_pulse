# PetPulse

Веб-приложение для владельцев домашних животных: карточки питомцев, медкарта, история здоровья и процедур, дневник питания и push-уведомления о грядущих делах. По сайту гуляет виртуальный питомец-тамагочи.

## Возможности

- **Аккаунт**: регистрация, вход по логину или почте, смена профиля, часового пояса и пароля. Браузер сам определяет IANA-зону (`Intl.DateTimeFormat`) при регистрации и входе и тихо синхронизирует её с профилем, чтобы напоминания приходили в локальное утро и вечер.
- **Питомцы**: имя, вид, порода, дата рождения, фото (до 10 МБ), сводка – возраст, последний вес, ближайшее дело.
- **Медкарта**: вес, аллергии, хронические заболевания, заметки. Сохранённый в карте вес автоматически попадает замером на график динамики.
- **Динамика веса**: график динамики в медкарте, раскрывается в большое окно по клику. Замер за сегодня добавляется полем «Вес» в форме медкарты, замер за любую прошлую дату – кнопкой в той же форме.
- **История**: вакцинации, обработки от паразитов, визиты к ветеринару, измерения, препараты. У записи есть заключение врача, дата следующей процедуры и отметка «выполнено».
- **Медицинский дневник**: на странице «Здоровье» приёмы в клинике и препараты вынесены в отдельные разделы. У приёма можно указать клинику, врача, повод обращения и что сделали; у препарата – дозировку/схему, причину назначения и результат. Сводка сверху показывает последний приём, следующий визит и активные препараты.
- **QR-паспорт питомца**: у каждого питомца есть секретная ссылка `/user/p/<токен>` с фотографией, контактом владельца, аллергиями, хроническими заболеваниями, визитами, препаратами и профилактикой. Страница открывается без входа, помечена `noindex` и содержит QR-код для печати. Тот же паспорт можно скачать в PDF (`/user/p/<токен>/passport.pdf`) – с векторным QR-кодом и встроенными шрифтами для кириллицы. Ссылку можно перевыпустить из медкарты: старые HTML, QR и PDF сразу перестают работать. Публичные HTML/QR/PDF ограничены по частоте запросов на IP и на токен (ответ `429` с `Retry-After`), отдают `X-Robots-Tag: noindex, nofollow`, `Cache-Control: no-store`, `X-Content-Type-Options: nosniff` и `Referrer-Policy: no-referrer`. Ссылку можно открыть из медкарты или карточки питомца.
- **Питание**: корма, предпочтения питомца, переносимость, нежелательные реакции.
- **Уведомления**: веб-push по стандарту Web Push + VAPID. Подписка кнопкой в интерфейсе (нужны VAPID-ключи и HTTPS – например, на задеплоенном домене). Cron на сервере запускает `send_reminders` каждый час; команда смотрит на `User.timezone` каждого пользователя и шлёт push в локальные 08:00 (сводка незавершённых дел на сегодня) и 20:00 (дела и повторные процедуры на завтра). Отправленные слоты запоминаются в `ReminderDispatch`, поэтому повторный запуск cron не задваивает напоминания.
- **PWA**: есть `manifest.json` и service worker (отдаётся как `/user/sw.js`), сайт можно установить как приложение.
- **Тамагочи**: собака или кот, который ходит по экрану. На пользователя один питомец. Имя и тип хранятся на сервере, положение на экране – в `localStorage`.
- **Вход для жюри**: вход по общему паролю `JUDGE_LOGIN_PASSWORD` (задаётся только в окружении, в коде и репозитории не хранится; без него вход закрыт) и любому имени. Аккаунт `judge-<имя>` получает права администратора и сразу заполняется демо-данными (два питомца, вес за восемь месяцев, история, питание и просроченное напоминание). При первом входе запускается короткая экскурсия по пяти шагам: главная, здоровье, QR-медпаспорт, напоминания и питание; повторно её можно включить из профиля. Демо-данные создаёт и команда `seed_demo`. Отключается переменной `JUDGE_LOGIN_ENABLED=0`.
- **Локализация RU/EN**: русский интерфейс по умолчанию, английский включается переключателем RU/EN в шапке и окне входа. Переводятся SPA, шаблон, ошибки API, демо-данные, push-уведомления, админка и названия моделей. Язык хранится в cookie `django_language` и в поле `User.language`, поэтому push приходит на выбранном языке.
- **Дежурный админ**: деплой идемпотентно создаёт суперюзера из секретов `SUPERUSER_USERNAME` / `SUPERUSER_EMAIL` / `SUPERUSER_PASSWORD` (скрипт `scripts/ensure_superuser.py`) – он может входить в `/admin/` по логину и паролю. Жюри пользуются judge-login с общим паролем `JUDGE_LOGIN_PASSWORD`.

## Стек

- Backend: Python 3.12, Django 6.1, PostgreSQL, Pillow, ReportLab, gunicorn
- QR: segno (SVG и PDF, без внешних сервисов)
- PDF: ReportLab + вендоренные шрифты Liberation Sans (кириллица) в `main_api/fonts/`
- Push: pywebpush (Web Push + VAPID)
- Frontend: чистый JavaScript (без сборки), Web Components (`<pet-widget>`), PWA (`manifest.json`, service worker)
- Прокси: nginx (статика и медиа, HTTPS + Let's Encrypt, редирект HTTP → HTTPS)
- Тесты: pytest + pytest-django, `node:test`
- Деплой: Docker, docker compose, GitHub Actions (тесты → образ в GHCR → ВМ по SSH)

## Структура

```
.
├── .github/
│   └── workflows/ci.yml    # CI/CD: тесты, сборка, деплой
├── Dockerfile, docker-compose.yml
├── nginx/
│   └── default.conf.template
├── scripts/                # ensure_superuser.py, backup_db.sh, setup_ssl.sh (certbot)
├── requirements/           # prod.txt / test.txt / dev.txt
└── main_app/
    ├── manage.py
    ├── backend/            # настройки и корневые URL
    ├── main_api/
    │   ├── push.py         # отправка web push (Web Push + VAPID)
    │   ├── passport_pdf.py # PDF публичного паспорта (ReportLab + segno)
    │   ├── fonts/          # LiberationSans Regular/Bold и лицензия для PDF
    │   ├── models, views, urls, tests, test_e2e
    │   ├── management/commands/
    │   │   ├── generate_vapid_keys.py   # генерация ключей для .env
    │   │   ├── seed_demo.py             # демо-данные для аккаунтов жюри
    │   │   └── send_reminders.py        # локальные push-напоминания (запуск раз в час)
    │   └── templates/      # страница (index.html), паспорт и service worker (sw.js)
    ├── locale/en/LC_MESSAGES/  # английский каталог django.po и собранный django.mo
    ├── static/
    │   ├── manifest.json   # PWA-манифест
    │   ├── css/styles.css
    │   ├── img/logo.jpeg
    │   └── js/
    │       ├── app.js         # основное SPA
    │       ├── i18n.js        # английский словарь интерфейса и функция t()
    │       ├── pet-widget.js  # веб-компонент тамагочи
    │       └── pet-app.js     # связка виджета с сервером
    └── js_tests/           # тесты фронтенда
```

## Локальный запуск

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements/dev.txt

cp .env.example .env        # при необходимости поменяйте значения

# PostgreSQL в Docker: compose.local.yaml публикует порт 5432 на localhost
docker compose -f docker-compose.yml -f compose.local.yaml up -d db

cd main_app
python manage.py migrate
python manage.py createsuperuser   # по желанию, для /admin/
python manage.py runserver
```

Приложение откроется на http://127.0.0.1:8000/ (редирект на `/user/`), админка – на http://127.0.0.1:8000/admin/.

Для запуска нужен PostgreSQL. Проще всего поднять его сервисом `db` (команда выше); если PostgreSQL уже установлен в системе, создайте базу и пользователя из `.env` (`DB_NAME`, `DB_USER`, `DB_PASSWORD`) и запускайте без Docker.

Push-уведомления локально по HTTP браузеры не дают: чтобы включить ключи, выполните `python manage.py generate_vapid_keys` и впишите строки `VAPID_*` в `.env` (работать они будут на HTTPS-домене).

## Демо-данные для жюри

Аккаунты жюри (`judge-<имя>`) заполняются автоматически при первом входе: два питомца, медкарты, 16 замеров веса у каждого, история процедур с заключениями, питание, просроченное и будущие напоминания, тамагочи. После входа запускается экскурсия из пяти подсказок, включая QR-медпаспорт; её можно пройти заново из профиля.

Заполнить другие аккаунты или пересоздать демо можно командой:

```bash
cd main_app
python manage.py seed_demo                      # все пустые judge-* аккаунты
python manage.py seed_demo --user мой_логин     # конкретный аккаунт
python manage.py seed_demo --reset --user мой_логин   # удалить питомцев и заполнить заново
```

Повторный запуск без `--reset` не дублирует записи: заполненный аккаунт пропускается. Даты считаются от сегодняшнего дня, поэтому демо всегда выглядит актуальным.

### Локализация

По умолчанию интерфейс русский. Кнопки **RU / EN** в шапке и в окне входа отправляют `POST /user/auth/language` с выбранным кодом: сервер выставляет cookie `django_language` (её читает `LocaleMiddleware`) и, если пользователь вошёл, сохраняет язык в `User.language` – по нему cron-команда `send_reminders` собирает push-напоминания на языке получателя. Демо-данные для жюри (`seed_demo` или первый вход жюри) создаются на языке, активном в момент входа.

Строки бэкенда, шаблона и демо-данных размечены `gettext` / `{% trans %}`; английский перевод лежит в `main_app/locale/en/LC_MESSAGES/django.po`, а собранный `django.mo` лежит рядом и коммитится (в образе нет gettext). После правки `.po` пересоберите каталог:

```bash
cd main_app
python manage.py compilemessages   # или: msgfmt -o locale/en/LC_MESSAGES/django.mo locale/en/LC_MESSAGES/django.po
```

Строки SPA и виджета тамагочи написаны по-русски и служат ключами для словаря `static/js/i18n.js`; язык страницы сервер передаёт в `window.PETPULSE_LANG`. Значения enum и API (`"Кот"`, `"Вакцинация"`, `"Подошло"`, `"Наблюдать"` и т. п.) остаются русскими, переводится только их отображение.

Строки демо-данных передаются в `gettext()` во время выполнения, поэтому `makemessages` не находит их автоматически и может пометить как устаревшие. В конце `django.po` они собраны отдельным блоком с комментарием — после пересоздания каталога проверьте, что этот блок сохранился.

### Через Docker

```bash
cp .env.example .env
docker build -t pet_pulse_1337:local .
docker compose up
```

При старте контейнер сам применяет миграции, собирает статику и запускает gunicorn на порту `8000`. Healthcheck проверяет `/user/test`. PostgreSQL поднимается сервисом `db` (`postgres:17-alpine`), данные БД лежат в named volume `pgdata`, медиа – в `media`. Контейнеры запускаются с `restart: unless-stopped`: после перезагрузки ВМ или падения контейнера сервис поднимается сам. Nginx сжимает статику и JSON gzip, а хешированные файлы статики (`app.<hash>.js` из `ManifestStaticFilesStorage` в проде) кеширует на год как `immutable`; нехешированные файлы отдаются с `Cache-Control: no-cache`.

Настроенный как в проде, compose также поднимает nginx на `80`/`443` (прокси на Django, выполняет `default.conf.template`). HTTPS-серверу nginx нужны сертификаты Let's Encrypt (`scripts/setup_ssl.sh` на сервере), без них сайт через compose не откроется.

Для локального запуска по HTTP (без SSL и без сертификатов) используйте override `compose.local.yaml` — nginx слушает только `80` и работает по `nginx/local.conf`:

```bash
cp .env.example .env
docker compose -f docker-compose.yml -f compose.local.yaml up --build
```

Сайт откроется на `http://localhost/`.

## Переменные окружения

| Переменная            | По умолчанию          | Описание                                          |
|-----------------------|-----------------------|---------------------------------------------------|
| `SECRET_KEY`          | `fake`                | Секретный ключ Django                             |
| `DEBUG`               | `true`                | В проде обязательно выключить (`env_file` в compose это делает) |
| `ALLOWED_HOSTS`       | `localhost,127.0.0.1` | Разрешённые хосты, через запятую                  |
| `FQDN` / `DOMAIN`     | –                     | Домен продакшена: включает HTTPS-режим (Secure-флаги кук, `CSRF_TRUSTED_ORIGINS`) и используется nginx/SSL |
| `JUDGE_LOGIN_ENABLED` | `1`                   | `0` – выключить вход для жюри                     |
| `JUDGE_LOGIN_PASSWORD` | пусто                 | Пароль для входа жюри (только из окружения); пусто – вход закрыт |
| `VAPID_PUBLIC_KEY`    | пусто                 | Публичный VAPID-ключ (`generate_vapid_keys`); пусто – push выключен |
| `VAPID_PRIVATE_KEY`   | пусто                 | Приватный VAPID-ключ                              |
| `VAPID_SUBJECT`       | `mailto:admin@example.com` | Контакт для push-сервисов браузеров          |
| `DB_NAME`             | `django_db`           | Имя базы PostgreSQL                               |
| `DB_USER`             | `user_db`             | Пользователь PostgreSQL                           |
| `DB_PASSWORD`         | `fake`                | Пароль PostgreSQL; в compose обязателен в `.env`  |
| `DB_HOST`             | `127.0.0.1`           | Хост БД; в compose переопределяется на `db`       |
| `DB_PORT`             | `5432`                | Порт PostgreSQL                                   |
| `CACHE_DIR`           | `main_app/cache`      | Каталог файлового кэша (общий для воркеров)       |
| `PASSPORT_RATE_LIMIT_IP` | `60`               | Лимит запросов к публичному паспорту с одного IP за окно |
| `PASSPORT_RATE_LIMIT_TOKEN` | `30`            | Лимит запросов к одному токену паспорта за окно   |
| `PASSPORT_RATE_WINDOW` | `60`                 | Окно лимитов публичного паспорта, секунд          |

> Загруженные фото в проде отдаёт nginx (`/media/`), при локальном запуске с включённым `DEBUG` – сам Django.

## API

Все адреса начинаются с `/user/`. Тело запросов и ответов – JSON (кроме загрузки фото, там `multipart/form-data`). Для всего, кроме страницы, входа/регистрации и публичного паспорта, нужна сессия, иначе ответ `401`. Запросы, меняющие данные, требуют CSRF-токен: кука `csrftoken` выставляется при открытии главной страницы.

| Метод                    | Путь                       | Описание                                            |
|--------------------------|----------------------------|-----------------------------------------------------|
| GET                      | `/user/`                   | HTML-страница; с `Accept: application/json` – список питомцев |
| POST / PUT               | `/user/`                   | Создать / обновить питомца                          |
| POST / DELETE            | `/user/pet_photo/<id>`     | Загрузить / удалить фото питомца                    |
| GET / POST / PUT / DELETE| `/user/med_card/<id>`      | Медкарта питомца                                    |
| GET / POST / PUT / DELETE| `/user/weight/<id>`        | Замеры веса питомца (график динамики)               |
| GET / POST / PUT / DELETE| `/user/history/<id>`       | Записи истории питомца (тип, дата, клиника/врач, дозировка, повод, заключение) |
| GET / POST / PUT / DELETE| `/user/food/<id>`          | Записи о питании питомца                            |
| GET                      | `/user/p/<token>`          | Публичный QR-паспорт питомца по токену (без входа, лимит запросов, `429` + `Retry-After`) |
| GET                      | `/user/p/<token>/qr.svg`   | SVG QR-кода со ссылкой на паспорт (лимит запросов)  |
| GET                      | `/user/p/<token>/passport.pdf` | PDF публичного паспорта с векторным QR-кодом    |
| POST                     | `/user/pet_passport/<id>/rotate` | Перевыпустить токен паспорта: старые ссылка, QR и PDF перестают работать |
| GET / POST / PUT / DELETE| `/user/tamagochi`          | Тамагочи текущего пользователя                      |
| GET                      | `/user/push/key`           | Публичный VAPID-ключ (пусто – push выключен)        |
| POST / DELETE            | `/user/push/subscribe`     | Подписаться / отписаться на push (DELETE – по endpoint) |
| GET                      | `/user/sw.js`              | Service worker для push-уведомлений                 |
| POST                     | `/user/auth/register`      | Регистрация (принимает `timezone`, по умолчанию `UTC`) |
| POST                     | `/user/auth/login`         | Вход                                                |
| POST                     | `/user/auth/judge`         | Вход для жюри                                       |
| POST                     | `/user/auth/language`      | Переключить язык (`{"language": "ru" \| "en"}`): ставит cookie и сохраняет `User.language` |
| POST                     | `/user/auth/timezone`      | Тихая синхронизация часового пояса (`{"timezone": "Europe/Moscow"}`) |
| POST                     | `/user/auth/logout`        | Выход                                               |
| GET / PUT                | `/user/auth/me`            | Профиль текущего пользователя (включая `timezone`)  |
| POST                     | `/user/auth/password`      | Смена пароля                                        |
| GET                      | `/user/test`               | Проверка, что сервер жив                            |

## Тесты

```bash
cd main_app

# backend (нужен запущенный PostgreSQL, см. «Локальный запуск»):
# тесты API/моделей/команд + сквозной test_e2e.py через live_server
pytest

# frontend (нужен Node.js 18+; тесты app.js в изолированном vm)
node --test js_tests/*.test.mjs
```

CI (`.github/workflows/ci.yml`) прогоняет `pytest` на PostgreSQL 17 и `node --test js_tests/*.test.mjs` на Node.js 24. Сквозной тест поднимает живой Django-сервер, регистрирует пользователя через HTTP с cookie jar и CSRF, создаёт питомца/медкарту/историю, проверяет публичные HTML/QR/PDF, перевыпуск токена и что старые ссылки возвращают `404`.

## Бэкапы

Бэкап PostgreSQL делает `scripts/backup_db.sh`: `pg_dump` из контейнера `db` в `~/app/backups/db-YYYYMMDD-HHMMSS.sql.gz`. Архивы старше 14 дней удаляются.

- деплой делает бэкап перед обновлением, если база уже запущена;
- cron на сервере – каждый день в 03:00 UTC;
- вручную: `cd ~/app && sudo bash backup_db.sh`.

Замер производительности с сети пользователя (размеры/сжатие/кеш статики и лёгкий нагрузочный тест):

```bash
python3 scripts/benchmark.py                    # прод по умолчанию
python3 scripts/benchmark.py http://localhost/  # другой адрес
```

Восстановление (дамп с `--clean`, поэтому перезапишет таблицы; на время восстановления лучше остановить `server`):

```bash
cd ~/app
set -o pipefail
gunzip -c backups/db-20261216-030000.sql.gz | \
  sudo docker compose exec -T db sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
```

Фото питомцев лежат в volume `media` и в дамп БД не входят – их нужно бэкапить отдельно (например, snapshot диска сервера).

## Деплой

Пайплайн в `.github/workflows/ci.yml`:

1. `test-and-lint` – pytest на PostgreSQL 17 и frontend-тесты (`node --test js_tests/*.test.mjs`) на всех пушах и PR.
2. `build-and-verify` – сборка Docker-образа; при пуше в `develop`/`main` он пушится в `ghcr.io` (`:latest`), на PR только проверяется сборкой.
3. `deploy` – на	push в `main`, по SSH на ВМ:
   - копирует `docker-compose.yml`, `nginx/`, `scripts/setup_ssl.sh`, `ensure_superuser.py` и `backup_db.sh` в `~/app`;
   - дописывает `DOMAIN`/`FQDN` в `.env` на сервере и запускает `setup_ssl.sh` – выпускает сертификат Let's Encrypt (certbot standalone, если его ещё нет);
   - если задан секрет `JUDGE_LOGIN_PASSWORD`, обновляет его в `.env` на сервере (пароль в коде и репозитории не хранится);
   - проверяет, что в `.env` задан `DB_PASSWORD` (креды PostgreSQL пайплайн не создаёт – добавьте `DB_NAME`, `DB_USER`, `DB_PASSWORD` в `~/app/.env` один раз);
   - делает `docker compose pull`, бэкап текущей БД (если она уже запущена), затем поднимает `db`, пересоздаёт `server` (чтобы применился обновлённый `.env`, включая пароль жюри) и `nginx` с ожиданием healthcheck;
   - создаёт/обновляет суперюзера (`docker compose exec -T ... python manage.py shell < ensure_superuser.py`, секреты `SUPERUSER_USERNAME`, `SUPERUSER_EMAIL`, `SUPERUSER_PASSWORD`);
   - восстанавливает cron-задачи: в 03:00 UTC – бэкап БД, каждый час – `python manage.py send_reminders` (команда сама выбирает пользователей, у которых локально 08:00 или 20:00, и шлёт push-напоминания).

CI-секреты задаются в настройках репозитория GitHub (Settings → Secrets and variables → Actions):

- `SERVER_IP`, `SERVER_USER`, `SSH_PRIVATE_KEY` – доступ к ВМ по SSH
- `DOMAIN`, `LE_EMAIL` – домен и почта для Let's Encrypt
- `SUPERUSER_USERNAME`, `SUPERUSER_EMAIL`, `SUPERUSER_PASSWORD` – дежурный админ
- `JUDGE_LOGIN_PASSWORD` – пароль для входа жюри (без него вход закрыт)

`GITHUB_TOKEN` для пуша в GHCR выдаётся автоматически.

## О проекте

Сайт был написан в рамках [Хакатона PROD](https://prodcontest.com/hackathon) в Санкт-Петербурге (2026 г.) за 3 дня и 3 бессонные ночи.

В разработке участвовали: Потапов Егор, Черанев Александр, Данилов Ярослав и еще Егор и Александр из нашей команды – спасибо за идеи, дизайн, тамагочи.