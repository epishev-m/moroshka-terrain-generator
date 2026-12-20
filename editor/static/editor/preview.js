// Предварительный вид шага: части цепочки в общей системе координат STL, без булевых операций.
// Часть — { url, matrix, ghost }: адрес STL, его размещение и признак выреза, который не вычитается.

import * as THREE from "three";
import { createCamera, createRenderer, createScene, frame, modelMaterial, parseSTL } from "../library/viewer.js";

const geometries = new Map();
const loading = new Map();
const wanted = new WeakMap();
let renderer;
let camera;
let solid;
let ghost;

// Поворот вокруг осей X, Y, Z начала координат STL в этом порядке, затем смещение.
export function placement(position, rotation) {
  const turn = new THREE.Euler(...rotation.map(THREE.MathUtils.degToRad), "ZYX");
  return new THREE.Matrix4().makeRotationFromEuler(turn).setPosition(...position);
}

function load(url) {
  if (!loading.has(url)) {
    const request = fetch(url)
      .then((response) => {
        if (!response.ok) throw new Error(response.statusText);
        return response.arrayBuffer();
      })
      .then((buffer) => geometries.set(url, parseSTL(buffer)));
    request.catch(() => loading.delete(url));
    loading.set(url, request);
  }
  return loading.get(url);
}

// Все миниатюры рисует один WebGL-контекст: браузер ограничивает их число.
function render(canvas, parts) {
  renderer ??= createRenderer();
  camera ??= createCamera();
  solid ??= modelMaterial();
  // Вырез лежит внутри рабочей копии, поэтому рисуется без проверки глубины.
  ghost ??= new THREE.MeshBasicMaterial({ color: 0xd3694f, transparent: true, opacity: 0.45, depthTest: false, side: THREE.DoubleSide });
  const { width, height } = canvas;
  renderer.setSize(width, height, false);
  const group = new THREE.Group();
  for (const part of parts) {
    const mesh = new THREE.Mesh(geometries.get(part.url), part.ghost ? ghost : solid);
    mesh.renderOrder = part.ghost ? 1 : 0;
    mesh.matrixAutoUpdate = false;
    mesh.matrix.copy(part.matrix);
    group.add(mesh);
  }
  group.updateMatrixWorld(true);
  const boundingSphere = new THREE.Box3().setFromObject(group).getBoundingSphere(new THREE.Sphere());
  // Центрируется только кадр: размещение частей относительно друг друга не меняется.
  group.position.copy(boundingSphere.center).negate();
  const scene = createScene(camera);
  scene.add(group);
  frame(camera, { boundingSphere }, width / height);
  renderer.render(scene, camera);
  const context = canvas.getContext("2d");
  context.clearRect(0, 0, width, height);
  context.drawImage(renderer.domElement, 0, 0);
}

// Превью для каталога того же размера, что рисует импорт библиотеки.
export async function snapshot(parts, width = 480, height = 370) {
  await Promise.all(parts.map((part) => load(part.url)));
  const canvas = Object.assign(document.createElement("canvas"), { width, height });
  render(canvas, parts);
  return new Promise((resolve) => canvas.toBlob(resolve, "image/png"));
}

// Загруженные части рисуются сразу, без кадра с пустой миниатюрой.
export function draw(canvas, parts) {
  wanted.set(canvas, parts);
  canvas.parentElement?.classList.remove("failed");
  const missing = parts.filter((part) => !geometries.has(part.url));
  if (!missing.length) return render(canvas, parts);
  Promise.all(missing.map((part) => load(part.url))).then(
    () => {
      if (wanted.get(canvas) === parts) render(canvas, parts);
    },
    () => canvas.parentElement?.classList.add("failed"),
  );
}
