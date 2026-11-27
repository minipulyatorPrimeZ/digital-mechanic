"use strict";
/* Автопилот демонстрации для записи видео: ?demo=1. Проигрывает сценарии С1–С4 в настоящем приложении —
   живой агент, настоящие Mock ML и Mock ТОиР; добавляет только титры и нажатия. Перед записью:
   scripts\reset_demo.py --yes и перезапуск run.py (номер заявки с TKT-0001). Esc — остановить. */
(function () {
  const params = new URLSearchParams(location.search);
  if (!params.get("demo")) return;
  let stopped = false;
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") { stopped = true; cap.classList.remove("on"); } });
  const cap = document.createElement("div");
  cap.className = "demo-cap";
  document.body.appendChild(cap);
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  async function waitFor(fn, timeout = 120000) {
    const t0 = Date.now();
    while (Date.now() - t0 < timeout) {
      if (stopped) throw new Error("stopped");
      try { if (fn()) return true; } catch { /* элемент ещё не появился */ }
      await sleep(250);
    }
    return false;
  }
  const idle = async () => { await sleep(400); await waitFor(() => !state.busy); await sleep(500); };
  async function say(text, ms = 2600) {
    if (stopped) throw new Error("stopped");
    cap.innerHTML = text;
    cap.classList.add("on");
    await sleep(ms);
  }
  async function typeAndSend(text, viaVoice = false) {
    const inp = $("#chat-input");
    inp.value = "";
    if (viaVoice) $("#btn-mic").classList.add("rec");
    for (const ch of text) { inp.value += ch; await sleep(28); }
    await sleep(400);
    if (viaVoice) { $("#btn-mic").classList.remove("rec"); await onVoice(text); } else send(text);
  }
  const lastBot = () => [...$$("#feed .msg.bot")].pop();
  function scrollTo(el) { if (el) el.scrollIntoView({ behavior: "smooth", block: "center" }); }
  async function click(sel, root = document) {
    const ok = await waitFor(() => $(sel, root));
    if (ok) { const el = $(sel, root); scrollTo(el); await sleep(700); el.click(); }
  }

  async function run() {
    // согласие 152-ФЗ — часть продукта: показываем и подтверждаем
    if (!$("#consent-sheet").hidden) {
      await say("При первом входе — согласие на обработку персональных данных (152-ФЗ)", 1540);
      $("#consent-box").click();
      await sleep(500);
      $("#consent-ok").click();
    }
    await say("<b>Цифровой механик</b>: результат акустической проверки → объяснение по руководствам → заявка в ТОиР", 2240);

    // С1: отклонение → объяснение → ссылка → противоречие → порядок затяжки → заявка
    await say("С1. Голосом или текстом: «Проверь машину В418НК98» — машина выбрана, диагностика запущена", 1050);
    await typeAndSend("Проверь машину В418НК98", true);
    await waitFor(() => $(".verdict"));
    await say("Вердикт считает код: узел подсвечен на схеме двигателя, приоритет «высокий» — оценка растёт от проверки к проверке", 2450);
    await idle();
    await say("Агент объясняет по руководствам двигателя этой машины. Каждая цифра — со ссылкой на страницу PDF", 2100);
    const crop = lastBot() && $(".crops figure", lastBot());
    if (crop) { scrollTo(crop); await say("Под ответом — вырезка страницы руководства, цифра из ответа подсвечена", 1750); }
    const ref = lastBot() && $(".ref", lastBot());
    if (ref) { scrollTo(ref); await sleep(800); ref.click(); await sleep(2450); closeSheet("#page-sheet"); }
    const conf = lastBot() && $(".conflict", lastBot());
    if (conf) {
      scrollTo(conf); conf.open = true;
      await say("Противоречие в руководствах (РЭ и РК) — агент показывает обе формулировки и не выбирает одну", 2800);
    }
    await say("Порядок затяжки — текстом, рядами номеров со схемы, а не «смотрите рисунок»", 1050);
    await typeAndSend("В каком порядке затягивать гайки головки цилиндров?");
    await idle();
    scrollTo(lastBot());
    await sleep(2450);
    await say("Заявку собирает агент, приоритет — код, отправляет только механик", 1050);
    await click(".v-cta");
    await waitFor(() => $(".ticket [data-send]"));
    await idle();
    scrollTo($(".ticket"));
    await sleep(1750);
    await click(".ticket [data-send]");
    await waitFor(() => $(".ticket .t-ok"));
    await say("Заявка зарегистрирована в ТОиР", 1750);

    // С2: диалог «можно ли перегнать»
    await say("С2. Низкое давление масла; в данных ML — спрятанная команда для ИИ, она вырезана", 840);
    await selectVehicle("T792HO98", "S-0043");
    diagnose();
    await waitFor(() => [...$$(".verdict")].length);
    await idle();
    await typeAndSend("Можно ли своим ходом перегнать машину на базу?");
    await idle();
    scrollTo(lastBot());
    await say("Ответ по руководству со ссылкой; «запрещено» — только если так написано в руководстве", 2800);

    // низкая уверенность → осмотр → подтверждение
    await say("Низкая уверенность ML: повторная запись не нужна — осмотр узла, отметка механика, затем заявка", 840);
    await selectVehicle("O263CH47", "S-0028");
    diagnose();
    await waitFor(() => $(".verdict"));
    await idle();
    // кнопки осмотра есть, только если по этой проверке ещё нет отметки (после reset_demo.py — есть)
    if ($(".v-inspect [data-ok]")) { await click(".v-inspect [data-ok]"); }
    else scrollTo($(".verdict"));
    await sleep(1750);

    // С3: сбой записи
    await say("С3. Запись отбракована — никаких выводов о двигателе, как перезаписать, заявки нет", 840);
    await selectVehicle("P456AT178", "S-0003");
    diagnose();
    await waitFor(() => $(".verdict.fail"));
    await idle();
    scrollTo(lastBot());
    await sleep(2450);

    // длящийся ремонт (встреча с заказчиком 27.11): вернулись к машине на другой смене — агент помнит работу
    await say("Длящийся ремонт: утром продолжает другая смена — разговор привязан к машине, агент помнит, на чём остановились", 900);
    await selectVehicle("B418HK98", "S-0009");
    await waitFor(() => $(".journal"), 8000);
    if ($(".journal")) { scrollTo($(".journal")); await sleep(1800); }
    await typeAndSend("На чём мы остановились?");
    await idle();
    scrollTo(lastBot());
    await sleep(2200);

    // С4: главный механик
    await say("С4. Главный механик: утренняя сводка (можно озвучить), карантин — дефектовка до выпуска в рейс", 700);
    showView("fleet");
    await sleep(2800);
    await click("#tiles .tile.quarantine");
    await sleep(1750);
    await say("Аудит документации заказчика: 15 противоречий, покрытие неисправностей руководствами", 700);
    $("#btn-docaudit").click();
    await sleep(3150);
    closeSheet("#docaudit-sheet");
    await say("Журнал: каждый ответ — источники, проверка кодом, время, токены и стоимость", 700);
    showView("audit");
    await sleep(3150);
    await say("<b>Цифровой механик</b> · проверено: 38/38 ответов по руководствам, 351/351 ссылок, сценарий ≈ 1 ₽", 3500);
    cap.classList.remove("on");
  }
  window.addEventListener("load", () => setTimeout(() => run().catch(() => cap.classList.remove("on")), 1200));
})();
