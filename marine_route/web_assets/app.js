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
const undoLine = byId("undo-line");
const placement = new MapPlacement(() => {
  if (previewRevision === revision) message("Положение элементов сохранено для скачивания.");
});
const lineEditor = new MapLineEditor(proposal => previewMap([...lineEdits, proposal], true));
const root = "/routebuilder";
const rows = [];
let nextId = 0;
let revision = 0;
let previewRevision = -1;
let busy = false;
let lineEdits = [];

function message(text, isError = false) {
  status.textContent = text;
  status.classList.toggle("error", isError);
}

function updateButtons() {
  preview.disabled = busy;
  start.disabled = busy;
  download.disabled = busy || previewRevision !== revision;
  placement.lock(busy);
  lineEditor.lock(busy || previewRevision !== revision);
  undoLine.hidden = !lineEdits.length;
  undoLine.disabled = busy || previewRevision !== revision;
}

function edit() {
  revision++;
  updateButtons();
  if (!busy && placement.data) message("Маршрут изменён. Обновите предпросмотр.");
}

function changeRoute() {
  lineEdits = [];
  edit();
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
  rows.forEach((row, i) => {
    const number = i + 1;
    row.node.querySelector(".stop-number").textContent = number;
    row.input.setAttribute("aria-label", `Порт ${number}`);
    row.terminal.setAttribute("aria-label", `Терминал порта ${number}`);
    row.direction.setAttribute("aria-label", `Направление от порта ${number} до следующего`);
    row.remove.setAttribute("aria-label", `Удалить порт ${number}`);
    row.remove.hidden = !row.code && !row.input.value;
    row.details.hidden = !row.code;
  });
}

function choose(row, port) {
  row.code = port.code;
  row.input.value = `${port.name} / ${port.code}`;
  closeSuggestions(row);
  if (rows.at(-1) === row && rows.length < 24) appendRow();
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

function appendRow() {
  const node = byId("stop-template").content.firstElementChild.cloneNode(true);
  const find = name => node.querySelector(`.${name}`);
  const row = {node, input: find("port"), suggestions: find("suggestions"), details: find("row-details"),
    terminal: find("terminal"), direction: find("direction"), remove: find("remove"), code: "", active: -1};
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
    closeSuggestions(row);
    rows.splice(rows.indexOf(row), 1);
    node.remove();
    if (rows.length === 0 || rows.at(-1).code) appendRow();
    updateRows();
    changeRoute();
  });
  rows.push(row);
  list.append(node);
  updateRows();
  return row;
}

function payload(edits) {
  const included = rows.filter((row, i) => i !== rows.length - 1 || row.code || row.input.value.trim());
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
    placement: placement.positions,
    lineEdits: edits
  }));
  if (logo.files[0]) form.set("logo", logo.files[0]);
  return form;
}

async function build(kind, edits = lineEdits) {
  const response = await fetch(`${root}/api/map/${kind}`, {method: "POST", body: payload(edits)});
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
  appendRow().input.focus();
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
undoLine.addEventListener("click", () => previewMap(lineEdits.slice(0, -1), true));
byId("reset-placement").addEventListener("click", () => {
  placement.positions = {};
  editor.requestSubmit();
});

async function previewMap(proposed = lineEdits, adjusting = false) {
  if (busy) return;
  const snapshot = revision;
  busy = true;
  updateButtons();
  try {
    message(adjusting ? "Проверяем изгиб по береговой линии…" : "Строим карту по воде…");
    const result = await build("preview", proposed);
    if (snapshot !== revision) {
      message("Маршрут изменён. Обновите предпросмотр.");
      return;
    }
    image.src = `data:image/png;base64,${result.png}`;
    image.alt = "Предпросмотр созданной карты морского маршрута";
    placement.show(result);
    lineEditor.show(result);
    lineEdits = proposed;
    byId("map-title").textContent = "Предпросмотр";
    byId("export").hidden = false;
    previewRevision = snapshot;
    message("Карта готова.");
    if (!adjusting && matchMedia("(max-width: 840px)").matches) {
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
