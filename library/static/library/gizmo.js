// Куб ориентации на CSS 3D. Локальные оси куба: x = X модели, y = −Y модели,
// z = Z модели, потому что в CSS ось y направлена вниз.
const HALF = 32;
const AXIS = 80;
const CORNER = HALF + 1;

// Для каждой грани в координатах модели: нормаль, направление вправо и вниз
// по самой грани. По ним ячейки сетки 3×3 получают свои направления.
const FACES = [
  ["Верхний", `translateZ(${HALF}px)`, [0, 0, 1], [1, 0, 0], [0, -1, 0]],
  ["Нижний", `rotateX(180deg) translateZ(${HALF}px)`, [0, 0, -1], [1, 0, 0], [0, 1, 0]],
  ["Спереди", `rotateX(-90deg) translateZ(${HALF}px)`, [0, -1, 0], [1, 0, 0], [0, 0, -1]],
  ["Сзади", `rotateX(90deg) rotateZ(180deg) translateZ(${HALF}px)`, [0, 1, 0], [-1, 0, 0], [0, 0, -1]],
  ["Правый", `rotateZ(-90deg) rotateX(-90deg) translateZ(${HALF}px)`, [1, 0, 0], [0, 1, 0], [0, 0, -1]],
  ["Левый", `rotateZ(90deg) rotateX(-90deg) translateZ(${HALF}px)`, [-1, 0, 0], [0, -1, 0], [0, 0, -1]],
];

const AXES = [
  ["X", "x", "", [1, 0, 0]],
  ["Y", "y", "rotateZ(-90deg)", [0, -1, 0]],
  ["Z", "z", "rotateY(-90deg)", [0, 0, 1]],
];

function element(tag, className, parent) {
  const node = document.createElement(tag);
  node.className = className;
  parent.append(node);
  return node;
}

const DRAG_THRESHOLD = 3;

export function createGizmo(container, { onPick, onDrag }) {
  const root = element("div", "gizmo", container);
  root.hidden = true;
  root.style.setProperty("--half", `${HALF}px`);
  root.style.setProperty("--axis", `${AXIS}px`);
  const cube = element("div", "gizmo-cube", root);

  // Ячейка в центре грани — вид на грань, у края — вид под 45° на ребро,
  // в углу — на вершину. Ячейки одного ребра лежат на двух гранях и
  // подсвечиваются вместе, потому что у них общее направление.
  const cells = new Map();
  for (const [label, transform, normal, right, down] of FACES) {
    const face = element("div", "gizmo-face", cube);
    face.style.transform = transform;
    for (const row of [-1, 0, 1]) {
      for (const column of [-1, 0, 1]) {
        const cell = element("div", "gizmo-cell", face);
        cell.dataset.direction = normal.map((n, i) => n + column * right[i] + row * down[i]).join(",");
        if (!cells.has(cell.dataset.direction)) cells.set(cell.dataset.direction, []);
        cells.get(cell.dataset.direction).push(cell);
      }
    }
    element("span", "gizmo-name", face).textContent = label;
  }

  let lit = [];
  function highlight(direction) {
    for (const cell of lit) cell.classList.remove("on");
    lit = cells.get(direction) || [];
    for (const cell of lit) cell.classList.add("on");
  }
  cube.addEventListener("pointerover", (event) => highlight(event.target.dataset.direction));
  cube.addEventListener("pointerleave", () => highlight());
  cube.addEventListener("click", (event) => {
    if (dragged || !event.target.dataset.direction) return;
    const [x, y, z] = event.target.dataset.direction.split(",").map(Number);
    // Строго по вертикали азимут не определён, поэтому даём небольшой наклон по Y.
    onPick(x || y ? [x, y, z] : [0, -0.001 * z, z]);
  });

  // Клик ставит вид, а протяжка от куба вращает камеру.
  let dragged = false;
  cube.addEventListener("pointerdown", (down) => {
    if (down.button !== 0) return;
    dragged = false;
    let last = down;
    const move = (event) => {
      if (!dragged && Math.hypot(event.clientX - down.clientX, event.clientY - down.clientY) < DRAG_THRESHOLD) return;
      dragged = true;
      onDrag(event.clientX - last.clientX, event.clientY - last.clientY);
      last = event;
    };
    const stop = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", stop);
      window.removeEventListener("pointercancel", stop);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", stop);
    window.addEventListener("pointercancel", stop);
  });

  const labels = AXES.map(([name, key, rotation, direction]) => {
    const axis = element("div", `gizmo-axis ${key}`, cube);
    axis.style.transform = `translate3d(${-CORNER}px, ${CORNER}px, ${-CORNER}px) ${rotation}`;
    const label = element("span", `gizmo-label ${key}`, root);
    label.textContent = name;
    const reach = AXIS + 8;
    return {
      label,
      end: [-CORNER + direction[0] * reach, CORNER + direction[1] * reach, -CORNER + direction[2] * reach],
    };
  });

  return {
    update(camera) {
      // Поворот камеры в координатах CSS: меняем знак у строки и столбца y.
      const m = Array.from(camera.matrixWorldInverse.elements);
      for (const index of [1, 4, 6, 9]) m[index] = -m[index];
      m[12] = m[13] = m[14] = 0;
      cube.style.transform = `matrix3d(${m.join(",")})`;
      for (const { label, end } of labels) {
        const x = m[0] * end[0] + m[4] * end[1] + m[8] * end[2];
        const y = m[1] * end[0] + m[5] * end[1] + m[9] * end[2];
        label.style.transform = `translate(-50%, -50%) translate(${x}px, ${y}px)`;
      }
      root.hidden = false;
    },
    hide() {
      root.hidden = true;
    },
  };
}
