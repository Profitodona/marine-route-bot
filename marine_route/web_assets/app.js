"use strict";

const byId = id => document.getElementById(id);
const workspace = byId("workspace");
const editor = byId("editor");
const list = byId("stops");
const start = byId("start");
const image = byId("image");
const status = byId("status");
const download = byId("download");
const preview = byId("preview");
const logo = byId("logo");
const inset = byId("inset");
const loop = byId("loop");
const styleSelect = byId("map-style");
const undoLine = byId("undo-line");
const viewTools = byId("map-view");
const defaultView = [1, 0, 0];
const placement = new MapPlacement(() => {
  if (previewRevision === revision) message("Положение элементов сохранено для скачивания.");
});
const lineEditor = new MapLineEditor(([index, fraction, dx, dy, ...mode]) =>
  previewMap([...lineEdits, [index, fraction, dx * viewScale, dy * viewScale, ...mode]], true));
const root = "/routebuilder";
const MAX_STOPS = 24;
const rows = [];
let nextId = 0;
let revision = 0;
let previewRevision = -1;
let busy = false;
let lineEdits = [];
let mapView = defaultView;
let viewScale = 1;
let stopDrag = null;
let mapStyles = [];

function message(text, isError = false) {
  status.textContent = text;
  status.classList.toggle("error", isError);
}

function updateButtons() {
  preview.disabled = busy;
  start.disabled = busy;
  styleSelect.disabled = busy;
  download.disabled = busy || previewRevision !== revision;
  placement.lock(busy);
  lineEditor.lock(busy || previewRevision !== revision);
  undoLine.hidden = !lineEdits.length;
  undoLine.disabled = busy || previewRevision !== revision;
  const [zoom, x, y] = mapView;
  byId("view-zoom").textContent = `${Math.round(100 / viewScale)}%`;
  for (const control of viewTools.querySelectorAll("button")) {
    const action = control.dataset.view;
    control.disabled = busy || previewRevision !== revision ||
      (action === "in" && zoom >= 1.2) || (action === "out" && zoom <= 0.8) ||
      (action === "reset" && zoom === 1 && Math.abs(x) < 0.00001 && Math.abs(y) < 0.00001);
  }
}

function edit() {
  revision++;
  updateButtons();
  if (!busy && placement.data) message("Маршрут изменён. Обновите предпросмотр.");
}

function changeRoute() {
  lineEdits = [];
  lineEditor.clearSelection();
  edit();
}

function paintSwatches() {
  const swatches = byId("style-swatches");
  const choice = mapStyles.find(item => item.id === styleSelect.value);
  swatches.replaceChildren();
  swatches.hidden = !choice;
  for (const color of choice?.swatches || []) {
    const swatch = document.createElement("span");
    swatch.style.backgroundColor = color;
    swatches.append(swatch);
  }
}

async function loadMapStyles() {
  try {
    const response = await fetch(`${root}/api/styles`);
    if (!response.ok) return;
    mapStyles = await response.json();
    const main = document.createElement("optgroup");
    const worldwide = document.createElement("optgroup");
    main.label = "HUB Shipping и FESCO";
    worldwide.label = "Топ-10 контейнерных перевозчиков";
    const current = styleSelect.value;
    for (const {id, name} of mapStyles) {
      (id === "hub" || id === "fesco" ? main : worldwide).append(new Option(name, id));
    }
    styleSelect.replaceChildren(main, worldwide);
    styleSelect.value = current;
    paintSwatches();
  } catch {
    // The default style is available even if the preset directory cannot be loaded.
  }
}

function closeSuggestions(row) {
  clearTimeout(row.timer);
  row.search?.abort();
  row.results = [];
  row.active = -1;
  row.suggestions.hidden = true;
  row.input.setAttribute("aria-expanded", "false");
  row.input.removeAttribute("aria-activedescendant");
}

function updateRows() {
  const count = rows.length - Number(Boolean(rows.at(-1)?.trailing));
  const spare = rows.at(-1);
  const room = rows.length < MAX_STOPS || (spare?.trailing && !spare.input.value.trim());
  rows.forEach((row, i) => {
    const number = i + 1;
    row.node.querySelector(".stop-number").textContent = number;
    row.input.setAttribute("aria-label", `Порт ${number}`);
    row.terminal.setAttribute("aria-label", `Терминал порта ${number}`);
    row.direction.setAttribute("aria-label", `Направление от порта ${number} до следующего`);
    row.remove.setAttribute("aria-label", `Удалить строку ${number}`);
    row.remove.hidden = row.trailing && !row.input.value;
    row.handle.setAttribute("aria-label", `Переместить строку ${number}`);
    row.handle.hidden = row.trailing;
    row.handle.disabled = count < 2;
    row.insert.setAttribute("aria-label", `Вставить порт между строками ${number} и ${number + 1}`);
    row.insert.hidden = !room || i + 1 >= count;
    row.details.hidden = !row.code;
  });
}

function choose(row, port) {
  row.code = port.code;
  row.trailing = false;
  row.input.value = `${port.name} / ${port.code}`;
  closeSuggestions(row);
  ensureTrailingRow();
  updateRows();
  changeRoute();
}

function paintSuggestions(row, results, fallback = "Порт не найден") {
  row.suggestions.replaceChildren();
  row.results = results;
  row.active = -1;
  row.input.removeAttribute("aria-activedescendant");
  if (!results.length) {
    const empty = document.createElement("li");
    empty.className = "empty";
    empty.setAttribute("role", "presentation");
    empty.textContent = fallback;
    row.suggestions.append(empty);
  }
  results.forEach((result, index) => {
    const item = document.createElement("li");
    const name = document.createElement("span");
    const code = document.createElement("code");
    item.id = `${row.suggestions.id}-${index}`;
    item.setAttribute("role", "option");
    item.setAttribute("aria-selected", "false");
    name.textContent = result.name;
    code.textContent = result.code;
    item.append(name, code);
    item.addEventListener("mousedown", event => event.preventDefault());
    item.addEventListener("click", () => choose(row, result));
    row.suggestions.append(item);
  });
  row.suggestions.hidden = false;
  row.input.setAttribute("aria-expanded", "true");
}

function search(row) {
  closeSuggestions(row);
  const query = row.input.value.trim();
  if (query.length < 2) return;
  row.timer = setTimeout(async () => {
    const abort = new AbortController();
    row.search = abort;
    try {
      const response = await fetch(`${root}/api/ports?q=${encodeURIComponent(query)}`, {signal: abort.signal});
      if (!response.ok) throw new Error();
      const results = await response.json();
      if (!abort.signal.aborted && row.input === document.activeElement) paintSuggestions(row, results);
    } catch (error) {
      if (error.name !== "AbortError" && row.input === document.activeElement) {
        paintSuggestions(row, [], "Подсказки недоступны. Повторите поиск.");
      }
    }
  }, 130);
}

function moveStop(row, index) {
  const current = rows.indexOf(row);
  if (current === index || index < 0 || !rows[index] || rows[index].trailing) return;
  rows.splice(current, 1);
  rows.splice(index, 0, row);
  list.insertBefore(row.node, rows[index + 1]?.node || null);
  row.handle.focus({preventScroll: true});
  updateRows();
  changeRoute();
  message(placement.data ? `Остановка на позиции ${index + 1}. Обновите предпросмотр.`
    : `Остановка на позиции ${index + 1}.`);
}

function showStopDrop(drag) {
  drag.target?.classList.remove("drop-before", "drop-after");
  const from = rows.indexOf(drag.row);
  const last = rows.length - 1 - Number(Boolean(rows.at(-1)?.trailing));
  const center = row => {
    const box = row.node.getBoundingClientRect();
    return box.top + box.height / 2;
  };
  let to = from;
  while (to > 0 && drag.y < center(rows[to - 1])) to--;
  while (to < last && drag.y > center(rows[to + 1])) to++;
  drag.to = to;
  drag.target = to === from ? null : rows[to].node;
  drag.target?.classList.add(to < from ? "drop-before" : "drop-after");
}

function scrollDuringDrag() {
  const drag = stopDrag;
  if (!drag?.active) return;
  const threshold = 66;
  const delta = drag.y < threshold ? Math.max(-13, (drag.y - threshold) / 4)
    : drag.y > window.innerHeight - threshold ? Math.min(13, (drag.y - window.innerHeight + threshold) / 4) : 0;
  if (delta) {
    window.scrollBy(0, delta);
    showStopDrop(drag);
  }
  drag.frame = requestAnimationFrame(scrollDuringDrag);
}

function endStopDrag(event) {
  if (stopDrag?.id !== event.pointerId) return;
  const drag = stopDrag;
  stopDrag = null;
  cancelAnimationFrame(drag.frame);
  drag.row.node.classList.remove("reordering");
  drag.target?.classList.remove("drop-before", "drop-after");
  if (event.type === "pointerup" && drag.active) moveStop(drag.row, drag.to);
}

function enableStopMovement(row) {
  row.handle.addEventListener("keydown", event => {
    if (!["ArrowUp", "ArrowDown"].includes(event.key)) return;
    event.preventDefault();
    moveStop(row, rows.indexOf(row) + (event.key === "ArrowUp" ? -1 : 1));
  });
  row.handle.addEventListener("pointerdown", event => {
    if (event.button !== 0 || stopDrag || row.handle.disabled) return;
    row.handle.setPointerCapture(event.pointerId);
    stopDrag = {row, id: event.pointerId, origin: event.clientY, y: event.clientY, active: false};
  });
  row.handle.addEventListener("pointermove", event => {
    if (stopDrag?.id !== event.pointerId) return;
    const drag = stopDrag;
    drag.y = event.clientY;
    if (!drag.active && Math.abs(drag.y - drag.origin) >= 5) {
      drag.active = true;
      row.node.classList.add("reordering");
      scrollDuringDrag();
    }
    if (drag.active) showStopDrop(drag);
  });
  for (const type of ["pointerup", "pointercancel", "lostpointercapture"]) {
    row.handle.addEventListener(type, endStopDrag);
  }
}

function removeRow(row) {
  closeSuggestions(row);
  rows.splice(rows.indexOf(row), 1);
  row.node.remove();
}

function ensureTrailingRow() {
  if (rows.length < MAX_STOPS && !rows.at(-1)?.trailing) insertRow(rows.length, true);
}

function insertRow(index, trailing = false) {
  const node = byId("stop-template").content.firstElementChild.cloneNode(true);
  const find = name => node.querySelector(`.${name}`);
  const row = {node, input: find("port"), suggestions: find("suggestions"), details: find("row-details"),
    terminal: find("terminal"), direction: find("direction"), remove: find("remove"), handle: find("move-stop"),
    insert: find("insert-stop"), trailing, code: "", active: -1};
  row.suggestions.id = `port-results-${++nextId}`;
  row.input.setAttribute("aria-controls", row.suggestions.id);
  row.input.addEventListener("input", () => {
    row.code = "";
    updateRows();
    changeRoute();
    search(row);
  });
  row.input.addEventListener("focus", () => { if (!row.code) search(row); });
  row.input.addEventListener("blur", () => setTimeout(() => closeSuggestions(row), 150));
  row.input.addEventListener("keydown", event => {
    if (event.key === "Escape") closeSuggestions(row);
    if (event.key === "Enter" && !row.code) {
      event.preventDefault();
      if (!row.suggestions.hidden && row.results.length) choose(row, row.results[Math.max(0, row.active)]);
    }
    if (row.suggestions.hidden || !row.results.length ||
        !["ArrowDown", "ArrowUp"].includes(event.key)) return;
    event.preventDefault();
    const count = row.results.length;
    row.active = (row.active < 0 && event.key === "ArrowUp") ? count - 1
      : (row.active + (event.key === "ArrowDown" ? 1 : -1) + count) % count;
    [...row.suggestions.children].forEach((item, index) => {
      item.setAttribute("aria-selected", String(index === row.active));
    });
    const item = row.suggestions.children[row.active];
    row.input.setAttribute("aria-activedescendant", item.id);
    item.scrollIntoView({block: "nearest"});
  });
  row.terminal.addEventListener("input", changeRoute);
  row.direction.addEventListener("change", () => {
    row.direction.dataset.direction = row.direction.value;
    changeRoute();
  });
  row.remove.addEventListener("click", () => {
    const index = rows.indexOf(row);
    removeRow(row);
    ensureTrailingRow();
    updateRows();
    changeRoute();
    (rows[index] || rows.at(-1))?.input.focus();
  });
  row.insert.addEventListener("click", () => {
    const spare = rows.at(-1);
    if (rows.length >= MAX_STOPS) {
      if (!spare.trailing || spare.input.value.trim()) return;
      removeRow(spare);
    }
    const inserted = insertRow(rows.indexOf(row) + 1);
    changeRoute();
    inserted.input.focus();
  });
  enableStopMovement(row);
  list.insertBefore(node, rows[index]?.node || null);
  rows.splice(index, 0, row);
  updateRows();
  return row;
}

function payload(edits, view) {
  const included = rows.filter(row => !row.trailing || row.input.value.trim());
  const missing = included.find(row => !row.code);
  if (missing) {
    missing.input.focus();
    throw new Error("Выберите каждый порт из подсказок.");
  }
  if (included.length < 2) throw new Error("Добавьте как минимум два порта.");
  const form = new FormData();
  form.set("route", JSON.stringify({
    stops: included.map(row => ({code: row.code, terminal: row.terminal.value, direction: row.direction.value})),
    inset: inset.checked,
    loop: loop.checked,
    style: styleSelect.value,
    placement: placement.positions,
    view,
    lineEdits: edits
  }));
  if (logo.files[0]) form.set("logo", logo.files[0]);
  return form;
}

async function build(kind, edits = lineEdits, view = mapView) {
  const response = await fetch(`${root}/api/map/${kind}`, {method: "POST", body: payload(edits, view)});
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.error || "Не удалось создать карту.");
  }
  return kind === "preview" ? response.json() : response.blob();
}

start.addEventListener("click", () => {
  if (rows.some(row => row.code || row.input.value.trim()) && !confirm("Начать новый маршрут? Текущий список портов очистится.")) return;
  for (const row of rows) closeSuggestions(row);
  rows.length = 0;
  list.replaceChildren();
  placement.clear();
  lineEditor.clear();
  mapView = defaultView;
  viewScale = 1;
  viewTools.hidden = true;
  previewRevision = -1;
  loop.checked = false;
  image.src = `${root}/assets/example.png`;
  image.alt = "Карта морского маршрута Shanghai — Pusan — Vladivostok";
  byId("map-title").textContent = "Пример карты";
  byId("export").hidden = true;
  message("");
  changeRoute();
  start.textContent = "＋ Новый маршрут";
  workspace.classList.add("active");
  editor.hidden = false;
  insertRow(0, true).input.focus();
});

logo.addEventListener("change", () => {
  const file = logo.files[0];
  if (file && (file.size > 5_000_000 || !["image/png", "image/jpeg"].includes(file.type))) {
    logo.value = "";
    byId("logo-name").textContent = "Загрузить логотип";
    byId("clear-logo").hidden = true;
    edit();
    message("Выберите PNG или JPEG размером до 5 МБ.", true);
    return;
  }
  byId("logo-name").textContent = file?.name || "Загрузить логотип";
  byId("clear-logo").hidden = !file;
  edit();
});

byId("clear-logo").addEventListener("click", () => {
  logo.value = "";
  logo.dispatchEvent(new Event("change"));
});
inset.addEventListener("change", edit);
loop.addEventListener("change", changeRoute);
styleSelect.addEventListener("change", () => {
  const refresh = previewRevision === revision;
  paintSwatches();
  edit();
  if (refresh) previewMap();
});
undoLine.addEventListener("click", () => previewMap(lineEdits.slice(0, -1), true));
viewTools.addEventListener("click", event => {
  const action = event.target.closest("[data-view]")?.dataset.view;
  if (!action || busy || previewRevision !== revision) return;
  const [zoom, x, y] = mapView;
  const step = 0.05;
  const offsets = {left: [-step, 0], right: [step, 0], up: [0, step], down: [0, -step]};
  let next = defaultView;
  if (action === "in" || action === "out") {
    const tenths = Math.round(zoom * 10) + (action === "in" ? 1 : -1);
    next = [Math.max(8, Math.min(12, tenths)) / 10, x, y];
  } else if (action !== "reset") {
    const [dx, dy] = offsets[action];
    next = [zoom, Math.max(-0.5, Math.min(0.5, x + dx)), Math.max(-0.5, Math.min(0.5, y + dy))];
  }
  previewMap(lineEdits, false, next);
});
byId("reset-placement").addEventListener("click", () => {
  placement.positions = {};
  editor.requestSubmit();
});

async function previewMap(proposed = lineEdits, adjusting = false, requestedView = mapView) {
  if (busy) return;
  const snapshot = revision;
  const changingView = requestedView !== mapView;
  busy = true;
  updateButtons();
  try {
    message(adjusting ? "Проверяем участок по береговой линии…" : "Строим карту по воде…");
    const result = await build("preview", proposed, requestedView);
    if (snapshot !== revision) {
      message("Маршрут изменён. Обновите предпросмотр.");
      return;
    }
    image.src = `data:image/png;base64,${result.png}`;
    image.alt = "Предпросмотр созданной карты морского маршрута";
    placement.show(result);
    lineEditor.show(result);
    lineEdits = proposed;
    mapView = result.view || defaultView;
    viewScale = result.viewScale || 1;
    viewTools.hidden = false;
    byId("map-title").textContent = "Предпросмотр";
    byId("export").hidden = false;
    previewRevision = snapshot;
    message("Карта готова.");
    if (!adjusting && !changingView && matchMedia("(max-width: 840px)").matches) {
      byId("map-title").scrollIntoView({block: "start"});
    }
  } catch (error) {
    message(error.message, true);
  } finally {
    busy = false;
    updateButtons();
  }
}

editor.addEventListener("submit", event => {
  event.preventDefault();
  previewMap();
});

download.addEventListener("click", async () => {
  if (busy || previewRevision !== revision) return;
  const kind = byId("format").value.toLowerCase();
  const snapshot = revision;
  busy = true;
  updateButtons();
  try {
    const result = await build(kind);
    if (snapshot !== revision) {
      message("Маршрут изменён. Обновите предпросмотр.");
      return;
    }
    const url = URL.createObjectURL(result);
    const link = document.createElement("a");
    link.href = url;
    link.download = `routebuilder.${kind}`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    message("Файл подготовлен.");
  } catch (error) {
    message(error.message, true);
  } finally {
    busy = false;
    updateButtons();
  }
});

loadMapStyles();
