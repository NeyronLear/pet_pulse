// Тесты экскурсии по демо-данным: шаги, переходы между экранами,
// запоминание показа и автозапуск.
// Запуск из папки main_app:  node --test js_tests/*.test.mjs
import assert from "node:assert/strict";
import { beforeEach, describe, test } from "node:test";

import { loadApp } from "./harness.mjs";

let app;
let $;

beforeEach(async () => {
  ({ app, $ } = await loadApp());
  app.ui.user = { id: 7 };
});

describe("экскурсия", () => {
  test("старт показывает первый шаг и открывает главную", () => {
    app.startTour();

    assert.equal($("#tour").hidden, false);
    assert.equal($("#tour-title").textContent, app.TOUR_STEPS[0].title);
    assert.equal($("#tour-step").textContent, `1 из ${app.TOUR_STEPS.length}`);
    assert.equal(app.location.hash, "#home");
  });

  test("четыре шага ведут на четыре экрана", () => {
    app.startTour();
    const routes = ["#home"];

    for (let i = 1; i < app.TOUR_STEPS.length; i += 1) {
      app.nextTourStep();
      routes.push(app.location.hash);
    }

    assert.deepEqual(
      routes,
      Array.from(app.TOUR_STEPS, (step) => `#${step.route}`),
    );
    assert.equal($("#tour-step").textContent, `4 из 4`);
    assert.equal($("[data-action='tour-next']").textContent, "Начать");
  });

  test("«Назад» возвращает на предыдущий шаг и не уходит раньше первого", () => {
    app.startTour();
    app.prevTourStep();
    assert.equal($("#tour-step").textContent, "1 из 4");

    app.nextTourStep();
    app.prevTourStep();
    assert.equal($("#tour-step").textContent, "1 из 4");
    assert.equal($("#tour-title").textContent, app.TOUR_STEPS[0].title);
  });

  test("финал закрывает карточку и запоминает показ", () => {
    app.startTour();
    for (let i = 1; i < app.TOUR_STEPS.length; i += 1) app.nextTourStep();

    app.nextTourStep();

    assert.equal($("#tour").hidden, true);
    assert.equal(app.tourSeen(), true);
    assert.equal(app.location.hash, "");
  });

  test("крестик закрывает экскурсию и больше её не показывает", () => {
    app.startTour();
    app.endTour();

    assert.equal($("#tour").hidden, true);
    assert.equal(app.tourSeen(), true);
  });

  test("автозапуск срабатывает один раз и только при наличии питомцев", async () => {
    app.state.pets = [];
    app.maybeStartTour();
    await new Promise((resolve) => setTimeout(resolve, 600));
    assert.equal($("#tour").hidden, true, "без питомцев экскурсия не нужна");

    app.state.pets = [{ id: 1 }];
    app.maybeStartTour();
    await new Promise((resolve) => setTimeout(resolve, 600));
    assert.equal($("#tour").hidden, false);

    app.endTour();
    app.maybeStartTour();
    await new Promise((resolve) => setTimeout(resolve, 600));
    assert.equal($("#tour").hidden, true, "повторно не навязываемся");
  });
});
