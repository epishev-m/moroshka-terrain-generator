// Предварительный вид шага: части цепочки в общей системе координат STL, без булевых операций.
// Часть — { url, matrix, ghost, chamfers, sockets }: адрес STL, его размещение, признак выреза, который не вычитается,
// фаски нод, через которые часть прошла, и число гнёзд на 2″, если вырез ставится копиями по сторонам габарита. Фаска — { id, size, matrix }: matrix переводит координаты ноды фаски
// в координаты частей, если цепочку после неё поставили по связи параметра в другое положение.

import * as THREE from "three";
import { createCamera, createRenderer, createScene, frame, modelMaterial, parseSTL } from "../library/viewer.js";

const geometries = new Map();
const loading = new Map();
const wanted = new WeakMap();
const solid = modelMaterial();
// Вырез лежит внутри рабочей копии, поэтому рисуется без проверки глубины.
const ghost = new THREE.MeshBasicMaterial({ color: 0xd3694f, transparent: true, opacity: 0.45, depthTest: false, side: THREE.DoubleSide });
let renderer;
let camera;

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

export function whenLoaded(parts) {
  return Promise.all(parts.filter((part) => !geometries.has(part.url)).map((part) => load(part.url)));
}

const chamferKey = (chamfer) => chamfer.id + ":" + chamfer.matrix.elements.join(",");

// Без булевых операций фаска срезается плоскостями по габариту охваченных частей,
// поэтому до расчёта внутренние рёбра фигурного контура остаются острыми.
function chamferPlanes(parts) {
  const boxes = new Map();
  for (const part of parts) {
    for (const chamfer of part.chamfers ?? []) {
      const key = chamferKey(chamfer);
      if (!boxes.has(key)) boxes.set(key, { chamfer, box: new THREE.Box3() });
      const mesh = new THREE.Mesh(geometries.get(part.url));
      mesh.matrixAutoUpdate = false;
      mesh.matrix.copy(chamfer.matrix).invert().multiply(part.matrix);
      mesh.updateMatrixWorld(true);
      boxes.get(key).box.expandByObject(mesh);
    }
  }
  const planes = new Map();
  for (const [key, { chamfer, box }] of boxes) {
    const { min, max } = box;
    const lift = min.z + chamfer.size;
    const sides = [
      [new THREE.Vector3(1, 0, 1), -(min.x + lift)],
      [new THREE.Vector3(-1, 0, 1), max.x - lift],
      [new THREE.Vector3(0, 1, 1), -(min.y + lift)],
      [new THREE.Vector3(0, -1, 1), max.y - lift],
    ];
    planes.set(
      key,
      sides.map(([normal, constant]) => {
        const local = new THREE.Plane(normal.multiplyScalar(Math.SQRT1_2), constant * Math.SQRT1_2).applyMatrix4(chamfer.matrix);
        return { local, world: local.clone() };
      }),
    );
  }
  return planes;
}

// Места гнёзд те же, что у cut_side_sockets в geometry/operations.py.
function socketPlaces(parts, perSide) {
  const box = new THREE.Box3();
  for (const part of parts) {
    if (part.ghost) continue;
    const mesh = new THREE.Mesh(geometries.get(part.url));
    mesh.matrixAutoUpdate = false;
    mesh.matrix.copy(part.matrix);
    mesh.updateMatrixWorld(true);
    box.expandByObject(mesh, true);
  }
  if (box.isEmpty()) return [];
  const { min, max } = box;
  const sides = [
    [0, min.x, 0],
    [0, max.x, 180],
    [1, min.y, 90],
    [1, max.y, -90],
  ];
  const places = [];
  for (const [normal, face, turn] of sides) {
    const along = 1 - normal;
    const start = min.getComponent(along);
    const pitch = (max.getComponent(along) - start) / perSide;
    for (let k = 0; k < perSide; k++) {
      const spot = [0, 0, min.z];
      spot[normal] = face;
      spot[along] = start + pitch / 2 + k * pitch;
      places.push(new THREE.Matrix4().makeRotationZ(THREE.MathUtils.degToRad(turn)).setPosition(...spot));
    }
  }
  return places;
}

// Срез плоскостью оставляет тело открытым. Изнутри оно закрашивается ровным цветом и выглядит как грань фаски.
function clipped(clippingPlanes) {
  return [
    modelMaterial({ side: THREE.FrontSide, clippingPlanes }),
    new THREE.MeshBasicMaterial({ color: 0x646464, side: THREE.BackSide, clippingPlanes }),
  ];
}

// Части должны быть загружены.
export function assemble(parts) {
  const group = new THREE.Group();
  const cuts = chamferPlanes(parts);
  group.userData.planes = [...cuts.values()].flat();
  for (const part of parts) {
    const planes = (part.chamfers ?? []).flatMap((chamfer) => cuts.get(chamferKey(chamfer)));
    const materials = part.ghost ? [ghost] : planes.length ? clipped(planes.map((plane) => plane.world)) : [solid];
    const places = part.sockets ? socketPlaces(parts, part.sockets) : [new THREE.Matrix4()];
    for (const place of places) {
      for (const material of materials) {
        const mesh = new THREE.Mesh(geometries.get(part.url), material);
        mesh.renderOrder = part.ghost ? 1 : 0;
        mesh.matrixAutoUpdate = false;
        mesh.matrix.multiplyMatrices(place, part.matrix);
        group.add(mesh);
      }
    }
  }
  return group;
}

// Центрируется только кадр: размещение частей относительно друг друга не меняется.
export function centre(group) {
  group.updateMatrixWorld(true);
  const boundingSphere = new THREE.Box3().setFromObject(group).getBoundingSphere(new THREE.Sphere());
  group.position.copy(boundingSphere.center).negate();
  // Плоскости отсечения задаются в мировых координатах и переезжают вместе с группой.
  group.updateMatrixWorld(true);
  for (const { local, world } of group.userData.planes ?? []) world.copy(local).applyMatrix4(group.matrixWorld);
  return { object: group, boundingSphere };
}

// Все миниатюры рисует один WebGL-контекст: браузер ограничивает их число.
function render(canvas, parts) {
  renderer ??= createRenderer();
  camera ??= createCamera();
  const { width, height } = canvas;
  renderer.setSize(width, height, false);
  const subject = centre(assemble(parts));
  const scene = createScene(camera);
  scene.add(subject.object);
  frame(camera, subject, width / height);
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
  if (!parts.length) {
    canvas.getContext("2d").clearRect(0, 0, canvas.width, canvas.height);
    return;
  }
  if (parts.every((part) => geometries.has(part.url))) return render(canvas, parts);
  whenLoaded(parts).then(
    () => {
      if (wanted.get(canvas) === parts) render(canvas, parts);
    },
    () => {
      if (wanted.get(canvas) === parts) canvas.parentElement?.classList.add("failed");
    },
  );
}
