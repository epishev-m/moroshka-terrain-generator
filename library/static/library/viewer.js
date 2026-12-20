import * as THREE from "three";
import { STLLoader } from "./three/STLLoader.js";
import { OrbitControls } from "./three/OrbitControls.js";
import { createGizmo } from "./gizmo.js";

// В STL для печати вверх смотрит ось Z.
const UP = new THREE.Vector3(0, 0, 1);
const VIEW_DIRECTION = new THREE.Vector3(1, -1, 0.8).normalize();
const FOV = 35;
const GIZMO_DRAG_SPEED = (2 * Math.PI) / 300;

export function parseSTL(buffer) {
  const geometry = new STLLoader().parse(buffer);
  const positions = geometry.getAttribute("position");
  if (!positions || positions.count === 0) throw new Error("В файле нет геометрии");
  geometry.computeBoundingBox();
  geometry.computeBoundingSphere();
  return geometry;
}

// Свет закреплён на камере: при вращении модель всегда освещена сверху слева
// от зрителя, и обратная сторона не уходит в тень.
export function createCamera() {
  const camera = new THREE.PerspectiveCamera();
  for (const [x, y, z, intensity] of [
    [-1, 1.4, 1.2, 2.8],
    [1.5, -0.4, 1, 0.7],
  ]) {
    const light = new THREE.DirectionalLight(0xffffff, intensity);
    light.position.set(x, y, z);
    // Цель в начале координат камеры, поэтому направление не зависит от расстояния.
    camera.add(light, light.target);
  }
  return camera;
}

export function createRenderer(options) {
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, ...options });
  // Сжимает яркие участки вместо обрезки в белое.
  renderer.toneMapping = THREE.NeutralToneMapping;
  // Предварительный вид фаски в редакторе срезает модель плоскостями материала.
  renderer.localClippingEnabled = true;
  return renderer;
}

export function createScene(camera) {
  const scene = new THREE.Scene();
  scene.add(camera);
  const sky = new THREE.HemisphereLight(0xffffff, 0x59625d, 1.4);
  // По умолчанию небо у HemisphereLight по оси Y, а верх модели по Z.
  sky.position.copy(UP);
  scene.add(sky);
  return scene;
}

// flatShading не использует нормали из файла: в STL они бывают нулевыми.
// Lambert даёт только рассеянный свет, без бликов.
export function modelMaterial(options) {
  return new THREE.MeshLambertMaterial({ color: 0x8e8e8e, flatShading: true, side: THREE.DoubleSide, ...options });
}

// subject — геометрия или { object, boundingSphere }: готовый объект сцены с центром в начале координат.
function buildScene(subject, camera) {
  const scene = createScene(camera);
  // Без модели сцена та же, только пустая.
  if (!subject) return scene;
  if (subject.object) return scene.add(subject.object);
  const geometry = subject;
  const mesh = new THREE.Mesh(geometry, modelMaterial());
  // Сдвигаем объект сцены, координаты вершин остаются исходными.
  mesh.position.copy(geometry.boundingBox.getCenter(new THREE.Vector3())).negate();
  scene.add(mesh);
  return scene;
}

function fitDistance(bounds, aspect) {
  const radius = bounds?.boundingSphere.radius || 1;
  const vertical = THREE.MathUtils.degToRad(FOV);
  const horizontal = 2 * Math.atan(Math.tan(vertical / 2) * aspect);
  return (radius / Math.sin(Math.min(vertical, horizontal) / 2)) * 1.05;
}

// bounds — геометрия или любой объект с boundingSphere, центр которого стоит в начале координат сцены.
export function frame(camera, bounds, aspect) {
  const distance = fitDistance(bounds, aspect);
  camera.fov = FOV;
  camera.aspect = aspect;
  camera.near = distance / 100;
  camera.far = distance * 100;
  camera.up.copy(UP);
  camera.position.copy(VIEW_DIRECTION).multiplyScalar(distance);
  camera.lookAt(0, 0, 0);
  camera.updateProjectionMatrix();
}

export function createViewer(container) {
  const renderer = createRenderer();
  renderer.setPixelRatio(window.devicePixelRatio);
  container.append(renderer.domElement);
  const camera = createCamera();
  // OrbitControls запоминает вертикаль камеры при создании и вращает вокруг неё.
  camera.up.copy(UP);
  const controls = new OrbitControls(camera, renderer.domElement);
  let scene = buildScene(null, camera);
  let geometry = null;
  frame(camera, null, 1);

  function orbitAngles() {
    const offset = camera.position.clone().sub(controls.target);
    const radius = offset.length();
    return {
      radius,
      azimuth: Math.atan2(offset.y, offset.x),
      polar: Math.acos(THREE.MathUtils.clamp(offset.z / radius, -1, 1)),
    };
  }

  function setOrbit(azimuth, polar, radius) {
    camera.position
      .set(Math.sin(polar) * Math.cos(azimuth), Math.sin(polar) * Math.sin(azimuth), Math.cos(polar))
      .multiplyScalar(radius)
      .add(controls.target);
    controls.update();
  }

  let flight = 0;
  function stopFlight() {
    cancelAnimationFrame(flight);
    flight = 0;
  }

  // Поворот по углам орбиты сохраняет горизонт даже при смене масштаба.
  function flyTo(direction, { resetView = false } = {}) {
    stopFlight();
    const from = orbitAngles();
    const [x, y, z] = direction;
    const polar = Math.acos(z / Math.hypot(x, y, z));
    // Азимут ведём по короткой дуге.
    const turn = THREE.MathUtils.euclideanModulo(Math.atan2(y, x) - from.azimuth + Math.PI, 2 * Math.PI) - Math.PI;
    const tilt = polar - from.polar;
    // Короткий поворот занимает меньше времени, чтобы не казаться вязким.
    const duration = 250 + 250 * Math.min(1, Math.max(Math.abs(turn), Math.abs(tilt)) / Math.PI);
    const target = controls.target.clone();
    const distance = resetView ? fitDistance(geometry, camera.aspect) : from.radius;
    animate(resetView ? 400 : duration, (eased) => {
      if (resetView && eased === 1) {
        resetCamera();
        render();
        return;
      }
      if (resetView) controls.target.copy(target).multiplyScalar(1 - eased);
      setOrbit(from.azimuth + turn * eased, from.polar + tilt * eased, THREE.MathUtils.lerp(from.radius, distance, eased));
    });
  }

  function animate(duration, apply) {
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      apply(1);
      return;
    }
    const started = performance.now();
    const step = (now) => {
      const t = Math.min(1, (now - started) / duration);
      // Кубическое ease-in-out: плавный разгон и плавная остановка.
      apply(t < 0.5 ? 4 * t ** 3 : 1 - (-2 * t + 2) ** 3 / 2);
      flight = t < 1 ? requestAnimationFrame(step) : 0;
    };
    flight = requestAnimationFrame(step);
  }

  // Любое ручное управление камерой прерывает перелёт.
  controls.addEventListener("start", stopFlight);

  const gizmo = createGizmo(container, {
    onPick: flyTo,
    // Те же направления, что у OrbitControls: модель идёт за указателем.
    onDrag(dx, dy) {
      stopFlight();
      const { radius, azimuth, polar } = orbitAngles();
      setOrbit(
        azimuth - dx * GIZMO_DRAG_SPEED,
        THREE.MathUtils.clamp(polar - dy * GIZMO_DRAG_SPEED, 0.001, Math.PI - 0.001),
        radius,
      );
    },
  });

  function addButton(className, title, icon) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `viewer-button ${className}`;
    button.title = title;
    button.setAttribute("aria-label", title);
    button.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true">${icon}</svg>`;
    button.hidden = true;
    container.append(button);
    return button;
  }

  const EXPAND = '<path d="M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5"/>';
  const COLLAPSE = '<path d="M9 4v5H4M20 9h-5V4M15 20v-5h5M4 15h5v5"/>';
  const fullscreenButton = addButton("viewer-fullscreen", "На весь экран", EXPAND);
  fullscreenButton.addEventListener("click", () => {
    if (document.fullscreenElement === container) document.exitFullscreen();
    else container.requestFullscreen();
  });
  container.addEventListener("fullscreenchange", () => {
    const on = document.fullscreenElement === container;
    fullscreenButton.title = on ? "Выйти из полноэкранного режима" : "На весь экран";
    fullscreenButton.setAttribute("aria-label", fullscreenButton.title);
    fullscreenButton.firstElementChild.innerHTML = on ? COLLAPSE : EXPAND;
  });

  const fitButton = addButton(
    "viewer-fit",
    "Вернуть исходный вид",
    `${EXPAND}<rect x="9" y="9" width="6" height="6"/>`,
  );
  fitButton.addEventListener("click", () => {
    if (geometry) flyTo(VIEW_DIRECTION, { resetView: true });
  });

  function render() {
    fitButton.hidden = !geometry;
    fullscreenButton.hidden = !document.fullscreenEnabled;
    renderer.render(scene, camera);
    gizmo.update(camera);
  }

  function resize() {
    const width = container.clientWidth;
    const height = container.clientHeight;
    if (!width || !height) return;
    renderer.setSize(width, height);
    camera.aspect = width / height;
    camera.updateProjectionMatrix();
    render();
  }

  controls.addEventListener("change", render);
  new ResizeObserver(resize).observe(container);

  function resetCamera() {
    frame(camera, geometry, container.clientWidth / container.clientHeight || 1);
    controls.target.set(0, 0, 0);
    controls.update();
  }

  // Без модели окно просмотра выглядит так же, как с ней: фон, куб ориентации, вращение.
  function show(nextGeometry) {
    stopFlight();
    geometry = nextGeometry;
    scene = buildScene(geometry, camera);
    resetCamera();
    resize();
  }

  return { show, render, clear: () => show(null) };
}

export function renderPreview(geometry, width = 480, height = 370) {
  const renderer = createRenderer({ preserveDrawingBuffer: true });
  renderer.setSize(width, height, false);
  const camera = createCamera();
  frame(camera, geometry, width / height);
  renderer.render(buildScene(geometry, camera), camera);
  return new Promise((resolve, reject) => {
    renderer.domElement.toBlob((blob) => {
      renderer.dispose();
      renderer.forceContextLoss();
      if (blob) resolve(blob);
      else reject(new Error("Не удалось создать превью"));
    }, "image/png");
  });
}
