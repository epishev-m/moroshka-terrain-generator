import * as THREE from "three";
import { STLLoader } from "./three/STLLoader.js";
import { OrbitControls } from "./three/OrbitControls.js";

// В STL для печати вверх смотрит ось Z.
const UP = new THREE.Vector3(0, 0, 1);
const VIEW_DIRECTION = new THREE.Vector3(1, -1, 0.8).normalize();
const FOV = 35;

export function parseSTL(buffer) {
  const geometry = new STLLoader().parse(buffer);
  const positions = geometry.getAttribute("position");
  if (!positions || positions.count === 0) throw new Error("В файле нет геометрии");
  geometry.computeBoundingBox();
  geometry.computeBoundingSphere();
  return geometry;
}

function buildScene(geometry) {
  const scene = new THREE.Scene();
  scene.add(new THREE.HemisphereLight(0xffffff, 0x7d8782, 2.4));
  const sun = new THREE.DirectionalLight(0xffffff, 1.8);
  sun.position.set(-1, -2, 3);
  scene.add(sun);
  // flatShading не использует нормали из файла: в STL они бывают нулевыми.
  const material = new THREE.MeshStandardMaterial({
    color: 0xb9b5a6,
    roughness: 0.85,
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
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
  renderer.setPixelRatio(window.devicePixelRatio);
  container.append(renderer.domElement);
  const camera = new THREE.PerspectiveCamera();
  // OrbitControls запоминает вертикаль камеры при создании и вращает вокруг неё.
  camera.up.copy(UP);
  const controls = new OrbitControls(camera, renderer.domElement);
  let scene = null;
  let geometry = null;

  function render() {
    if (scene) renderer.render(scene, camera);
    else renderer.clear();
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
      scene = buildScene(geometry);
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
  const renderer = new THREE.WebGLRenderer({
    antialias: true,
    alpha: true,
    preserveDrawingBuffer: true,
  });
  renderer.setSize(width, height, false);
  const camera = new THREE.PerspectiveCamera();
  frame(camera, geometry, width / height);
  renderer.render(buildScene(geometry), camera);
  return new Promise((resolve, reject) => {
    renderer.domElement.toBlob((blob) => {
      renderer.dispose();
      renderer.forceContextLoss();
      if (blob) resolve(blob);
      else reject(new Error("Не удалось создать превью"));
    }, "image/png");
  });
}
