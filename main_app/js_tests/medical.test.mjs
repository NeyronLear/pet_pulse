// Тесты медицинского дневника и QR-паспорта.
// Запуск из папки main_app:  node --test js_tests/
import assert from "node:assert/strict";
import { beforeEach, describe, test } from "node:test";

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

const visit = {
  id: 10,
  pet: 1,
  type: "Визит к ветеринару",
  title: "Осмотр уха",
  date: "2026-12-01",
  time: "10:30",
  clinic: "Ветклиника «Зелёный кот»",
  doctor: "Анна Смирнова",
  dosage: "",
  note: "Питомец чешет ухо.",
  vet_conclusion: "Взяли соскоб, назначили капли.",
  next_date: "2026-12-20",
  done: true,
};

const medicine = {
  id: 11,
  pet: 1,
  type: "Препарат",
  title: "Капли для ушей",
  date: "2026-12-01",
  time: "",
  clinic: "",
  doctor: "",
  dosage: "2 капли 2 раза в день",
  note: "Отит наружного уха.",
  vet_conclusion: "Стало лучше.",
  next_date: "2099-01-15",
  done: true,
};

const vaccination = {
  id: 12,
  pet: 1,
  type: "Вакцинация",
  title: "Прививка",
  date: "2026-11-01",
  time: "",
  note: "",
  vet_conclusion: "",
  next_date: "",
  done: true,
};

let app;

beforeEach(async () => {
  ({ app } = await loadApp());
  app.state.pets = [pet];
  app.state.history = [visit, medicine, vaccination];
  app.state.medCards = [
    {
      id: 1,
      pet: 1,
      weight: "6.80",
      allergies: "Курица",
      chronic_conditions: "Гастрит",
      notes: "",
    },
  ];
  app.state.weights = [];
  app.ui.historyPet = 1;
  app.ui.historyType = "Все";
});

describe("медицинский дневник", () => {
  test("приёмы и препараты разложены по отдельным разделам", () => {
    const html = str(app.healthView());
    assert.match(html, /ПРИЁМЫ В КЛИНИКЕ/);
    assert.match(html, /ПРЕПАРАТЫ/);
    assert.match(html, /ДРУГИЕ ЗАПИСИ/);
    assert.match(html, /data-action="add" data-kind="visit"/);
    assert.match(html, /data-action="add" data-kind="medicine"/);
    assert.match(html, /data-action="edit" data-kind="visit" data-id="10"/);
    assert.match(html, /data-action="edit" data-kind="medicine" data-id="11"/);
    assert.match(html, /data-action="edit" data-kind="health" data-id="12"/);
  });

  test("в приёме видно клинику, врача, причину и что сделали", () => {
    const html = str(app.visitCard(visit));
    assert.match(html, /Ветклиника «Зелёный кот»/);
    assert.match(html, /Анна Смирнова/);
    assert.match(html, /Зачем обращались:/);
    assert.match(html, /Питомец чешет ухо\./);
    assert.match(html, /Что сделали:/);
    assert.match(html, /Взяли соскоб, назначили капли\./);
    assert.match(html, /Следующий визит:/);
  });

  test("у препарата видна дозировка, причина и результат", () => {
    const html = str(app.medicineCard(medicine));
    assert.match(html, /2 капли 2 раза в день/);
    assert.match(html, /Зачем назначен:/);
    assert.match(html, /Отит наружного уха\./);
    assert.match(html, /Результат:/);
    assert.match(html, /Стало лучше\./);
  });

  test("сводка показывает последний и следующий визит, активные препараты", () => {
    const html = str(app.healthSummary(pet));
    assert.match(html, /ПОСЛЕДНИЙ ПРИЁМ/);
    assert.match(html, /Осмотр уха/);
    assert.match(html, /СЛЕДУЮЩИЙ ВИЗИТ/);
    assert.match(html, /Капли для ушей/);
  });

  test("следующий визит — ближайшая будущая дата, прошедшие не считаются", () => {
    app.state.history = [
      { ...visit, id: 20, next_date: "2020-01-01" },
      { ...visit, id: 21, next_date: "2099-01-01", title: "Далёкий" },
      { ...visit, id: 22, next_date: "2098-01-01", title: "Ближайший" },
    ];
    assert.equal(app.nextVisitFor(1).title, "Ближайший");
  });

  test("без приёмов и препаратов разделы не ломаются", () => {
    app.state.history = [];
    const html = str(app.healthView());
    assert.match(html, /Пока нет приёмов в клинике\./);
    assert.match(html, /Пока нет записей о препаратах\./);
    assert.match(html, /У этого питомца пока нет записей здоровья\./);
  });

  test("QR-паспорт виден в медкарте и карточке питомца", () => {
    const medCard = str(app.medCard(pet));
    assert.match(medCard, /QR-ПАСПОРТ/);
    assert.match(medCard, /\/user\/p\/token-123\/qr.svg/);
    assert.match(medCard, /\/user\/p\/token-123"/);

    const petCard = str(app.petCard(pet));
    assert.match(petCard, /QR-паспорт/);
    assert.match(petCard, /\/user\/p\/token-123"/);
  });

  test("без токена ссылка на паспорт не рисуется", () => {
    const withoutToken = { ...pet, public_token: "" };
    assert.doesNotMatch(str(app.medCard(withoutToken)), /QR-ПАСПОРТ/);
    assert.doesNotMatch(str(app.petCard(withoutToken)), /QR-паспорт/);
  });

  test("быстрые формы содержат поля клиники и дозировки", () => {
    const visitFields = str(app.EDITORS.visit.fields({}));
    assert.match(visitFields, /name="clinic"/);
    assert.match(visitFields, /name="doctor"/);
    assert.match(visitFields, /name="note"/);

    const medicineFields = str(app.EDITORS.medicine.fields({}));
    assert.match(medicineFields, /name="dosage"/);
    assert.match(medicineFields, /name="vet_conclusion"/);
  });

  test("английские подписи разделов", async () => {
    const { app: en } = await loadApp({ lang: "en" });
    en.state.pets = [pet];
    en.state.history = [visit, medicine, vaccination];
    en.state.medCards = [];
    en.state.weights = [];
    en.ui.historyPet = 1;

    const html = str(en.healthView());
    assert.match(html, /Vet visits/);
    assert.match(html, /Medications/);
    assert.match(html, /Vaccinations, treatments and more/);
    assert.match(html, /QR PASSPORT/);
  });
});
