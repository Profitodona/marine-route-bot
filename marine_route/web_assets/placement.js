"use strict";

class MapPlacement {
  constructor(onChange) {
    this.onChange = onChange;
    this.stage = document.getElementById("map-stage");
    this.guides = document.getElementById("map-guides");
    this.buttons = {logo: document.getElementById("map-logo"), inset: document.getElementById("map-inset")};
    this.labelContainer = document.getElementById("map-labels");
    this.layers = new Map();
    this.tools = document.getElementById("map-tools");
    this.resetButton = document.getElementById("reset-placement");
    this.positions = {};
    for (const [name, button] of Object.entries(this.buttons)) this.bind(name, button);
  }

  bind(name, button) {
    button.addEventListener("pointerdown", event => this.startDrag(name, event));
    button.addEventListener("pointermove", event => this.drag(event));
    button.addEventListener("lostpointercapture", () => { this.dragging = null; });
    button.addEventListener("pointerup", event => this.drag(event));
    button.addEventListener("keydown", event => this.moveWithKeys(name, event));
  }

  show(data) {
    this.data = data;
    this.dragging = null;
    this.layers.clear();
    this.labelContainer.replaceChildren();
    this.tools.hidden = false;
    for (const [name, button] of Object.entries(this.buttons)) {
      const layer = data[name];
      button.hidden = !layer;
      if (layer) {
        button.firstElementChild.src = `data:image/png;base64,${layer.png}`;
        this.layers.set(name, {layer, button});
      }
    }
    for (const layer of data.labels || []) {
      const name = `label:${layer.key}`;
      const button = document.createElement("button");
      button.type = "button";
      button.className = "map-layer map-label";
      button.title = layer.text;
      button.setAttribute("aria-label", `Переместить подпись ${layer.text}`);
      const image = document.createElement("img");
      image.alt = "";
      image.draggable = false;
      image.src = `data:image/png;base64,${layer.png}`;
      button.append(image);
      this.layers.set(name, {layer, button});
      this.bind(name, button);
      this.labelContainer.append(button);
    }
    if (this.positions.labels) {
      const current = Object.entries(this.positions.labels).filter(([key]) => this.layers.has(`label:${key}`));
      if (current.length) this.positions.labels = Object.fromEntries(current);
      else delete this.positions.labels;
    }
    this.guides.setAttribute("viewBox", `0 0 ${data.width} ${data.height}`);
    this.guides.style.setProperty("--map-guide", data.guide || "#456675");
    this.paint();
  }

  clear() {
    this.data = null;
    this.positions = {};
    this.dragging = null;
    this.layers.clear();
    this.labelContainer.replaceChildren();
    this.tools.hidden = true;
    this.guides.setAttribute("hidden", "");
    for (const button of Object.values(this.buttons)) button.hidden = true;
  }

  lock(locked) {
    for (const button of Object.values(this.buttons)) button.disabled = locked;
    for (const {button} of this.layers.values()) button.disabled = locked;
    this.resetButton.disabled = locked;
  }

  paint() {
    const {width, height, source, inset} = this.data;
    for (const {layer, button} of this.layers.values()) {
      const [x, y, w, h] = layer.box;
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
    const {layer} = this.layers.get(name);
    const [left, top, maxWidth, maxHeight] = map;
    const [oldX, oldY, w, h] = layer.box;
    x = Math.max(left + 7, Math.min(x, left + maxWidth - w - 7));
    y = Math.max(top + 7, Math.min(y, top + maxHeight - h - 7));
    if (Math.abs(x - oldX) + Math.abs(y - oldY) < 0.1) return;
    layer.box = [x, y, w, h];
    const center = [(x + w / 2) / width, (y + h / 2) / height];
    if (layer.anchor) {
      this.positions.labels ??= Object.create(null);
      this.positions.labels[layer.key] = center.map((value, i) => value - layer.anchor[i]);
    } else {
      this.positions[name] = center;
      if (name === "inset") this.positions[name].push(layer.scale);
    }
    this.paint();
    this.onChange();
  }

  startDrag(name, event) {
    if (event.button !== 0 || this.dragging) return;
    const {layer, button} = this.layers.get(name);
    button.setPointerCapture(event.pointerId);
    this.dragging = {name, pointer: event.pointerId, x: event.clientX, y: event.clientY,
      box: layer.box.slice()};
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
    const [x, y] = this.layers.get(name).layer.box;
    const step = event.shiftKey ? 40 : 10;
    this.move(name, x + direction[0] * step, y + direction[1] * step);
  }
}

class MapLineEditor {
  constructor(onDrop) {
    this.svg = document.getElementById("map-lines");
    this.targets = this.svg.querySelector(".line-targets");
    this.draft = this.svg.querySelector(".line-draft");
    this.bends = this.svg.querySelector(".line-bends");
    this.straighten = document.getElementById("straighten-bend");
    this.onDrop = onDrop;
    this.svg.addEventListener("pointermove", event => this.move(event));
    this.svg.addEventListener("pointerup", event => this.finish(event));
    this.svg.addEventListener("lostpointercapture", () => this.cancel());
    this.straighten.addEventListener("click", () => {
      if (this.selection) this.onDrop([this.selection.index, this.selection.fraction, 0, 0, "straighten"]);
    });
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
    if (this.selection && data.tracks[this.selection.index]) {
      this.select(this.selection.index, this.selection.fraction);
    } else {
      this.clearSelection();
    }
  }

  clear() {
    this.cancel();
    this.svg.setAttribute("hidden", "");
    this.targets.replaceChildren();
    this.clearSelection();
  }

  clearSelection() {
    this.selection = null;
    this.bends.replaceChildren();
    this.straighten.hidden = true;
  }

  lock(locked) {
    this.svg.toggleAttribute("data-locked", locked);
    this.straighten.disabled = locked;
  }

  select(index, fraction) {
    const track = this.data.tracks[index];
    const closest = track.bends.reduce((best, bend) =>
      !best || Math.abs(bend[2] - fraction) < Math.abs(best[2] - fraction) ? bend : best, null);
    this.bends.replaceChildren();
    this.selection = closest ? {index, fraction: closest[2]} : null;
    this.straighten.hidden = !closest;
    for (const [i, bend] of track.bends.entries()) {
      const circle = document.createElementNS("http://www.w3.org/2000/svg", "circle");
      circle.setAttribute("cx", bend[0]);
      circle.setAttribute("cy", bend[1]);
      circle.setAttribute("r", "12");
      circle.setAttribute("tabindex", "0");
      circle.setAttribute("role", "button");
      circle.setAttribute("aria-label", `Сгиб ${i + 1}`);
      circle.classList.toggle("active", bend === closest);
      circle.addEventListener("pointerdown", event => this.start(event, track.points, index, bend[2]));
      circle.addEventListener("keydown", event => {
        if (!["Enter", " "].includes(event.key)) return;
        event.preventDefault();
        this.select(index, bend[2]);
        this.straighten.focus();
      });
      this.bends.append(circle);
    }
  }

  point(event) {
    const bounds = this.svg.getBoundingClientRect();
    return [(event.clientX - bounds.left) * this.data.width / bounds.width,
      (event.clientY - bounds.top) * this.data.height / bounds.height];
  }

  start(event, points, index, fixedFraction = null) {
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
    if (fixedFraction !== null) along = fixedFraction * lengths.at(-1);
    this.select(index, along / lengths.at(-1));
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
    const radius = Math.min(245, Math.max(58, length * 0.23, Math.hypot(dx, dy) * 1.45));
    const sample = distance => {
      const at = Math.max(0, Math.min(distance, length));
      const end = lengths.findIndex(value => value >= at);
      if (end === 0) return points[0];
      const f = (at - lengths[end - 1]) / (lengths[end] - lengths[end - 1]);
      return points[end].map((value, i) => points[end - 1][i] + f * (value - points[end - 1][i]));
    };
    const begin = Math.max(0, along - radius);
    const end = Math.min(length, along + radius);
    const a = sample(begin);
    const center = sample(along);
    const middle = [center[0] + dx, center[1] + dy];
    const b = sample(end);
    const unit = (p, q) => {
      const v = q.map((value, i) => value - p[i]);
      const size = Math.max(0.001, Math.hypot(...v));
      return v.map(value => value / size);
    };
    const tangent = unit(a, b);
    const cubic = (p, q, first, last) => {
      const reach = 0.30 * Math.hypot(q[0] - p[0], q[1] - p[1]);
      return `C${p.map((value, i) => value + reach * first[i])} ${q.map((value, i) => value - reach * last[i])} ${q}`;
    };
    this.draft.setAttribute("d", `M${a} ${cubic(a, middle, unit(sample(begin - 9), sample(begin + 9)), tangent)} ${cubic(middle, b, tangent, unit(sample(end - 9), sample(end + 9)))}`);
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
      this.onDrop([index, along / lengths.at(-1), dx / this.data.width, dy / this.data.height, "smooth"]);
    }
  }
}
