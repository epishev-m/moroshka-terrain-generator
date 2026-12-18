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

  const gizmo = createGizmo(container, {
    onPick(direction) {
      const distance = camera.position.distanceTo(controls.target);
      camera.position
        .set(...direction)
        .normalize()
        .multiplyScalar(distance)
        .add(controls.target);
      controls.update();
    },
    // Те же направления, что у OrbitControls: модель идёт за указателем.
    onDrag(dx, dy) {
      const offset = camera.position.clone().sub(controls.target);
      const radius = offset.length();
      const azimuth = Math.atan2(offset.y, offset.x) - dx * GIZMO_DRAG_SPEED;
      const polar = THREE.MathUtils.clamp(
        Math.acos(THREE.MathUtils.clamp(offset.z / radius, -1, 1)) - dy * GIZMO_DRAG_SPEED,
        0.001,
        Math.PI - 0.001,
      );
      camera.position
        .set(Math.sin(polar) * Math.cos(azimuth), Math.sin(polar) * Math.sin(azimuth), Math.cos(polar))
        .multiplyScalar(radius)
        .add(controls.target);
      controls.update();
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
      geometry = nextGeometry;
      scene = buildScene(geometry, camera);
      frame(camera, geometry, container.clientWidth / container.clientHeight || 1);
      controls.target.set(0, 0, 0);
      controls.update();
      resize();
    },
    clear() {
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
