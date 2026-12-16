// Загружает static/js/app.js в изолированный контекст vm с минимальной заглушкой браузера.
// Настоящий DOM не нужен: тесты проверяют HTML-строки, которые строит app.js, и запросы к серверу.
import { readFileSync } from "node:fs";
import vm from "node:vm";

const APP_JS = new URL("../static/js/app.js", import.meta.url);
const I18N_JS = new URL("../static/js/i18n.js", import.meta.url);

class FakeClassList {
  constructor() {
    this.classes = new Set();
    // как у настоящего DOM: не передан force — переключаем состояние
    this.toggle = (name, force) => {
      const wanted = force === undefined ? !this.classes.has(name) : Boolean(force);
      if (wanted) this.classes.add(name);
      else this.classes.delete(name);
      return wanted;
    };
  }
  add(...names) {
    names.forEach((name) => this.classes.add(name));
  }
  remove(...names) {
    names.forEach((name) => this.classes.delete(name));
  }
  contains(name) {
    return this.classes.has(name);
  }
}

// Элемент-заглушка: принимает любые свойства, которые app.js выставляет при старте.
// Хранит слушатели событий, чтобы тесты могли отправить submit/change в обработчик app.js.
class FakeElement {
  constructor() {
    this.innerHTML = "";
    this.textContent = "";
    this.hidden = false;
    this.open = false;
    this.disabled = false;
    this.required = false;
    this.checked = false;
    this.value = "";
    this.dataset = {};
    this.elements = {};
    this.listeners = new Map();
    this.children = new Map();
    this.attributes = new Map();
    this.classList = new FakeClassList();
  }
  addEventListener(type, handler) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(handler);
  }
  removeEventListener(type, handler) {
    const handlers = this.listeners.get(type);
    if (!handlers) return;
    this.listeners.set(
      type,
      handlers.filter((item) => item !== handler),
    );
  }
  async emit(type, event = {}) {
    const ev = {
      type,
      target: this,
      currentTarget: this,
      defaultPrevented: false,
      preventDefault() {
        this.defaultPrevented = true;
      },
      stopPropagation() {},
      ...event,
    };
    let result;
    for (const handler of this.listeners.get(type) ?? []) {
      result = handler.call(this, ev);
      if (result && typeof result.then === "function") await result;
    }
    return result;
  }
  setAttribute(name, value) {
    this.attributes.set(name, String(value));
  }
  removeAttribute(name) {
    this.attributes.delete(name);
  }
  getAttribute(name) {
    return this.attributes.get(name) ?? null;
  }
  showModal() {
    this.open = true;
  }
  close() {
    this.open = false;
  }
  focus() {}
  reset() {}
  click() {}
  remove() {}
  checkValidity() {
    return true;
  }
  reportValidity() {
    return true;
  }
  querySelector(selector) {
    if (!this.children.has(selector)) {
      this.children.set(selector, new FakeElement());
    }
    return this.children.get(selector);
  }
  querySelectorAll() {
    return [];
  }
  closest() {
    return null;
  }
}

// Как FormData в браузере: пустой конструктор и сбор полей формы.
// Наследуемся от настоящего FormData, чтобы `body instanceof FormData` в app.js и тестах работал.
class FakeFormData extends FormData {
  constructor(form) {
    super();
    if (!form) return;
    const fields = Array.isArray(form.elements)
      ? form.elements
      : Object.values(form.elements ?? {});
    for (const field of fields) {
      if (!field?.name || field.disabled) continue;
      const type = field.type ?? "text";
      if (type === "file") continue;
      if (type === "checkbox" || type === "radio") {
        if (field.checked) this.append(field.name, field.value ?? "on");
      } else {
        this.append(field.name, field.value ?? "");
      }
    }
  }
}

// Intl с подменённой зоной браузера: detectTimezone() видит timezone,
// а проверка `new Intl.DateTimeFormat("en-US", { timeZone })` по-прежнему
// валидирует настоящим Intl и бросает RangeError на несуществующей зоне.
function makeIntl(timezone) {
  if (!timezone) return Intl;
  function DateTimeFormat(...args) {
    if (args.length === 0) {
      return new Intl.DateTimeFormat(undefined, { timeZone: timezone });
    }
    return new Intl.DateTimeFormat(...args);
  }
  DateTimeFormat.prototype = Intl.DateTimeFormat.prototype;
  DateTimeFormat.supportedLocalesOf = Intl.DateTimeFormat.supportedLocalesOf.bind(
    Intl.DateTimeFormat,
  );
  return { DateTimeFormat };
}

const unrefTimeout = (handler, delay, ...args) => {
  const timer = setTimeout(handler, delay, ...args);
  timer?.unref?.();
  return timer;
};

const jsonResponse = (status, body) => ({
  ok: status >= 200 && status < 300,
  status,
  json: async () => body,
  text: async () => (body === undefined ? "" : JSON.stringify(body)),
});

// Возвращает объект с функциями и состоянием app.js и журналом запросов fetch.
// respond(method, url, options) → [status, body] — как сервер отвечает на запрос.
// timezone — зона браузера для detectTimezone (по умолчанию системная).
// confirm — функция или boolean для window.confirm (по умолчанию true).
export async function loadApp({
  respond = () => [401, { detail: "Требуется вход." }],
  lang = "ru",
  hash = "",
  timezone,
  confirm: confirmOption = true,
} = {}) {
  const elements = new Map();
  const document = {
    cookie: "csrftoken=test-token",
    title: "",
    readyState: "complete",
    querySelector(selector) {
      if (!elements.has(selector)) elements.set(selector, new FakeElement());
      return elements.get(selector);
    },
    querySelectorAll: () => [],
    createElement: () => new FakeElement(),
    addEventListener() {},
  };
  const fetchCalls = [];
  const storage = new Map();
  const confirm =
    typeof confirmOption === "function"
      ? confirmOption
      : () => confirmOption !== false;
  const context = {
    document,
    window: { addEventListener() {} },
    // язык страницы: i18n.js читает PETPULSE_LANG и выставляет t/PETPULSE_LOCALE
    PETPULSE_LANG: lang,
    location: { hash, pathname: "/user/", search: "", reload() {} },
    // как браузер: replaceState без «#» убирает hash со страницы
    history: {
      replaceState(_state, _title, url) {
        const hashIndex = String(url).indexOf("#");
        context.location.hash = hashIndex === -1 ? "" : String(url).slice(hashIndex);
      },
    },
    localStorage: {
      getItem: (key) => (storage.has(key) ? storage.get(key) : null),
      setItem: (key, value) => storage.set(key, String(value)),
      removeItem: (key) => storage.delete(key),
    },
    PetApp: {
      getPet: () => null,
      showPet() {},
      removePet() {},
      ready: Promise.resolve(),
    },
    fetch: async (url, options) => {
      fetchCalls.push({ url, ...options });
      const [status, body] = respond(options.method, url, options);
      return jsonResponse(status, body);
    },
    FormData: FakeFormData,
    File,
    Blob,
    Intl: makeIntl(timezone),
    console: { ...console, error() {} }, // ошибки сети app.js пишет в console.error
    confirm,
    setTimeout: unrefTimeout,
    clearTimeout,
    URL,
  };
  vm.createContext(context);
  vm.runInContext(readFileSync(I18N_JS, "utf8"), context, { filename: "i18n.js" });
  vm.runInContext(readFileSync(APP_JS, "utf8"), context, { filename: "app.js" });
  // init() ждёт ответ на /auth/me — даём промисам завершиться
  await new Promise((resolve) => setImmediate(resolve));

  // const и function верхнего уровня видны следующему скрипту в том же контексте
  const app = vm.runInContext(`({
    state, ui, RESOURCES, EDITORS, api, request, auth, actions,
    petAvatar, petTag, photoField, miniPet, petCard, medCard,
    healthView, healthSummary, visitCard, medicineCard, nextVisitFor,
    healthRecord, foodCard, eventRow, replaceItem, PHOTO_MAX_SIZE,
    petAge, lastWeight, nextEventFor, formatWeight,
    drawLineChart, drawWeightCharts, reloadWeights,
    profileView, detectTimezone, startApp, render, currentPage,
    TOUR_STEPS, startTour, endTour, nextTourStep, prevTourStep,
    maybeStartTour, tourSeen, location, localStorage,
    t, PETPULSE_LANG, PETPULSE_LOCALE,
  })`, context);
  return { app, fetchCalls, $: (selector) => document.querySelector(selector) };
}

// Строка HTML из результата html`` (SafeHtml) или массива таких результатов.
export const str = (value) => String(value);
