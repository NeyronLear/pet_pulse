// Тесты локализации фронтенда (static/js/i18n.js + app.js).
// Запуск из папки main_app:  node --test js_tests/
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import { loadApp, str } from "./harness.mjs";

describe("словарь i18n", () => {
  test("по умолчанию русский: строки не меняются", async () => {
    const { app } = await loadApp();

    assert.equal(app.PETPULSE_LANG, "ru");
    assert.equal(app.PETPULSE_LOCALE, "ru-RU");
    assert.equal(app.t("Мои питомцы"), "Мои питомцы");
    assert.equal(app.t("Привет! Я {name}!", { name: "Барсик" }), "Привет! Я Барсик!");
  });

  test("английский: перевод и подстановка параметров", async () => {
    const { app } = await loadApp({ lang: "en" });

    assert.equal(app.PETPULSE_LANG, "en");
    assert.equal(app.PETPULSE_LOCALE, "en-US");
    assert.equal(app.t("Мои питомцы"), "My pets");
    assert.equal(app.t("Привет! Я {name}!", { name: "Barsik" }), "Hi! I'm Barsik!");
    assert.equal(app.t("Привет, {name}!", { name: "Barsik" }), "Привет, Barsik!");
    assert.equal(app.t("Цветочная поляна"), "Цветочная поляна");
  });
});

describe("интерфейс на английском", () => {
  const pet = { id: 1, name: "Barsik", species: "Кот", breed: "", birth: "", photo: "" };

  test("подписи, enum-значения и даты", async () => {
    const { app } = await loadApp({ lang: "en" });
    app.state.pets = [pet];
    app.state.medCards = [];
    app.state.weights = [];

    const food = { id: 5, pet: 1, title: "Monge", status: "Подошло", note: "" };
    const foodHtml = str(app.foodCard(food));
    assert.match(foodHtml, /Suits/);
    assert.doesNotMatch(foodHtml, /Подошло/);

    const record = {
      id: 10,
      pet: 1,
      type: "Вакцинация",
      title: "Check-up",
      date: "2026-10-01",
      time: "",
      note: "",
      done: false,
    };
    const eventHtml = str(app.eventRow(record));
    assert.match(eventHtml, /All day/);
    assert.match(eventHtml, /Vaccination/);

    const cardHtml = str(app.petCard(pet));
    assert.match(cardHtml, /Cat/);
    assert.match(cardHtml, /No breed specified/);
  });

  test("виды питомца остаются значениями API", async () => {
    const { app } = await loadApp({ lang: "en" });
    app.state.pets = [pet];
    const html = str(app.petCard(pet));
    // отображается Cat, но в state/API species по-прежнему «Кот»
    assert.equal(pet.species, "Кот");
    assert.match(html, /Cat · No breed specified/);
  });
});
