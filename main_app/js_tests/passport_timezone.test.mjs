// Тесты фронтенда: PDF и перевыпуск публичного паспорта, часовой пояс
// в профиле и автосинхронизация зоны браузера.
// Запуск из папки main_app:  node --test js_tests/*.test.mjs
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import { loadApp, str } from "./harness.mjs";

const pet = {
  id: 1,
  name: "Барсик",
  species: "Кот",
  breed: "Британский",
  birth: "2022-04-12",
  photo: "",
  public_token: "token-123",
};

const user = {
  id: 7,
  username: "anna",
  email: "anna@example.com",
  phone: "+7 900 000-00-00",
  first_name: "Анна",
  last_name: "Петрова",
  date_joined: "2026-01-15",
  is_staff: false,
  language: "ru",
  timezone: "Europe/Moscow",
};

const emptyLoad = () => [200, []];
const notFound = () => [404, { detail: "Не найдено." }];

describe("ссылки публичного паспорта в медкарте", () => {
  test("есть QR, PDF и кнопка перевыпуска", async () => {
    const { app } = await loadApp();
    app.state.medCards = [];
    app.state.weights = [];

    const html = str(app.medCard(pet));

    assert.match(html, /src="\/user\/p\/token-123\/qr\.svg"/);
    assert.match(html, /href="\/user\/p\/token-123\/passport\.pdf"/);
    assert.match(html, /Скачать PDF/);
    assert.match(html, /data-action="rotate-passport"/);
    assert.match(html, /data-pet="1"/);
    assert.match(html, /Перевыпустить ссылку/);
  });

  test("без публичного токена ссылки не рисуются", async () => {
    const { app } = await loadApp();
    app.state.medCards = [];
    app.state.weights = [];

    const html = str(app.medCard({ ...pet, public_token: "" }));

    assert.doesNotMatch(html, /passport\.pdf/);
    assert.doesNotMatch(html, /rotate-passport/);
  });
});

describe("перевыпуск ссылки на паспорт", () => {
  const rotatedPet = {
    id: 1,
    name: "Барсик",
    species: "Кот",
    breed: "Британский",
    birth_date: "2022-04-12",
    photo: null,
    public_token: "new-token",
  };

  test("после подтверждения шлёт POST и обновляет токен", async () => {
    const rotates = [];
    const confirms = [];
    const respond = (method, url, options) => {
      if (url === "/user/pet_passport/1/rotate") {
        rotates.push({ method, headers: options.headers });
        return [200, rotatedPet];
      }
      return [401, { detail: "Требуется вход." }];
    };
    const { app, fetchCalls, $ } = await loadApp({
      confirm: (message) => {
        confirms.push(message);
        return true;
      },
      respond,
    });
    app.state.pets = [pet];
    fetchCalls.length = 0;

    await app.actions["rotate-passport"]({ pet: "1" }, {});

    assert.deepEqual(confirms, [
      "Перевыпустить ссылку? Старая ссылка, QR-код и PDF перестанут работать.",
    ]);
    assert.equal(rotates.length, 1);
    assert.equal(rotates[0].method, "POST");
    assert.equal(rotates[0].headers["X-CSRFToken"], "test-token");
    assert.equal(fetchCalls.length, 1);
    assert.equal(fetchCalls[0].url, "/user/pet_passport/1/rotate");
    assert.equal(fetchCalls[0].method, "POST");
    assert.equal(fetchCalls[0].body, undefined);

    assert.equal(app.state.pets[0].public_token, "new-token");
    assert.equal(app.state.pets.length, 1);
    assert.match(str(app.medCard(app.state.pets[0])), /\/user\/p\/new-token\/passport\.pdf/);
    assert.doesNotMatch(str(app.medCard(app.state.pets[0])), /token-123/);
    assert.equal($("#toast").textContent, "Ссылка на паспорт обновлена.");
  });

  test("отмена не отправляет запрос и не меняет токен", async () => {
    const { app, fetchCalls } = await loadApp({
      confirm: () => false,
    });
    app.state.pets = [pet];
    fetchCalls.length = 0;

    await app.actions["rotate-passport"]({ pet: "1" }, {});

    assert.equal(fetchCalls.length, 0);
    assert.equal(app.state.pets[0].public_token, "token-123");
  });

  test("английские подтверждение и уведомление", async () => {
    const confirms = [];
    const { app, $ } = await loadApp({
      lang: "en",
      confirm: (message) => {
        confirms.push(message);
        return true;
      },
      respond: (method, url) =>
        url === "/user/pet_passport/1/rotate"
          ? [200, rotatedPet]
          : [401, { detail: "Login required." }],
    });
    app.state.pets = [pet];

    await app.actions["rotate-passport"]({ pet: "1" }, {});

    assert.deepEqual(confirms, [
      "Reissue the link? The old link, QR code and PDF will stop working.",
    ]);
    assert.equal($("#toast").textContent, "The passport link has been updated.");
  });
});

describe("часовой пояс в профиле", () => {
  test("профиль показывает зону пользователя, пустая — UTC", async () => {
    const { app } = await loadApp();
    app.ui.user = { ...user, timezone: "Asia/Vladivostok" };

    let html = str(app.profileView());
    assert.match(html, /Часовой пояс/);
    assert.match(html, /Asia\/Vladivostok/);

    app.ui.user = { ...user, timezone: "" };
    html = str(app.profileView());
    assert.match(html, /Часовой пояс/);
    assert.match(html, /<dd>UTC<\/dd>/);
  });

  test("поле редактора профиля заполнено текущей зоной", async () => {
    const { app } = await loadApp();
    const fields = app.EDITORS.profile.fields(user).map(str).join("");

    assert.match(fields, /name="timezone"/);
    assert.match(fields, /value="Europe\/Moscow"/);
    assert.match(fields, /required/);
    assert.match(fields, /placeholder="Europe\/Moscow"/);
  });

  test("проверка зоны до запроса", async () => {
    const { app } = await loadApp();
    const check = (timezone) => app.EDITORS.profile.check({ timezone });

    assert.equal(check("Europe/Moscow"), "");
    assert.equal(check(" Europe/Moscow "), "");
    assert.equal(check(""), "Укажите часовой пояс, например Europe/Moscow.");
    assert.equal(check("   "), "Укажите часовой пояс, например Europe/Moscow.");
    assert.equal(check(undefined), "Укажите часовой пояс, например Europe/Moscow.");
    assert.equal(check("Mars/Olympus"), "Неизвестный часовой пояс.");
  });

  test("сохранение профиля отправляет timezone без пробелов", async () => {
    const { app, fetchCalls } = await loadApp({
      respond: (method, url) =>
        method === "PUT" && url === "/user/auth/me"
          ? [200, { ...user, first_name: "Анна", timezone: "Europe/Moscow" }]
          : [401, { detail: "Требуется вход." }],
    });
    app.ui.user = { ...user, timezone: "UTC" };
    fetchCalls.length = 0;

    await app.EDITORS.profile.save({
      username: "anna",
      email: "anna@example.com",
      phone: "",
      first_name: "Анна",
      last_name: "",
      timezone: " Europe/Moscow ",
    });

    assert.equal(fetchCalls.length, 1);
    assert.equal(fetchCalls[0].method, "PUT");
    assert.equal(fetchCalls[0].url, "/user/auth/me");
    assert.deepEqual(JSON.parse(fetchCalls[0].body), {
      username: "anna",
      email: "anna@example.com",
      phone: "",
      first_name: "Анна",
      last_name: "",
      timezone: "Europe/Moscow",
    });
    assert.equal(app.ui.user.timezone, "Europe/Moscow");
  });
});

describe("автосинхронизация часового пояса", () => {
  test("POST /auth/timezone уходит с телом и CSRF", async () => {
    const { app, fetchCalls } = await loadApp({
      respond: (method, url) =>
        url === "/user/auth/timezone" ? [200, { timezone: "Europe/Moscow" }] : [401, {}],
    });
    fetchCalls.length = 0;

    const result = await app.auth.setTimezone("Europe/Moscow");

    assert.equal(result.timezone, "Europe/Moscow");
    assert.equal(fetchCalls[0].method, "POST");
    assert.equal(fetchCalls[0].url, "/user/auth/timezone");
    assert.equal(fetchCalls[0].headers["Content-Type"], "application/json");
    assert.equal(fetchCalls[0].headers["X-CSRFToken"], "test-token");
    assert.equal(fetchCalls[0].body, '{"timezone":"Europe/Moscow"}');
  });

  test("startApp досылает зону браузера, если она отличается от профиля", async () => {
    const account = { ...user, timezone: "UTC" };
    const respond = (method, url) => {
      if (url === "/user/auth/me") return [200, account];
      if (url === "/user/auth/timezone") return [200, { timezone: "Europe/Moscow" }];
      if (url === "/user/") return emptyLoad();
      if (url === "/user/tamagochi") return notFound();
      return emptyLoad();
    };
    const { app, fetchCalls } = await loadApp({
      timezone: "Europe/Moscow",
      respond,
    });

    const urls = fetchCalls.map((call) => `${call.method} ${call.url}`);
    assert.deepEqual(urls, [
      "GET /user/auth/me",
      "POST /user/auth/timezone",
      "GET /user/",
      "GET /user/tamagochi",
    ]);
    assert.equal(fetchCalls[1].body, '{"timezone":"Europe/Moscow"}');
    assert.equal(fetchCalls[1].headers["X-CSRFToken"], "test-token");
    assert.equal(app.ui.user.timezone, "Europe/Moscow");
    assert.equal(app.ui.user.username, "anna");
  });

  test("при совпадении зон лишнего запроса нет", async () => {
    const account = { ...user, timezone: "Asia/Yekaterinburg" };
    const respond = (method, url) => {
      if (url === "/user/auth/me") return [200, account];
      if (url === "/user/") return emptyLoad();
      if (url === "/user/tamagochi") return notFound();
      return emptyLoad();
    };
    const { fetchCalls } = await loadApp({
      timezone: "Asia/Yekaterinburg",
      respond,
    });

    assert.equal(
      fetchCalls.some((call) => call.url === "/user/auth/timezone"),
      false,
    );
  });

  test("ошибка синхронизации не мешает загрузке приложения", async () => {
    const account = { ...user, timezone: "UTC" };
    const respond = (method, url) => {
      if (url === "/user/auth/me") return [200, account];
      if (url === "/user/auth/timezone") return [500, { detail: "Сбой." }];
      if (url === "/user/") return emptyLoad();
      if (url === "/user/tamagochi") return notFound();
      return emptyLoad();
    };
    const { app, fetchCalls } = await loadApp({
      timezone: "Europe/Moscow",
      respond,
    });

    assert.equal(
      fetchCalls.some((call) => call.url === "/user/auth/timezone"),
      true,
    );
    assert.equal(
      fetchCalls.some((call) => call.url === "/user/"),
      true,
    );
    assert.equal(app.ui.user.username, "anna");
  });
});

describe("регистрация", () => {
  test("форма регистрации отправляет определённую в браузере зону", async () => {
    const registered = {
      ...user,
      id: 8,
      username: "newbie",
      email: "newbie@example.com",
      phone: "+7 900 111-22-33",
      first_name: "",
      last_name: "",
      timezone: "Asia/Yekaterinburg",
    };
    const respond = (method, url) => {
      if (method === "POST" && url === "/user/auth/register") return [201, registered];
      if (url === "/user/auth/me") return [401, { detail: "Требуется вход." }];
      if (url === "/user/") return emptyLoad();
      if (url === "/user/tamagochi") return notFound();
      return emptyLoad();
    };
    const { app, fetchCalls, $ } = await loadApp({
      timezone: "Asia/Yekaterinburg",
      respond,
    });

    const form = $("#register-form");
    const field = (name, value) => ({
      name,
      value,
      required: true,
      type: name.startsWith("password") ? "password" : "text",
    });
    form.elements = [
      field("username", " newbie "),
      field("email", " newbie@example.com "),
      field("phone", " +7 900 111-22-33 "),
      field("password", "Kot-Barsik-2026"),
      field("password2", "Kot-Barsik-2026"),
    ];
    form.checkValidity = () => true;
    form.reportValidity = () => {};
    fetchCalls.length = 0;

    await form.emit("submit");

    const registerCall = fetchCalls.find(
      (call) => call.url === "/user/auth/register",
    );
    assert.ok(registerCall, "запрос регистрации не отправлен");
    assert.equal(registerCall.method, "POST");
    assert.equal(registerCall.headers["X-CSRFToken"], "test-token");
    assert.deepEqual(JSON.parse(registerCall.body), {
      username: "newbie",
      email: "newbie@example.com",
      phone: "+7 900 111-22-33",
      password: "Kot-Barsik-2026",
      timezone: "Asia/Yekaterinburg",
    });
    assert.equal(
      fetchCalls.some((call) => call.url === "/user/auth/timezone"),
      false,
      "после регистрации зона уже совпадает — повторный запрос не нужен",
    );
    assert.equal(app.ui.user.username, "newbie");
    assert.equal($("#auth").hidden, true);
  });
});

describe("английские подписи новых функций", () => {
  test("PDF, перевыпуск, профиль и ошибки часового пояса", async () => {
    const { app } = await loadApp({ lang: "en" });
    app.state.medCards = [];
    app.state.weights = [];
    app.ui.user = { ...user, language: "en", timezone: "Europe/Moscow" };

    const medCard = str(app.medCard(pet));
    assert.match(medCard, /Download PDF/);
    assert.match(medCard, /Reissue link/);

    const profile = str(app.profileView());
    assert.match(profile, /Timezone/);
    assert.match(profile, /Europe\/Moscow/);

    assert.equal(
      app.EDITORS.profile.check({ timezone: "" }),
      "Enter a timezone, e.g. Europe/Moscow.",
    );
    assert.equal(
      app.EDITORS.profile.check({ timezone: "Mars/Olympus" }),
      "Unknown timezone.",
    );
  });
});
