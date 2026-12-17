"use strict";

// ---------- Утилиты ----------

const $ = (selector) => document.querySelector(selector);

const HTML_ESCAPES = {
  "&": "&amp;",
  "<": "&lt;",
  ">": "&gt;",
  '"': "&quot;",
  "'": "&#39;",
};
const esc = (value) =>
  String(value ?? "").replace(/[&<>"']/g, (char) => HTML_ESCAPES[char]);

// Готовый безопасный HTML: в шаблон вставляется как есть, без экранирования.
class SafeHtml {
  constructor(value) {
    this.value = value;
  }
  toString() {
    return this.value;
  }
}

// Шаблон html`<b>${text}</b>`: подстановки экранируются автоматически,
// кроме результатов другого html`` (их можно вкладывать и передавать массивами).
// Переносы строк между тегами вырезаются, поэтому отступы в шаблонах не влияют на вёрстку.
function html(strings, ...values) {
  const toHtml = (value) => {
    if (value instanceof SafeHtml) return value.value;
    if (Array.isArray(value)) return value.map(toHtml).join("");
    if (value == null || value === false) return "";
    return esc(value);
  };
  let result = strings[0];
  values.forEach((value, i) => {
    result += toHtml(value) + strings[i + 1];
  });
  return new SafeHtml(result.replace(/>\s*\n\s*</g, "><").trim());
}

const pad = (number) => String(number).padStart(2, "0");
// Браузер знает IANA-зону пользователя; на сервере она нужна для локальных 08:00/20:00.
const detectTimezone = () => {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "";
  } catch {
    return "";
  }
};
const toDateKey = (date) =>
  `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
const todayKey = () => toDateKey(new Date());
const formatDate = (dateKey) =>
  new Date(`${dateKey}T12:00:00`).toLocaleDateString(PETPULSE_LOCALE, {
    day: "numeric",
    month: "short",
  });

// id могут быть числами (из БД) или строками (из data-атрибутов и <select>),
// поэтому сравниваем их как строки.
const sameId = (a, b) => String(a) === String(b);
const findById = (items, id) => items.find((item) => sameId(item.id, id));

const initial = (name) => Array.from(name)[0] ?? "";
// value остаётся прежним (его ждёт API), переводится только подпись
const plainOptions = (...values) => values.map((value) => [value, t(value)]);
const byDateTime = (a, b) =>
  `${a.date}${a.time || ""}`.localeCompare(`${b.date}${b.time || ""}`);

// ---------- Данные ----------

// Ключи state совпадают с моделями Django: pets — Pet, history — History,
// food — Food, medCards — MedCard, weights — WeightEntry.
const emptyState = () => ({
  pets: [],
  history: [],
  food: [],
  medCards: [],
  weights: [],
});

// History хранит и напоминания, и записи здоровья: невыполненные записи
// показываются как напоминания, выполненные — на странице «Здоровье».
// Поэтому events и health отдельно не хранятся, а считаются из history.
const state = {
  ...emptyState(),
  get events() {
    return this.history.filter((record) => !record.done);
  },
  get health() {
    return this.history.filter((record) => record.done);
  },
};

// ---------- Обращения к серверу ----------

// Маршруты из main_api/urls.py подключены в backend/urls.py под префиксом user/.
const API_ROOT = "/user";

class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

// Django проверяет CSRF у POST/PUT/DELETE. Токен лежит в cookie csrftoken,
// а сама cookie появляется, если страницу отдаёт вьюха с @ensure_csrf_cookie.
const csrfToken = () =>
  document.cookie
    .split("; ")
    .find((row) => row.startsWith("csrftoken="))
    ?.split("=")[1] ?? "";

// body — объект (уходит как JSON) или FormData с файлами (Content-Type с границей
// частей multipart браузер проставит сам).
async function request(method, path, body) {
  const isForm = body instanceof FormData;
  const response = await fetch(API_ROOT + path, {
    method,
    credentials: "same-origin",
    headers: {
      Accept: "application/json",
      ...(body !== undefined && !isForm && { "Content-Type": "application/json" }),
      ...(method !== "GET" && { "X-CSRFToken": csrfToken() }),
    },
    body: body === undefined || isForm ? body : JSON.stringify(body),
  });
  if (!response.ok) {
    // Ошибки вьюх приходят как {"detail": "..."} — этот текст можно показать пользователю.
    const error = await response.json().catch(() => null);
    throw new ApiError(
      error?.detail || `${method} ${path}: ${response.status}`,
      response.status,
    );
  }
  const text = await response.text();
  return text ? JSON.parse(text) : null;
}

// Как каждый ресурс интерфейса связан с моделью и маршрутом Django:
//   path       — маршрут из urls.py (без завершающего «/», как в path("history/<int:pet_id>"))
//   fromServer — JSON модели → запись интерфейса
//   toServer   — запись интерфейса → JSON модели
// В интерфейсе пустое значение — "", в БД у необязательных дат, времени и веса — null,
// поэтому конвертируем в обе стороны. Поля, которых нет в форме (vet_conclusion, next_date,
// preference, reaction), пропускаем через интерфейс как есть, чтобы update их не затирал.
const RESOURCES = {
  pets: {
    path: () => "/",
    fromServer: (row) => ({
      id: row.id,
      name: row.name,
      species: row.species,
      breed: row.breed,
      birth: row.birth_date ?? "",
      photo: row.photo ?? "", // адрес картинки; меняется только через api.savePhoto/removePhoto
      public_token: row.public_token ?? "",
    }),
    toServer: (pet) => ({
      id: pet.id,
      name: pet.name,
      species: pet.species,
      breed: pet.breed,
      birth_date: pet.birth || null,
    }),
  },
  history: {
    path: (petId) => `/history/${petId}`,
    fromServer: (row) => ({
      id: row.id,
      pet: row.pet,
      type: row.type,
      title: row.title,
      date: row.date,
      time: (row.time ?? "").slice(0, 5), // Django отдаёт "10:00:00", интерфейсу нужно "10:00"
      clinic: row.clinic ?? "",
      doctor: row.doctor ?? "",
      dosage: row.dosage ?? "",
      note: row.note,
      vet_conclusion: row.vet_conclusion,
      next_date: row.next_date,
      done: row.done,
    }),
    toServer: (record) => ({
      id: record.id,
      pet: Number(record.pet),
      type: record.type,
      title: record.title,
      date: record.date,
      time: record.time || null,
      clinic: record.clinic ?? "",
      doctor: record.doctor ?? "",
      dosage: record.dosage ?? "",
      note: record.note,
      vet_conclusion: record.vet_conclusion,
      next_date: record.next_date ?? null,
      done: record.done,
    }),
  },
  food: {
    path: (petId) => `/food/${petId}`,
    fromServer: (row) => ({
      id: row.id,
      pet: row.pet,
      title: row.name, // в модели Food поле называется name
      date: row.date,
      status: row.status,
      note: row.note,
      preference: row.preference,
      reaction: row.reaction,
    }),
    toServer: (item) => ({
      id: item.id,
      pet: Number(item.pet),
      name: item.title,
      date: item.date,
      status: item.status,
      note: item.note,
      preference: item.preference,
      reaction: item.reaction,
    }),
  },
  medCards: {
    path: (petId) => `/med_card/${petId}`,
    fromServer: (row) => ({
      id: row.id,
      pet: row.pet,
      weight: row.weight ?? "",
      allergies: row.allergies,
      chronic_conditions: row.chronic_conditions,
      notes: row.notes,
    }),
    toServer: (card) => ({
      id: card.id,
      pet: Number(card.pet),
      weight: card.weight === "" ? null : card.weight,
      allergies: card.allergies,
      chronic_conditions: card.chronic_conditions,
      notes: card.notes,
    }),
  },
  weights: {
    path: (petId) => `/weight/${petId}`,
    fromServer: (row) => ({
      id: row.id,
      pet: row.pet,
      weight: row.weight ?? "",
      date: row.date,
    }),
    toServer: (entry) => ({
      id: entry.id,
      pet: Number(entry.pet),
      weight: entry.weight === "" ? null : entry.weight,
      date: entry.date,
    }),
  },
};

// У питомца может ещё не быть медкарты: это не ошибка.
const ignoreNotFound = (error) => {
  if (error.status === 404) return null;
  throw error;
};

// Слой данных: единственное место, которое общается с сервером.
// Остальной код работает только с записями интерфейса (state).
const api = {
  // Питомцы приходят с «главной» (GET /user/), остальное запрашивается по каждому питомцу.
  async load() {
    const pets = (await request("GET", RESOURCES.pets.path())).map(
      RESOURCES.pets.fromServer,
    );
    const perPet = await Promise.all(
      pets.map(async ({ id }) => {
        const [history, food, medCard, weights] = await Promise.all([
          request("GET", RESOURCES.history.path(id)),
          request("GET", RESOURCES.food.path(id)),
          request("GET", RESOURCES.medCards.path(id)).catch(ignoreNotFound),
          request("GET", RESOURCES.weights.path(id)),
        ]);
        return {
          history: history.map(RESOURCES.history.fromServer),
          food: food.map(RESOURCES.food.fromServer),
          medCards: medCard?.id == null ? [] : [RESOURCES.medCards.fromServer(medCard)],
          weights: weights.map(RESOURCES.weights.fromServer),
        };
      }),
    );
    return {
      pets,
      history: perPet.flatMap((part) => part.history),
      food: perPet.flatMap((part) => part.food),
      medCards: perPet.flatMap((part) => part.medCards),
      weights: perPet.flatMap((part) => part.weights),
    };
  },
  // Нет id — создаём (POST), есть — обновляем (PUT, id уходит в теле запроса).
  // Сервер должен вернуть сохранённую запись вместе с id.
  async save(bucket, item) {
    const resource = RESOURCES[bucket];
    const saved = await request(
      item.id == null ? "POST" : "PUT",
      resource.path(item.pet),
      resource.toServer(item),
    );
    return resource.fromServer(saved);
  },
  // Фото загружается отдельным запросом: JSON файлы не передаёт.
  // Сервер отвечает питомцем целиком, как при обычном сохранении.
  async savePhoto(petId, file) {
    const body = new FormData();
    body.append("photo", file);
    return RESOURCES.pets.fromServer(await request("POST", `/pet_photo/${petId}`, body));
  },
  async removePhoto(petId) {
    return RESOURCES.pets.fromServer(await request("DELETE", `/pet_photo/${petId}`));
  },
  // Перевыпуск токена публичного паспорта: старая ссылка/QR/PDF сразу гаснут.
  async rotatePassport(petId) {
    return RESOURCES.pets.fromServer(
      await request("POST", `/pet_passport/${petId}/rotate`),
    );
  },
  // id удаляемой записи уходит в query-параметре: DELETE /user/history/<pet_id>?id=<id>
  async remove(bucket, item) {
    const path = RESOURCES[bucket].path(item.pet);
    await request("DELETE", `${path}?id=${encodeURIComponent(item.id)}`);
  },
};

// Вход и регистрация: сервер сам ставит cookie сессии и возвращает пользователя.
const auth = {
  me: () => request("GET", "/auth/me"),
  updateMe: (body) => request("PUT", "/auth/me", body),
  changePassword: (body) => request("POST", "/auth/password", body),
  login: (body) => request("POST", "/auth/login", body),
  judgeLogin: (body) => request("POST", "/auth/judge", body),
  register: (body) => request("POST", "/auth/register", body),
  logout: () => request("POST", "/auth/logout"),
  setLanguage: (language) => request("POST", "/auth/language", { language }),
  setTimezone: (timezone) => request("POST", "/auth/timezone", { timezone }),
};

// Подписка браузера на push хранится на сервере — по ней main_api/push.py шлёт напоминания.
const pushApi = {
  key: () => request("GET", "/push/key"),
  subscribe: (subscription) => request("POST", "/push/subscribe", subscription),
  unsubscribe: (endpoint) => request("DELETE", "/push/subscribe", { endpoint }),
};

// Тамагочи у пользователя один, поэтому маршрут без id. Нет тамагочи — null.
const tamagochi = {
  get: () => request("GET", "/tamagochi").catch(ignoreNotFound),
  create: (body) => request("POST", "/tamagochi", body),
  update: (body) => request("PUT", "/tamagochi", body),
  remove: () => request("DELETE", "/tamagochi"),
};

// Кладёт сохранённую запись в state: новую добавляет, существующую заменяет.
function replaceItem(bucket, saved) {
  const index = state[bucket].findIndex((x) => sameId(x.id, saved.id));
  if (index < 0) state[bucket].push(saved);
  else state[bucket][index] = saved;
}

// Сервер обновляет замер веса вместе с медкартой (см. _remember_weight во views.py),
// поэтому после сохранения карты замеры перечитываем — иначе график отстанет.
async function reloadWeights() {
  state.weights = (
    await Promise.all(
      state.pets.map(({ id }) => request("GET", RESOURCES.weights.path(id))),
    )
  ).flatMap((list) => list.map(RESOURCES.weights.fromServer));
}

async function saveItem(bucket, item) {
  const saved = await api.save(bucket, item);
  replaceItem(bucket, saved);
  return saved;
}

async function removeItem(bucket, id) {
  const item = findById(state[bucket], id);
  if (!item) return;
  await api.remove(bucket, item);
  state[bucket] = state[bucket].filter((x) => !sameId(x.id, id));
}

const petName = (id) => findById(state.pets, id)?.name ?? t("Питомец не найден");

// ---------- Сводка по питомцу ----------

// Русские формы числительного: 1 год, 2 года, 5 лет.
const plural = (n, [one, few, many], enForms) => {
  // для английского форм две: 1 year — 2 years
  if (PETPULSE_LANG === "en" && enForms) return n === 1 ? enForms[0] : enForms[1];
  const mod10 = n % 10;
  const mod100 = n % 100;
  if (mod10 === 1 && mod100 !== 11) return one;
  return mod10 >= 2 && mod10 <= 4 && (mod100 < 10 || mod100 >= 20) ? few : many;
};

// Возраст словами: «2 года 3 месяца». Без даты рождения — "".
function petAge(pet) {
  if (!pet.birth || pet.birth > todayKey()) return "";
  const born = new Date(`${pet.birth}T12:00:00`);
  const now = new Date();
  // полные месяцы: если день рождения в этом месяце ещё не наступил, месяц не засчитан
  let months =
    (now.getFullYear() - born.getFullYear()) * 12 + now.getMonth() - born.getMonth();
  if (now.getDate() < born.getDate()) months -= 1;
  if (months <= 0) return t("меньше месяца");
  const years = Math.floor(months / 12);
  const rest = months % 12;
  return [
    years && `${years} ${plural(years, ["год", "года", "лет"], ["year", "years"])}`,
    rest && `${rest} ${plural(rest, ["месяц", "месяца", "месяцев"], ["month", "months"])}`,
  ]
    .filter(Boolean)
    .join(" ");
}

const formatWeight = (value) =>
  Number(value).toLocaleString(PETPULSE_LOCALE, { maximumFractionDigits: 2 });

// Последний замер веса питомца: в state замеры идут по возрастанию даты.
const lastWeight = (petId) => state.weights.filter((item) => sameId(item.pet, petId)).at(-1);

// Ближайшее незавершённое напоминание питомца (сегодня и позже).
const nextEventFor = (petId) =>
  state.events
    .filter((item) => sameId(item.pet, petId) && item.date >= todayKey())
    .sort(byDateTime)[0];

// Состояние интерфейса, которое не нужно хранить в базе.
// push — состояние уведомлений в этом браузере, ключи PUSH_STATUS.
const ui = {
  day: todayKey(),
  foodFilter: "Все",
  historyPet: null,
  historyType: "Все",
  editing: null,
  // Недозаполненная форма медкарты: пока в окне открыт редактор замера веса.
  pendingMedcard: null,
  user: null,
  push: "unsupported",
};

let toastTimer;
function toast(message) {
  const element = $("#toast");
  element.textContent = message;
  element.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => element.classList.remove("show"), 3500);
}

// ---------- Общие блоки страниц ----------

function pageHeading({ title, note, kind, button }) {
  return html`
    <div class="heading">
      <div>
        <h1>${title}</h1>
        <p class="muted">${note}</p>
      </div>
      <button class="button" data-action="add" data-kind="${kind}">+ ${button}</button>
    </div>`;
}

function eventRow(item) {
  const isMedicine = item.type === "Препарат";
  return html`
    <div class="event ${item.done && "done"}">
      <span class="symbol ${isMedicine && "yellow"}" aria-hidden="true">${isMedicine ? "◒" : "+"}</span>
      <div class="event-body">
        <strong>${item.title}</strong>
        <small>${petTag(item.pet)} · ${t(item.type)}</small>
      </div>
      <small>${item.time || t("Весь день")}</small>
      <button class="check" data-action="toggle-done" data-id="${item.id}"
        aria-label="${item.done ? t("Отменить выполнение") : t("Отметить выполненным")}">${item.done ? "✓" : ""}</button>
    </div>`;
}

// Заглушка пустого раздела: на всех страницах одна и та же карточка во всю ширину.
const emptyCard = (text) => html`<div class="card empty">${text}</div>`;

function eventList(items) {
  return items.length
    ? items.map(eventRow)
    : html`<div class="empty">${t("На этот день ничего не запланировано.")}<br>${t("Можно просто побыть рядом.")}</div>`;
}

// ---------- Страница «Главная» ----------

function homeView() {
  return html`
    ${pageHeading({
      title: t("Хороший день для заботы"),
      note: t("Всё важное о ваших любимцах под рукой."),
      kind: "event",
      button: t("Добавить напоминание"),
    })}
    <div class="dashboard">
      ${weekCard()}
      <div class="right">
        ${homePetsCard()}
        <div class="tip">
          <strong>${t("Немного внимания каждый день")}</strong>
          <p>${t("Наблюдайте за привычками питомца. Небольшие изменения помогут вовремя заметить важное.")}</p>
        </div>
      </div>
    </div>
    <div class="lower">
      <section class="card">
        <div class="section-head">
          <h2>${t("Здоровье")}</h2>
          <a class="link" href="#health">${t("История")} →</a>
        </div>
        <div class="metric">${state.health.length}</div>
        <p class="muted">${t("записей в карте здоровья")}</p>
      </section>
      <section class="card">
        <div class="section-head">
          <h2>${t("Питание")}</h2>
          <a href="#food" class="link">${t("Дневник")} →</a>
        </div>
        <div class="metric">${state.food.filter((item) => item.status === "Подошло").length} / ${state.food.length}</div>
        <p class="muted">${t("кормов с хорошей переносимостью")}</p>
      </section>
    </div>`;
}

function weekCard() {
  const days = Array.from({ length: 7 }, (_, offset) => {
    const date = new Date();
    date.setDate(date.getDate() + offset);
    return { date, key: toDateKey(date) };
  });
  const dayLabel =
    ui.day === todayKey() ? t("СЕГОДНЯ") : formatDate(ui.day).toUpperCase();

  return html`
    <section class="card">
      <div class="section-head">
        <h2>${t("Ближайшая неделя")}</h2>
        <span class="muted">${formatDate(days[0].key)} — ${formatDate(days[6].key)}</span>
      </div>
      <div class="week">${days.map(dayButton)}</div>
      <p class="day-label">${dayLabel}</p>
      ${eventList(state.events.filter((item) => item.date === ui.day))}
      <a href="#reminders" class="link">${t("Все напоминания")} →</a>
    </section>`;
}

function dayButton({ date, key }) {
  const isActive = key === ui.day;
  const hasOpenEvents = state.events.some(
    (item) => item.date === key && !item.done,
  );
  return html`
    <button class="day ${isActive && "active"}" data-action="select-day" data-day="${key}" aria-pressed="${String(isActive)}">
      <span>${date.toLocaleDateString(PETPULSE_LOCALE, { weekday: "short" })}</span>
      <b>${date.getDate()}</b>
      <i class="${hasOpenEvents ? "" : "hidden"}"></i>
    </button>`;
}

function homePetsCard() {
  return html`
    <section class="card">
      <div class="section-head">
        <h2>${t("Мои питомцы")}</h2>
        <button class="button light" data-action="add" data-kind="pet">+ ${t("Добавить")}</button>
      </div>
      ${
        state.pets.length
          ? state.pets.map(miniPet)
          : html`<p class="empty">${t("Добавьте первого питомца")}</p>`
      }
    </section>`;
}

// Фото питомца, а если его нет — первая буква имени. size — доп. класс размера, например "small".
const petAvatar = (pet, size = "") => html`
  <span class="avatar ${size}">${pet.photo ? html`<img src="${pet.photo}" alt="">` : initial(pet.name)}</span>`;

// Подпись «аватарка + имя» для записей, которые относятся к питомцу.
function petTag(id) {
  const pet = findById(state.pets, id);
  return pet
    ? html`<span class="pet-tag">${petAvatar(pet, "small")}${pet.name}</span>`
    : petName(id);
}

function miniPet(pet) {
  const age = petAge(pet);
  const weight = lastWeight(pet.id);
  const next = nextEventFor(pet.id);
  return html`
    <a class="mini-pet" href="#pets">
      ${petAvatar(pet)}
      <div>
        <strong>${pet.name}</strong>
        <p>${t(pet.species)} · ${pet.breed || t("Порода не указана")}</p>
        <p class="pet-note">
          ${[
            age,
            weight ? `${formatWeight(weight.weight)} ${t("кг")}` : "",
            next ? t("Ближайшее: {date}", { date: formatDate(next.date) }) : "",
          ].filter(Boolean).join(" · ") || t("Данных пока нет")}
        </p>
      </div>
    </a>`;
}

// ---------- Страница «Мои питомцы» ----------

function petsView() {
  return html`
    ${pageHeading({
      title: t("Те, о ком мы заботимся"),
      note: t("Маленькие личности с большой историей."),
      kind: "pet",
      button: t("Добавить питомца"),
    })}
    ${
      state.pets.length
        ? html`<div class="pet-grid">${state.pets.map(petCard)}</div>`
        : emptyCard(t("Здесь появятся ваши питомцы."))
    }`;
}

function petCard(pet) {
  const healthRecords = state.health.filter((record) =>
    sameId(record.pet, pet.id),
  );
  const weight = lastWeight(pet.id);
  return html`
    <article class="card pet-card">
      ${petAvatar(pet)}
      <h2>${pet.name}</h2>
      <p class="muted">${t(pet.species)} · ${pet.breed || t("Без указанной породы")}</p>
      <dl>
        <dt>${t("День рождения")}</dt>
        <dd>${pet.birth ? formatDate(pet.birth) : t("Не указан")}</dd>
        <dt>${t("Возраст")}</dt>
        <dd>${petAge(pet) || t("Неизвестен")}</dd>
        <dt>${t("Последний вес")}</dt>
        <dd>${weight ? `${formatWeight(weight.weight)} ${t("кг")}` : t("не измерен")}</dd>
        <dt>${t("Записей здоровья")}</dt>
        <dd>${healthRecords.length}</dd>
      </dl>
      <div class="pet-actions">
        <button class="button light full" data-action="edit" data-kind="pet" data-id="${pet.id}">${t("Изменить карточку")}</button>
        ${pet.public_token && html`
          <a
            class="button light full"
            href="${API_ROOT}/p/${pet.public_token}"
            target="_blank"
            rel="noopener"
          >${t("QR-паспорт")}</a>`}
      </div>
    </article>`;
}

// ---------- Страница «Здоровье» ----------

// Питомец, чья история открыта: выбранный или первый в списке.
function historyPet() {
  return (
    state.pets.find((pet) => sameId(pet.id, ui.historyPet)) ?? state.pets[0] ?? null
  );
}

function healthView() {
  const pet = historyPet();
  const petRecords = healthRecordsFor(pet?.id);
  const visits = visitsFor(pet?.id);
  const medications = medicationsFor(pet?.id);
  const otherRecords = petRecords.filter(
    (record) => record.type !== VISIT_TYPE && record.type !== MEDICINE_TYPE,
  );
  const otherFilters = ["Все", ...HISTORY_TYPES.map(([value]) => value)].filter(
    (type) =>
      type === "Все" ||
      (type !== VISIT_TYPE &&
        type !== MEDICINE_TYPE &&
        otherRecords.some((record) => record.type === type)),
  );
  const activeFilter = otherFilters.includes(ui.historyType)
    ? ui.historyType
    : "Все";
  const filteredOther = otherRecords
    .filter((record) => activeFilter === "Все" || record.type === activeFilter)
    .sort(newestHealthFirst);
  return html`
    ${pageHeading({
      title: t("Здоровье в деталях"),
      note: t("История заботы, которую легко восстановить."),
      kind: "health",
      button: t("Добавить запись"),
    })}
    <div class="notice">${t("Личная карта наблюдений не заменяет консультацию ветеринара.")}</div>
    ${
      pet
        ? html`
            <div class="filters pet-tabs" role="group" aria-label="${t("Питомец")}">
              ${state.pets.map(
                (item) => html`<button
                  class="filter ${sameId(item.id, pet.id) && "active"}"
                  data-action="select-history-pet"
                  data-pet="${item.id}"
                  aria-pressed="${String(sameId(item.id, pet.id))}"
                >${petAvatar(item, "small")} ${item.name}</button>`,
              )}
            </div>
            ${medCard(pet)}
            ${healthSummary(pet)}

            <section class="medical-section">
              <div class="section-head">
                <div>
                  <p class="day-label">${t("ПРИЁМЫ В КЛИНИКЕ")}</p>
                  <h2>${t("Приёмы в клинике")}</h2>
                  <p class="muted">${t("Зачем обращались и что сделали.")}</p>
                </div>
                <button class="button light" data-action="add" data-kind="visit">+ ${t("Добавить приём")}</button>
              </div>
              ${
                visits.length
                  ? html`<div class="medical-grid">${visits.map(visitCard)}</div>`
                  : emptyCard(t("Пока нет приёмов в клинике."))
              }
            </section>

            <section class="medical-section">
              <div class="section-head">
                <div>
                  <p class="day-label">${t("ПРЕПАРАТЫ")}</p>
                  <h2>${t("Препараты")}</h2>
                  <p class="muted">${t("Дозировка, причина назначения и результат.")}</p>
                </div>
                <button class="button light" data-action="add" data-kind="medicine">+ ${t("Добавить препарат")}</button>
              </div>
              ${
                medications.length
                  ? html`<div class="medical-grid">${medications.map(medicineCard)}</div>`
                  : emptyCard(t("Пока нет записей о препаратах."))
              }
            </section>

            <section class="medical-section">
              <div class="section-head">
                <div>
                  <p class="day-label">${t("ДРУГИЕ ЗАПИСИ")}</p>
                  <h2>${t("Вакцинации, обработки и другое")}</h2>
                </div>
                <button class="button light" data-action="add" data-kind="health">+ ${t("Добавить запись")}</button>
              </div>
              ${otherRecords.length
                ? html`
                    <div class="filters" role="group" aria-label="${t("Тип записи")}">
                      ${otherFilters.map(
                        (type) => html`<button
                          class="filter ${activeFilter === type && "active"}"
                          data-action="filter-history"
                          data-filter="${type}"
                          aria-pressed="${String(activeFilter === type)}"
                        >${t(type)}</button>`,
                      )}
                    </div>
                    ${
                      filteredOther.length
                        ? html`<div class="timeline">${filteredOther.map(healthRecord)}</div>`
                        : emptyCard(t("Нет записей с выбранным типом."))
                    }`
                : emptyCard(
                    petRecords.length
                      ? t("У этого питомца пока нет других записей.")
                      : t("У этого питомца пока нет записей здоровья."),
                  )}
            </section>`
        : emptyCard(t("Пока нет записей здоровья."))
    }`;
}

const VISIT_TYPE = "Визит к ветеринару";
const MEDICINE_TYPE = "Препарат";

const healthRecordsFor = (petId) =>
  state.health.filter((record) => sameId(record.pet, petId));
const newestHealthFirst = (a, b) => byDateTime(b, a);
const visitsFor = (petId) =>
  healthRecordsFor(petId)
    .filter((record) => record.type === VISIT_TYPE)
    .sort(newestHealthFirst);
const medicationsFor = (petId) =>
  healthRecordsFor(petId)
    .filter((record) => record.type === MEDICINE_TYPE)
    .sort(newestHealthFirst);

function nextVisitFor(petId) {
  return visitsFor(petId)
    .filter((record) => record.next_date && record.next_date >= todayKey())
    .sort((a, b) => a.next_date.localeCompare(b.next_date))[0];
}

function healthSummary(pet) {
  const visits = visitsFor(pet.id);
  const lastVisit = visits[0];
  const nextVisit = nextVisitFor(pet.id);
  const activeMedications = medicationsFor(pet.id).filter(
    (record) => !record.next_date || record.next_date >= todayKey(),
  );
  return html`
    <div class="medical-summary">
      <article class="card summary-card">
        <span class="eyebrow">${t("ПОСЛЕДНИЙ ПРИЁМ")}</span>
        ${
          lastVisit
            ? html`<strong>${lastVisit.title}</strong>
                <small>${formatDate(lastVisit.date)}${lastVisit.clinic && ` · ${lastVisit.clinic}`}</small>`
            : html`<strong>${t("Пока не было")}</strong>`
        }
      </article>
      <article class="card summary-card">
        <span class="eyebrow">${t("СЛЕДУЮЩИЙ ВИЗИТ")}</span>
        ${
          nextVisit
            ? html`<strong>${formatDate(nextVisit.next_date)}</strong>
                <small>${nextVisit.title}</small>`
            : html`<strong>${t("Не запланирован")}</strong>`
        }
      </article>
      <article class="card summary-card">
        <span class="eyebrow">${t("АКТИВНЫЕ ПРЕПАРАТЫ")}</span>
        <strong>${activeMedications.length || t("Нет")}</strong>
        <small>${
          activeMedications.length
            ? activeMedications.slice(0, 2).map((record) => record.title).join(" · ")
            : t("Курсов сейчас нет")
        }</small>
      </article>
    </div>`;
}

function visitCard(record) {
  return html`
    <article class="card record medical-card visit-card">
      <div class="section-head">
        <span class="eyebrow">${formatDate(record.date)}</span>
        <span class="badge">${t("Визит")}</span>
      </div>
      <h3>${record.title}</h3>
      ${
        (record.time || record.clinic || record.doctor) &&
        html`<p class="medical-where">${[record.time, record.clinic, record.doctor].filter(Boolean).join(" · ")}</p>`
      }
      ${record.note && html`<p class="record-field"><b>${t("Зачем обращались:")}</b> ${record.note}</p>`}
      ${record.vet_conclusion && html`<p class="record-field"><b>${t("Что сделали:")}</b> ${record.vet_conclusion}</p>`}
      ${record.next_date && html`<p class="record-next">${t("Следующий визит:")} ${formatDate(record.next_date)}</p>`}
      <div class="actions">
        <button class="button light" data-action="edit" data-kind="visit" data-id="${record.id}">${t("Изменить")}</button>
        <button class="button-danger" data-action="delete" data-bucket="history" data-id="${record.id}">${t("Удалить запись")}</button>
      </div>
    </article>`;
}

function medicineCard(record) {
  return html`
    <article class="card record medical-card medicine-card">
      <div class="section-head">
        <span class="eyebrow">${formatDate(record.date)}</span>
        <span class="badge warn">${t("Препарат")}</span>
      </div>
      <h3>${record.title}</h3>
      ${record.dosage && html`<p class="medical-where"><b>${t("Дозировка / схема:")}</b> ${record.dosage}</p>`}
      ${record.note && html`<p class="record-field"><b>${t("Зачем назначен:")}</b> ${record.note}</p>`}
      ${record.vet_conclusion && html`<p class="record-field"><b>${t("Результат:")}</b> ${record.vet_conclusion}</p>`}
      ${record.next_date && html`<p class="record-next">${t("Курс до:")} ${formatDate(record.next_date)}</p>`}
      <div class="actions">
        <button class="button light" data-action="edit" data-kind="medicine" data-id="${record.id}">${t("Изменить")}</button>
        <button class="button-danger" data-action="delete" data-bucket="history" data-id="${record.id}">${t("Удалить запись")}</button>
      </div>
    </article>`;
}

// Медкарта питомца: в БД она одна на питомца (OneToOne) и может быть ещё не создана.
function medCard(pet) {
  const card = state.medCards.find((item) => sameId(item.pet, pet.id));
  const weight =
    card?.weight === "" || card?.weight == null
      ? t("не указан")
      : `${formatWeight(card.weight)} ${t("кг")}`;
  const last = lastWeight(pet.id);
  const points = state.weights
    .filter((item) => sameId(item.pet, pet.id))
    .sort((a, b) => a.date.localeCompare(b.date));
  return html`
    <article class="card record">
      <span class="eyebrow">${t("МЕДКАРТА")}</span>
      <div class="pet-title">
        ${petAvatar(pet)}
        <h2>${pet.name}</h2>
      </div>
      ${
        card
          ? html`
              <p>${t("Вес:")} ${weight}</p>
              <p>${t("Аллергии:")} ${card.allergies || t("не указаны")}</p>
              <p>${t("Хронические заболевания:")} ${card.chronic_conditions || t("не указаны")}</p>
              <p>${t("Заметки:")} ${card.notes || t("нет")}</p>`
          : html`<p>${t("Медкарта ещё не заполнена.")}</p>`
      }
      <p class="day-label">${t("ДИНАМИКА ВЕСА")}</p>
      ${
        points.length >= 2
          ? html`<canvas
                class="weight-chart"
                data-pet="${pet.id}"
                data-action="expand-weight-chart"
                role="button"
                title="${t("Развернуть график")}"
                width="720"
                height="250"
              ></canvas>
              <p class="muted chart-caption">${t("Последний замер:")} ${formatWeight(last.weight)} ${t("кг")} · ${formatDate(last.date)} · ${t("нажмите на график, чтобы развернуть")}</p>`
          : html`<p class="muted">${t("Для графика нужно хотя бы два замера — вписывайте вес в медкарте или добавляйте замер за другую дату в её форме.")}</p>`
      }
      <div class="actions center">
        <button class="button light full" data-action="edit" data-kind="medcard" data-id="${pet.id}">${card ? t("Изменить") : t("Заполнить")}</button>
      </div>
      ${pet.public_token && html`
        <div class="passport-share">
          <span class="eyebrow">${t("QR-ПАСПОРТ")}</span>
          <div class="passport-share-body">
            <img
              class="passport-qr-thumb"
              src="${API_ROOT}/p/${pet.public_token}/qr.svg"
              alt="${t("QR-код паспорта")}"
              loading="lazy"
            />
            <div>
              <p class="muted">${t("Ссылка для ветеринара или того, кто найдёт питомца. Открывается без входа.")}</p>
              <div class="passport-actions">
                <a
                  class="button light full"
                  href="${API_ROOT}/p/${pet.public_token}"
                  target="_blank"
                  rel="noopener"
                >${t("Открыть паспорт")}</a>
                <a
                  class="button light full"
                  href="${API_ROOT}/p/${pet.public_token}/passport.pdf"
                  target="_blank"
                  rel="noopener"
                >${t("Скачать PDF")}</a>
                <button
                  class="button light full"
                  type="button"
                  data-action="rotate-passport"
                  data-pet="${pet.id}"
                >${t("Перевыпустить ссылку")}</button>
              </div>
            </div>
          </div>
        </div>`}
    </article>`;
}

function healthRecord(record) {
  const isMedicine = record.type === MEDICINE_TYPE;
  return html`
    <article class="card record timeline-item ${isMedicine && "medicine"}">
      <div class="section-head">
        <span class="eyebrow">${petTag(record.pet)} · ${t(record.type)}</span>
        <span class="muted">${formatDate(record.date)}${record.time && ` · ${record.time}`}</span>
      </div>
      <h2>${record.title}</h2>
      ${record.note && html`<p class="record-field"><b>${t("Причина и наблюдения:")}</b> ${record.note}</p>`}
      ${record.vet_conclusion && html`<p class="record-field"><b>${t("Что сделано:")}</b> ${record.vet_conclusion}</p>`}
      ${record.next_date && html`<p class="record-next">${t("Следующая дата:")} ${formatDate(record.next_date)}</p>`}
      <div class="actions">
        <button class="button light" data-action="edit" data-kind="health" data-id="${record.id}">${t("Изменить")}</button>
        <button class="button-danger" data-action="delete" data-bucket="history" data-id="${record.id}">${t("Удалить запись")}</button>
      </div>
    </article>`;
}

// ---------- Страница «Питание» ----------

const FOOD_FILTERS = ["Все", "Подошло", "Не подошло", "Наблюдать"];

function foodView() {
  const items = state.food.filter(
    (item) => ui.foodFilter === "Все" || item.status === ui.foodFilter,
  );
  const emptyText = state.food.length
    ? t("Нет записей с выбранной оценкой.")
    : t("Пока нет записей о питании.");
  return html`
    ${pageHeading({
      title: t("Подходит именно им"),
      note: t("Корма, предпочтения и ваши наблюдения."),
      kind: "food",
      button: t("Добавить корм"),
    })}
    <div class="filters">${FOOD_FILTERS.map(foodFilterButton)}</div>
    ${
      items.length
        ? html`<div class="food-grid">${items.map(foodCard)}</div>`
        : emptyCard(emptyText)
    }`;
}

function foodFilterButton(value) {
  return html`<button class="filter ${ui.foodFilter === value && "active"}" data-action="filter-food" data-filter="${value}">${t(value)}</button>`;
}

function foodCard(item) {
  return html`
    <article class="card record">
      <span class="eyebrow">${petTag(item.pet)}</span>
      <h2>${item.title}</h2>
      <p>${item.note}</p>
      <div class="section-head">
        <span class="badge ${item.status !== "Подошло" && "warn"}">${t(item.status)}</span>
        <button class="button-danger" data-action="delete" data-bucket="food" data-id="${item.id}">${t("Удалить")}</button>
      </div>
    </article>`;
}

// ---------- Страница «Напоминания» ----------

function remindersView() {
  const items = [...state.events].sort(byDateTime);
  return html`
    ${pageHeading({
      title: t("Важное не потеряется"),
      note: t("Процедуры и маленькие дела на каждый день."),
      kind: "event",
      button: t("Добавить напоминание"),
    })}
    ${
      items.length
        ? html`<section class="card">${items.map(reminderItem)}</section>`
        : emptyCard(t("Пока нет напоминаний."))
    }`;
}

function reminderItem(item) {
  const isOverdue = item.date < todayKey() && !item.done;
  return html`
    <div class="reminder">
      <p class="day-label">${formatDate(item.date)}${isOverdue && ` · ${t("ПРОСРОЧЕНО")}`}</p>
      ${eventRow(item)}
      <div class="actions">
        <button class="button" data-action="export" data-id="${item.id}">${t("В календарь")}</button>
        <button class="button-danger" data-action="delete" data-bucket="history" data-id="${item.id}">${t("Удалить")}</button>
      </div>
    </div>`;
}

// ---------- Страница «Профиль» ----------

const fullName = (user) => [user.first_name, user.last_name].filter(Boolean).join(" ");

function profileView() {
  const user = ui.user;
  const stats = [
    [t("Питомцев"), state.pets.length],
    [t("Записей здоровья"), state.health.length],
    [t("Напоминаний"), state.events.length],
    [t("Записей о питании"), state.food.length],
  ];
  return html`
    ${pageHeading({
      title: t("Мой профиль"),
      note: t("Ваши данные и настройки входа."),
      kind: "profile",
      button: t("Редактировать профиль"),
    })}
    <div class="profile">
      <section class="card profile-card">
        <div class="avatar">${initial(fullName(user) || user.username).toUpperCase()}</div>
        <h2>${fullName(user) || user.username}</h2>
        <p class="muted">@${user.username}</p>
        <dl>
          <dt>${t("Почта")}</dt>
          <dd>${user.email}</dd>
          <dt>${t("Телефон")}</dt>
          <dd>${user.phone || t("Не указан")}</dd>
          <dt>${t("Часовой пояс")}</dt>
          <dd>${user.timezone || "UTC"}</dd>
          <dt>${t("С нами с")}</dt>
          <dd>${new Date(`${user.date_joined}T12:00:00`).toLocaleDateString(PETPULSE_LOCALE, { day: "numeric", month: "long", year: "numeric" })}</dd>
        </dl>
      </section>
      <div class="profile-side">
        <section class="card">
          <div class="section-head">
            <h2>${t("Забота в цифрах")}</h2>
          </div>
          <div class="profile-stats">
            ${stats.map(([label, value]) => html`
              <div>
                <div class="metric">${value}</div>
                <p class="muted">${label}</p>
              </div>`)}
          </div>
        </section>
        ${pushCard()}
        <section class="card">
          <div class="section-head">
            <h2>${t("Экскурсия")}</h2>
          </div>
          <p class="muted">${t("Короткий тур по главным экранам: главная, здоровье, медпаспорт, напоминания и питание.")}</p>
          <div class="actions">
            <button class="button light" data-action="tour-start">${t("Начать экскурсию")}</button>
          </div>
        </section>
        <section class="card">
          <div class="section-head">
            <h2>${t("Безопасность")}</h2>
          </div>
          <p class="muted">${t("Используйте надёжный пароль, который не совпадает с логином и почтой.")}</p>
          <div class="actions">
            <button class="button light" data-action="add" data-kind="password">${t("Сменить пароль")}</button>
            <button class="button-danger" data-action="logout">${t("Выйти из аккаунта")}</button>
          </div>
        </section>
        ${tamagochiCard()}
      </div>
    </div>`;
}

const PUSH_STATUS = {
  unsupported: t(
    "Браузер не поддерживает уведомления или сайт открыт не по HTTPS. На iPhone сначала добавьте сайт на экран «Домой».",
  ),
  unavailable: t("Уведомления пока не настроены на сервере."),
  denied: t(
    "Уведомления запрещены в настройках браузера. Разрешите их для этого сайта и обновите страницу.",
  ),
  off: t("Пришлём напоминание накануне и в день процедуры."),
  on: t("Уведомления включены в этом браузере."),
};

function pushCard() {
  return html`
    <section class="card">
      <div class="section-head">
        <h2>${t("Уведомления")}</h2>
      </div>
      <p class="muted">${PUSH_STATUS[ui.push]}</p>
      ${ui.push === "off" && html`
        <div class="actions">
          <button class="button" data-action="push-on">${t("Включить уведомления")}</button>
        </div>`}
      ${ui.push === "on" && html`
        <div class="actions">
          <button class="button light" data-action="push-off">${t("Выключить уведомления")}</button>
        </div>`}
    </section>`;
}

// ---------- Тамагочи ----------

// Виджет из pet-widget.js живёт в углу экрана на всех страницах.
// Имя и тип хранятся на сервере (модель Tamagochi), положение на экране — в браузере.
const TAMAGOCHI_TYPES = [
  ["dog", t("Собака")],
  ["cat", t("Кот")],
];

function tamagochiCard() {
  const pet = PetApp.getPet();
  return html`
    <section class="card">
      <div class="section-head">
        <h2>${t("Тамагочи")}</h2>
      </div>
      <p class="muted">
        ${pet
          ? t("Питомец «{name}» живёт в углу экрана. Его можно таскать мышкой и гладить кликом.", { name: pet.petName })
          : t("Заведите виртуального питомца — он будет гулять по сайту.")}
      </p>
      ${inputField("tamagochi-name", t("Имя"), { value: pet?.petName ?? "", maxlength: 20 })}
      ${selectField("tamagochi-type", t("Тип"), TAMAGOCHI_TYPES, pet?.petType ?? "dog")}
      <div class="actions">
        ${pet
          ? html`
            <button class="button light" data-action="tamagochi-play">${pet.isPlaying ? t("Стоп") : t("Играть")}</button>
            <button class="button-danger" data-action="tamagochi-delete">${t("Удалить")}</button>`
          : html`<button class="button" data-action="tamagochi-create">${t("Создать")}</button>`}
      </div>
    </section>`;
}

// ---------- График динамики веса ----------

// Простая линия по точкам на canvas: библиотеки не нужны.
// canvas.width/height — размеры в пикселях, CSS растягивает по ширине карточки.
// width > 800px — большое окно развёрнутого графика: масштабируем линии и подписи.
function drawLineChart(canvas, points) {
  const ctx = canvas.getContext?.("2d");
  if (!ctx || points.length < 2) return;
  const width = canvas.width;
  const height = canvas.height;
  const scale = width > 800 ? 1.7 : 1;
  const pad = { top: 18, right: 14, bottom: 26, left: 44 };
  for (const key of Object.keys(pad)) pad[key] *= scale;
  const values = points.map((point) => Number(point.weight));
  const min = Math.min(...values);
  const max = Math.max(...values);
  // одна точка не задаёт масштаб: расширяем диапазон вокруг единственного значения
  const low = min === max ? min - 1 : min - (max - min) * 0.15;
  const high = min === max ? max + 1 : max + (max - min) * 0.15;
  const x = (index) => pad.left + (index / (points.length - 1)) * (width - pad.left - pad.right);
  const y = (value) =>
    pad.top + (1 - (value - low) / (high - low)) * (height - pad.top - pad.bottom);

  ctx.clearRect(0, 0, width, height);
  // сетка и подписи шкал
  ctx.lineWidth = 1;
  ctx.strokeStyle = "#dfe9e4";
  ctx.beginPath();
  ctx.moveTo(pad.left, pad.top);
  ctx.lineTo(width - pad.right, pad.top);
  ctx.moveTo(pad.left, height - pad.bottom);
  ctx.lineTo(width - pad.right, height - pad.bottom);
  ctx.stroke();
  ctx.fillStyle = "#687570";
  ctx.font = `${Math.round(11 * scale)}px Trebuchet MS, Arial, sans-serif`;
  ctx.textAlign = "right";
  ctx.textBaseline = "middle";
  ctx.fillText(formatWeight(Math.round(high * 10) / 10), pad.left - 6, pad.top);
  ctx.fillText(formatWeight(Math.round(low * 10) / 10), pad.left - 6, height - pad.bottom);

  ctx.strokeStyle = "#258a67";
  ctx.lineWidth = 2.5 * scale;
  ctx.lineJoin = "round";
  ctx.beginPath();
  values.forEach((value, index) =>
    index ? ctx.lineTo(x(index), y(value)) : ctx.moveTo(x(index), y(value)),
  );
  ctx.stroke();
  ctx.fillStyle = "#258a67";
  values.forEach((value, index) => {
    ctx.beginPath();
    ctx.arc(x(index), y(value), 3.5 * scale, 0, Math.PI * 2);
    ctx.fill();
  });

  // даты по оси X: первая, последняя и промежуточные, если они не слипаются.
  // Минимальный зазор gap подобран под ширину подписи «1 окт.» при 11px.
  ctx.fillStyle = "#687570";
  ctx.textBaseline = "alphabetic";
  const gap = 52 * scale;
  const spacing = (width - pad.left - pad.right) / (points.length - 1);
  const step = Math.max(1, Math.ceil(gap / spacing));
  const indexes = [];
  for (let i = 0; i < points.length; i += step) indexes.push(i);
  if (indexes.at(-1) !== points.length - 1) indexes.push(points.length - 1);
  const edgeGap = 55 * scale; // подпись у кромки не должна налезать на метки в углах
  indexes.forEach((index) => {
    const isLast = index === points.length - 1;
    const px = x(index);
    if (index !== 0 && !isLast && (px - pad.left < edgeGap || width - pad.right - px < edgeGap)) return;
    const align = isLast ? "right" : "left";
    const pxX = isLast ? width - pad.right : px;
    ctx.textAlign = align;
    ctx.fillText(formatDate(points[index].date), pxX, height - 7 * scale);
  });
}

// innerHTML очищает и заменяет canvas, поэтому после каждой перерисовки графики рисуются заново.
function drawWeightCharts() {
  document.querySelectorAll("canvas[data-pet]").forEach((canvas) => {
    const weights = state.weights
      .filter((item) => sameId(item.pet, canvas.dataset.pet))
      .sort((a, b) => a.date.localeCompare(b.date));
    drawLineChart(canvas, weights);
  });
}

// Большой график по клику на маленький в карточке (#chart-viewer в index.html):
// то же черчение, но у canvas крупные внутренние размеры, поэтому всё читаемо.
function openWeightChart(petId) {
  const weights = state.weights
    .filter((item) => sameId(item.pet, petId))
    .sort((a, b) => a.date.localeCompare(b.date));
  if (weights.length < 2) {
    toast(t("Для графика нужно хотя бы два замера."));
    return;
  }
  $("#chart-title").textContent = t("Динамика веса · {name}", { name: findById(state.pets, petId)?.name ?? "" });
  $("#chart-viewer").showModal();
  drawLineChart($("#big-weight-chart"), weights);
}

// ---------- Страницы и навигация ----------

// title показывается во вкладке браузера: «<title> · PetPulse».
const PAGES = {
  home: { title: t("Главная"), view: homeView },
  pets: { title: t("Мои питомцы"), view: petsView },
  health: { title: t("Здоровье"), view: healthView },
  food: { title: t("Питание"), view: foodView },
  reminders: { title: t("Напоминания"), view: remindersView },
  profile: { title: t("Профиль"), view: profileView },
};

// location.hash начинается с «#», поэтому первый символ отбрасываем.
function currentPage() {
  const name = location.hash.slice(1);
  // Профиль есть только у вошедшего пользователя
  if (name === "profile" && !ui.user) return "home";
  return Object.hasOwn(PAGES, name) ? name : "home";
}

function render() {
  const page = currentPage();
  document.title = `${PAGES[page].title} · PetPulse`;
  document
    .querySelectorAll("nav a")
    .forEach((link) => link.classList.toggle("active", link.hash === `#${page}`));
  $("#main").innerHTML = PAGES[page].view().toString();
  drawWeightCharts();
}

// ---------- Форма добавления и редактирования ----------

// attrs — дополнительные атрибуты input готовым html``, например step и min для числа.
function inputField(
  name,
  label,
  { type = "text", value = "", required = false, maxlength = 100, attrs = "" } = {},
) {
  return html`
    <div class="field">
      <label for="field-${name}">${label}${required && " *"}</label>
      <input id="field-${name}" name="${name}" type="${type}" value="${value}" maxlength="${maxlength}" ${attrs} ${required && "required"}>
    </div>`;
}

function selectField(name, label, options, selected) {
  return html`
    <div class="field">
      <label for="field-${name}">${label}</label>
      <select name="${name}" id="field-${name}">
        ${options.map(([value, text]) => html`<option value="${value}" ${value === selected && "selected"}>${text}</option>`)}
      </select>
    </div>`;
}

const petField = (selected) =>
  selectField(
    "pet",
    t("Питомец"),
    state.pets.map((pet) => [pet.id, pet.name]),
    selected != null ? String(selected) : undefined,
  );
const titleField = (label = t("Название"), value = "") =>
  inputField("title", label, { required: true, value });
const dateField = (value) =>
  inputField("date", t("Дата"), {
    type: "date",
    value: value || todayKey(),
    required: true,
  });
const textareaField = (name, label, value = "") => html`
  <div class="field">
    <label for="field-${name}">${label}</label>
    <textarea id="field-${name}" name="${name}" maxlength="2000">${value}</textarea>
  </div>`;
const noteField = () => textareaField("note", t("Наблюдения и заметки"));

// Ограничение сервера: PHOTO_MAX_SIZE во views.py = 10МБ, nginx режет по 12МБ.
// Проверяем заранее, чтобы не гонять большой файл зря.
const PHOTO_MAX_SIZE = 10 * 1024 * 1024;

const photoField = (pet) => html`
  <div class="field">
    <label for="field-photo">${pet.photo ? t("Заменить фото") : t("Фото")}</label>
    ${pet.photo && html`<img class="photo-preview" src="${pet.photo}" alt="${t("Текущее фото")}">`}
    <input id="field-photo" name="photo" type="file" accept="image/*">
    ${pet.photo && html`
      <label class="checkbox">
        <input type="checkbox" name="remove_photo"> ${t("Удалить фото")}
      </label>`}
  </div>`;

// Варианты поля «Тип» — это History.TYPE_CHOICES из models.py, значение уходит в БД как есть.
const HISTORY_TYPES = [
  ["Вакцинация", t("Вакцинация")],
  ["Обработка", t("Обработка от паразитов")],
  ["Визит к ветеринару", t("Визит к ветеринару")],
  ["Измерение", t("Измерение")],
  ["Препарат", t("Препарат")],
  ["Другое", t("Другое")],
];

const HEALTH_TYPES = HISTORY_TYPES.filter(
  ([value]) => value !== VISIT_TYPE && value !== MEDICINE_TYPE,
);

// Описание каждой формы:
//   bucket   — ключ state (он же ресурс в RESOURCES), куда сохраняем
//   defaults — поля, которых нет в форме, но нужны новой записи (получает id из openEditor)
//   find     — как искать редактируемую запись, если не по её id
//   save     — своё сохранение вместо saveItem (для форм, не связанных с питомцами)
//   noPet    — форму можно открыть, даже если питомцев ещё нет
//   check    — проверка значений до отправки (values, form), возвращает текст ошибки
//   afterSave — что сделать с сохранённой записью (например, загрузить фото), возвращает её новую версию
//   title, fields — заголовок и набор полей; item — редактируемая запись, если она есть
const EDITORS = {
  pet: {
    bucket: "pets",
    noPet: true,
    title: (item) => (item ? t("Карточка питомца") : t("Знакомимся с питомцем")),
    fields: (item = {}) => [
      inputField("name", t("Имя"), { value: item.name, required: true }),
      selectField(
        "species",
        t("Вид"),
        [
          ["Кот", t("Кот")],
          ["Собака", t("Собака")],
          ["Другое", t("Другой питомец")],
        ],
        item.species,
      ),
      inputField("breed", t("Порода"), { value: item.breed }),
      inputField("birth", t("Дата рождения"), { type: "date", value: item.birth }),
      photoField(item),
    ],
    check: (values, form) => {
      const file = form.elements.photo.files[0];
      if (file && !file.type.startsWith("image/")) return t("Выберите файл с картинкой.");
      if (file?.size > PHOTO_MAX_SIZE) return t("Фото должно быть не больше 10 МБ.");
      return "";
    },
    afterSave: async (pet, form) => {
      const file = form.elements.photo.files[0];
      if (file) return api.savePhoto(pet.id, file);
      if (form.elements.remove_photo?.checked) return api.removePhoto(pet.id);
      return pet;
    },
  },
  // Напоминание и запись здоровья — одна модель History, разница в поле done:
  // напоминание ещё не выполнено, запись здоровья — уже выполнена.
  event: {
    bucket: "history",
    defaults: () => ({ done: false }),
    title: () => t("Новое напоминание"),
    fields: () => [
      petField(),
      titleField(),
      dateField(),
      inputField("time", t("Время (необязательно)"), { type: "time" }),
      selectField("type", t("Тип"), HISTORY_TYPES),
    ],
  },
  health: {
    bucket: "history",
    defaults: () => ({ done: true }),
    title: () => t("Запись о здоровье"),
    fields: (item = {}) => [
      petField(item.pet),
      titleField(t("Название"), item.title ?? ""),
      dateField(item.date),
      selectField("type", t("Тип записи"), HEALTH_TYPES, item.type),
      textareaField("note", t("Причина и наблюдения"), item.note ?? ""),
      textareaField(
        "vet_conclusion",
        t("Что сделано и заключение"),
        item.vet_conclusion ?? "",
      ),
      inputField("next_date", t("Следующая дата (необязательно)"), {
        type: "date",
        value: item.next_date ?? "",
      }),
    ],
  },
  visit: {
    bucket: "history",
    defaults: () => ({ done: true, type: VISIT_TYPE }),
    title: (item) =>
      item ? t("Приём в клинике") : t("Новый приём в клинике"),
    fields: (item = {}) => [
      petField(item.pet),
      titleField(t("Повод / название"), item.title ?? ""),
      dateField(item.date),
      inputField("time", t("Время (необязательно)"), {
        type: "time",
        value: item.time ?? "",
      }),
      inputField("clinic", t("Клиника"), {
        value: item.clinic ?? "",
        maxlength: 200,
      }),
      inputField("doctor", t("Врач"), {
        value: item.doctor ?? "",
        maxlength: 150,
      }),
      textareaField("note", t("Зачем обращались"), item.note ?? ""),
      textareaField(
        "vet_conclusion",
        t("Что сделали и назначили"),
        item.vet_conclusion ?? "",
      ),
      inputField("next_date", t("Следующий визит (необязательно)"), {
        type: "date",
        value: item.next_date ?? "",
      }),
    ],
  },
  medicine: {
    bucket: "history",
    defaults: () => ({ done: true, type: MEDICINE_TYPE }),
    title: (item) => (item ? t("Препарат") : t("Новый препарат")),
    fields: (item = {}) => [
      petField(item.pet),
      titleField(t("Название препарата"), item.title ?? ""),
      dateField(item.date),
      inputField("dosage", t("Дозировка / схема"), {
        value: item.dosage ?? "",
        maxlength: 200,
      }),
      textareaField("note", t("Зачем назначен"), item.note ?? ""),
      textareaField(
        "vet_conclusion",
        t("Результат / что сделано"),
        item.vet_conclusion ?? "",
      ),
      inputField("next_date", t("Курс до (необязательно)"), {
        type: "date",
        value: item.next_date ?? "",
      }),
    ],
  },
  food: {
    bucket: "food",
    title: () => t("Новый корм"),
    fields: () => [
      petField(),
      titleField(t("Название корма")),
      dateField(),
      selectField("status", t("Переносимость"), plainOptions("Наблюдать", "Подошло", "Не подошло")),
      noteField(),
    ],
  },
  // У питомца одна медкарта, поэтому для неё id в openEditor — это id питомца.
  medcard: {
    bucket: "medCards",
    find: (petId) => state.medCards.find((card) => sameId(card.pet, petId)),
    defaults: (petId) => ({ pet: petId }),
    title: () => t("Медицинская карта"),
    fields: (card = {}) => [
      inputField("weight", t("Вес, кг"), {
        type: "number",
        value: card.weight,
        attrs: html`step="0.01" min="0" max="9999.99"`,
      }),
      html`<p class="muted">${t("Сохранённый вес запишется в график динамики как замер за сегодня.")}</p>`,
      html`<div class="field">
        <button type="button" class="button light" data-action="weight-entry">${t("Записать замер за другую дату")}</button>
      </div>`,
      textareaField("allergies", t("Аллергии"), card.allergies),
      textareaField("chronic_conditions", t("Хронические заболевания"), card.chronic_conditions),
      textareaField("notes", t("Заметки"), card.notes),
    ],
    afterSave: async (card) => {
      await reloadWeights().catch(console.error);
      return card;
    },
  },
  // Замер веса хранится отдельно от «текущего» веса в медкарте:
  // каждый замер — отдельная точка графика динамики.
  weight: {
    bucket: "weights",
    title: (item) => (item ? t("Замер веса") : t("Новый замер веса")),
    fields: (item = {}) => [
      petField(),
      inputField("weight", t("Вес, кг"), {
        type: "number",
        value: item.weight,
        required: true,
        attrs: html`step="0.01" min="0.01" max="9999.99"`,
      }),
      dateField(),
    ],
    check: (values) =>
      values.date > todayKey()
        ? t("Дата замера не может быть в будущем.")
        : "",
  },
  profile: {
    noPet: true,
    find: () => ui.user,
    save: async (values) =>
      showAccount(
        await auth.updateMe({
          ...values,
          timezone: (values.timezone || "").trim(),
        }),
      ),
    title: () => t("Редактирование профиля"),
    fields: (user) => [
      inputField("username", t("Логин"), { value: user.username, required: true, maxlength: 150 }),
      inputField("email", t("Почта"), { type: "email", value: user.email, required: true, maxlength: 254 }),
      inputField("phone", t("Телефон"), { type: "tel", value: user.phone, maxlength: 20 }),
      inputField("first_name", t("Имя"), { value: user.first_name, maxlength: 150 }),
      inputField("last_name", t("Фамилия"), { value: user.last_name, maxlength: 150 }),
      inputField("timezone", t("Часовой пояс"), {
        value: user.timezone || "UTC",
        required: true,
        maxlength: 64,
        attrs: html`placeholder="Europe/Moscow"`,
      }),
    ],
    check: ({ timezone }) => {
      const value = (timezone || "").trim();
      if (!value) return t("Укажите часовой пояс, например Europe/Moscow.");
      try {
        new Intl.DateTimeFormat("en-US", { timeZone: value });
        return "";
      } catch {
        return t("Неизвестный часовой пояс.");
      }
    },
  },
  password: {
    noPet: true,
    save: ({ old_password, new_password }) =>
      auth.changePassword({ old_password, new_password }),
    check: ({ new_password, new_password2 }) =>
      new_password === new_password2 ? "" : t("Пароли не совпадают."),
    title: () => t("Смена пароля"),
    fields: () => [
      inputField("old_password", t("Текущий пароль"), { type: "password", required: true, maxlength: 128 }),
      inputField("new_password", t("Новый пароль"), { type: "password", required: true, maxlength: 128, attrs: html`minlength="8"` }),
      inputField("new_password2", t("Повторите новый пароль"), { type: "password", required: true, maxlength: 128, attrs: html`minlength="8"` }),
    ],
  },
};

// Запись, которую редактирует форма; у новой записи её нет.
function findEditing(kind, id) {
  const editor = EDITORS[kind];
  // у форм со своим save редактируемый объект не зависит от id (профиль — всегда текущий пользователь)
  if (editor.save) return editor.find?.();
  if (id == null) return undefined;
  return editor.find ? editor.find(id) : findById(state[editor.bucket], id);
}

function openEditor(kind, id) {
  const editor = EDITORS[kind];
  if (!editor.noPet && !state.pets.length) {
    toast(t("Сначала добавьте питомца"));
    return;
  }
  const item = findEditing(kind, id);

  ui.editing = { kind, id };
  $("#dialog-title").textContent = editor.title(item);
  $("#fields").innerHTML = html`${editor.fields(item)}`.toString();
  $("#error").textContent = "";
  $("#editor").showModal();
  $("#fields input")?.focus();
}

// required пропускает пробелы, поэтому пустые после trim() проверяем отдельно.
const hasBlankRequired = (form) =>
  [...form.elements].some((element) => element.required && !element.value.trim());

$("#form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  // пароли не обрезаем: пробелы по краям — тоже часть пароля.
  // Файлы и флажки в values не попадают: их читает из формы afterSave.
  const values = Object.fromEntries(
    [...new FormData(form)]
      .filter(([key]) => !["file", "checkbox"].includes(form.elements[key].type))
      .map(([key, value]) => [
        key,
        form.elements[key].type === "password" ? value : value.trim(),
      ]),
  );

  if (!form.checkValidity() || hasBlankRequired(form)) {
    $("#error").textContent = t("Заполните обязательные поля и проверьте значения.");
    form.reportValidity();
    return;
  }
  if (values.birth > todayKey()) {
    $("#error").textContent = t("Дата рождения не может быть в будущем.");
    return;
  }

  const { kind, id } = ui.editing;
  const editor = EDITORS[kind];
  const problem = editor.check?.(values, form);
  if (problem) {
    $("#error").textContent = problem;
    return;
  }
  const existing = findEditing(kind, id);
  try {
    if (editor.save) await editor.save(values);
    else {
      const saved = await saveItem(editor.bucket, { ...editor.defaults?.(id), ...existing, ...values });
      // Запись уже на сервере: если afterSave упадёт, повторное «Сохранить» её обновит, а не создаст заново
      ui.editing.id = saved.id;
      if (editor.afterSave) replaceItem(editor.bucket, await editor.afterSave(saved, form));
    }
  } catch (error) {
    console.error(error);
    if (isUnauthorized(error)) {
      $("#editor").close();
      return;
    }
    // 400 — понятная пользователю причина от сервера (например, почта занята)
    $("#error").textContent =
      error.status === 400 ? error.message : t("Не удалось сохранить. Попробуйте ещё раз.");
    return;
  }
  $("#editor").close();
  render();
  toast(t("Сохранено"));
});

// «×» и «Отмена» просто закрывают окно, ничего не сохраняя.
["#close", "#cancel"].forEach((selector) =>
  $(selector).addEventListener("click", () => $("#editor").close()),
);

// Из замера веса возвращаемся к недозаполненной форме медкарты
// и восстанавливаем всё, что пользователь успел вписать до замера.
$("#editor").addEventListener("close", () => {
  if (!ui.pendingMedcard) return;
  const { petId, values } = ui.pendingMedcard;
  ui.pendingMedcard = null;
  openEditor("medcard", petId);
  const form = $("#form");
  for (const [name, value] of Object.entries(values)) {
    if (form.elements[name]) form.elements[name].value = value;
  }
});

// Большой график закрывается «×», Esc, кликом по затемнённому фону.
$("#chart-close").addEventListener("click", () => $("#chart-viewer").close());
$("#chart-viewer").addEventListener("click", (event) => {
  if (event.target === $("#chart-viewer")) $("#chart-viewer").close();
});

// ---------- Действия по клику ----------

// Сколько строка с отмеченным напоминанием остаётся на экране, пока играет анимация.
const DONE_ANIMATION_MS = 500;
const FADE_OUT_MS = 400; // должно совпадать с transition у .leaving в styles.css
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// Плавно скрывает элемент: растворяет и схлопывает по высоте.
// max-height нужно задать числом заранее, иначе переход от auto не анимируется.
function fadeOut(element) {
  element.style.maxHeight = `${element.offsetHeight}px`;
  element.getBoundingClientRect(); // фиксируем стартовое состояние перед сменой класса
  element.classList.add("leaving");
  return delay(FADE_OUT_MS);
}

// Кнопка в разметке: data-action="<имя>" и параметры в data-* (приходят в dataset),
// вторым аргументом приходит сама кнопка.
const actions = {
  add: ({ kind }) => openEditor(kind),
  edit: ({ kind, id }) => openEditor(kind, id),
  // Отдельная кнопка замера с карточки убрана: замер за сегодня записывается
  // полем «Вес» в форме медкарты, а за другую дату — отсюда, из её формы.
  "weight-entry": () => {
    const form = $("#form");
    const values = Object.fromEntries(new FormData(form));
    const { weight } = form.elements;
    const petId = ui.editing?.id;
    openEditor("weight");
    // openEditor мог отказать (нет питомца): тогда остаёмся в форме медкарты
    if (ui.editing?.kind !== "weight") return;
    ui.pendingMedcard = { petId, values };
    $("#field-pet").value = petId;
    // вес обычно уже вписан в форму — подсказываем его в замер
    if (weight.value) $("#field-weight").value = weight.value;
  },
  // Клик по графику карточки открывает его крупно в отдельном окне.
  "expand-weight-chart": ({ pet }) => openWeightChart(pet),
  "select-day": ({ day }) => {
    ui.day = day;
    render();
  },
  "filter-food": ({ filter }) => {
    ui.foodFilter = filter;
    render();
  },
  "select-history-pet": ({ pet }) => {
    ui.historyPet = pet;
    render();
  },
  "filter-history": ({ filter }) => {
    ui.historyType = filter;
    render();
  },
  "rotate-passport": async ({ pet }) => {
    if (
      !confirm(
        t("Перевыпустить ссылку? Старая ссылка, QR-код и PDF перестанут работать."),
      )
    )
      return;
    const saved = await api.rotatePassport(pet);
    replaceItem("pets", saved);
    render();
    toast(t("Ссылка на паспорт обновлена."));
  },
  "toggle-done": async ({ id }, button) => {
    const item = findById(state.history, id);
    if (!item) return;
    // Выполненная запись пропадает из списка напоминаний при перерисовке,
    // поэтому сначала показываем анимацию отметки и только потом рендерим.
    const row = button.closest(".event");
    if (!item.done) {
      row?.classList.add("done");
      button.setAttribute("aria-pressed", "true");
    }
    button.disabled = true;
    try {
      const [saved] = await Promise.all([
        saveItem("history", { ...item, done: !item.done }),
        item.done ? null : delay(DONE_ANIMATION_MS),
      ]);
      if (saved.done && row) await fadeOut(row.closest(".reminder") ?? row);
      render();
      if (saved.done) toast(t("Выполнено. Запись перенесена в «Здоровье»"));
    } catch (error) {
      row?.classList.toggle("done", item.done);
      button.removeAttribute("aria-pressed");
      button.disabled = false;
      throw error;
    }
  },
  delete: async ({ bucket, id }) => {
    if (!confirm(t("Удалить запись?"))) return;
    await removeItem(bucket, id);
    render();
  },
  export: ({ id }) => exportCalendar(id),
  // Переключатель RU/EN в шапке и в окне входа. Сервер запоминает язык
  // в cookie и в профиле, после чего страница перерисовывается на нём.
  "set-lang": async ({ lang }) => {
    if (!lang || lang === PETPULSE_LANG) return;
    await auth.setLanguage(lang);
    location.reload();
  },
  "tour-start": () => startTour(),
  "tour-next": () => nextTourStep(),
  "tour-prev": () => prevTourStep(),
  "tour-skip": () => endTour(),
  "auth-mode": ({ mode }) => setAuthMode(mode),
  "auth-close": () => hideAuth(),
  "push-on": async () => {
    await enablePush();
    render();
  },
  "push-off": async () => {
    await disablePush();
    render();
    toast(t("Уведомления выключены"));
  },
  logout: async () => {
    await forgetPushSubscription();
    await auth.logout();
    goHome();
    showGuest();
  },
  "tamagochi-create": async () => {
    const name = $("#field-tamagochi-name").value.trim();
    if (!name) {
      toast(t("Придумайте тамагочи имя."));
      return;
    }
    PetApp.showPet(await tamagochi.create({ name, type: $("#field-tamagochi-type").value }));
    render();
  },
  "tamagochi-play": () => PetApp.getPet()?.togglePlayMode(),
  "tamagochi-delete": async () => {
    if (!confirm(t("Удалить тамагочи?"))) return;
    await tamagochi.remove();
    PetApp.getPet()?.destroy();
  },
};

// Гость может смотреть сайт: переходить по страницам, листать дни и фильтры.
// Всё, что меняет данные, и профиль вместо действия предлагают зарегистрироваться.
// Перехват в фазе capture срабатывает раньше остальных обработчиков кликов.
const GUEST_ACTIONS = new Set([
  "select-day",
  "filter-food",
  "select-history-pet",
  "filter-history",
  "set-lang",
]);

function allowedForGuest(element) {
  if (element.matches("a[href^='#']")) return element.hash !== "#profile";
  return GUEST_ACTIONS.has(element.dataset.action);
}

document.addEventListener(
  "click",
  (event) => {
    if (ui.user || event.target.closest("#auth")) return;
    const target = event.target.closest("a, button");
    if (!target || allowedForGuest(target)) return;
    event.preventDefault();
    event.stopPropagation();
    showAuth("register");
  },
  true,
);

document.addEventListener("click", async (event) => {
  const target = event.target.closest("[data-action]");
  if (!target) return;
  try {
    await actions[target.dataset.action]?.(target.dataset, target);
  } catch (error) {
    console.error(error);
    if (!isUnauthorized(error)) toast(t("Не удалось выполнить действие. Попробуйте ещё раз."));
  }
});

// ---------- Экспорт в календарь (.ics) ----------

const escapeIcsText = (text) =>
  String(text)
    .replace(/\\/g, "\\\\")
    .replace(/\r?\n/g, "\\n")
    .replace(/;/g, "\\;")
    .replace(/,/g, "\\,");

function buildIcs(item) {
  const stamp = new Date()
    .toISOString()
    .replace(/[-:]/g, "")
    .replace(/\.\d{3}/, "");
  const start = item.date.replace(/-/g, "");
  const startLine = item.time
    ? `DTSTART:${start}T${item.time.replace(":", "")}00`
    : `DTSTART;VALUE=DATE:${start}`;

  return [
    "BEGIN:VCALENDAR",
    "VERSION:2.0",
    `PRODID:-//PetCare//Local Frontend//${PETPULSE_LANG.toUpperCase()}`,
    "BEGIN:VEVENT",
    `UID:${escapeIcsText(item.id)}@petcare.local`,
    `DTSTAMP:${stamp}`,
    startLine,
    `SUMMARY:${escapeIcsText(item.title)}`,
    `DESCRIPTION:${escapeIcsText(petName(item.pet))}`,
    "END:VEVENT",
    "END:VCALENDAR",
    "",
  ].join("\r\n");
}

function exportCalendar(id) {
  const item = findById(state.events, id);
  if (!item) return;
  const url = URL.createObjectURL(
    new Blob([buildIcs(item)], { type: "text/calendar;charset=utf-8" }),
  );
  const link = document.createElement("a");
  link.href = url;
  link.download = "petcare-event.ics";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  toast(t("Файл календаря подготовлен. Импорт выполните в вашем календаре."));
}

// ---------- Push-уведомления ----------

// Service worker и push работают только по HTTPS (или на localhost).
// На iPhone PushManager появляется, только если сайт открыт с экрана «Домой».
const pushSupported = () =>
  window.isSecureContext && "serviceWorker" in navigator && "PushManager" in window;

// Сервер отдаёт ключ в base64url, а pushManager.subscribe() ждёт байты.
function base64UrlToBytes(text) {
  const base64 = text.replace(/-/g, "+").replace(/_/g, "/");
  const padded = base64 + "=".repeat((4 - (base64.length % 4)) % 4);
  return Uint8Array.from(atob(padded), (char) => char.charCodeAt(0));
}

let pushKey = "";

// Регистрирует service worker и выясняет, подписан ли этот браузер.
async function initPush() {
  if (!pushSupported()) {
    ui.push = "unsupported";
    return;
  }
  pushKey = (await pushApi.key()).public_key;
  if (!pushKey) {
    ui.push = "unavailable";
    return;
  }
  const registration = await navigator.serviceWorker.register(`${API_ROOT}/sw.js`);
  const subscription = await registration.pushManager.getSubscription();
  if (Notification.permission === "denied") {
    ui.push = "denied";
  } else if (subscription) {
    // сервер мог не получить подписку при включении (сбой сети) — сохраняем повторно
    await pushApi.subscribe(subscription.toJSON());
    ui.push = "on";
  } else {
    ui.push = "off";
  }
}

// Разрешение на уведомления браузер даёт спросить только по действию пользователя (клику).
async function enablePush() {
  const permission = await Notification.requestPermission();
  if (permission !== "granted") {
    ui.push = permission === "denied" ? "denied" : "off";
    toast(t("Браузер не разрешил уведомления."));
    return;
  }
  const registration = await navigator.serviceWorker.ready;
  const subscription = await registration.pushManager.subscribe({
    userVisibleOnly: true, // каждое push-сообщение обязано показывать уведомление
    applicationServerKey: base64UrlToBytes(pushKey),
  });
  await pushApi.subscribe(subscription.toJSON());
  ui.push = "on";
  toast(t("Уведомления включены"));
}

async function disablePush() {
  const subscription = await currentPushSubscription();
  if (subscription) {
    await pushApi.unsubscribe(subscription.endpoint);
    await subscription.unsubscribe();
  }
  ui.push = "off";
}

async function currentPushSubscription() {
  if (!pushSupported()) return null;
  const registration = await navigator.serviceWorker.getRegistration(`${API_ROOT}/`);
  return registration ? registration.pushManager.getSubscription() : null;
}

// При выходе полностью отписываем браузер, чтобы напоминания не получал следующий,
// кто войдёт с этого устройства. Ошибка здесь не должна мешать выходу.
async function forgetPushSubscription() {
  try {
    await disablePush();
  } catch (error) {
    console.error(error);
  }
}

// ---------- Вход, регистрация и выход ----------

// Сброс открытого раздела на главную (выход, истёкшая сессия, конец тура).
// При обычной загрузке и перезагрузке (в том числе при смене языка) hash
// сохраняется, чтобы пользователь оставался на открытой странице.
function goHome() {
  history.replaceState(null, "", location.pathname + location.search);
}

// Гость видит сайт с пустыми данными; войти или зарегистрироваться
// ему предлагает окно #auth поверх страницы.
function showGuest() {
  ui.user = null;
  Object.assign(state, emptyState());
  if ($("#editor").open) $("#editor").close();
  hideTour();
  PetApp.removePet();
  $("#account-initial").textContent = "?";
  $("#account-name").textContent = t("Гость");
  $("#account-email").textContent = t("Войдите или зарегистрируйтесь");
  $("#admin-link").hidden = true;
  render();
}

function showAuth(mode = "login") {
  $("#auth").hidden = false;
  setAuthMode(mode);
}

function hideAuth() {
  $("#auth").hidden = true;
}

// Сессия могла закончиться посреди работы: любой 401 возвращает на главную с окном входа.
function isUnauthorized(error) {
  if (error.status !== 401) return false;
  goHome();
  showGuest();
  showAuth("login");
  toast(t("Сессия закончилась. Войдите снова."));
  return true;
}

function setAuthMode(mode) {
  document.querySelectorAll(".auth-tabs [data-action='auth-mode']").forEach((tab) => {
    const isActive = tab.dataset.mode === mode;
    tab.classList.toggle("active", isActive);
    tab.setAttribute("aria-pressed", String(isActive));
  });
  document.querySelectorAll(".auth-form").forEach((form) => {
    form.hidden = form.dataset.mode !== mode;
    form.reset();
    form.querySelector(".error").textContent = "";
  });
  $(".auth-judge").hidden = mode === "judge";
  $(`.auth-form[data-mode="${mode}"] input`).focus();
}

// Блок пользователя в боковой панели.
function showAccount(user) {
  ui.user = user;
  const name = fullName(user) || user.username;
  $("#account-initial").textContent = initial(name).toUpperCase();
  $("#account-name").textContent = name;
  $("#account-email").textContent = user.email;
  $("#admin-link").hidden = !user.is_staff;
}

async function startApp(user) {
  // Аккаунт мог быть создан на другом языке: сервер уже обновил cookie,
  // поэтому просто перерисовываем страницу на языке профиля.
  if (user.language && user.language !== PETPULSE_LANG) {
    location.reload();
    return;
  }
  // Часовой пояс браузера мог измениться (переезд/другое устройство):
  // тихо досылаем его, чтобы push приходил в локальные 08:00 и 20:00.
  const timezone = detectTimezone();
  if (timezone && timezone !== user.timezone) {
    try {
      await auth.setTimezone(timezone);
      user.timezone = timezone;
    } catch (error) {
      console.error(error);
    }
  }
  showAccount(user);
  hideAuth();
  try {
    const [data, pet] = await Promise.all([api.load(), tamagochi.get(), PetApp.ready]);
    Object.assign(state, data);
    if (pet) PetApp.showPet(pet);
    else PetApp.removePet();
  } catch (error) {
    console.error(error);
    if (isUnauthorized(error)) return;
    toast(t("Не удалось загрузить данные."));
  }
  // без уведомлений приложение работает как обычно, поэтому ошибку только логируем
  await initPush().catch(console.error);
  render();
  maybeStartTour();
}

// Обе формы устроены одинаково: проверяем поля, отправляем, при успехе входим в приложение.
// check возвращает текст ошибки, если значения не подходят ещё до запроса.
function handleAuthForm(form, { send, check = () => "" }) {
  const errorBox = form.querySelector(".error");
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const values = Object.fromEntries(new FormData(form));
    const problem =
      !form.checkValidity() || hasBlankRequired(form)
        ? t("Заполните обязательные поля и проверьте значения.")
        : check(values);
    if (problem) {
      errorBox.textContent = problem;
      form.reportValidity();
      return;
    }

    const submit = form.querySelector("[type=submit]");
    submit.disabled = true;
    try {
      await startApp(await send(values));
    } catch (error) {
      console.error(error);
      // 400 — понятная пользователю причина от сервера, остальное — сбой
      errorBox.textContent =
        [400, 403].includes(error.status) ? error.message : t("Сервер недоступен. Попробуйте позже.");
    } finally {
      submit.disabled = false;
    }
  });
}

handleAuthForm($("#login-form"), {
  send: ({ login, password }) => auth.login({ login: login.trim(), password }),
});

handleAuthForm($("#judge-form"), {
  send: ({ name, password }) => auth.judgeLogin({ name: name.trim(), password }),
});

handleAuthForm($("#register-form"), {
  check: ({ password, password2 }) =>
    password === password2 ? "" : t("Пароли не совпадают."),
  send: ({ username, email, phone, password }) =>
    auth.register({
      username: username.trim(),
      email: email.trim(),
      phone: phone.trim(),
      password,
      timezone: detectTimezone(),
    }),
});

// ---------- Экскурсия по демо-данным ----------

// Пять подсказок для жюри: что смотреть и где. Маршрут каждой подсказки
// совпадает с пунктом меню, поэтому тур сам переключает страницы.
const TOUR_STEPS = [
  {
    route: "home",
    title: t("Два питомца уже в системе"),
    text: t("В демо-аккаунте есть Барсик и Бублик. На главной видно, что происходит сегодня, ближайшие дела и последние замеры веса."),
  },
  {
    route: "health",
    title: t("Здоровье под контролем"),
    text: t("В медкарте — аллергии и хронические болезни, график веса за восемь месяцев (клик по графику раскрывает его крупно), отдельные разделы приёмов и препаратов и история процедур с заключениями врача."),
  },
  {
    route: "health",
    title: t("Медпаспорт по QR-коду"),
    text: t("В медкарте есть QR-медпаспорт: покажите его ветеринару или тому, кто найдёт питомца. Там фото, контакты владельца, аллергии, визиты, препараты и профилактика."),
  },
  {
    route: "reminders",
    title: t("Ничего не забыть"),
    text: t("Просроченные дела подсвечены, у каждого есть экспорт в календарь. В профиле можно включить push-уведомления: сводка приходит накануне и в день дела."),
  },
  {
    route: "food",
    title: t("Питание и тамагочи"),
    text: t("Отмечайте, как питомец переносит корм и что ему нравится. А виртуальный питомец живёт в профиле и гуляет по сайту на всех страницах."),
  },
];

let tourStep = 0;

// Тур показывается один раз на аккаунт; повторно его можно запустить из профиля.
const TOUR_VERSION = "v2";
const tourSeenKey = () =>
  `petpulse-tour:${TOUR_VERSION}:${ui.user?.id ?? "guest"}`;

function tourSeen() {
  try {
    return localStorage.getItem(tourSeenKey()) === "1";
  } catch {
    // приватный режим браузера: считаем, что тур уже показан, чтобы не мешать
    return true;
  }
}

function markTourSeen() {
  try {
    localStorage.setItem(tourSeenKey(), "1");
  } catch {
    /* нечего запоминать — тур просто покажется ещё раз */
  }
}

function showTourStep() {
  const step = TOUR_STEPS[tourStep];
  $("#tour-step").textContent = t("{current} из {total}", {
    current: tourStep + 1,
    total: TOUR_STEPS.length,
  });
  $("#tour-title").textContent = step.title;
  $("#tour-text").textContent = step.text;
  document
    .querySelectorAll("nav a")
    .forEach((link) => link.classList.toggle("tour-target", link.hash === `#${step.route}`));
  $("[data-action='tour-prev']").disabled = tourStep === 0;
  $("[data-action='tour-next']").textContent =
    tourStep === TOUR_STEPS.length - 1 ? t("Начать") : t("Далее");
  if (location.hash !== `#${step.route}`) location.hash = `#${step.route}`;
}

function startTour() {
  if (!ui.user) return;
  tourStep = 0;
  $("#tour").hidden = false;
  showTourStep();
}

function endTour() {
  hideTour();
  markTourSeen();
}

function hideTour() {
  $("#tour").hidden = true;
  document
    .querySelectorAll("nav a.tour-target")
    .forEach((link) => link.classList.remove("tour-target"));
}

function nextTourStep() {
  if (tourStep === TOUR_STEPS.length - 1) {
    endTour();
    goHome();
    render();
    return;
  }
  tourStep += 1;
  showTourStep();
}

function prevTourStep() {
  if (tourStep === 0) return;
  tourStep -= 1;
  showTourStep();
}

// Автозапуск только один раз и только если в аккаунте есть что показывать.
function maybeStartTour() {
  if (!ui.user || !state.pets.length || tourSeen()) return;
  setTimeout(startTour, 500);
}

// ---------- Запуск ----------

async function init() {
  $("#today").textContent = new Date().toLocaleDateString(PETPULSE_LOCALE, {
    day: "numeric",
    month: "long",
    year: "numeric",
  });
  // hash из адреса не сбрасываем: после перезагрузки (смена языка)
  // остаёмся на открытой странице, а без hash currentPage() вернёт «home».
  try {
    await startApp(await auth.me());
  } catch (error) {
    if (error.status !== 401) console.error(error);
    showGuest();
  }
}

// Окно входа можно закрыть крестиком, клавишей Escape или кликом мимо карточки.
$("#auth").addEventListener("click", (event) => {
  if (event.target === event.currentTarget) hideAuth();
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !$("#auth").hidden) hideAuth();
});

window.addEventListener("hashchange", render);
// Тамагочи меняется и без кнопок профиля (например, режим игры), поэтому карточку перерисовываем.
const renderTamagochiCard = () => {
  if (currentPage() === "profile") render();
};
document.addEventListener("pet-closed", renderTamagochiCard);
document.addEventListener("pet-play-changed", renderTamagochiCard);
document.addEventListener("change", async (event) => {
  const field = event.target.id;
  if (field !== "field-tamagochi-name" && field !== "field-tamagochi-type") return;
  if (!PetApp.getPet()) return;
  try {
    PetApp.showPet(
      await tamagochi.update({
        name: $("#field-tamagochi-name").value.trim(),
        type: $("#field-tamagochi-type").value,
      }),
    );
  } catch (error) {
    console.error(error);
    if (!isUnauthorized(error)) toast(error.status === 400 ? error.message : t("Не удалось сохранить тамагочи."));
  }
  renderTamagochiCard();
});
init();
