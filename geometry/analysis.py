import io
import struct
from dataclasses import dataclass

import numpy as np
import trimesh

OPEN_SURFACE = "open_surface"
SELF_INTERSECTIONS = "self_intersections"
NORMALS = "normals"
DISCONNECTED_PARTS = "disconnected_parts"

_WARNING_TEXTS = {
    OPEN_SURFACE: "Поверхность не замкнута. Рёбер без пары: {count}.",
    SELF_INTERSECTIONS: "Найдены самопересечения. Затронуто треугольников: {count}.",
    NORMALS: "Нормали направлены некорректно.",
    DISCONNECTED_PARTS: "Модель состоит из несвязанных частей: {count}.",
}

# Названия проверок в порядке показа. Проверка пройдена, если её предупреждения нет.
_CHECK_NAMES = {
    OPEN_SURFACE: "Замкнутая поверхность",
    SELF_INTERSECTIONS: "Без самопересечений",
    NORMALS: "Нормали наружу",
    DISCONNECTED_PARTS: "Цельная модель",
}


class GeometryError(Exception):
    """Файл нельзя принять: он не читается или в нём нет геометрии."""

    UNREADABLE = "unreadable"
    EMPTY = "empty"

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class GeometryWarning:
    code: str
    count: int = 0


@dataclass(frozen=True)
class Report:
    size_mm: tuple[float, float, float]
    triangle_count: int
    warnings: tuple[GeometryWarning, ...]

    def to_dict(self):
        return {
            "size_mm": list(self.size_mm),
            "triangle_count": self.triangle_count,
            "warnings": [{"code": w.code, "count": w.count} for w in self.warnings],
        }


def warning_text(code, count=0):
    return _WARNING_TEXTS[code].format(count=count)


def passed_checks(warnings):
    failed = {warning.code for warning in warnings}
    return [name for code, name in _CHECK_NAMES.items() if code not in failed]


def analyze(stl_bytes):
    """Измерить и проверить STL. Единицы считаем миллиметрами, геометрию не исправляем."""
    mesh = load_mesh(stl_bytes)
    low, high = mesh.bounds
    size = tuple(float(value) for value in high - low)
    triangle_count = len(mesh.faces)

    # В STL у каждого треугольника свои вершины. Без слияния совпадающих
    # вершин любая модель выглядит набором отдельных треугольников.
    mesh.merge_vertices()

    warnings = []
    edge_ids = trimesh.grouping.hashable_rows(mesh.edges_sorted)
    _, faces_per_edge = np.unique(edge_ids, return_counts=True)
    unpaired = int(np.count_nonzero(faces_per_edge != 2))
    if unpaired:
        warnings.append(GeometryWarning(OPEN_SURFACE, unpaired))

    intersecting = _self_intersecting_faces(mesh)
    if intersecting:
        warnings.append(GeometryWarning(SELF_INTERSECTIONS, intersecting))

    labels = trimesh.graph.connected_component_labels(
        mesh.face_adjacency, node_count=triangle_count
    )
    part_count = int(labels.max()) + 1

    if not mesh.is_winding_consistent or (not unpaired and _has_inverted_part(mesh, labels)):
        warnings.append(GeometryWarning(NORMALS))
    if part_count > 1:
        warnings.append(GeometryWarning(DISCONNECTED_PARTS, part_count))

    return Report(size, triangle_count, tuple(warnings))


def load_mesh(stl_bytes):
    unreadable = GeometryError(GeometryError.UNREADABLE, "Файл не удалось прочитать как STL.")
    try:
        mesh = trimesh.load_mesh(io.BytesIO(stl_bytes), file_type="stl", process=False)
    except Exception:
        raise unreadable from None
    if not isinstance(mesh, trimesh.Trimesh):
        raise unreadable
    if len(mesh.faces) == 0:
        # trimesh возвращает пустую модель и для мусора, и для корректного STL
        # без треугольников. Различаем их сами.
        if _is_stl_without_triangles(stl_bytes):
            raise GeometryError(GeometryError.EMPTY, "В файле нет геометрии.")
        raise unreadable
    if not np.isfinite(mesh.vertices).all():
        raise unreadable
    return mesh


def _is_stl_without_triangles(stl_bytes):
    if len(stl_bytes) == 84 and struct.unpack("<I", stl_bytes[80:])[0] == 0:
        return True
    return stl_bytes.lstrip().lower().startswith(b"solid")


def _self_intersecting_faces(mesh):
    # Импорт PyMeshLab занимает заметное время, поэтому он отложен до первой проверки.
    import pymeshlab

    meshes = pymeshlab.MeshSet()
    meshes.add_mesh(
        pymeshlab.Mesh(
            vertex_matrix=np.asarray(mesh.vertices, dtype=np.float64),
            face_matrix=np.asarray(mesh.faces, dtype=np.int32),
        )
    )
    meshes.compute_selection_by_self_intersections_per_face()
    return int(meshes.current_mesh().selected_face_number())


def _has_inverted_part(mesh, labels):
    """Есть ли замкнутая часть, вывернутая наизнанку.

    Вызывать только для замкнутой модели с согласованным обходом: у незамкнутой
    части знак объёма ничего не говорит о направлении нормалей.
    Внутренняя полость тоже имеет отрицательный объём, но это корректная
    геометрия. Полостью считаем часть, габариты которой лежат строго внутри
    габаритов другой части.
    """
    triangles = mesh.triangles - mesh.bounds.mean(axis=0)
    signed = np.einsum("ij,ij->i", triangles[:, 0], np.cross(triangles[:, 1], triangles[:, 2]))
    volumes = np.bincount(labels, weights=signed)
    inverted = np.flatnonzero(volumes < 0)
    if not len(inverted):
        return False

    order = np.argsort(labels, kind="stable")
    starts = np.searchsorted(labels[order], np.arange(len(volumes)))
    low = np.minimum.reduceat(triangles.min(axis=1)[order], starts, axis=0)
    high = np.maximum.reduceat(triangles.max(axis=1)[order], starts, axis=0)
    for part in inverted:
        enclosed = ((low < low[part]) & (high > high[part])).all(axis=1)
        if not enclosed.any():
            return True
    return False
