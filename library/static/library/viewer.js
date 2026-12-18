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
function createCamera() {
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

function createRenderer(options) {
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, ...options });
  // Сжимает яркие участки вместо обрезки в белое.
  renderer.toneMapping = THREE.NeutralToneMapping;
  return renderer;
}

function buildScene(geometry, camera) {
  const scene = new THREE.Scene();
  scene.add(camera);
  const sky = new THREE.HemisphereLight(0xffffff, 0x59625d, 1.4);
  // По умолчанию небо у HemisphereLight по оси Y, а верх модели по Z.
  sky.position.copy(UP);
  scene.add(sky);
  // flatShading не использует нормали из файла: в STL они бывают нулевыми.
  // Lambert даёт только рассеянный свет, без бликов.
  const material = new THREE.MeshLambertMaterial({
    color: 0x8e8e8e,
    flatShading: true,
    side: THREE.DoubleSide,
  });
  const mesh = new THREE.Mesh(geometry, material);
  // Сдвигаем объект сцены, координаты вершин остаются исходными.
  mesh.position.copy(geometry.boundingBox.getCenter(new THREE.Vector3())).negate();
  scene.add(mesh);
  return scene;
}

function frame(camera, geometry, aspect) {
  const radius = geometry.boundingSphere.radius || 1;
  const vertical = THREE.MathUtils.degToRad(FOV);
  const horizontal = 2 * Math.atan(Math.tan(vertical / 2) * aspect);
  const distance = (radius / Math.sin(Math.min(vertical, horizontal) / 2)) * 1.05;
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
  let scene = null;
  let geometry = null;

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

  // Перелёт идёт по углам орбиты, а не по прямой: расстояние до модели
  // не меняется и горизонт не заваливается, как при обычном вращении.
  function flyTo(direction) {
    stopFlight();
    const from = orbitAngles();
    const [x, y, z] = direction;
    const polar = Math.acos(z / Math.hypot(x, y, z));
    // Азимут ведём по короткой дуге.
    const turn = THREE.MathUtils.euclideanModulo(Math.atan2(y, x) - from.azimuth + Math.PI, 2 * Math.PI) - Math.PI;
    const tilt = polar - from.polar;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      setOrbit(from.azimuth + turn, polar, from.radius);
      return;
    }
    // Короткий поворот занимает меньше времени, чтобы не казаться вязким.
    const duration = 250 + 250 * Math.min(1, Math.max(Math.abs(turn), Math.abs(tilt)) / Math.PI);
    const started = performance.now();
    const step = (now) => {
      const t = Math.min(1, (now - started) / duration);
      // Кубическое ease-in-out: плавный разгон и плавная остановка.
      const eased = t < 0.5 ? 4 * t ** 3 : 1 - (-2 * t + 2) ** 3 / 2;
      setOrbit(from.azimuth + turn * eased, from.polar + tilt * eased, from.radius);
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

  function render() {
    if (scene) {
      renderer.render(scene, camera);
      gizmo.update(camera);
    } else {
      renderer.clear();
      gizmo.hide();
    }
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

  return {
    show(nextGeometry) {
      stopFlight();
      geometry = nextGeometry;
      scene = buildScene(geometry, camera);
      frame(camera, geometry, container.clientWidth / container.clientHeight || 1);
      controls.target.set(0, 0, 0);
      controls.update();
      resize();
    },
    clear() {
      stopFlight();
      scene = null;
      geometry = null;
      render();
    },
  };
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
