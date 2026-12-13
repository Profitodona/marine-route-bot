"use strict";

class MapPlacement {
  constructor(onChange) {
    this.onChange = onChange;
    this.stage = document.getElementById("map-stage");
    this.guides = document.getElementById("map-guides");
    this.buttons = {logo: document.getElementById("map-logo"), inset: document.getElementById("map-inset")};
    this.tools = document.getElementById("map-tools");
    this.resetButton = document.getElementById("reset-placement");
    this.positions = {};
    for (const [name, button] of Object.entries(this.buttons)) {
      button.addEventListener("pointerdown", event => this.startDrag(name, event));
      button.addEventListener("pointermove", event => this.drag(event));
      button.addEventListener("lostpointercapture", () => { this.dragging = null; });
      button.addEventListener("pointerup", event => this.drag(event));
      button.addEventListener("keydown", event => this.moveWithKeys(name, event));
    }
  }

  show(data) {
    this.data = data;
    this.dragging = null;
    this.tools.hidden = !data.logo && !data.inset && !data.tracks.length;
    for (const [name, button] of Object.entries(this.buttons)) {
      const layer = data[name];
      button.hidden = !layer;
      if (layer) button.firstElementChild.src = `data:image/png;base64,${layer.png}`;
    }
    this.guides.setAttribute("viewBox", `0 0 ${data.width} ${data.height}`);
    this.paint();
  }

  clear() {
    this.data = null;
    this.positions = {};
    this.dragging = null;
    this.tools.hidden = true;
    this.guides.setAttribute("hidden", "");
    for (const button of Object.values(this.buttons)) button.hidden = true;
  }

  lock(locked) {
    for (const button of Object.values(this.buttons)) button.disabled = locked;
    this.resetButton.disabled = locked;
  }

  paint() {
    const {width, height, source, inset} = this.data;
    for (const [name, button] of Object.entries(this.buttons)) {
      if (!this.data[name]) continue;
      const [x, y, w, h] = this.data[name].box;
      button.style.left = `${100 * x / width}%`;
      button.style.top = `${100 * y / height}%`;
      button.style.width = `${100 * w / width}%`;
      button.style.height = `${100 * h / height}%`;
    }
    this.resetButton.hidden = !Object.keys(this.positions).length;
    this.guides.toggleAttribute("hidden", !inset);
    this.guides.firstElementChild.setAttribute("d", inset ? this.linkPath(source, inset.box) : "");
  }

  linkPath([x, y, w, h], [u, v, a, b]) {
    const dx = (u + a / 2) - (x + w / 2);
    const dy = (v + b / 2) - (y + h / 2);
    const gapX = Math.max(u - x - w, x - u - a);
    const gapY = Math.max(v - y - h, y - v - b);
    if (gapX > 0 && (gapY <= 0 || Math.abs(dx) >= Math.abs(dy))) {
      const [from, to] = dx >= 0 ? [x + w, u] : [x, u + a];
      return `M${from},${y} L${to},${v} M${from},${y + h} L${to},${v + b}`;
    }
    if (gapY > 0) {
      const [from, to] = dy >= 0 ? [y + h, v] : [y, v + b];
      return `M${x},${from} L${u},${to} M${x + w},${from} L${u + a},${to}`;
    }
    return "";
  }

  move(name, x, y) {
    const {map, width, height} = this.data;
    const layer = this.data[name];
    const [left, top, maxWidth, maxHeight] = map;
    const [oldX, oldY, w, h] = layer.box;
    x = Math.max(left + 7, Math.min(x, left + maxWidth - w - 7));
    y = Math.max(top + 7, Math.min(y, top + maxHeight - h - 7));
    if (Math.abs(x - oldX) + Math.abs(y - oldY) < 0.1) return;
    layer.box = [x, y, w, h];
    this.positions[name] = [(x + w / 2) / width, (y + h / 2) / height];
    if (name === "inset") this.positions[name].push(layer.scale);
    this.paint();
    this.onChange();
  }

  startDrag(name, event) {
    if (event.button !== 0 || this.dragging) return;
    this.buttons[name].setPointerCapture(event.pointerId);
    this.dragging = {name, pointer: event.pointerId, x: event.clientX, y: event.clientY,
      box: this.data[name].box.slice()};
  }

  drag(event) {
    const drag = this.dragging;
    if (!drag || drag.pointer !== event.pointerId) return;
    const bounds = this.stage.getBoundingClientRect();
    this.move(drag.name, drag.box[0] + (event.clientX - drag.x) * this.data.width / bounds.width,
      drag.box[1] + (event.clientY - drag.y) * this.data.height / bounds.height);
  }

  moveWithKeys(name, event) {
    const offsets = {ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1]};
    const direction = offsets[event.key];
    if (!direction) return;
    event.preventDefault();
    const [x, y] = this.data[name].box;
    const step = event.shiftKey ? 40 : 10;
    this.move(name, x + direction[0] * step, y + direction[1] * step);
  }
}

class MapLineEditor {
  constructor(onDrop) {
    this.svg = document.getElementById("map-lines");
    this.targets = this.svg.querySelector(".line-targets");
    this.draft = this.svg.querySelector(".line-draft");
    this.onDrop = onDrop;
    this.svg.addEventListener("pointermove", event => this.move(event));
    this.svg.addEventListener("pointerup", event => this.finish(event));
    this.svg.addEventListener("lostpointercapture", () => this.cancel());
  }

  path(points) {
    return points.map(([x, y], i) => `${i ? "L" : "M"}${x},${y}`).join(" ");
  }

  show(data) {
    this.data = data;
    this.cancel();
    this.targets.replaceChildren();
    this.svg.setAttribute("viewBox", `0 0 ${data.width} ${data.height}`);
    this.svg.toggleAttribute("hidden", !data.tracks.length);
    data.tracks.forEach(({points}, index) => {
      const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
      path.setAttribute("d", this.path(points));
      path.dataset.track = index;
      path.addEventListener("pointerdown", event => this.start(event, points, index));
      this.targets.append(path);
    });
  }

  clear() {
    this.cancel();
    this.svg.setAttribute("hidden", "");
    this.targets.replaceChildren();
  }

  lock(locked) {
    this.svg.toggleAttribute("data-locked", locked);
  }

  point(event) {
    const bounds = this.svg.getBoundingClientRect();
    return [(event.clientX - bounds.left) * this.data.width / bounds.width,
      (event.clientY - bounds.top) * this.data.height / bounds.height];
  }

  start(event, points, index) {
    if (event.button !== 0 || this.gesture || this.svg.hasAttribute("data-locked")) return;
    const origin = this.point(event);
    const lengths = [0];
    let bestDistance = Infinity;
    let along = 0;
    for (let i = 0; i + 1 < points.length; i++) {
      const [x, y] = points[i];
      const vx = points[i + 1][0] - x;
      const vy = points[i + 1][1] - y;
      const length = Math.hypot(vx, vy);
      lengths.push(lengths[i] + length);
      if (!length) continue;
      const t = Math.max(0, Math.min(1, ((origin[0] - x) * vx + (origin[1] - y) * vy) / length ** 2));
      const distance = Math.hypot(origin[0] - x - t * vx, origin[1] - y - t * vy);
      if (distance < bestDistance) {
        bestDistance = distance;
        along = lengths[i] + t * length;
      }
    }
    if (lengths.at(-1) < 16) return;
    event.preventDefault();
    this.svg.setPointerCapture(event.pointerId);
    this.svg.setAttribute("data-dragging", "");
    this.gesture = {origin, points, lengths, index, along, pointer: event.pointerId};
  }

  shift(event) {
    const [x, y] = this.point(event);
    return [x - this.gesture.origin[0], y - this.gesture.origin[1]];
  }

  move(event) {
    if (this.gesture?.pointer !== event.pointerId) return;
    const [dx, dy] = this.shift(event);
    const {points, lengths, along} = this.gesture;
    const length = lengths.at(-1);
    const radius = Math.min(210, Math.max(45, length * 0.24, Math.hypot(dx, dy) * 1.3));
    const draft = points.map(([x, y], i) => {
      const proximity = Math.min(1, Math.abs(lengths[i] - along) / radius);
      const t = Math.min(1, Math.min(lengths[i], length - lengths[i]) / Math.min(36, length / 3));
      const weight = (1 - proximity ** 2) ** 2 * t * t * (3 - 2 * t);
      return [x + dx * weight, y + dy * weight];
    });
    this.draft.setAttribute("d", this.path(draft));
    this.draft.removeAttribute("hidden");
  }

  cancel() {
    this.gesture = null;
    this.svg.removeAttribute("data-dragging");
    this.draft.setAttribute("hidden", "");
  }

  finish(event) {
    if (this.gesture?.pointer !== event.pointerId) return;
    const [dx, dy] = this.shift(event);
    const {index, along, lengths} = this.gesture;
    this.cancel();
    if (Math.hypot(dx, dy) >= 5) {
      this.onDrop([index, along / lengths.at(-1), dx / this.data.width, dy / this.data.height]);
    }
  }
}
