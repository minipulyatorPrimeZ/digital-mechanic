"use strict";
/* Автопилот демонстрации для записи видео в настоящем приложении — живой агент, настоящие Mock ML и Mock ТОиР;
   добавляет только титры и нажатия. Перед записью: scripts\reset_demo.py --yes и перезапуск run.py (TKT-0001).
     ?demo=1      — сценарии С1–С4 и дополнительные возможности (ролик до 3 минут); с &voice=1 в С1 — голосовой
                    режим: агент рассказывает о проблеме, ведёт по шагам, спрашивает замер и сверяет с нормой, итог —
                    в заявку (ответы механика подставляет автопилот, микрофон не включается);
     ?demo=short  — ролик до 60 секунд: голос → вердикт → объяснение со ссылками → вопрос → заявка → плохая запись.
   Правила организаторов (27.11): экран — одним фрагментом, ускорять можно только ожидание ответа модели; руководства —
   небольшими фрагментами со ссылкой на страницу (вырезки), без целых страниц и их последовательного просмотра.
   Esc — остановить. */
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
  // панель «Сейчас показываем»: этапы ролика, текущий подсвечен (этап узнаём по началу титра)
  const STAGES = [
    [/^С1\./, "С1. Отклонение: вердикт и объяснение со ссылками"],
    [/^Голосом:/, "С1. Голосом: рассказ, шаги, замер"],
    [/^(В заявке|Заявку собирает)/, "С1. Заявка в ТОиР — кнопкой механика"],
    [/^С2\./, "С2. Диалог по руководству"],
    [/^Низкая уверенность/, "Низкая уверенность ML → осмотр"],
    [/^С3\./, "С3. Сбой записи — без выводов"],
    [/^Длящийся ремонт/, "Длящийся ремонт: агент помнит"],
    [/^(С4\.|Журнал:)/, "С4. Главный механик и журнал"],
  ];
  const side = document.createElement("div");
  side.className = "demo-side";
  side.innerHTML = `<div class="ds-title">Сейчас показываем</div>`
    + STAGES.map(([, t]) => `<div class="ds-item">${t}</div>`).join("");
  document.body.appendChild(side);
  function markStage(text) {
    const plain = text.replace(/<[^>]+>/g, "");
    const i = STAGES.findIndex(([re]) => re.test(plain));
    if (i < 0) return;
    side.classList.add("on");
    $$(".ds-item", side).forEach((el, k) => { el.classList.toggle("cur", k === i); el.classList.toggle("done", k < i); });
  }
  // стрелка к кнопке, которую сейчас нажмёт автопилот
  const arrow = document.createElement("div");
  arrow.className = "demo-arrow";
  arrow.textContent = "➜";
  document.body.appendChild(arrow);
  function pointAt(el) {
    const r = el.getBoundingClientRect();
    arrow.style.left = Math.max(4, r.left - 44) + "px";
    arrow.style.top = (r.top + r.height / 2 - 18) + "px";
    arrow.classList.add("on");
    el.classList.add("demo-target");
    setTimeout(() => { arrow.classList.remove("on"); el.classList.remove("demo-target"); }, 1400);
  }
  async function say(text, ms = 2600) {
    if (stopped) throw new Error("stopped");
    markStage(text);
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
    if (ok) { const el = $(sel, root); scrollTo(el); await sleep(500); pointAt(el); await sleep(700); el.click(); }
  }
  // &voice=1 — в ролике звучит вердикт голосом. Браузер даёт странице говорить только после настоящего клика
  // человека, поэтому сначала кнопка «Начать демонстрацию»: её нажимают один раз в начале записи.
  const withVoice = params.get("voice") === "1";
  async function startGate() {
    if (!withVoice) return;
    const b = document.createElement("button");
    b.className = "primary demo-start";
    b.textContent = "▶ Начать демонстрацию";
    document.body.appendChild(b);
    await new Promise((r) => b.addEventListener("click", r, { once: true }));
    b.remove();
    if (typeof pickVoice === "function") pickVoice();
  }
  async function sayVerdict() {
    if (!withVoice) return;
    const b = $(".verdict .speak");
    if (!b || b.hidden) return;
    scrollTo($(".verdict"));
    b.click();
    await sleep(600);
    await waitFor(() => !speechActive, 45000);
  }

  // Голосом (трек «Цифровой аватар»): механик в масле нажимает одну кнопку — агент рассказывает, что нашла
  // диагностика, и ведёт по шагам; на шаге с замером спрашивает число и сверяет с нормой из руководства; нашли
  // отклонение — «заканчиваем», итог уходит в заявку. Ответы механика подставляет автопилот (подпись «Механик: …»),
  // речь агента не ускоряем — ждём, пока договорит.
  const TENS = ["", "десять", "двадцать", "тридцать", "сорок", "пятьдесят", "шестьдесят", "семьдесят", "восемьдесят", "девяносто"];
  const ONES = ["", "один", "два", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять"];
  // замер чуть выше нормы — как его скажет механик: «ноль тридцать пять» при норме 0,25–0,30 мм
  function overNorm(r) {
    if (isFinite(r.hi) && r.hi < 1) {
      const n = Math.round((r.hi + 0.05) * 100);
      return n >= 20 && n <= 99 ? `ноль ${TENS[Math.floor(n / 10)]}${n % 10 ? " " + ONES[n % 10] : ""}` : String(n / 100).replace(".", ",");
    }
    if (isFinite(r.hi)) return String(Math.round(r.hi * 1.1));
    return String(Math.round(r.lo * 0.8));  // норма «не менее …» — замер ниже
  }
  async function mechanicSays(text) {
    await waitFor(() => !guide.active || (guide.listening && !speechActive), 120000);
    if (!guide.active) return false;
    await sleep(500);
    await say(`🎤 Механик: «${text}»`, 1000);
    guideHeard(text);
    return true;
  }
  async function talkEpisode() {
    await say("Голосом: руки в масле — одна кнопка, агент рассказывает о проблеме и ведёт по шагам", 1800);
    await click("#btn-talk");
    await waitFor(() => guide.active && guide.phase === "intro", 30000);
    if (!(await mechanicSays("да"))) return;
    await waitFor(() => !guide.active || guide.phase === "steps", 120000);
    let shown = -1, measured = false;
    while (guide.active && guide.phase === "steps") {
      await waitFor(() => !guide.active || guide.phase !== "steps" || guide.decide || guide.i !== shown, 120000);
      if (!guide.active || guide.phase !== "steps") break;
      if (guide.decide) {
        await say("Нашли отклонение — агент спрашивает, проверять ли дальше", 1200);
        await mechanicSays("заканчиваем");
        break;
      }
      shown = guide.i;
      if (guide.expectValue && !measured) {
        measured = true;
        await say("Шаг с замером: агент спрашивает число и сверяет с нормой из руководства", 1500);
        await mechanicSays(overNorm(guide.ranges[0]));
      } else {
        // шаги до замера механик уже сделал (крышки сняты): слышит «Шаг первый» и начало — и жмёт «Готово»
        await waitFor(() => /^Шаг\s/.test(speechNow) || !speechActive || guide.i !== shown, 30000);
        await waitFor(() => !/^Шаг\s/.test(speechNow) || guide.i !== shown, 10000);
        await say("Шаг за шагом: «готово» голосом или кнопкой", 2600);
        if (guide.active && guide.i === shown && !guide.decide) await click("#g-next");
      }
    }
    await waitFor(() => !guide.active || guide.phase === "final", 60000);
    if (guide.active && guide.phase === "final") {
      await say("Итог проверки — в заявку: замер механика и норма из руководства", 1500);
      await mechanicSays("да");
    }
    await waitFor(() => $(".ticket [data-send]"));
    await idle();
    scrollTo($(".ticket"));
    await say("В заявке — результаты проверки по шагам. В ТОиР её отправляет только механик, кнопкой", 1750);
    await waitFor(() => !speechActive, 12000);  // агент договаривает «…нажмите «Отправить в ТОиР»» — механик жмёт
    await click(".ticket [data-send]");
    await waitFor(() => $(".ticket .t-ok"));
    await say("Заявка зарегистрирована в ТОиР", 1750);
  }

  async function run() {
    await startGate();
    // согласие 152-ФЗ — часть продукта: показываем и подтверждаем
    if (!$("#consent-sheet").hidden) {
      await say("При первом входе — согласие на обработку персональных данных (152-ФЗ)", 1540);
      $("#consent-box").click();
      await sleep(500);
      $("#consent-ok").click();
    }
    await say("<b>Цифровой механик</b>: результат акустической проверки → объяснение по руководствам → заявка в ТОиР", 2240);

    // С1: отклонение → объяснение → ссылка → противоречие → (голосом: шаги, замер, итог) → заявка → порядок затяжки
    await say("С1. Голосом или текстом: «Проверь машину В418НК98» — машина выбрана, диагностика запущена", 1050);
    await typeAndSend("Проверь машину В418НК98", true);
    await waitFor(() => $(".verdict"));
    await say("Вердикт считает код: узел подсвечен на схеме двигателя, приоритет «высокий» — оценка растёт от проверки к проверке", 2450);
    await idle();  // вердикт вслух здесь не читаем: о проблеме расскажет голосовой режим
    await say("Агент объясняет по руководствам двигателя этой машины. Каждая цифра — со ссылкой на документ и страницу PDF", 2100);
    // руководство показываем небольшим фрагментом со ссылкой на страницу — целые страницы в ролик не берём
    const crop = lastBot() && $(".crops figure", lastBot());
    if (crop) { scrollTo(crop); await say("Под ответом — вырезка страницы руководства, цифра из ответа подсвечена", 2200); }
    const conf = lastBot() && $(".conflict", lastBot());
    if (conf) {
      scrollTo(conf); conf.open = true;
      await say("Противоречие в руководствах (РЭ и РК) — агент показывает обе формулировки и не выбирает одну", 2800);
    }
    // с голосом С1 продолжается голосовым режимом (около полутора минут речи — порядок затяжки и аудит документации
    // в этот дубль не входят, чтобы уложиться в 3 минуты); без голоса — как раньше
    if (withVoice) {
      await talkEpisode();
    } else {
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
    }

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
    if (!withVoice) {
      await say("Аудит документации заказчика: 17 противоречий, покрытие неисправностей руководствами", 700);
      $("#btn-docaudit").click();
      await sleep(3150);
      closeSheet("#docaudit-sheet");
    }
    await say("Журнал: каждый ответ — источники, проверка кодом, время, токены и стоимость", 700);
    showView("audit");
    await sleep(3150);
    await say("<b>Цифровой механик</b> · проверено: 42/42 ответа по руководствам, 351/351 ссылок, сценарий ≈ 1 ₽", 3500);
    cap.classList.remove("on");
  }
  // ролик до 60 секунд одним дублем: без учёта ожидания модели (его при монтаже можно ускорить) — около 30 секунд
  async function runShort() {
    await startGate();
    if (!$("#consent-sheet").hidden) { $("#consent-box").click(); await sleep(300); $("#consent-ok").click(); }
    await say("<b>Цифровой механик</b>: проверка двигателя → объяснение по руководству → заявка в ТОиР", 1500);
    await typeAndSend("Проверь машину В418НК98", true);
    await waitFor(() => $(".verdict"));
    await say("Вердикт считает код: узел на схеме двигателя, приоритет с обоснованием", 1600);
    await sayVerdict();
    await idle();
    const crop = lastBot() && $(".crops figure", lastBot());
    if (crop) scrollTo(crop);
    await say("Каждая цифра — со ссылкой на страницу PDF, под ответом — вырезка с подсвеченным значением", 1900);
    await typeAndSend("Какой тепловой зазор выставлять на клапанах?");
    await idle();
    scrollTo(lastBot());
    await say("Диалог — только по руководству двигателя этой машины, цифры сверены кодом", 1700);
    await click(".v-cta");
    await waitFor(() => $(".ticket [data-send]"));
    await idle();
    scrollTo($(".ticket"));
    await sleep(1200);
    await click(".ticket [data-send]");
    await waitFor(() => $(".ticket .t-ok"));
    await say("Заявку отправляет механик — номер из ТОиР", 1500);
    await selectVehicle("P456AT178", "S-0003");
    diagnose();
    await waitFor(() => $(".verdict.fail"));
    await idle();
    scrollTo(lastBot());
    await say("Плохая запись — без диагноза: как перезаписать, заявки нет", 1900);
    await say("<b>Цифровой механик</b> · 42/42 ответа по руководствам, каждая ссылка и цифра проверены кодом", 2300);
    cap.classList.remove("on");
  }
  const mode = params.get("demo") === "short" ? runShort : run;
  window.addEventListener("load", () => setTimeout(() => mode().catch(() => cap.classList.remove("on")), 1200));
})();
