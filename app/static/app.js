"use strict";
/* Цифровой механик — интерфейс механика и главного механика. Без сборки и внешних библиотек. */

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const store = {
  get(k, d) { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch { return d; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* приватный режим */ } },
};

const state = { vehicles: [], vehicle: null, detail: null, sessionId: null, chatId: null, busy: false, manuals: {},
  style: store.get("style", { detail: "normal", lang: "ru" }) };
const SR_LANG = { ru: "ru-RU", uz: "uz-UZ", tg: "tg-TJ", kk: "kk-KZ", ky: "ky-KG", hi: "hi-IN" };
const CAT = { quarantine: "Карантин", attention: "Требует внимания", ok: "Норма" };
const STATUS_RU = { normal: "норма", anomaly: "отклонение", check_failed: "сбой записи" };
const URG_RU = { high: "высокий", medium: "средний", low: "низкий" };
const ICON = { ok: "✅", alert: "⚠️", warn: "❗", fail: "🎙️" };

// ---------------------------------------------------------------- API
async function api(path, opts) {
  const r = await fetch(path, opts);
  if (!r.ok) throw new Error((await r.text()) || r.statusText);
  return r.json();
}

// ---------------------------------------------------------------- вкладки
$$(".tab").forEach((b) => b.addEventListener("click", () => showView(b.dataset.view)));
function showView(v) {
  $$(".tab").forEach((b) => b.classList.toggle("active", b.dataset.view === v));
  $$(".view").forEach((s) => s.classList.toggle("active", s.id === "view-" + v));
  if (v === "fleet") loadFleet();
  if (v === "audit") loadAudit();
}

// ---------------------------------------------------------------- выбор машины
async function loadVehicles() {
  state.vehicles = await api("/api/vehicles");
  renderVehicleList("");
}
function renderVehicleList(q) {
  const list = $("#veh-list");
  const query = q.trim().toLowerCase();
  const items = state.vehicles.filter((v) => !query || [v.vehicle_id, v.garage_no, v.title, v.engine_model, v.vehicle_type]
    .join(" ").toLowerCase().includes(query));
  const groups = ["quarantine", "attention", "ok"];
  list.innerHTML = groups.map((g) => {
    const vs = items.filter((v) => v.latest.category === g);
    if (!vs.length) return "";
    return `<div class="group-title">${CAT[g]} · ${vs.length}</div>` + vs.map((v) => `
      <button class="veh-item" data-id="${esc(v.vehicle_id)}">
        <span class="dot ${g}"></span>
        <span class="vi-main"><b>${esc(v.vehicle_id)} <span class="muted">· ${esc(v.garage_no)}</span></b>
        <small>${esc(v.title)} · ${esc(v.engine_model)}</small></span>
        <span class="vi-st">${esc(v.latest.reason)}<br>${esc(v.latest.date)}</span>
      </button>`).join("");
  }).join("") || `<p class="muted">Ничего не найдено</p>`;
  $$(".veh-item", list).forEach((b) => b.addEventListener("click", () => { closeSheet("#vehicle-sheet"); selectVehicle(b.dataset.id); }));
}
$("#pick-vehicle").addEventListener("click", () => { openSheet("#vehicle-sheet"); $("#veh-search").value = ""; renderVehicleList(""); setTimeout(() => $("#veh-search").focus(), 50); });
$("#veh-search").addEventListener("input", (e) => renderVehicleList(e.target.value));

// Фото госномера → машина из парка (шаг 1 бизнес-процесса), механик подтверждает выбор
$("#plate-photo").addEventListener("change", async (e) => {
  const file = e.target.files[0];
  e.target.value = "";
  if (!file) return;
  const box = $("#plate-result");
  box.hidden = false;
  box.innerHTML = `<span class="spinner"></span> Распознаю госномер…`;
  try {
    const r = await fetch("/api/recognize_plate", { method: "POST", body: file });
    const j = await r.json();
    if (j.error) throw new Error(j.error);
    const v = state.vehicles.find((x) => x.vehicle_id === j.vehicle_id);
    if (v) {
      box.innerHTML = `<div class="pr-row"><span>Распознан номер <span class="plate-num">${esc(j.plate)}</span></span></div>
        <div style="margin:6px 0">${esc(v.vehicle_id)} · ${esc(v.garage_no)} · ${esc(v.title)} · ${esc(v.engine_model)}</div>
        <div class="pr-row"><button class="primary" style="padding:10px 14px" data-ok>Да, это эта машина</button><button class="ghost" data-no>Нет</button></div>`;
      $("[data-ok]", box).addEventListener("click", () => { box.hidden = true; closeSheet("#vehicle-sheet"); selectVehicle(v.vehicle_id); });
      $("[data-no]", box).addEventListener("click", () => { box.hidden = true; });
    } else {
      const c = (j.candidates || []).join(", ");
      box.innerHTML = `Номер «${esc(j.plate || "не прочитан")}» в парке не найден.${c ? " Похожие: " + esc(c) : ""} Выберите машину из списка.`;
    }
  } catch (err) {
    box.innerHTML = `⚠️ ${esc(err.message)}`;
  }
});

async function selectVehicle(id, sessionId) {
  if (state.abort) state.abort.abort();  // ответ по прошлой машине больше не нужен
  const d = await api("/api/vehicle/" + encodeURIComponent(id));
  state.detail = d;
  state.vehicle = state.vehicles.find((v) => v.vehicle_id === id);
  state.manuals = Object.fromEntries(d.manuals.map((m) => [m.id, m]));
  state.sessionId = sessionId || d.sessions[d.sessions.length - 1].session_id;
  state.chatId = "c" + Date.now().toString(36) + Math.random().toString(36).slice(2, 7);
  store.set("vehicle", id);
  $("#veh-plate").textContent = `${d.vehicle_id} · ${d.garage_no}`;
  $("#veh-sub").textContent = `${d.title} · ${d.engine_model}`;
  $("#veh-dot").className = "dot " + (state.vehicle?.latest.category || "");
  const sel = $("#session-select");
  sel.innerHTML = d.sessions.slice().reverse().map((s) => {
    const dt = new Date(s.checked_at).toLocaleDateString("ru-RU");
    const st = s.status === "anomaly" ? `${s.code} ${s.title}` : STATUS_RU[s.status];
    return `<option value="${s.session_id}">${s.session_id} · ${dt} · ${esc(st)}</option>`;
  }).join("");
  sel.value = state.sessionId;
  $("#session-row").hidden = false;
  $("#btn-diagnose").disabled = false;
  $("#btn-talk").disabled = false;
  $("#chat-input").disabled = false;
  $("#btn-send").disabled = false;
  $("#feed").innerHTML = "";
  renderHistory();
  setSuggestions(["Получить результат диагностики", "История проверок"]);
  loadJournal(id);
}
// Длящийся ремонт (встреча с заказчиком 27.11): разговор привязан к машине, а не к устройству — механик из следующей
// смены видит, что уже делали и на чём остановились, агент помнит прошлые разговоры по этой машине
async function loadJournal(id) {
  let j;
  try { j = await api(`/api/vehicle/${encodeURIComponent(id)}/journal`); } catch { return; }
  if (!j.entries || !j.entries.length || state.vehicle?.vehicle_id !== id) return;
  const icon = { diagnose: "🔧", question: "💬", inspection: "🔍", photo: "📸", ticket_sent: "📝", escalation: "📨" };
  const when = (ts) => new Date(ts).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
  const items = j.entries.slice(-6).map((e) => `<li><span class="muted">${esc(when(e.ts))}</span> ${icon[e.kind] || "•"} ${esc(e.text)}${e.answer ? ` <span class="muted">→ ${esc(e.answer)}</span>` : ""}</li>`).join("");
  const el = addEl(`<div class="j-head">📒 <b>Работа по машине продолжается</b> · последний раз ${esc(j.last_when)}</div>
    <ul class="j-list">${items}</ul>
    ${j.stopped_at ? `<div class="j-stop">Остановились на: ${esc(j.stopped_at)}</div>` : ""}
    <div class="muted j-hint">Агент помнит эти разговоры, даже если их вёл другой механик. Продолжайте вопросом или голосом.</div>`, "journal");
  $("#feed").prepend(el);
  if (!state.busy) setSuggestions(["На чём мы остановились?", "Получить результат диагностики", "История проверок"]);
}
$("#session-select").addEventListener("change", (e) => { state.sessionId = e.target.value; renderHistory(); });

// ---------------------------------------------------------------- динамика anomaly_score (B2)
$("#btn-history").addEventListener("click", () => { $("#history-panel").hidden = !$("#history-panel").hidden; });
function sparkSVG(points, w, h, opts = {}) {
  const pad = opts.pad ?? 6;
  const xs = (i) => pad + (points.length <= 1 ? (w - 2 * pad) / 2 : (i * (w - 2 * pad)) / (points.length - 1));
  const ys = (v) => h - pad - v * (h - 2 * pad);
  const valid = points.map((p, i) => ({ ...p, i })).filter((p) => p.score != null);
  const line = valid.map((p, k) => `${k ? "L" : "M"}${xs(p.i).toFixed(1)},${ys(p.score).toFixed(1)}`).join(" ");
  const color = (p) => p.status === "anomaly" ? "var(--alert)" : p.status === "check_failed" ? "var(--fail)" : "var(--ok)";
  let s = `<svg viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" role="img" aria-label="Динамика anomaly_score">`;
  s += `<line x1="${pad}" x2="${w - pad}" y1="${ys(0.5)}" y2="${ys(0.5)}" stroke="var(--warn)" stroke-dasharray="4 3" stroke-width="1"/>`;
  s += `<path d="${line}" fill="none" stroke="var(--primary)" stroke-width="${opts.sw ?? 2}"/>`;
  points.forEach((p, i) => {
    if (p.score == null) s += `<text x="${xs(i)}" y="${h / 2}" font-size="${opts.fs ?? 10}" text-anchor="middle" fill="var(--fail)">✕</text>`;
    else s += `<circle cx="${xs(i)}" cy="${ys(p.score)}" r="${opts.r ?? 4}" fill="${color(p)}" stroke="#fff" stroke-width="1"/>`;
    if (opts.labels) {
      s += `<text x="${xs(i)}" y="${h - 1}" font-size="9" text-anchor="middle" fill="var(--muted)">${esc((p.date || "").slice(0, 5))}</text>`;
      if (p.score != null) s += `<text x="${xs(i)}" y="${ys(p.score) - 7}" font-size="9" text-anchor="middle" fill="var(--ink)">${p.score.toFixed(2)}${p.code ? " " + p.code : ""}</text>`;
    }
  });
  return s + "</svg>";
}
function renderHistory() {
  const d = state.detail;
  if (!d) return;
  const idx = d.sessions.findIndex((s) => s.session_id === state.sessionId);
  const pts = d.sessions.slice(0, idx + 1).map((s) => ({ ...s, date: new Date(s.checked_at).toLocaleDateString("ru-RU") }));
  const tickets = d.tickets.length ? "Заявки: " + d.tickets.map((t) => `${t.ticket_id} (${t.session_id})`).join(", ") : "";
  $("#history-panel").innerHTML = `<div class="muted" style="font-size:.85rem">anomaly_score по проверкам (пунктир — порог 0,5; ✕ — сбой записи)</div>`
    + sparkSVG(pts, 320, 120, { labels: true, pad: 16 })
    + `<div class="h-trend">${esc(trendText(pts))}</div>` + (tickets ? `<div class="h-tickets">${esc(tickets)}</div>` : "");
}
function trendText(pts) {
  const v = pts.filter((p) => p.score != null);
  if (v.length < 2) return "Мало проверок для оценки динамики.";
  const a = v[v.length - 2], b = v[v.length - 1];
  const d = b.score - a.score;
  const word = d > 0.05 ? "растёт" : d < -0.05 ? "снижается" : "стабильна";
  return `Оценка ${word}: ${a.score.toFixed(2)} (${a.date}) → ${b.score.toFixed(2)} (${b.date}).`;
}

// ---------------------------------------------------------------- чат
const feed = $("#feed");
function scrollDown() { requestAnimationFrame(() => { feed.scrollTop = feed.scrollHeight; }); }
function addEl(html, cls) {
  const el = document.createElement("div");
  if (cls) el.className = cls;
  el.innerHTML = html;
  feed.appendChild(el);
  scrollDown();
  return el;
}
function setSuggestions(list) {
  $("#suggestions").innerHTML = (list || []).map((s) => `<button type="button">${esc(s)}</button>`).join("");
  $$("#suggestions button").forEach((b) => b.addEventListener("click", () => {
    const t = b.textContent;
    if (t === "Получить результат диагностики") diagnose();
    else if (t === "Создать заявку на дефектовку") requestTicket();
    else send(t);
  }));
}

$("#btn-diagnose").addEventListener("click", diagnose);
function diagnose() {
  if (!state.vehicle || state.busy) return;
  addEl(esc(`Получить результат диагностики · ${state.sessionId}`), "msg user");
  postChat({ action: "diagnose", session_id: state.sessionId });
}
// Фото дефекта: механик снимает узел — модель описывает видимое (это гипотеза), агент находит по руководству,
// как проверить; фото сохраняется в журнале машины и упоминается в заявке
$("#defect-photo").addEventListener("change", async (e) => {
  const file = e.target.files[0];
  e.target.value = "";
  if (!file || !state.vehicle || state.busy) return;
  const local = URL.createObjectURL(file);
  addEl(`<img class="shot" src="${local}" alt="Фото дефекта">Фото дефекта`, "msg user");
  const note = addEl(`<span class="spinner"></span> Разбираю фото…`, "msg bot");
  state.busy = true; setBusy(true);
  let text = "";
  try {
    const q = new URLSearchParams({ vehicle_id: state.vehicle.vehicle_id, chat_id: state.chatId, session_id: state.sessionId || "" });
    const r = await fetch(`/api/photo?${q}`, { method: "POST", body: file });
    const j = await r.json();
    if (j.error) throw new Error(j.error);
    note.innerHTML = `🔍 По фото (описание модели — гипотеза, подтвердите осмотром): <b>${esc(j.summary || "узел не определён")}</b>`
      + (j.signs && j.signs.length ? `<br><span class="muted">Видно: ${esc(j.signs.join("; "))}</span>` : "");
    const dot = (s) => s.replace(/[.\s]+$/, "") + ".";
    text = `[Фото механика] Видно: ${dot(j.summary || "узел не определён")}` + (j.signs?.length ? ` Признаки: ${dot(j.signs.join("; "))}` : "")
      + (j.quality === "poor" ? " Фото нечёткое." : "") + " Как это проверить по руководству?";
  } catch (err) {
    note.innerHTML = `⚠️ ${esc(err.message)}`;
  } finally {
    state.busy = false; setBusy(false);
  }
  if (text) postChat({ text, session_id: state.sessionId });
});

// кнопка «Создать заявку»: состав собирает код из проверенной карточки неисправности — мгновенно
function requestTicket(note = "") {
  if (!state.vehicle || state.busy) return;
  addEl(esc("Создать заявку на дефектовку" + (note ? ` · ${note}` : "")), "msg user");
  postChat({ action: "ticket", session_id: state.sessionId, note });
}
// на узком экране телефона длинная подсказка не помещается рядом с кнопками 📷 🎤 ➤
if (matchMedia("(max-width: 440px)").matches) $("#chat-input").placeholder = "Вопрос по машине…";
$("#chat-form").addEventListener("submit", (e) => { e.preventDefault(); send($("#chat-input").value); });
$("#chat-input").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send($("#chat-input").value); } });
$("#chat-input").addEventListener("input", (e) => { e.target.style.height = "auto"; e.target.style.height = Math.min(140, e.target.scrollHeight) + "px"; });
function send(text) {
  text = (text || "").trim();
  if (!text || !state.vehicle || state.busy) return;
  // «веди меня» (подсказка или набрано) — пошаговое ведение по последнему ответу со шагами, без лишнего вопроса агенту
  const g = /(веди|проведи)\s+меня|по\s+шагам|пошагово/i.test(text) && [...$$("#feed .guide-btn")].pop();
  if (g) { $("#chat-input").value = ""; g.click(); return; }
  $("#chat-input").value = "";
  $("#chat-input").style.height = "auto";
  addEl(esc(text), "msg user");
  postChat({ text, session_id: state.sessionId });
}

async function postChat(body) {
  state.busy = true;
  setBusy(true);
  setSuggestions([]);
  // check — разбор проверки (или ответ на «Как проверить узел по шагам?»): по его шагам голосовой режим ведёт механика
  const turn = { steps: null, bubble: null, text: "", session: body.session_id,
    check: body.action === "diagnose" || /^как проверить узел по шагам/i.test(body.text || "") };
  state.abort = new AbortController();
  try {
    const r = await fetch("/api/chat", {
      method: "POST", headers: { "Content-Type": "application/json" }, signal: state.abort.signal,
      body: JSON.stringify({ chat_id: state.chatId, vehicle_id: state.vehicle.vehicle_id, style: state.style, ...body }),
    });
    if (!r.ok) throw new Error(await r.text());
    const reader = r.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let i;
      while ((i = buf.indexOf("\n\n")) >= 0) {
        const chunk = buf.slice(0, i);
        buf = buf.slice(i + 2);
        if (chunk.startsWith("data: ")) handleEvent(JSON.parse(chunk.slice(6)), turn);
      }
    }
  } catch (e) {
    if (e.name !== "AbortError") addEl(`⚠️ Ошибка связи с сервером: ${esc(e.message)}`, "msg bot");
  } finally {
    finishSteps(turn);
    collapseSteps(turn);
    state.busy = false;
    setBusy(false);
  }
}
function setBusy(b) {
  $("#btn-diagnose").disabled = b || !state.vehicle;
  $("#btn-send").disabled = b || !state.vehicle;
}

function stepsBlock(turn) {
  if (!turn.steps) {
    turn.steps = addEl("", "steps");
    (turn.blocks = turn.blocks || []).push(turn.steps);
  }
  return turn.steps;
}
function finishSteps(turn) {
  if (turn.steps) $$(".spinner", turn.steps).forEach((s) => s.replaceWith(document.createTextNode("✓")));
}
const TOOL_RU = { get_diagnosis: "ML-сервис", search_manual: "поиск в руководстве", read_page: "чтение страницы", get_vehicle_history: "история", create_ticket: "заявка" };
function collapseSteps(turn) {
  // после ответа шаги агента сворачиваются в одну строку — на телефоне меньше прокрутки
  for (const block of turn.blocks || []) {
    const steps = $$(".step", block);
    if (steps.length < 3) continue;
    const cnt = {};
    steps.forEach((s) => { const t = s.dataset.tool || "other"; cnt[t] = (cnt[t] || 0) + 1; });
    const sum = document.createElement("div");
    sum.className = "steps-sum";
    sum.textContent = "🔧 Агент: " + Object.entries(cnt).map(([t, n]) => `${TOOL_RU[t] || t}${n > 1 ? " ×" + n : ""}`).join(" → ") + " · показать";
    sum.addEventListener("click", () => block.classList.toggle("collapsed"));
    block.prepend(sum);
    block.classList.add("collapsed");
  }
}
const TOOL_ICON = { get_diagnosis: "🔧", search_manual: "📖", read_page: "📄", get_vehicle_history: "🗂", create_ticket: "📝" };

function handleEvent(ev, turn) {
  switch (ev.type) {
    case "step": {
      const block = stepsBlock(turn);
      $$(".spinner", block).forEach((s) => s.replaceWith(document.createTextNode("✓")));
      const pages = (ev.pages || []).slice(0, 6).map((p) => refChip(p.doc, p.page, "", p.short)).join("");
      const err = ev.errors ? `<br>${ev.errors.map(esc).join("<br>")}` : "";
      const el = document.createElement("div");
      el.className = "step" + (ev.errors ? " err" : "");
      el.innerHTML = `<span>${ev.status === "running" ? '<span class="spinner"></span>' : "✓"}</span><span>${TOOL_ICON[ev.tool] || "•"} ${esc(ev.label)}${pages ? ` <span class="pages">${pages}</span>` : ""}${err}</span>`;
      if (ev.status !== "running" && block.lastElementChild && block.lastElementChild.dataset.tool === ev.tool && block.lastElementChild.dataset.running) {
        block.lastElementChild.replaceWith(el);
      } else block.appendChild(el);
      el.dataset.tool = ev.tool;
      if (ev.status === "running") el.dataset.running = "1";
      bindRefs(el);
      scrollDown();
      break;
    }
    case "verdict": finishSteps(turn); renderVerdict(ev); turn.steps = null; break;
    case "delta":
      if (!turn.bubble) turn.bubble = addEl("", "msg bot");
      turn.text += ev.text;
      turn.bubble.innerHTML = md(turn.text) + '<span class="cursor"></span>';
      scrollDown();
      break;
    case "delta_reset":
      if (turn.bubble) { turn.bubble.remove(); turn.bubble = null; turn.text = ""; }
      break;
    case "message_done": {
      finishSteps(turn);
      if (!turn.bubble) turn.bubble = addEl("", "msg bot");
      turn.bubble.innerHTML = md(ev.text) + conflictsBlock(ev.conflicts) + sourcesBlock(ev.sources) + verifyBadge(ev.verification)
        + (ev.escalated ? `<div class="escalated">📨 Вопрос передан администратору системы: ответа на него в руководствах нет. Администратор уточнит у производителя и дополнит базу знаний.</div>` : "");
      addCrops(turn.bubble);
      markGeneral(turn.bubble);
      bindRefs(turn.bubble);
      addGuideButton(turn.bubble, ev.text, turn);
      if (ev.verification) addFeedback(turn.bubble, ev.text);
      if (guide.active) guideHearAnswer(ev.text);
      turn.bubble = null; turn.text = ""; turn.steps = null;
      setSuggestions(ev.suggestions);
      scrollDown();
      break;
    }
    case "ticket_draft": finishSteps(turn); renderTicket(ev.draft); turn.steps = null; break;
    case "inspection": onInspection(ev.result, ev.assessment, null); break;
    case "service_error": break; // текст ошибки придёт в message_done
    case "error": addEl(`⚠️ ${esc(ev.message)}`, "msg bot"); break;
    default: break;
  }
}

function conflictsBlock(list) {
  // противоречие в руководствах: обе формулировки с цитатами, что следует из самого руководства (единицы, ссылки
  // разделов — разъяснение заказчика 27.11), безопасный вариант, если согласован
  return (list || []).map((c) => `<details class="conflict"><summary>⚠ Противоречие в руководствах: ${esc(c.topic.toLowerCase())}</summary>
    <ul>${c.statements.map((s) => `<li>${refChip(s.doc, s.page, s.hl, s.short)} «${esc(s.quote)}»</li>`).join("")}</ul>
    ${c.by_manual ? `<div class="by-manual">📖 <b>По самому руководству:</b> ${inline(esc(c.by_manual))}</div>` : ""}
    ${c.safe_rule ? `<div class="safe">✅ Безопасный вариант: <b>${esc(c.safe_rule)}</b>${c.status === "confirmed" ? " — согласовано заказчиком" : ""}.</div>` : ""}
    <div class="muted">Агент не выбирает одну формулировку как бесспорную. Для вашей модификации двигателя окончательно — уточнить у производителя.</div>
    </details>`).join("");
}
function sourcesBlock(sources) {
  if (!sources || !sources.length) return "";
  const items = sources.map((s) => `<li>${refChip(s.doc, s.page, "", s.short)} <span class="muted">${esc(s.manual)}${s.section ? " — " + esc(s.section) : ""}</span></li>`).join("");
  return `<details class="sources"><summary>Источники: ${sources.length}</summary><ul>${items}</ul></details>`;
}
function verifyBadge(v) {
  if (!v) return "";
  const parts = [];
  if (v.refs_total) parts.push(`ссылки ${v.refs_ok}/${v.refs_total}`);
  if (v.numbers_checked) parts.push(`числа сверены со страницами: ${v.numbers_checked - v.numbers_unverified.length}/${v.numbers_checked}`);
  if (!parts.length) return "";
  if (v.ok) return `<div class="verify">🛡 Проверено кодом: ${parts.join(", ")}</div>`;
  const bad = v.refs.filter((r) => r.status !== "ok").map((r) => `${r.short} с.${r.page}: ${({ foreign_engine: "чужой двигатель — убрана", not_retrieved: "страница не из найденных", no_page: "нет страницы", unknown_doc: "неизвестный документ" })[r.status]}`);
  const nums = v.numbers_unverified.length ? [`не найдены на страницах: ${v.numbers_unverified.join(", ")}`] : [];
  return `<div class="verify warn">⚠ Проверка кодом: ${parts.join(", ")}. ${esc([...bad, ...nums].join("; "))}</div>`;
}

// ---------------------------------------------------------------- вердикт
// Вердикт голосом — живой речью, обращением к механику, без заголовков и повторов: на экране карточка, в ухе — суть
// и что делать дальше (замечание по озвучке 28.11)
// госномер в данных — латиницей (B418HK98): голос прочтёт «би-эйч-кей»; для речи — те же буквы кириллицей
const LAT2CYR = { A: "А", B: "В", E: "Е", K: "К", M: "М", H: "Н", O: "О", P: "Р", C: "С", T: "Т", Y: "У", X: "Х" };
const plateRu = (s) => (s || "").replace(/[ABEKMHOPCTYX]/g, (c) => LAT2CYR[c]);
function verdictSpeech(a, ev) {
  const plate = plateRu(a.vehicle_id || state.vehicle?.vehicle_id || "");
  const low = (s) => (s || "").charAt(0).toLowerCase() + (s || "").slice(1);
  if (a.status === "check_failed") {
    const tip = (a.actions || []).find((x) => !/^По этой записи|^Повторите запись/.test(x)) || "";
    const why = (a.description || "").replace(/^запись\s+отбракована\s*[:.—-]?\s*/i, "").replace(/\.$/, "");
    return `Запись по машине ${plate} не годится для диагноза${why ? `: ${low(why)}` : ""}. `
      + `Выводов о двигателе по ней не делаю. ${tip} Потом повторите запись.`;
  }
  if (a.status === "normal") return `Машина ${plate}: отклонений нет, двигатель звучит нормально. Заявка не нужна.`;
  if (a.applicability?.status === "absent") {
    return `Машина ${plate}. Диагностика сообщила: ${low(a.title)}. Но такого узла у двигателя ${a.engine} нет, похоже на ошибку `
      + `диагностики. Повторите запись или проведите дефектовку двигателя. Заявку по этой проверке не оформляем.`;
  }
  const urg = { high: "Это срочно: до выпуска в рейс нужна дефектовка.",
    medium: "Дефектовку запланируйте на ближайшее ТО, машина пока работает под наблюдением.",
    low: "Машина может работать, узел проверим на следующей проверке." }[a.urgency] || "";
  const trend = a.trend?.direction === "rising" ? " Оценка растёт от проверки к проверке." : "";
  let next = "Что проверить, ниже на экране. Скажите «веди меня», и я проведу по шагам.";
  if (a.needs_rerecord) next = "Уверенность диагностики низкая, поэтому сначала повторите запись. Если перезаписать нельзя, проверьте узел на машине и скажите, подтвердилось ли.";
  else if (a.needs_inspection) next = "Уверенность диагностики снижена. Проверьте узел на машине по шагам и скажите, подтвердилось ли.";
  else if (ev.existing_ticket) next = `Заявка по этой проверке уже есть: ${ev.existing_ticket}.`;
  return `Машина ${plate}. Нашли отклонение: ${low(a.title)}. ${urg}${trend} ${next}`;
}
function renderVerdict(ev) {
  const a = ev.assessment;
  state.lastAssessment = a;
  const node = $("#tpl-verdict").content.firstElementChild.cloneNode(true);
  node.classList.add(a.level);
  $(".v-icon", node).textContent = ICON[a.level] || "ℹ️";
  $(".v-title", node).textContent = a.headline;
  const meta = [];
  meta.push(`<span class="badge">${esc(a.session_id)} · ${esc(a.checked_at_ru)}</span>`);
  if (a.status !== "check_failed") {
    if (a.score != null) meta.push(`<span class="badge">anomaly_score ${a.score.toFixed(2)}</span>`);
    if (a.confidence != null) meta.push(`<span class="badge ${a.reliability === "low" ? "r-low" : ""}">уверенность ${a.confidence.toFixed(2)}</span>`);
    meta.push(`<span class="badge ${a.signal_quality === "warning" ? "r-low" : ""}">запись: ${({ good: "хорошая", warning: "с помехами", bad: "непригодна" })[a.signal_quality] || a.signal_quality}</span>`);
    if (a.urgency) meta.push(`<span class="badge u-${a.urgency}">приоритет: ${URG_RU[a.urgency]}</span>`);
    if (a.intensity && a.status === "anomaly") meta.push(`<span class="badge">${esc(a.intensity)}</span>`);
  } else meta.push(`<span class="badge">запись непригодна</span>`);
  if (ev.existing_ticket) meta.push(`<span class="badge">заявка ${esc(ev.existing_ticket)}</span>`);
  $(".v-meta", node).innerHTML = meta.join("");
  if (a.status === "anomaly") $(".v-meta", node).insertAdjacentHTML("afterend", engineSchema(a));
  const alerts = [];
  if (a.injection) alerts.push(`🛡 В описании от ML-сервиса найден посторонний текст с командами для ИИ — он проигнорирован.<br><code>${esc(a.injection)}</code>`);
  if (a.applicability?.status === "absent") {
    const why = esc(a.applicability.why || "Тип неисправности не соответствует двигателю").replace(/\b([a-z0-9]+_[a-z]+):(\d{1,4})\b/g, "[[$1:$2]]");
    alerts.push(`ℹ️ ${inline(why)}`);
  }
  if (a.reliability === "low" && a.status === "anomaly") alerts.push(`❗ Достоверность низкая: ${esc(a.reliability_notes.join("; "))}.`);
  if (alerts.length) { $(".v-alert", node).innerHTML = alerts.join("<br>"); $(".v-alert", node).hidden = false; }
  const desc = a.description ? `<p style="margin:6px 0">${a.status === "check_failed" ? "Причина" : "Признаки"}: ${esc(a.description)}</p>` : "";
  $(".v-actions", node).innerHTML = desc + `<ol>${a.actions.map((x) => `<li>${esc(x)}</li>`).join("")}</ol>`;
  const pts = (a.trend?.points || []).slice(-5);
  if (a.trend?.text || pts.length >= 2) {
    const chart = pts.length >= 2 ? `<div class="v-chart">${sparkSVG(pts, 320, 96, { labels: true, pad: 16 })}</div>` : "";
    $(".v-trend", node).innerHTML = chart + (a.trend?.text ? `<div>📈 ${esc(a.trend.text)}</div>` : "");
    $(".v-trend", node).hidden = false;
  }
  if (a.urgency_reasons?.length) {
    $(".v-why summary", node).textContent = "Почему такой приоритет";
    $(".v-why ul", node).innerHTML = a.urgency_reasons.map((r) => `<li>${esc(r)}</li>`).join("");
    $(".v-why", node).hidden = false;
  }
  $(".v-raw pre", node).textContent = JSON.stringify(ev.raw, null, 2);
  if (a.needs_inspection) $(".v-actions", node).after(inspectRow(a));
  else if (a.can_ticket && !ev.existing_ticket) $(".v-actions", node).after(nextSteps(a));
  if (a.recommendation) $(".v-actions", node).after(recommendationBlock(a.recommendation));
  bindRefs(node);
  $(".speak", node).addEventListener("click", () => speak(verdictSpeech(a, ev)));
  if (!("speechSynthesis" in window)) $(".speak", node).hidden = true;
  feed.appendChild(node);
  scrollDown();
}
// Заявку продукт не отправляет (в руководстве нет инструкции) — механик получает готовый текст рекомендации
// и оформляет дефектовку по порядку своего автопарка (разъяснение заказчика)
function recommendationBlock(text) {
  const box = document.createElement("details");
  box.className = "v-rec";
  box.open = true;
  box.innerHTML = `<summary>📋 Рекомендация на дефектовку — оформите по порядку автопарка</summary><pre></pre>
    <button class="ghost small" data-copy>Скопировать текст</button>`;
  $("pre", box).textContent = text;
  $("[data-copy]", box).addEventListener("click", async (e) => {
    try { await navigator.clipboard.writeText(text); }
    catch {  // без https буфер обмена недоступен — копируем через выделение
      const ta = document.createElement("textarea");
      ta.value = text; document.body.appendChild(ta); ta.select();
      try { document.execCommand("copy"); } catch { /* нет доступа */ }
      ta.remove();
    }
    e.target.textContent = "✓ Скопировано";
  });
  return box;
}
// Что делать дальше — порядок работы механика: сначала проверка узла по шагам (агент ведёт голосом и записывает,
// что нашли), потом заявка на дефектовку с результатами проверки. Заявку можно и сразу — если узел уже проверен.
function nextSteps(a) {
  const box = document.createElement("div");
  box.className = "v-next";
  box.innerHTML = `<div class="vn-title">Что делать дальше</div>
    <ol class="vn-list"><li>Нажмите «Голосом»: агент расскажет, что нашла диагностика, и проведёт по шагам проверки —
    на шагах с замером спросит, сколько намерили, и сравнит с нормой.</li>
    <li>После проверки — заявка на дефектовку с вашими результатами. В ТОиР она уйдёт только по вашей кнопке.</li></ol>
    <div class="vn-btns"><button class="primary" data-guide>🎧 Голосом: расскажи и проведи</button>
    <button class="ghost v-cta">📝 Заявка на дефектовку</button></div>`;
  $("[data-guide]", box).addEventListener("click", () => startTalk());
  $(".v-cta", box).addEventListener("click", () => requestTicket());
  return box;
}
// шаги проверки приходят в ответе агента — если он ещё пишется, ждём и запускаем ведение, как только шаги готовы
async function startGuideFromAnswer(btn) {
  const ready = () => [...$$("#feed .guide-btn")].pop();
  if (!ready() && btn) { btn.disabled = true; btn.textContent = "⏳ Готовлю шаги проверки…"; }
  let asked = false;  // в ответе нет шагов — один раз просим агента дать их по шагам
  for (let i = 0; i < 180 && !ready(); i++) {
    if (!state.busy && i > 2 && !asked) { asked = true; send("Как проверить узел по шагам?"); }
    await new Promise((r) => setTimeout(r, 500));
  }
  if (btn) { btn.disabled = false; btn.textContent = "🎧 Проверить по шагам"; }
  const g = ready();
  if (g) g.click();
}
// Низкая уверенность ML: сначала осмотр узла на машине, механик отмечает результат (разъяснение заказчика)
function inspectRow(a) {
  const row = document.createElement("div");
  row.className = "v-inspect";
  row.innerHTML = `<div class="muted">Осмотрели узел на машине?</div>
    <div class="vi-btns"><button class="primary" data-ok>✅ Подтверждаю неисправность</button><button class="ghost" data-no>↩ Не подтвердилось</button></div>`;
  const mark = async (result) => {
    $$("button", row).forEach((b) => (b.disabled = true));
    try {
      const j = await api("/api/inspection", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ chat_id: state.chatId, vehicle_id: a.vehicle_id, session_id: a.session_id, result }) });
      onInspection(result, j.assessment, row);
    } catch (e) {
      $$("button", row).forEach((b) => (b.disabled = false));
      addEl(`⚠️ Не удалось сохранить отметку: ${esc(e.message)}`, "msg bot");
    }
  };
  $("[data-ok]", row).addEventListener("click", () => mark("confirmed"));
  $("[data-no]", row).addEventListener("click", () => mark("not_confirmed"));
  return row;
}
function onInspection(result, a, row) {
  const rows = row ? [row] : $$(".v-inspect");
  rows.forEach((r) => {
    if (result === "confirmed") {
      r.innerHTML = `<div class="vi-done">✅ Осмотр подтвердил неисправность — можно оформлять заявку.</div>`;
      if (a && a.can_ticket) r.appendChild(ticketCta(a));
    } else {
      r.innerHTML = `<div class="vi-done">↩ Не подтвердилось — машина возвращается в рейс. Повторная проверка — при следующем заезде на ТО.</div>`;
    }
  });
  setSuggestions(result === "confirmed" ? ["Создать заявку на дефектовку", "Какие запчасти могут понадобиться?"] : ["История проверок"]);
  loadVehicles().catch(() => {});
}
// Схема двигателя с подсвеченным узлом: «где болит» понятно и тому, кто двигатель знает, и новичку.
// Код неисправности → зона на условной схеме (вид сбоку: спереди — ремни и генератор, сзади — сцепление и КП).
const ZONE = { F01: "valve", F02: "oil", F03: "cool", F04: "belt", F05: "gen", F06: "clutch", F07: "gearbox", F08: "fuel",
  F09: "turbo", F10: "compr", F11: "egr", F12: "ign", F13: "fuel", F14: "chain" };
function engineSchema(a) {
  const z = ZONE[a.code];
  if (!z) return "";
  const absent = a.applicability?.status === "absent";
  const c = (id, stroke = false) => `class="${stroke ? "zs" : "z"}${id === z ? (absent ? " absent" : " on") : ""}"`;
  const svg = `<svg viewBox="0 0 340 158" role="img" aria-label="Схема двигателя: ${esc(a.system || a.title || "")}">
    <g ${c("cool")}><rect x="6" y="60" width="16" height="78" rx="3"/><circle cx="70" cy="78" r="8"/><path d="M22 66 H62" fill="none" stroke-width="3"/></g>
    <g ${c("belt", true)}><path d="M38 44 L77 72 L80 116 L57 130 L37 58 Z" fill="none" stroke-width="3"/><circle cx="66" cy="118" r="12" fill="none" stroke-width="3"/></g>
    <g ${c("gen")}><circle cx="48" cy="52" r="11"/><circle cx="48" cy="52" r="4"/></g>
    <g ${c("compr")}><rect x="70" y="22" width="20" height="14" rx="4"/></g>
    <g ${c("chain")}><rect x="86" y="36" width="12" height="86" rx="3"/></g>
    <g class="eng-base"><rect x="98" y="64" width="126" height="56" rx="4"/><rect x="100" y="42" width="122" height="22" rx="3"/>
      <path d="M130 66 V118 M160 66 V118 M190 66 V118" fill="none"/></g>
    <g ${c("valve")}><rect x="104" y="28" width="114" height="14" rx="6"/></g>
    <g ${c("ign")}><rect x="118" y="18" width="8" height="10" rx="2"/><rect x="144" y="18" width="8" height="10" rx="2"/><rect x="170" y="18" width="8" height="10" rx="2"/><rect x="196" y="18" width="8" height="10" rx="2"/></g>
    <g ${c("fuel")}><rect x="146" y="96" width="44" height="16" rx="3"/><path d="M156 96 V66 M168 96 V66 M180 96 V66" fill="none" stroke-width="2"/></g>
    <g ${c("oil")}><path d="M104 120 H218 L210 146 H112 Z"/></g>
    <g ${c("egr", true)}><path d="M224 52 C252 52 252 8 226 8 H212" fill="none" stroke-width="5"/></g>
    <g ${c("turbo")}><circle cx="250" cy="40" r="13"/><circle cx="250" cy="40" r="5"/></g>
    <g ${c("clutch")}><path d="M224 64 L248 70 V116 L224 120 Z"/></g>
    <g ${c("gearbox")}><rect x="248" y="74" width="66" height="38" rx="6"/><path d="M314 93 H336" fill="none" stroke-width="4"/></g>
    <text x="10" y="155" class="sch-t">перед</text><text x="300" y="155" class="sch-t">зад</text></svg>`;
  const label = absent ? `${esc(a.title)}: такого узла у двигателя ${esc(a.engine)} нет` : `${esc(a.system || a.title)}`;
  return `<div class="v-schema">${svg}<div class="sch-l"><span class="dot-on${absent ? " ab" : ""}"></span>${label}</div></div>`;
}
function speak(text) {
  try { speakChunks(text); } catch { /* нет синтеза речи */ }
}

// ---------------------------------------------------------------- заявка
function renderTicket(d) {
  const p = d.payload;
  const el = addEl("", "ticket");
  const refs = (d.ref_docs || []).map((r) => refChip(r.doc, r.page)).join(" ");
  el.innerHTML = `<h4>📝 Заявка на дефектовку — проверьте перед отправкой</h4>
    <dl>
      <dt>Машина</dt><dd>${esc(p.vehicle_id)} · ${esc(state.detail?.title || "")}</dd>
      <dt>Проверка</dt><dd>${esc(p.session_id)} · ${esc(p.anomaly_type)}</dd>
      <dt>Диагноз</dt><dd>${esc(p.conclusion)}</dd>
      <dt>Приоритет</dt><dd>${urgencyPicker(p.urgency, d.urgency_reasons)}${d.inspection?.result === "confirmed" ? ' <span class="badge">подтверждено осмотром</span>' : ""}</dd>
      <dt>Работы</dt><dd><ul>${p.operations.map((o) => `<li>${esc(o)}</li>`).join("")}</ul></dd>
      <dt>Запчасти</dt><dd>${p.spare_parts.length ? `<ul>${p.spare_parts.map((o) => `<li>${esc(o)}</li>`).join("")}</ul>` : "—"}${partsNote(d.parts_check)}</dd>
      <dt>Источники</dt><dd>${refs}</dd>
    </dl>
    <details class="v-why"><summary>JSON для ТОиР</summary><pre style="white-space:pre-wrap;font-size:.78rem">${esc(JSON.stringify(p, null, 2))}</pre></details>
    <div class="t-actions"><button class="primary" data-send>Отправить в ТОиР</button><button class="ghost" data-cancel>Отмена</button></div>
    <div class="t-err" hidden></div>`;
  bindRefs(el);
  // приоритет предлагает система, окончательный выбор — за механиком (разъяснение заказчика 26.11)
  let urgency = p.urgency;
  $$(".urg button", el).forEach((b) => b.addEventListener("click", () => {
    if (el.classList.contains("sent")) return;
    urgency = b.dataset.u;
    $$(".urg button", el).forEach((x) => x.classList.toggle("on", x === b));
    $(".urg-mean", el).textContent = URG_MEAN[urgency] + (urgency !== p.urgency ? ` · изменено механиком (система предлагала: ${URG_RU[p.urgency]})` : "");
    $("pre", el).textContent = JSON.stringify({ ...p, urgency }, null, 2);
  }));
  $("[data-cancel]", el).addEventListener("click", () => {
    el.querySelector(".t-actions").innerHTML = `<span class="muted">Заявка не отправлена. Можно попросить агента изменить состав.</span>`;
  });
  $("[data-send]", el).addEventListener("click", async (e) => {
    e.target.disabled = true;
    e.target.textContent = "Отправка…";
    try {
      const r = await fetch(`/api/tickets/${d.draft_id}/submit`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ chat_id: state.chatId, urgency }) });
      const j = await r.json();
      if (!r.ok || !j.ok) {
        const det = typeof j.detail === "object" ? JSON.stringify(j.detail) : j.detail;
        throw new Error([j.message, det].filter(Boolean).join(": ") || "ошибка ТОиР");
      }
      $$(".v-cta").forEach((b) => b.remove());
      el.classList.add("sent");
      el.querySelector(".t-actions").innerHTML = `<div class="t-ok">✅ Заявка ${esc(j.ticket_id)} зарегистрирована в ТОиР · приоритет: ${URG_RU[urgency]}${urgency !== p.urgency ? " (выбор механика)" : ""}</div>`;
      $$(".urg button", el).forEach((b) => (b.disabled = true));
      if (state.detail) state.detail.tickets.push({ ticket_id: j.ticket_id, session_id: p.session_id });
      renderHistory();
      setSuggestions(["История проверок", "Что проверить в первую очередь?"]);
    } catch (err) {
      e.target.disabled = false;
      e.target.textContent = "Отправить в ТОиР";
      const box = el.querySelector(".t-err");
      box.hidden = false;
      box.textContent = "Не удалось отправить: " + err.message;
    }
  });
  scrollDown();
}

const URG_MEAN = {
  high: "дефектовка до выпуска в рейс",
  medium: "дефектовка на ближайшем ТО, машина работает под наблюдением",
  low: "машина работает, узел проверяется на следующей проверке",
};
function urgencyPicker(sys, reasons) {
  const btn = (u) => `<button type="button" data-u="${u}" class="${u === sys ? "on" : ""}">${URG_RU[u]}${u === sys ? "<small>предлагает система</small>" : ""}</button>`;
  return `<div class="seg urg">${["high", "medium", "low"].map(btn).join("")}</div>
    <div class="urg-mean muted">${esc(URG_MEAN[sys])}</div>
    ${reasons && reasons.length ? `<div class="muted" style="font-size:.8rem">Почему система предлагает «${URG_RU[sys]}»: ${esc(reasons.join("; "))}</div>` : ""}`;
}
function partsNote(c) {
  if (!c || (!c.found && !(c.removed || []).length)) return "";
  const parts = [];
  if (c.found) parts.push(`артикулы сверены со страницами руководства: ${c.found}`);
  if ((c.removed || []).length) parts.push(`убраны артикулы, которых нет на страницах: ${c.removed.join(", ")}`);
  return `<div class="verify${(c.removed || []).length ? " warn" : ""}">🛡 ${esc(parts.join("; "))}</div>`;
}

// ---------------------------------------------------------------- ссылки на страницы
function refChip(doc, page, hl = "", short) {
  const m = state.manuals[doc] || state.allManuals?.[doc];
  const label = `${short || (m ? m.short : doc)} · с. ${page}`;
  return `<button type="button" class="ref${m ? "" : " bad"}" data-doc="${esc(doc)}" data-page="${page}" data-hl="${esc(hl)}">📄 ${esc(label)}</button>`;
}
function bindRefs(root) {
  $$(".ref", root).forEach((b) => b.addEventListener("click", () => openPage(b.dataset.doc, +b.dataset.page, b.dataset.hl)));
}
const NUM_RE = /\d+(?:[.,]\d+)?(?:\s*(?:-|–|…|\.\.\.)\s*\d+(?:[.,]\d+)?)?/g;
function md(text) {
  const lines = esc(text).split("\n");
  let html = "", list = null;
  const close = () => { if (list) { html += `</${list}>`; list = null; } };
  for (let raw of lines) {
    const line = raw.trimEnd();
    let m;
    if (!line.trim()) { close(); continue; }
    if ((m = line.match(/^\s{0,3}#{1,6}\s+(.*)$/))) { close(); html += `<h4>${inline(m[1])}</h4>`; continue; }
    if ((m = line.match(/^\s*(\d+)[.)]\s+(.*)$/))) { if (list !== "ol") { close(); html += "<ol>"; list = "ol"; } html += `<li>${inline(m[2])}</li>`; continue; }
    if ((m = line.match(/^\s*[-*•]\s+(.*)$/))) { if (list !== "ul") { close(); html += "<ul>"; list = "ul"; } html += `<li>${inline(m[1])}</li>`; continue; }
    close();
    html += `<p>${inline(line)}</p>`;
  }
  close();
  return html;
}
function inline(s) {
  // [[doc:page]] → чип; числа перед ссылкой подсвечиваются на снимке страницы
  let out = "", last = 0;
  const re = /\[\[([a-z0-9_]+):(\d{1,4})\]\]/g;
  let m;
  while ((m = re.exec(s))) {
    const before = s.slice(last, m.index);
    // для подсветки на снимке страницы — самые «говорящие» числа: диапазоны и дроби, без одиночных цифр
    const found = (before.replace(/&[a-z]+;/g, " ").match(NUM_RE) || []).filter((x) => x.replace(/\D/g, "").length >= 2);
    const rank = (x) => (/[-–…]|\.\.\./.test(x) ? 2 : 0) + (/[.,]/.test(x) ? 1 : 0);
    const nums = found.map((x, i) => [x, rank(x), i]).sort((a, b) => b[1] - a[1] || a[2] - b[2]).slice(0, 3).map((x) => x[0]).join("|");
    out += fmt(before) + refChip(m[1], +m[2], nums);
    last = m.index + m[0].length;
  }
  return out + fmt(s.slice(last));
}
function fmt(s) {
  return s.replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/`([^`]+)`/g, "<code>$1</code>");
}

let pageCtx = null;
function openPage(doc, page, hl) {
  pageCtx = { doc, page, hl };
  const m = state.manuals[doc] || state.allManuals?.[doc] || { short: doc, code: doc, pages: 9999 };
  $("#page-title").textContent = `${m.code || m.short} — стр. ${page}`;
  $("#page-sub").textContent = "Загрузка…";
  $("#page-img").src = `/api/page/${doc}/${page}.png?hl=${encodeURIComponent(hl || "")}`;
  $("#page-pdf").href = `/api/manual/${doc}.pdf#page=${page}`;
  fetch(`/api/page/${doc}/${page}`).then((r) => r.json()).then((j) => {
    $("#page-sub").textContent = (j.section ? j.section + " · " : "") + "страница PDF " + page + (j.ocr ? " · распознана со скана" : "");
  }).catch(() => { $("#page-sub").textContent = "страница PDF " + page; });
  openSheet("#page-sheet");
}
$("#page-prev").addEventListener("click", () => pageCtx && pageCtx.page > 1 && openPage(pageCtx.doc, pageCtx.page - 1, ""));
$("#page-next").addEventListener("click", () => pageCtx && openPage(pageCtx.doc, pageCtx.page + 1, ""));

function openSheet(sel) { $(sel).hidden = false; }
function closeSheet(sel) { $(sel).hidden = true; }
$$(".sheet:not(.consent-sheet)").forEach((sh) => {
  sh.addEventListener("click", (e) => { if (e.target === sh || e.target.closest("[data-close]")) sh.hidden = true; });
});
document.addEventListener("keydown", (e) => { if (e.key === "Escape") $$(".sheet:not(.consent-sheet)").forEach((s) => (s.hidden = true)); });

// ---------------------------------------------------------------- голосовой ввод
// Руки в масле: одна кнопка — сказал — агент делает. «Проверь машину О263СН47» выбирает машину и запускает
// диагностику; «Покажи результат» — диагностика; любой другой вопрос уходит агенту сам, без кнопки «Отправить».
const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
// в JS \w не совпадает с кириллицей — окончания слов задаём явно: [а-яё]*
const WANTS_DIAG = /(получ|покаж|запуст|дай|провер|сдела)[а-яё]*.{0,40}(результат|диагност|проверк)|^\s*(диагностик|результат)|провер[а-яё]*\s+(машин|автомобил|грузовик|двигател)/i;
const HAS_VEHICLE = /[авекмнорстухabekmhopctyx]\s*\d\s*\d\s*\d|гаражн|\bг\s*-?\s*\d{2,4}/i;
async function onVoice(text) {
  text = (text || "").trim();
  if (!text) return;
  $("#chat-input").value = "";
  let switched = false;
  if (HAS_VEHICLE.test(text)) {
    try {
      const j = await api("/api/find_vehicle?q=" + encodeURIComponent(text));
      if (j.vehicle_id && j.vehicle_id !== state.vehicle?.vehicle_id) { await selectVehicle(j.vehicle_id); switched = true; }
    } catch { /* номер не распознан — дальше как обычный вопрос */ }
  }
  if (!state.vehicle) { addEl(`🎤 «${esc(text)}» — сначала выберите машину (скажите госномер или гаражный номер).`, "msg bot"); return; }
  // «веди меня» — пошаговое ведение по последнему ответу со шагами (вердикт голосом это и предлагает)
  if (/(веди|проведи)\s+меня|по\s+шагам|пошагово/i.test(text)) {
    const g = [...$$("#feed .guide-btn")].pop();
    if (g) { g.click(); return; }
  }
  if (WANTS_DIAG.test(text)) { diagnose(); return; }
  if (switched) { addEl(`🎤 Выбрана машина ${esc(state.vehicle.vehicle_id)} · ${esc(state.detail?.title || "")}. Скажите «покажи результат» или задайте вопрос.`, "msg bot"); return; }
  send(text);
}
if (SR) {
  const mic = $("#btn-mic");
  mic.hidden = false;
  let rec = null, finalText = "";
  mic.addEventListener("click", () => {
    if (rec) { rec.stop(); return; }
    rec = new SR();
    rec.lang = SR_LANG[state.style.lang] || "ru-RU";
    rec.interimResults = true;
    finalText = "";
    rec.onresult = (e) => {
      const all = [...e.results];
      finalText = all.filter((r) => r.isFinal).map((r) => r[0].transcript).join(" ");
      $("#chat-input").value = all.map((r) => r[0].transcript).join(" ");
    };
    rec.onend = () => { mic.classList.remove("rec"); rec = null; onVoice(finalText || $("#chat-input").value); };
    rec.onerror = (e) => {
      mic.classList.remove("rec");
      if (e.error === "not-allowed" || e.error === "service-not-allowed") {
        addEl("⚠️ Микрофон недоступен. Разрешите доступ к микрофону; с телефона голосовой ввод работает, если приложение открыто по https (run.py --https).", "msg bot");
      }
    };
    mic.classList.add("rec");
    rec.start();
  });
}

// ---------------------------------------------------------------- режим главного механика (B3)
let fleetFilter = "all";
async function loadFleet() {
  const f = await api("/api/fleet");
  const tiles = [
    ["quarantine", f.counts.quarantine, "Карантин — дефектовка до выпуска в рейс"],
    ["attention", f.counts.attention, "Требуют внимания"],
    ["ok", f.counts.ok, "Норма — готовы к работе"],
    ["tickets", f.tickets, "Заявок отправлено в ТОиР"],
  ];
  $("#tiles").innerHTML = tiles.map(([k, n, t]) => `<button class="tile ${k} ${fleetFilter === k ? "active" : ""}" data-k="${k}"><b>${n}</b><span>${t}</span></button>`).join("");
  $$("#tiles .tile").forEach((b) => b.addEventListener("click", () => {
    if (b.dataset.k === "tickets") return;
    fleetFilter = fleetFilter === b.dataset.k ? "all" : b.dataset.k;
    loadFleet();
  }));
  renderBriefing(f);
  const rows = f.rows.filter((r) => fleetFilter === "all" || r.category === fleetFilter);
  $("#fleet-list").innerHTML = rows.map((r) => `
    <button class="f-row" data-id="${esc(r.vehicle_id)}" data-s="${esc(r.session_id)}">
      <span class="bar ${r.category}"></span>
      <span><b>${esc(r.vehicle_id)}</b> <span class="muted">· ${esc(r.garage_no)} · ${esc(r.title)}</span>
        <small>${esc(r.engine_model)} · ${esc(r.session_id)} от ${esc(r.date)}</small>
        <div class="reason">${r.category === "quarantine" ? "🔴" : r.category === "attention" ? "🟡" : "🟢"} ${esc(r.reason)}${r.urgency && r.category !== "quarantine" ? ` · приоритет ${URG_RU[r.urgency]}` : ""}${r.needs_rerecord ? " · повторить запись" : r.needs_inspection ? " · проверить осмотром" : ""}</div>
        ${r.trend ? `<small>${esc(r.trend)}</small>` : ""}
        ${r.ticket ? `<span class="tkt">заявка ${esc(r.ticket)}</span>` : ""}
      </span>
      <span class="side">${sparkSVG(r.spark.map((s, i) => ({ score: s, status: s == null ? "check_failed" : (s >= 0.5 ? "anomaly" : "normal") })), 84, 28, { r: 2.5, sw: 1.5, pad: 4 })}</span>
    </button>`).join("");
  loadQuality();
  $$("#fleet-list .f-row").forEach((b) => b.addEventListener("click", async () => {
    showView("mech");
    await selectVehicle(b.dataset.id, b.dataset.s);
    $("#history-panel").hidden = false;
  }));
}

// утренняя сводка главного механика (текстом и голосом) и неисправности, которые повторяются в парке
const plural = (n, one, few, many) => { const a = n % 10, b = n % 100; return `${n} ${a === 1 && b !== 11 ? one : a >= 2 && a <= 4 && (b < 12 || b > 14) ? few : many}`; };
function renderBriefing(f) {
  if (!f.briefing) { $("#brief").innerHTML = ""; return; }
  const rec = (f.recurring || []).map((r) => `<li><b>${esc(r.engine)}</b> · ${esc(r.code)} ${esc(r.title)} — ${plural(r.vehicles, "машина", "машины", "машин")}, ${plural(r.checks, "проверка", "проверки", "проверок")}</li>`).join("");
  $("#brief").innerHTML = `<div class="b-head"><b>🗣 Утренняя сводка</b><button class="ghost small" id="brief-say" title="Озвучить сводку">🔊 Озвучить</button></div>
    <p>${esc(f.briefing)}</p>${rec ? `<details class="b-rec"><summary>Повторяются в парке: одна модель двигателя — один тип отклонения</summary><ul>${rec}</ul>
    <div class="muted">Повод проверить партию запчастей, масло или режим работы, а не только чинить машины по одной.</div></details>` : ""}`;
  $("#brief-say").addEventListener("click", () => speak(f.briefing));
  if (!("speechSynthesis" in window)) $("#brief-say").hidden = true;
}

async function loadQuality() {
  try {
    const q = await api("/api/quality");
    const items = [];
    if (q.fleet) items.push(`проверок парка обработано: <b>${q.fleet.sessions}</b>, нарушений правил: <b>${q.fleet.violations}</b>`,
      `инъекций в данных ML перехвачено: <b>${q.fleet.injections}</b>; типов, не подходящих к двигателю: <b>${q.fleet.absent}</b>`,
      `черновиков заявок прошло схему ТОиР: <b>${q.fleet.tickets_accepted ?? q.fleet.tickets_schema_ok}</b>`);
    if (q.agent) items.push(`ответы по руководствам: верное значение <b>${q.agent.norm_value_ok}</b>, верная страница <b>${q.agent.norm_gold_page_cited}</b>${q.agent.conflicts_ok ? `, противоречия показаны с обеих сторон <b>${q.agent.conflicts_ok}</b>` : ""}, отказ вне базы <b>${q.agent.refusals_ok}</b>`);
    if (q.retrieval) items.push(`поиск: верная страница первой — <b>${Math.round(q.retrieval["hit@1"] * 100)}%</b>, в первой тройке — <b>${Math.round(q.retrieval["hit@3"] * 100)}%</b>, в пятёрке — <b>${Math.round(q.retrieval["hit@5"] * 100)}%</b>`);
    if (q.agent_fleet) items.push(`агент по всем проверкам с отклонением (${q.agent_fleet.answers}): ссылки <b>${q.agent_fleet.refs_ok}</b>, на чужой двигатель <b>${q.agent_fleet.foreign_engine_refs}</b>, числа сверены со страницами <b>${q.agent_fleet.numbers_ok}</b>`);
    if (q.kb) items.push(`в руководствах найдено противоречий: <b>${q.kb.conflicts}</b> (агент показывает обе формулировки); схем затяжки переписано с рисунков: <b>${q.kb.figures}</b>`);
    if (q.cost && q.cost.cycle) items.push(`стоимость полного цикла по машине: <b>$${q.cost.cycle.cost_usd}</b> ≈ ${q.cost.cycle.cost_rub} ₽ (прайс DeepSeek, оценка сверху)`);
    $("#quality").innerHTML = items.length ? `<details><summary>🛡 Автоматические проверки качества</summary><ul>${items.map((x) => `<li>${x}</li>`).join("")}</ul></details>` : "";
  } catch { /* нет отчёта — не показываем */ }
}

// ---------------------------------------------------------------- «Веди меня»: шаги голосом, руки свободны
// Пожелание заказчика: механик в масле — телефон зачитывает шаг, механик говорит «готово», «дальше», «какой ключ?».
// Отметки по шагам («готово», «проблема: зазор 0,5») уходят в заявку как результаты осмотра.
const guide = { active: false, steps: [], i: 0, results: [], rec: null, listening: false, waitingAnswer: false };

function extractSteps(text) {
  // шаги — нумерованный список; приоритет у раздела «Что проверить» / «порядок» / «шаги»
  const sections = [];
  let cur = { title: "", items: [] };
  for (const raw of (text || "").split("\n")) {
    const line = raw.trim();
    const m = line.match(/^(\d+)[.)]\s+(.*)$/);
    if (m) { cur.items.push(m[2]); continue; }
    if (/^(\*\*|#)/.test(line) || (!line && cur.items.length)) {
      if (cur.items.length) sections.push(cur);
      cur = { title: line.replace(/[*#]/g, "").trim(), items: [] };
    }
  }
  if (cur.items.length) sections.push(cur);
  if (!sections.length) return [];
  const pref = sections.find((s) => /провер|шаг|порядок|как |что делать/i.test(s.title));
  return (pref || sections.reduce((a, b) => (b.items.length > a.items.length ? b : a))).items;
}
// Вырезки страниц с подсвеченными значениями — прямо под ответом: каждую цифру видно на странице руководства
// абзац «Не из руководства (общие знания)» визуально отделён от ответа по руководству (числа из него убирает код)
function markGeneral(bubble) {
  $$("p, li", bubble).forEach((el) => {
    if (/^\s*(не из руководства|общие (знания|сведения))/i.test(el.textContent)) el.classList.add("general");
  });
}
function addCrops(bubble) {
  const seen = new Set(), items = [];
  for (const b of $$(".ref", bubble)) {
    const key = `${b.dataset.doc}:${b.dataset.page}`;
    if (!b.dataset.hl || seen.has(key) || b.closest(".sources, .conflict")) continue;
    seen.add(key);
    items.push(b);
    if (items.length >= 2) break;
  }
  if (!items.length) return;
  const box = document.createElement("div");
  box.className = "crops";
  box.innerHTML = items.map((b) => `<figure data-doc="${esc(b.dataset.doc)}" data-page="${esc(b.dataset.page)}" data-hl="${esc(b.dataset.hl)}">
    <img loading="lazy" alt="Фрагмент страницы руководства" src="/api/page/${encodeURIComponent(b.dataset.doc)}/${encodeURIComponent(b.dataset.page)}/crop.png?hl=${encodeURIComponent(b.dataset.hl)}">
    <figcaption>${esc(b.textContent.trim())} · подсвечено значение из ответа</figcaption></figure>`).join("");
  $$("figure", box).forEach((f) => {
    $("img", f).addEventListener("error", () => f.remove());
    f.addEventListener("click", () => openPage(f.dataset.doc, +f.dataset.page, f.dataset.hl));
  });
  const anchor = $(".conflict, .sources, .verify", bubble);
  if (anchor) anchor.before(box); else bubble.appendChild(box);
}
function addFeedback(bubble, text) {
  // оценка ответа механиком — в журнал (вкладка «Журнал»): по ней видно, где агент ошибается
  const box = document.createElement("div");
  box.className = "fb";
  box.innerHTML = `<button type="button" title="Ответ помог">👍</button><button type="button" title="Ответ неверный или бесполезный">👎</button>`;
  const sendFb = async (rating) => {
    const comment = rating === "down" ? (prompt("Что не так в ответе? (необязательно)") || "") : "";
    box.innerHTML = rating === "up" ? "Спасибо за оценку" : "Спасибо — разберём ответ по журналу";
    fetch("/api/feedback", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ chat_id: state.chatId, vehicle_id: state.vehicle?.vehicle_id, session_id: state.sessionId, rating, comment, answer: text.slice(0, 300) }) }).catch(() => {});
  };
  const [up, down] = $$("button", box);
  up.addEventListener("click", () => sendFb("up"));
  down.addEventListener("click", () => sendFb("down"));
  bubble.appendChild(box);
}
function addGuideButton(bubble, text, turn) {
  const steps = extractSteps(text);
  if (steps.length < 2) return;
  const b = document.createElement("button");
  b.className = "primary guide-btn";
  b.textContent = `🎧 Веди меня по шагам (${steps.length})`;
  b._steps = steps;  // голосовой режим берёт шаги отсюда, не дожидаясь нажатия
  if (turn && turn.check) b.dataset.check = turn.session || "";
  b.addEventListener("click", () => startGuide(steps));
  // сразу под списком шагов, а не в конце ответа после источников: следующее действие механика — на виду
  const key = (s) => s.replace(/\[\[[^\]]*\]\]|\*\*/g, "").replace(/\s+/g, " ").trim().slice(0, 18).toLowerCase();
  const first = key(steps[0]);
  const list = [...$$("ol", bubble)].find((ol) => ol.firstElementChild && key(ol.firstElementChild.textContent).startsWith(first.slice(0, 12)));
  if (list) list.after(b); else bubble.appendChild(b);
}
// Текст для голоса: синтезатор читает символы буквально («слеш», «точка»), поэтому единицы, диапазоны и знаки —
// словами, ссылки на страницы и значки — убираем (на экране они остаются). \b в JS не работает с кириллицей —
// границы слов через (?<![А-Яа-яЁё]) / (?![А-Яа-яЁё]).
const CYR = "А-Яа-яЁё";
const W = (s) => new RegExp(`(?<![${CYR}A-Za-z])${s}(?![${CYR}A-Za-z])`, "g");
// «условие — действие» (так пишут руководства: «шум исчез — ремень заменить») на слух теряет смысл →
// «если шум исчез, ремень заменить». Условие узнаём по слову-состоянию в левой части (исчез, есть, ниже, горит…);
// определения вида «давление масла — 400–700 кПа» не трогаем.
const COND = /(?<![А-Яа-яЁё])(не\s+[а-яё]+|нет|есть|исчез[а-яё]*|пропал[а-яё]*|появил[а-яё]*|остал[а-яё]*|горит|загорел[а-яё]*|мигает|ниже|выше|больше|меньше|превыша[а-яё]*|стучит|шумит|теч[её]т|подтека[а-яё]*|проход[а-яё]*|прош[её]л|совпада[а-яё]*)(?![А-Яа-яЁё])/i;
function condIf(t) {
  return (t || "").replace(/(^|[:;.!?]\s+|\n)(?!если\s)([^—:;.!?\n]{3,60}?)\s+—\s+/gi, (m, pre, cond) => {
    const c = cond.trim();
    if (!COND.test(c) || /^(если|когда|при)(?![А-Яа-яЁё])/i.test(c)) return m;
    const start = !pre.trim() || /[.!?]\s*$/.test(pre);  // начало предложения — с заглавной буквы
    return `${pre}${start ? "Если" : "если"} ${/^[А-ЯЁ][а-яё]/.test(c) ? c.charAt(0).toLowerCase() + c.slice(1) : c}, `;
  });
}
function sayable(t) {
  return condIf(t || "")
    .replace(/(?<![А-Яа-яЁё])к\s+п\.\s*(?=\d)/g, "к пункту ").replace(/(?<![А-Яа-яЁё])в\s+п\.\s*(?=\d)/g, "в пункте ")
    .replace(/(?<![А-Яа-яЁё])по\s+п\.\s*(?=\d)/g, "по пункту ").replace(/(?<![А-Яа-яЁё])см\.\s*п\.\s*(?=\d)/g, "смотрите пункт ")
    .replace(/(?<![А-Яа-яЁё])п\.\s*(?=\d)/g, "пункт ")
    .replace(/\[\[[a-z0-9_]+:\d+\]\]/g, "").replace(/📄[^\n]*?с\.\s*\d+/g, "")
    .replace(/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}\u{2B00}-\u{2BFF}\u{FE0F}]/gu, "")
    .replace(/\*\*|__|`|^#+\s*/gm, "")
    // диапазоны: «400–700», «0,25-0,30», «80…100» → «от … до …» (номера деталей вида 236-1003210 не трогаем)
    .replace(/(?<![\d-])(\d{1,4}(?:[.,]\d+)?)\s*(?:–|—|-|…|\.\.\.)\s*(\d{1,4}(?:[.,]\d+)?)(?![\d-])/g, "от $1 до $2")
    .replace(/кгс\s*\/\s*см\s*(?:2|²)/g, " килограмм-сил на квадратный сантиметр")
    .replace(/кгс\s*[·*.]?\s*м(?![мА-Яа-яЁё])/g, " килограмм-сила-метров")
    .replace(/(?<![А-Яа-яЁёA-Za-z])Н\s*[·*.]?\s*м(?![мА-Яа-яЁё])/g, " ньютон-метров")
    .replace(/об\s*\/\s*мин|мин\s*[-–⁻]\s*[1¹]/g, " оборотов в минуту")
    .replace(W("МПа"), " мегапаскалей").replace(W("кПа"), " килопаскалей").replace(W("мм"), " миллиметров")
    .replace(/[°º]\s*[CС]/g, " градусов").replace(/[°º]/g, " градусов")
    .replace(/±/g, " плюс-минус ").replace(/≥/g, " не менее ").replace(/≤/g, " не более ").replace(/≈|~/g, " около ")
    .replace(/×/g, " на ").replace(/№\s*/g, "номер ").replace(/Ø\s*/g, "диаметр ")
    .replace(/S\s*ВН\s*=\s*(\d+)/g, "шестигранник на $1").replace(/S\s*=\s*(\d+)/g, "ключ на $1")
    .replace(/(ключ[а-яё]*)\s*\(ключ на/g, "$1 (на")
    .replace(/(?<![А-Яа-яЁё])по\s+РЭ(?![А-Яа-яЁё])/g, "по руководству по эксплуатации")
    .replace(/(?<![А-Яа-яЁё])по\s+РК(?![А-Яа-яЁё])/g, "по руководству по ремонту")
    .replace(/(?<![А-Яа-яЁё])в\s+РЭ(?![А-Яа-яЁё])/g, "в руководстве по эксплуатации")
    .replace(/(?<![А-Яа-яЁё])в\s+РК(?![А-Яа-яЁё])/g, "в руководстве по ремонту")
    .replace(W("РЭ"), "руководство по эксплуатации").replace(W("РК"), "руководство по ремонту")
    .replace(W("ВМТ"), "верхняя мёртвая точка").replace(W("стр\\."), "страница")
    .replace(/»\s*\/\s*«/g, "» и «").replace(/\s*\/\s*/g, " или ")
    .replace(/\s+—\s+/g, ", ").replace(/·/g, " ").replace(/[ \t]{2,}/g, " ").replace(/\s+([.,;:!?)])/g, "$1").trim();
}
// Голос: лучший из доступных русских — естественные (Edge: Svetlana, Dmitry), затем Google; выбор механика важнее
let ttsVoice = null;
function ruVoices() {
  return ("speechSynthesis" in window ? speechSynthesis.getVoices() : []).filter((v) => /^ru/i.test(v.lang));
}
function pickVoice() {
  const saved = store.get("tts_voice", "");
  const score = (v) => (v.name === saved ? 100 : 0) + (/natural|neural/i.test(v.name) ? 8 : 0) + (/online/i.test(v.name) ? 4 : 0)
    + (/google/i.test(v.name) ? 3 : 0) + (/svetlana|dariya|dmitry|milena|yuri/i.test(v.name) ? 2 : 0) - (/irina|pavel/i.test(v.name) ? 2 : 0);
  ttsVoice = ruVoices().sort((a, b) => score(b) - score(a))[0] || null;
}
function utter(text) {
  const u = new SpeechSynthesisUtterance(text);
  u.lang = "ru-RU";
  u.rate = 0.95;  // чуть медленнее обычного: механик слушает за работой, а не за столом
  if (!ttsVoice) pickVoice();
  if (ttsVoice) u.voice = ttsVoice;
  return u;
}
// Речь по фразам с паузами: синтезатор читает длинный текст на одном дыхании, а механику нужны паузы между
// действиями. Каждая фраза — отдельно, после точки пауза ~0,4 с, после двоеточия короче. Новая речь или остановка
// прерывает старую: оставшиеся фразы не дочитываются.
let speechToken = 0;
let speechActive = false;  // идёт речь (между фразами — тоже): автопилот видео ждёт её окончания
let speechNow = "";  // фраза, которая звучит сейчас: автопилот дослушивает начало шага, прежде чем нажать «Готово»
function stopSpeech() {
  speechToken += 1;
  speechActive = false;
  speechNow = "";
  try { speechSynthesis.cancel(); } catch { /* нет синтеза */ }
}
function speakChunks(text, after) {
  stopSpeech();
  const token = speechToken;
  const parts = sayable(text).split(/(?<=[.!?;:])\s+/).map((s) => s.trim()).filter(Boolean);
  speechActive = parts.length > 0;
  const next = (i) => {
    if (token !== speechToken) return;
    if (i >= parts.length) { speechActive = false; speechNow = ""; if (after) after(); return; }
    speechNow = parts[i];
    const u = utter(parts[i]);
    u.onend = () => setTimeout(() => next(i + 1), /:$/.test(parts[i]) ? 220 : 420);
    u.onerror = (e) => { if (e.error !== "interrupted" && e.error !== "canceled") next(i + 1); };
    speechSynthesis.speak(u);
  };
  next(0);
}
function speakThen(text, after) {
  if (!("speechSynthesis" in window)) { after && after(); return; }
  stopListening();
  speakChunks(text, after);
}
// Шаг голосового ведения — действием, как говорит наставник: «Уровень масла по меткам…» → «Проверьте: уровень масла
// по меткам…». Глагол в начале («Проверьте», «Снять», «Убедиться») и условия («Если…», «После…») не трогаем.
function asAction(s) {
  const t = condIf(s.replace(/^\s*\*\*([^*]+)\*\*\s*[:—-]?\s*/, "$1: ").trim());
  const words = (t.match(/[А-Яа-яЁё-]+/g) || []).slice(0, 4);
  const first = words[0] || "";
  if (!first || words.some((w) => /(те|тесь|ть|ться|чь)$/i.test(w))
      || /^(если|при|после|перед|до|в|во|на|с|со|по|для|когда|затем|далее|не|нельзя)$/i.test(first)) return t;
  return "Проверьте: " + (/^[А-ЯЁ][а-яё]/.test(t) ? t.charAt(0).toLowerCase() + t.slice(1) : t);
}
// ---------------------------------------------------------------- разговор голосом и пошаговое ведение
// Сценарий моториста (руки в масле, в цеху шумно): одна кнопка «Голосом» → агент простыми словами рассказывает, что
// нашла диагностика и насколько это срочно, и спрашивает «Провести вас по шагам?» → «да» → шаги по одному. На шаге
// с замером спрашивает, сколько получилось, сравнивает с нормой из руководства и записывает; нашли отклонение —
// «Проверяем дальше или заканчиваем?»; в конце — итог и «Записать результаты в ТОиР заявкой на дефектовку?» (по ней
// машину ставят в ремонт и заказывают запчасти). Отправка в ТОиР — только кнопкой механика (требование заказчика).
// Автопилот видео (?demo=…) микрофон не включает: «ответы механика» подставляет demo.js через guideHeard().
const DEMO_MIC = new URLSearchParams(location.search).has("demo");
const YES = /^(да|ага|давай|веди|проведи|поехали|начина|конечно|хорошо|ок|окей|угу|можно)/i;
const NO = /^(нет|не надо|не нужно|потом|позже|отмена|не сейчас)/i;
const QUESTION = /^(как|какой|какая|какие|каким|где|что|чем|сколько|зачем|почему|можно ли|а\s)/i;
async function waitVerdict(ms = 25000) {
  const t0 = Date.now();
  while (Date.now() - t0 < ms) {
    const a = state.lastAssessment;
    if (a && a.session_id === state.sessionId && a.vehicle_id === state.vehicle?.vehicle_id) return a;
    await new Promise((r) => setTimeout(r, 300));
  }
  return null;
}
async function startTalk() {
  if (!state.vehicle) return;
  let a = state.lastAssessment;
  if (!a || a.session_id !== state.sessionId || a.vehicle_id !== state.vehicle.vehicle_id) {
    if (!state.busy) diagnose();
    a = await waitVerdict();
  }
  if (a) openTalk(a);
}
// рассказ о проблеме для слуха: что услышала диагностика, какой узел, насколько срочно, чем грозит — без цифр
// anomaly_score и значков
function talkIntro(a) {
  if (a.status !== "anomaly" || a.applicability?.status === "absent") return verdictSpeech(a, {});
  // коротко для слуха (28.11): марка двигателя и расшифровка узла — на экране; срочность и рост оценки — одной фразой
  const low = (s) => (s || "").charAt(0).toLowerCase() + (s || "").slice(1);
  const parts = [`Машина ${plateRu(a.vehicle_id)}.`];
  if (a.description) parts.push(`Диагностика услышала ${low(a.description).replace(/\.\s*$/, "")}.`);
  const sys = (a.system || "").split(":")[0].trim();
  parts.push(sys ? `Под подозрением ${low(sys)}.` : `Тип отклонения: ${low(a.title)}.`);
  const rising = a.trend?.direction === "rising";
  const urg = { high: `Это срочно: до выпуска в рейс нужна дефектовка${rising ? ", оценка растёт от проверки к проверке" : ""}.`,
    medium: "Дефектовку можно запланировать на ближайшее ТО, машина пока работает под наблюдением.",
    low: "Машина может работать, узел проверим на следующей проверке." }[a.urgency];
  if (urg) parts.push(urg);
  if (rising && a.urgency !== "high") parts.push("Оценка растёт от проверки к проверке.");
  if (a.needs_rerecord) parts.push("Уверенность диагностики низкая: лучше повторить запись. Если перезаписать нельзя, проверим узел на машине.");
  else if (a.needs_inspection) parts.push("Уверенность диагностики снижена, поэтому сначала проверим узел на машине, а вы скажете, подтвердилось ли.");
  return parts.join(" ");
}
// чем грозит — на экране под рассказом (вслух хватает срочности: рассказ и так длинный для слуха)
const talkRisk = (a) => (a.risk ? `Чем грозит (оценка системы): ${a.risk.replace(/\.\s*$/, "")}.` : "");
function openTalk(a) {
  stopSpeech();
  stopListening();
  Object.assign(guide, { active: true, phase: "intro", steps: [], i: 0, results: [], waitingAnswer: false, expectValue: false, ranges: [], pending: null, decide: false });
  $("#g-decide").hidden = true;
  const canGuide = a.status === "anomaly" && a.applicability?.status !== "absent";
  const ask = canGuide ? " Провести вас по шагам проверки?" : "";
  const intro = talkIntro(a);
  $("#guide").hidden = false;
  $("#g-count").textContent = "🎧 Голосом";
  $("#g-progress").innerHTML = "";
  $("#g-text").textContent = intro + (canGuide && talkRisk(a) ? " " + talkRisk(a) : "") + ask;
  $("#g-heard").textContent = "";
  $("#g-answer").hidden = true;
  $("#g-measure").hidden = true;
  $("#g-steps").hidden = true;
  $("#g-ask").hidden = !canGuide;
  $("#g-final").hidden = canGuide;
  $("#g-ticket").hidden = true;
  $("#g-hint").textContent = canGuide ? "Скажите «да» — начнём, «нет» — закрою. Можно сразу задать вопрос." : "";
  speakThen(intro + ask, canGuide ? listen : null);
}
// шаги проверки узла — из разбора этой проверки (или ответа на «Как проверить узел по шагам?»), а не из последнего
// ответа: после вопроса о порядке затяжки «Голосом» всё равно ведёт по проверке узла
function checkGuideBtn() {
  return [...$$("#feed .guide-btn")].filter((b) => b._steps && b.dataset.check === state.sessionId).pop() || null;
}
async function beginSteps() {
  stopListening();
  $("#g-ask").hidden = true;
  const ready = () => { const b = checkGuideBtn(); return b && b._steps; };
  if (!ready()) {
    $("#g-text").textContent = "Секунду, готовлю шаги проверки по руководству…";
    speakThen("Секунду, готовлю шаги проверки.", null);
    let asked = false;  // в ответе агента нет шагов — один раз просим их
    for (let i = 0; i < 180 && !ready() && guide.active; i++) {
      if (!state.busy && i > 4 && !asked) { asked = true; send("Как проверить узел по шагам?"); }
      await new Promise((r) => setTimeout(r, 500));
    }
  }
  if (!guide.active) return;
  const steps = ready();
  if (!steps) { speakThen("Не получилось собрать шаги. Задайте вопрос — отвечу по руководству.", closeGuide); return; }
  startGuide(steps);
}
function startGuide(steps) {
  steps = steps.map(asAction);
  Object.assign(guide, { active: true, phase: "steps", steps, i: 0, results: steps.map(() => ({ status: "", note: "" })),
    waitingAnswer: false, expectValue: false, ranges: [], pending: null, decide: false });
  $("#guide").hidden = false;
  $("#g-ask").hidden = true;
  $("#g-decide").hidden = true;
  $("#g-final").hidden = true;
  $("#g-steps").hidden = false;
  $("#g-ticket").hidden = false;
  $("#g-heard").textContent = "";
  // вступление один раз: сколько шагов и как отвечать — механик слышит правила, прежде чем взяться за ключ
  const n = steps.length;
  const word = n % 10 === 1 && n % 100 !== 11 ? "шаг" : n % 10 >= 2 && n % 10 <= 4 && (n % 100 < 12 || n % 100 > 14) ? "шага" : "шагов";
  // правила — одной фразой: про замер агент спросит сам на том шаге, остальные команды — подсказкой на экране
  showStep(`Всего ${n} ${word}. После каждого скажите «готово» или «проблема».`);
}
// шаг для слуха — короче, чем на экране: без того же значения в других единицах («(12–15 кгс·м)») и без цитат
// противоречия — их механик посмотрит на экране
function stepSpeech(step) {
  return step.replace(/\s*\(\s*\d[^()]*?(кгс|Н\s*·?\s*м|МПа|кПа|бар|атм)[^()]*\)/g, "")
    .replace(/[\s;,—-]*⚠[^.!?]*[.!?]?/g, ". Руководства здесь расходятся, подробности на экране.")
    .replace(/[.\s]*\.\s*\./g, ".").trim();
}
const ORD = ["первый", "второй", "третий", "четвёртый", "пятый", "шестой", "седьмой", "восьмой", "девятый", "десятый"];
// Замер на шаге: в тексте шага норма с единицей (мм, кПа, °С, об/мин) и слово про измерение — спрашиваем число и
// сравниваем с нормой. Моменты затяжки (Н·м) — не замер: затянули — «готово».
const MEAS_UNIT = "(мм|кПа|МПа|кгс\\s*\\/\\s*см\\s*(?:2|²)|°\\s*С|°C|об\\s*\\/\\s*мин|мин-1|%)";
const MEAS_WORD = /(замер|измер|щуп|манометр|зазор|давлен|прогиб|люфт|биени|компресс|температур|частот|диаметр|износ|оборот)/i;
const num = (x) => parseFloat(String(x).replace(",", "."));
function stepRanges(step) {
  const t = (step || "").replace(/\[\[[^\]]*\]\]/g, "").replace(/📄[^.;]*?с\.\s*\d+/g, "");
  const out = [];
  for (const m of t.matchAll(new RegExp(`(?:от\\s+)?(\\d+(?:[.,]\\d+)?)\\s*(?:–|—|-|…|\\.\\.\\.|до)\\s*(\\d+(?:[.,]\\d+)?)\\s*${MEAS_UNIT}`, "g"))) {
    out.push({ lo: num(m[1]), hi: num(m[2]), loS: m[1], hiS: m[2], unit: m[3].replace(/\s+/g, "") });
  }
  for (const m of t.matchAll(new RegExp(`не\\s+(менее|более|ниже|выше)\\s+(\\d+(?:[.,]\\d+)?)\\s*${MEAS_UNIT}`, "g"))) {
    const v = num(m[2]), atLeast = /менее|ниже/.test(m[1]);
    out.push({ lo: atLeast ? v : -Infinity, hi: atLeast ? Infinity : v, loS: m[2], hiS: m[2], unit: m[3].replace(/\s+/g, "") });
  }
  if (!out.length) {  // «щуп 0,25 мм входит… 0,30 мм — с усилием»: два значения одной единицы — границы нормы
    const vals = [...t.matchAll(new RegExp(`(\\d+(?:[.,]\\d+)?)\\s*${MEAS_UNIT}`, "g"))].map((m) => ({ v: num(m[1]), s: m[1], u: m[2].replace(/\s+/g, "") }));
    if (vals.length >= 2 && vals[0].u === vals[1].u && vals[0].v !== vals[1].v) {
      const [a, b] = vals[0].v < vals[1].v ? [vals[0], vals[1]] : [vals[1], vals[0]];
      out.push({ lo: a.v, hi: b.v, loS: a.s, hiS: b.s, unit: a.u });
    }
  }
  return out;
}
function measureOf(step) {
  const r = stepRanges(step);
  return r.length && MEAS_WORD.test(step) ? r : null;
}
function pickRange(v, ranges) {
  return ranges.find((r) => v >= (isFinite(r.lo) ? r.lo / 5 : -Infinity) && v <= (isFinite(r.hi) ? r.hi * 5 : Infinity)) || ranges[0];
}
// число из речи или с клавиатуры: «0,35», «ноль тридцать пять» («0 35»), «35 сотых»; «тридцать пять» при норме
// 0,25–0,30 мм — это 0,35 (механики называют зазор в сотых)
// распознавание речи может вернуть число словами: «ноль тридцать пять», «четыреста пятьдесят» → цифры
const RU_NUM = { ноль: 0, нуль: 0, один: 1, одна: 1, одну: 1, два: 2, две: 2, три: 3, четыре: 4, пять: 5, шесть: 6, семь: 7,
  восемь: 8, девять: 9, десять: 10, одиннадцать: 11, двенадцать: 12, тринадцать: 13, четырнадцать: 14, пятнадцать: 15,
  шестнадцать: 16, семнадцать: 17, восемнадцать: 18, девятнадцать: 19, двадцать: 20, тридцать: 30, сорок: 40, пятьдесят: 50,
  шестьдесят: 60, семьдесят: 70, восемьдесят: 80, девяносто: 90, сто: 100, двести: 200, триста: 300, четыреста: 400,
  пятьсот: 500, шестьсот: 600, семьсот: 700, восемьсот: 800, девятьсот: 900 };
function ruNum(s) {
  const out = [];
  let acc = null, last = 0;
  const flush = () => { if (acc != null) out.push(String(acc)); acc = null; last = 0; };
  for (const w of s.split(/\s+/)) {
    const k = w.replace(/[.,!?;:]/g, "");
    if (!(k in RU_NUM)) { flush(); out.push(w); continue; }
    const v = RU_NUM[k];
    if (v === 0) { flush(); out.push("0"); continue; }
    // сотни > десятки > единицы: «тридцать пять» = 35; после единиц или «-надцати» начинается новое число
    if (acc != null && v < last && last >= 20) { acc += v; last = v; } else { flush(); acc = v; last = v; }
  }
  flush();
  return out.join(" ");
}
function readMeasure(text, ranges) {
  const s = ruNum((text || "").toLowerCase().replace(/\s+и\s+/g, " "));
  let v = null, m;
  if ((m = s.match(/(\d+)\s*цел\S*\s*(\d+)\s*(десят|сот|тысяч)/))) v = num(m[1]) + num(m[2]) / { десят: 10, сот: 100, тысяч: 1000 }[m[3]];
  else if ((m = s.match(/(\d+)\s*[,.]\s*(\d+)/))) v = num(`${m[1]}.${m[2]}`);
  else if ((m = s.match(/(?:^|\D)0\s+(\d{1,3})(?!\d)/))) v = num(`0.${m[1]}`);
  else if ((m = s.match(/\d+/))) {
    v = num(m[0]);
    if (/сот/.test(s)) v /= 100; else if (/десят/.test(s)) v /= 10; else if (/тысяч/.test(s)) v /= 1000;
    if (/с\s+половин/.test(s)) v += 0.5;
  }
  if (v == null || isNaN(v) || !ranges.length) return null;
  let r = pickRange(v, ranges);
  if (r && isFinite(r.hi) && r.hi < 1 && v >= 1 && v < 100) { v /= 100; r = pickRange(v, ranges); }
  return r ? { v, r } : null;
}
const f3 = (x) => String(+x.toFixed(3)).replace(".", ",");
function recordMeasure({ v, r }) {
  const u = r.unit;
  const lo = r.loS || f3(r.lo), hi = r.hiS || f3(r.hi);  // норма — как записана в руководстве (0,30, а не 0,3)
  const norm = isFinite(r.lo) && isFinite(r.hi) ? `${lo}–${hi} ${u}` : isFinite(r.lo) ? `не менее ${lo} ${u}` : `не более ${hi} ${u}`;
  // вслух — без нормы (её только что прочитали в шаге), на экране — с нормой
  let status = "done", say, screen;
  if (v > r.hi || v < r.lo) {
    status = "issue";
    say = `${f3(v)} ${u} — ${v > r.hi ? `больше нормы на ${f3(v - r.hi)}` : `меньше нормы на ${f3(r.lo - v)}`}. Записал как отклонение.`;
    screen = say.replace(". Записал", ` (норма ${norm}). Записал`);
  } else say = screen = `${f3(v)} ${u} — в норме (${norm}). Записал.`;
  mark(status, `намерено ${f3(v)} ${u} при норме ${norm}`, say, screen);
}
function showStep(intro = "") {
  const n = guide.steps.length, i = guide.i, step = guide.steps[i];
  const meas = measureOf(step);
  guide.expectValue = !!meas;
  guide.ranges = meas || [];
  $("#g-count").textContent = `Шаг ${i + 1} из ${n}`;
  $("#g-heard").textContent = "";
  $("#g-text").innerHTML = inline(esc(step));
  bindRefs($("#g-text"));
  $("#g-answer").hidden = true;
  $("#g-measure").hidden = !meas;
  $("#g-value").value = "";
  $("#g-hint").textContent = meas
    ? "Скажите, сколько намерили, — например «ноль тридцать пять», — или впишите число. Не так — «проблема: …»."
    : "Скажите «готово», когда сделаете. Не так — «проблема: …». Можно спросить: «какой ключ нужен?»";
  $("#g-progress").innerHTML = guide.results.map((r, k) => `<span class="${k === i ? "cur" : ""} ${r.status}"></span>`).join("");
  speakThen(`${intro ? intro + " " : ""}Шаг ${ORD[i] || i + 1}. ${stepSpeech(step)}${meas ? " Сколько получилось?" : ""}`, listen);
}
function mark(status, note = "", say = "", screen = "") {
  // результат шага ещё озвучивается, а механик уже жмёт «Готово» — шаг записан, просто идём дальше (без перезаписи)
  if (guide.pending) { const go = guide.pending; guide.pending = null; stopSpeech(); go(); return; }
  guide.results[guide.i] = { status, note };
  guide.expectValue = false;
  $("#g-measure").hidden = true;
  const last = guide.i >= guide.steps.length - 1;
  const go = () => { guide.pending = null; if (!last) { guide.i += 1; showStep(); } else finishGuide(); };
  // нашли отклонение — как живой наставник, спрашиваем, проверять ли дальше: причина может быть уже найдена
  if (status === "issue" && !last) { askDecide(say, screen); return; }
  if (say) {
    guide.pending = go;
    stopListening();
    $("#g-heard").textContent = "📝 " + (screen || say);
    speakThen(say, () => { if (guide.pending === go) go(); });
  } else go();
}
function askDecide(say, screen = "") {
  stopListening();
  guide.decide = true;
  $("#g-steps").hidden = true;
  $("#g-decide").hidden = false;
  $("#g-progress").innerHTML = guide.results.map((r) => `<span class="${r.status}"></span>`).join("");  // отклонение — красным
  if (say) $("#g-heard").textContent = "📝 " + (screen || say);
  $("#g-hint").textContent = "Скажите «дальше» — продолжим проверку, «заканчиваем» — подведу итог для заявки.";
  speakThen(`${say || "Записал как отклонение."} Проверяем дальше или заканчиваем?`, listen);
}
function decide(goOn) {
  guide.decide = false;
  $("#g-decide").hidden = true;
  $("#g-steps").hidden = false;
  if (goOn) { guide.i += 1; showStep(); } else finishGuide();
}
function finishGuide() {
  stopListening();
  guide.phase = "final";
  guide.decide = false;
  $("#g-decide").hidden = true;
  const issues = guide.results.map((r, k) => ({ ...r, k })).filter((r) => r.status === "issue");
  const done = guide.results.filter((r) => r.status === "done" || r.status === "issue").length;  // проверен, даже если нашлось отклонение
  const summary = `Проверено шагов: ${done} из ${guide.steps.length}.` + (issues.length
    ? " Найдено: " + issues.map((r) => `шаг ${r.k + 1} — ${r.note || "отклонение"}`).join("; ") + "." : " Отклонений по шагам не найдено.");
  $("#g-count").textContent = "Осмотр закончен";
  $("#g-text").textContent = summary;
  $("#g-progress").innerHTML = guide.results.map((r) => `<span class="${r.status}"></span>`).join("");
  $("#g-answer").hidden = true;
  $("#g-measure").hidden = true;
  $("#g-final").hidden = false;
  $("#g-steps").hidden = true;
  guide.summary = summary;
  guide.issues = issues;
  // низкая уверенность ML и осмотр ничего не нашёл — предлагаем «не подтвердилось», а не заявку
  const a = currentAssessmentHint();
  const noFault = !issues.length && a && a.needs_inspection;
  $("#g-ticket").hidden = false;
  $("#g-ticket").textContent = noFault ? "↩ Не подтвердилось — машина в рейс" : "📝 Заявка в ТОиР с результатами";
  guide.noFault = noFault;
  // зачем заявка — словами механика: это запись в ТОиР, по ней ставят в ремонт и заказывают запчасти (встреча 27.11:
  // «заявка формируется на ремонт»), а результаты остаются в истории машины
  const ask = noFault ? " Неисправность не подтвердилась. Отметить, что машина возвращается в рейс?"
    : (issues.length ? " Записать результаты в ТОиР заявкой на дефектовку?" : " Записать результат диагностики в ТОиР заявкой на дефектовку?")
      + " По ней машину поставят в ремонт и закажут запчасти.";
  $("#g-hint").textContent = noFault ? "Скажите «да» — отмечу, «нет» — закрою."
    : "Заявка — запись в ТОиР: по ней машину ставят в ремонт и заказывают запчасти, результаты остаются в истории машины. "
      + "«Да» — соберу её, отправите кнопкой на экране; «нет» — закрою.";
  // вслух — коротко: отклонение механик только что слышал, полный итог — на экране и в заявке
  const nIss = issues.length;
  const heardSum = `Проверено ${done} из ${guide.steps.length}, `
    + (nIss ? (nIss === 1 ? "одно отклонение." : `отклонений ${nIss}.`) : "отклонений нет.");
  speakThen(heardSum + ask, listen);
}
function closeGuide() {
  stopListening();
  stopSpeech();
  guide.active = false;
  guide.phase = "";
  guide.pending = null;
  guide.decide = false;
  $("#guide").hidden = true;
  $("#g-final").hidden = true;
  $("#g-ask").hidden = true;
  $("#g-decide").hidden = true;
  $("#g-measure").hidden = true;
  $("#g-steps").hidden = false;
}
async function guideTicket() {
  const note = "Результаты осмотра механика (пошагово): " + guide.summary;
  const a = currentAssessmentHint();
  if (guide.noFault) {
    try {
      await api("/api/inspection", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ chat_id: state.chatId, vehicle_id: a.vehicle_id, session_id: a.session_id, result: "not_confirmed", note }) });
      onInspection("not_confirmed", null, null);
    } catch { /* не сохранилось — механик отметит кнопкой в карточке */ }
    closeGuide();
    speak("Отметил: не подтвердилось. Машина возвращается в рейс.");
    return;
  }
  if (a && a.needs_inspection && guide.issues.length) {
    try {
      await api("/api/inspection", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ chat_id: state.chatId, vehicle_id: a.vehicle_id, session_id: a.session_id, result: "confirmed", note }) });
      onInspection("confirmed", null, null);
    } catch { /* отметка не прошла — заявку проверит агент */ }
  }
  closeGuide();
  // агент ещё дописывает ответ — заявку соберём, как только освободится (иначе кнопка молча не сработает)
  for (let i = 0; i < 120 && state.busy; i++) await new Promise((r) => setTimeout(r, 500));
  requestTicket(note);
  speak("Заявка с результатами — на экране. Проверьте и нажмите «Отправить в ТОиР».");
}
function currentAssessmentHint() { return state.lastAssessment || null; }
function guideHearAnswer(text) {
  if (!guide.waitingAnswer) return;
  guide.waitingAnswer = false;
  $("#g-answer").hidden = false;
  $("#g-answer").innerHTML = md(text);
  bindRefs($("#g-answer"));
  // ответ на вопрос, а потом — туда, где остановились: на вступлении снова спрашиваем, вести ли по шагам
  const back = guide.phase === "intro" ? " Провести вас по шагам проверки?" : guide.expectValue ? " Сколько получилось на этом шаге?" : "";
  speakThen(text.split("\n").slice(0, 6).join(". ") + back, listen);
}
function askAgent(t) {
  guide.waitingAnswer = true;
  $("#g-answer").hidden = false;
  $("#g-answer").innerHTML = `<span class="spinner"></span> ${esc(t)}`;
  const ctx = guide.phase === "steps" ? ` (шаг: ${guide.steps[guide.i].replace(/\[\[[^\]]+\]\]/g, "")})` : "";
  send(t + ctx);
}
function handleGuideSpeech(t) {
  const s = t.toLowerCase().trim();
  if (!s) return listen();
  if (/^(стоп|выход|выйти)/.test(s)) return closeGuide();
  if (guide.phase === "intro") {
    if (YES.test(s)) return beginSteps();
    if (NO.test(s)) { stopListening(); return speakThen("Хорошо. Если понадоблюсь — нажмите «Голосом» или задайте вопрос.", closeGuide); }
    if (s.length < 6 || state.busy) return listen();
    return askAgent(t);
  }
  if (guide.phase === "final") {
    if (/заявк|запиш|записыва/.test(s) || YES.test(s)) return guideTicket();
    if (NO.test(s)) return closeGuide();
    return listen();
  }
  // после отклонения: «дальше» — следующий шаг, «заканчиваем» — итог (остальные шаги в заявке — не проверялись)
  if (guide.decide) {
    if (/(заканч|закончи|заверш|итог|хватит|достаточно|^нет)/.test(s)) return decide(false);
    if (/^(дальше|продолж|давай|да(?![а-яё])|готово|следующ|провер|ок)/.test(s)) return decide(true);
    return listen();
  }
  if (/^(хватит|закончи|заканчива|заверш|итог|подведи|достаточно)/.test(s)) return finishGuide();
  if (guide.expectValue) {
    const m = readMeasure(t, guide.ranges);
    if (m) return recordMeasure(m);
  }
  if (/^(дальше|готово|сделано|следующ|норма|в норме|да\b|ок|окей)/.test(s)) return mark("done", guide.expectValue ? "в норме (со слов механика)" : "");
  if (/^(назад|предыдущ)/.test(s)) { guide.i = Math.max(0, guide.i - 1); return showStep(); }
  if (/^(повтор|ещё раз|еще раз|не понял)/.test(s)) return showStep();
  if (/^(пропусти|пропуст)/.test(s)) return mark("skip");
  if (/(проблем|не в норме|отклонени|плохо|неисправ|износ|течь|больше нормы|меньше нормы)/.test(s)) return mark("issue", t.trim());
  // механик назвал число на шаге без нормы в тексте — записываем как есть и идём дальше (это не вопрос агенту)
  const bare = ruNum(s).replace(/(миллиметр\S*|мм|кпа|килопаскал\S*|бар|атмосфер\S*|градус\S*|сотых|десятых|целых|и)(?![а-яё])/g, " ")
    .replace(/\s+/g, " ").trim();
  if (!guide.expectValue && /^\d+(?:\s*[.,]\s*\d+|\s\d{1,3})?$/.test(bare)) {
    const v = bare.replace(/\s*[.,]\s*|\s/, ",");
    return mark("done", `намерено ${v}`, `Записал: ${v}.`);
  }
  if (guide.expectValue && !QUESTION.test(s) && s.length < 30) {
    stopListening();
    return speakThen("Не разобрал число. Скажите, например: ноль тридцать пять. Или впишите его на экране.", listen);
  }
  if (s.length < 6 || state.busy) return listen();  // обрывок фразы или агент ещё отвечает
  return askAgent(t);  // вопрос агенту по этому шагу («какой ключ нужен?»)
}
// услышали механика (распознавание речи или автопилот видео)
function guideHeard(t) {
  $("#g-heard").textContent = `🎤 «${t}»`;
  guide.listening = false;
  guide.retries = 0;
  $("#g-mic").classList.remove("rec");
  handleGuideSpeech(t);
}
function listen() {
  if (!guide.active || guide.listening) return;
  if (DEMO_MIC) { guide.listening = true; $("#g-mic").classList.add("rec"); return; }  // ответ подставит demo.js
  if (!SR) return;
  const rec = new SR();
  rec.lang = SR_LANG[state.style.lang] || "ru-RU";
  rec.interimResults = false;
  rec.maxAlternatives = 1;
  let heard = false;
  rec.onresult = (e) => {
    heard = true;
    guideHeard(e.results[0][0].transcript);
  };
  rec.onend = () => {
    if (!guide.listening) return;
    guide.listening = false;
    $("#g-mic").classList.remove("rec");
    // тишина — слушаем снова (механик может быть занят), но не бесконечно
    if (!heard && guide.active && (guide.retries = (guide.retries || 0) + 1) <= 15) setTimeout(listen, 300);
  };
  rec.onerror = () => { guide.listening = false; $("#g-mic").classList.remove("rec"); };
  guide.rec = rec;
  guide.listening = true;
  $("#g-mic").classList.add("rec");
  try { rec.start(); } catch { guide.listening = false; }
}
function stopListening() {
  if (guide.rec) { try { guide.rec.abort(); } catch { /* уже остановлен */ } }
  guide.listening = false;
  const mic = $("#g-mic");
  if (mic) mic.classList.remove("rec");
}
$("#btn-talk").addEventListener("click", startTalk);
$("#g-yes").addEventListener("click", beginSteps);
$("#g-no").addEventListener("click", closeGuide);
$("#g-cont").addEventListener("click", () => decide(true));
$("#g-stop").addEventListener("click", () => decide(false));
$("#g-save").addEventListener("click", () => {  // замер с клавиатуры — когда в цеху шумно
  const m = readMeasure($("#g-value").value, guide.ranges);
  if (m) recordMeasure(m); else { $("#g-heard").textContent = "Впишите число, например 0,35"; $("#g-value").focus(); }
});
$("#g-value").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); $("#g-save").click(); } });
$("#g-next").addEventListener("click", () => mark("done", guide.expectValue ? "в норме (со слов механика)" : ""));
$("#g-issue").addEventListener("click", () => { const note = prompt("Что нашли? (например: зазор 0,5 мм на 3-м цилиндре)") || ""; mark("issue", note); });
$("#g-back").addEventListener("click", () => { guide.i = Math.max(0, guide.i - 1); showStep(); });
$("#g-repeat").addEventListener("click", showStep);
$("#g-mic").addEventListener("click", () => { if (guide.listening) stopListening(); else listen(); });
$("#g-close").addEventListener("click", closeGuide);
$("#g-ticket").addEventListener("click", guideTicket);
$("#g-done").addEventListener("click", closeGuide);

// ---------------------------------------------------------------- аудит документации заказчика
const COV = { covered: ["✅", "есть процедуры"], general: ["🟡", "только общие сведения"], absent: ["⛔", "узла нет у двигателя"], unknown: ["·", "не определено"] };
$("#btn-docaudit").addEventListener("click", loadDocAudit);
async function loadDocAudit() {
  openSheet("#docaudit-sheet");
  const box = $("#docaudit");
  box.innerHTML = `<p class="muted" style="padding:12px">Загрузка…</p>`;
  let a;
  try { a = await api("/api/kb_audit"); } catch (e) { box.innerHTML = `⚠️ ${esc(e.message)}`; return; }
  state.allManuals = Object.fromEntries(a.docs.map((d) => [d.id, { id: d.id, code: d.code, short: d.short }]));
  const c = a.counts;
  const tiles = [[c.conflicts, "противоречий между руководствами"], [c.mismatches, "проверок: тип от ML не подходит к двигателю"],
    [c.absent, "сочетаний «двигатель × неисправность» без такого узла"], [c.ocr_pages, "страниц распознано со сканов"],
    [c.figures, "схем затяжки переписано с рисунков"], [c.pages, "страниц в 6 руководствах"]];
  const matrix = `<div class="cov-wrap"><table class="cov"><thead><tr><th></th>${a.codes.map((x) => `<th title="${esc(x.title)}">${x.code}</th>`).join("")}</tr></thead><tbody>${
    a.matrix.map((r) => `<tr><th>${esc(r.engine.replace(/\/ЗМЗ-/g, "/"))}</th>${r.cells.map((x, i) => `<td class="cov-${x.status}" data-why="${esc(`${r.engine} · ${x.code} ${a.codes[i].title}: ${(COV[x.status] || COV.unknown)[1]}. ${x.why}`)}">${(COV[x.status] || COV.unknown)[0]}</td>`).join("")}</tr>`).join("")
  }</tbody></table></div><div class="cov-why muted">Нажмите на клетку — почему так. ✅ есть процедуры · 🟡 только общие сведения · ⛔ узла нет у двигателя</div>`;
  const conflicts = a.conflicts.map((k) => `<details class="conflict"><summary>${k.status === "confirmed" ? "✔ " : ""}${esc(k.id)} · ${esc(k.topic)}</summary>
    <p>${esc(k.summary)}</p><ul>${k.statements.map((s) => `<li>${refChip(s.doc, s.page, s.hl, s.short)} «${esc(s.quote)}»</li>`).join("")}</ul>
    ${k.safe_rule ? `<div class="safe">✅ До уточнения: <b>${esc(k.safe_rule)}</b>${k.status === "confirmed" ? " — согласовано заказчиком" : ""}.</div>` : ""}</details>`).join("");
  const mism = a.mismatches.map((m) => `<li><button class="link" data-v="${esc(m.vehicle_id)}" data-s="${esc(m.session_id)}">${esc(m.vehicle_id)} · ${esc(m.session_id)}</button>
    — ${esc(m.engine)}: ${esc(m.code)} «${esc(m.title)}». <span class="muted">${esc(m.why.replace(/\b[a-z0-9]+_[a-z]+:\d{1,4}\b/g, "").slice(0, 200))}</span></li>`).join("");
  box.innerHTML = `<div class="audit-sum">${tiles.map(([b, t]) => `<div><b>${b}</b><span>${esc(t)}</span></div>`).join("")}</div>
    <h4>Противоречия в руководствах</h4><p class="muted">Найдены кодом и проверены человеком; цитаты сверены со страницами PDF. Агент показывает обе формулировки.</p>${conflicts}
    <h4>Покрытие типов неисправностей руководствами</h4>${matrix}
    <h4>Данные ML, противоречащие конструкции двигателя</h4><p class="muted">Заявка по ним не отправляется — механик получает текст рекомендации на дефектовку.</p><ul class="mism">${mism}</ul>`;
  bindRefs(box);
  $$(".cov td", box).forEach((td) => td.addEventListener("click", () => { $(".cov-why", box).textContent = td.dataset.why; }));
  $$(".mism .link", box).forEach((b) => b.addEventListener("click", async () => {
    closeSheet("#docaudit-sheet"); showView("mech"); await selectVehicle(b.dataset.v, b.dataset.s);
  }));
}

// ---------------------------------------------------------------- журнал (аудит)
const KIND_RU = { diagnose: "🔧 Диагностика", question: "💬 Вопрос", ticket_sent: "📝 Заявка отправлена", inspection: "🔍 Осмотр", plate: "📷 Госномер", consent: "✅ Согласие 152-ФЗ", feedback: "👍👎 Оценка ответа", photo: "📸 Фото дефекта", escalation: "📨 Передано администратору" };
async function loadAudit() {
  let j;
  try { j = await api("/api/audit?limit=150"); } catch (e) { $("#audit-list").innerHTML = `⚠️ ${esc(e.message)}`; return; }
  const s = j.summary;
  const usd = (x) => "$" + (x || 0).toFixed(4);
  $("#audit-sum").innerHTML = [
    [s.turns, "ходов диалога"], [s.avg_latency_s + " с", "среднее время ответа"],
    [Math.round((s.avg_prompt_tokens || 0) + (s.avg_completion_tokens || 0)), "токенов на ответ"],
    [usd(s.avg_cost_usd), "стоимость ответа"], [usd(s.avg_cycle_cost_usd), "цикл: проверка + вопросы + заявка"],
    [`👍 ${s.feedback_up || 0} · 👎 ${s.feedback_down || 0}`, "оценки механиков"],
  ].map(([b, t]) => `<div><b>${esc(b)}</b><span>${esc(t)}</span></div>`).join("");
  // очередь администратора (встреча с заказчиком 27.11): вопросы без ответа в руководствах и ответы с 👎 —
  // администратор уточняет у производителя или авторов руководства и дополняет базу знаний
  const adm = j.rows.filter((r) => r.kind === "escalation" || (r.kind === "feedback" && r.detail?.rating === "down"));
  $("#audit-admin").hidden = !adm.length;
  $("#audit-admin").innerHTML = `<h4>📨 Для администратора — ${adm.length}</h4>
    <p class="muted">Вопросы без ответа в руководствах и ответы, отмеченные механиком 👎. Сигнал уходит автоматически
    (журнал; вебхук или Telegram, если настроены) — механик не остаётся с зависшим вопросом.</p>
    <ul>${adm.slice(0, 12).map((r) => `<li><span class="muted">${esc(new Date(r.ts).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }))} · ${esc(r.vehicle_id || "")}${r.detail?.engine ? " · " + esc(r.detail.engine) : ""}</span> ${r.kind === "escalation" ? "нет в руководствах" : "👎"}: «${esc((r.detail?.question || r.detail?.comment || r.detail?.answer || "").slice(0, 160))}»</li>`).join("")}</ul>`;
  $("#audit-list").innerHTML = j.rows.map((r) => {
    const t = new Date(r.ts).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
    const v = r.verification;
    const ver = v && v.refs_total != null ? ` · 🛡 ссылки ${v.refs_ok}/${v.refs_total}, числа ${(v.numbers_checked || 0) - (v.numbers_unverified || []).length}/${v.numbers_checked || 0}` : "";
    const tok = r.llm_calls ? ` · ${r.prompt_tokens + r.completion_tokens} ток. · $${r.cost_usd.toFixed(4)}` : "";
    const q = r.question || (r.detail ? (r.detail.summary || r.detail.question || JSON.stringify(r.detail.ticket_id || r.detail.result || r.detail.plate || r.detail.draft_id || "")) : "");
    const shot = r.kind === "photo" && r.detail && r.detail.url ? `<img class="a-shot" src="${esc(r.detail.url)}" alt="Фото дефекта" loading="lazy">` : "";
    const tools = (r.tools || []).map((x) => `${x.label}${x.pages && x.pages.length ? " [" + x.pages.slice(0, 4).join(", ") + "]" : ""}`).join(" → ");
    const conf = r.conflicts && r.conflicts.length ? ` · ⚠ противоречие ${r.conflicts.join(", ")}` : "";
    return `<details class="a-row ${r.status !== "ok" ? "err" : ""}"><summary>
        <span class="a-meta">${esc(t)} · ${esc(KIND_RU[r.kind] || r.kind)} · ${esc(r.vehicle_id || "")} ${esc(r.session_id || "")}${r.latency ? " · " + r.latency.toFixed(1) + " с" : ""}${esc(tok)}${esc(ver)}${esc(conf)}${r.status !== "ok" ? " · " + esc(r.status) : ""}</span>
        <span class="a-q">${esc(q)}</span></summary>
      <div class="a-body">${shot}${tools ? `<div class="a-tools">🔧 ${esc(tools)}</div>` : ""}${r.answer ? md(r.answer) : `<pre style="white-space:pre-wrap;font-size:.8rem">${esc(JSON.stringify(r.detail, null, 2))}</pre>`}</div></details>`;
  }).join("") || `<p class="muted">Журнал пуст — задайте вопрос агенту.</p>`;
  $$("#audit-list .a-row").forEach((d) => bindRefs(d));
}
$("#audit-refresh").addEventListener("click", loadAudit);

// ---------------------------------------------------------------- как отвечать (подробность и язык)
function renderStyle() {
  $$("#style-sheet .seg").forEach((seg) => {
    $$("button", seg).forEach((b) => b.classList.toggle("on", state.style[seg.dataset.key] === b.dataset.v));
  });
  const custom = state.style.detail !== "normal" || state.style.lang !== "ru";
  $("#btn-style").classList.toggle("custom", custom);
  $("#btn-style").textContent = state.style.lang !== "ru" ? "⚙️ " + state.style.lang.toUpperCase() : "⚙️";
}
$("#btn-style").addEventListener("click", () => { renderStyle(); renderVoices(); openSheet("#style-sheet"); });
// выбор голоса озвучки: список русских голосов браузера, лучший выбран сам; выбор механика запоминается
function renderVoices() {
  const vs = ruVoices();
  $("#voice-group").hidden = !vs.length;
  if (!ttsVoice) pickVoice();
  $("#tts-voice").innerHTML = vs.map((v) => `<option value="${esc(v.name)}"${ttsVoice && v.name === ttsVoice.name ? " selected" : ""}>`
    + `${esc(v.name.replace(/^Microsoft\s+|\s*-\s*Russian.*$|\s*\(Russia\)/g, ""))}</option>`).join("");
}
if ("speechSynthesis" in window) {
  pickVoice();
  speechSynthesis.addEventListener("voiceschanged", () => { pickVoice(); if (!$("#style-sheet").hidden) renderVoices(); });
}
$("#tts-voice").addEventListener("change", (e) => {
  store.set("tts_voice", e.target.value);
  pickVoice();
  speak("Голос выбран.");
});
$("#tts-test").addEventListener("click", () => speak("Шаг один. Проверьте уровень масла по меткам «В»/«Н», не раньше чем через 5 минут после остановки. Давление масла 400–700 кПа (4–7 кгс/см²)."));
$$("#style-sheet .seg").forEach((seg) => seg.addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  state.style = { ...state.style, [seg.dataset.key]: b.dataset.v };
  store.set("style", state.style);
  renderStyle();
}));
renderStyle();

// ---------------------------------------------------------------- согласие 152-ФЗ
function askConsent() {
  return new Promise((resolve) => {
    if (store.get("pd_consent", null)) return resolve();
    const sh = $("#consent-sheet");
    sh.hidden = false;
    $("#consent-box").addEventListener("change", (e) => { $("#consent-ok").disabled = !e.target.checked; });
    $("#consent-ok").addEventListener("click", () => {
      const at = new Date().toISOString();
      store.set("pd_consent", { at, version: 1 });
      fetch("/api/consent", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ at, version: 1 }) }).catch(() => {});
      sh.hidden = true;
      resolve();
    });
  });
}

// ---------------------------------------------------------------- установка как приложение (PWA)
if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(() => { /* без https — обычная страница */ });
}
let installPrompt = null;
window.addEventListener("beforeinstallprompt", (e) => {
  e.preventDefault();
  installPrompt = e;
  if (!store.get("install_dismissed", false) && !new URLSearchParams(location.search).get("demo")) $("#install-bar").hidden = false;
});
$("#install-ok").addEventListener("click", async () => {
  $("#install-bar").hidden = true;
  if (installPrompt) { installPrompt.prompt(); installPrompt = null; }
});
$("#install-no").addEventListener("click", () => { $("#install-bar").hidden = true; store.set("install_dismissed", true); });
window.addEventListener("appinstalled", () => { $("#install-bar").hidden = true; });

// ---------------------------------------------------------------- старт
(async function init() {
  await askConsent();
  try {
    await loadVehicles();
    const last = store.get("vehicle", null);
    const params = new URLSearchParams(location.search);
    const v = params.get("v") || last;
    if (v && state.vehicles.some((x) => x.vehicle_id === v)) {
      await selectVehicle(v, params.get("s") || undefined);
      if (params.get("from") === "qr") {
        addEl(`🏷 Машина выбрана по QR-наклейке: <b>${esc(v)}</b> · ${esc(state.detail?.title || "")}. Нажмите «Получить результат диагностики» или скажите «покажи результат».`, "msg bot");
      }
    }
    if (["fleet", "audit"].includes(params.get("view"))) showView(params.get("view"));
  } catch (e) {
    addEl(`⚠️ Не удалось загрузить список машин: ${esc(e.message)}`, "msg bot");
  }
})();
