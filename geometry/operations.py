"""Операции редактора над рабочей копией. Рабочая копия — байты STL, пустая — None."""

import numpy as np
import trimesh

from .analysis import GeometryError, load_mesh


CUTTER_IS_BASE = "Вырез совпадает с основой компонента. Смените или отключите вырез."


class OperationError(Exception):
    """Операцию нельзя выполнить на этой геометрии. Текст показывается оператору."""


def place_model(working, model, position, rotation):
    """Поворот идёт вокруг осей X, Y, Z начала координат STL в этом порядке, затем смещение."""
    placed = _read(model, "Модель")
    placed.apply_transform(_placement(position, rotation))
    if working is None:
        return _stl(placed)
    return _stl(_union(_solid(_read(working, "Рабочая копия"), "Рабочая копия"), _solid(placed, "Модель")))


def place_component(working, base, cutter, position, rotation):
    """Вычесть вырез из рабочей копии и объединить её с основой в одном положении и повороте.

    Вырез None и пустая рабочая копия пропускают вычитание.
    """
    if cutter is not None and bytes(cutter) == bytes(base):
        raise OperationError(CUTTER_IS_BASE)
    placement = _placement(position, rotation)
    placed = _read(base, "Модель основы")
    placed.apply_transform(placement)
    if working is None:
        return _stl(placed)
    solid = _solid(_read(working, "Рабочая копия"), "Рабочая копия")
    if cutter is not None:
        cut = _read(cutter, "Модель выреза")
        cut.apply_transform(placement)
        solid = solid - _solid(cut, "Модель выреза", "Вычитание")
    return _stl(_union(solid, _solid(placed, "Модель основы")))


NO_CHAMFER_BASE = "Нет геометрии для фаски: подключите ноду с моделью."
CHAMFER_TOO_HIGH = "Фаска не меньше высоты модели. Уменьшите размер."
CHAMFER_TOO_WIDE = "Фаска не помещается в контур дна. Уменьшите размер."
NO_BOTTOM = "У модели нет дна для фаски."

# Срезаемый объём выходит за дно и за верх фаски, чтобы его грани не совпали с гранями модели.
_CHAMFER_MARGIN = 0.01


def chamfer_bottom(working, size):
    """Снять фаску 45° с катетами size по внешнему контуру дна. Дно — минимальный Z рабочей копии.

    Контур берётся сечением у самого дна, поэтому стенки в пределах фаски должны быть вертикальными.
    Отверстия в дне и вложенные в них острова остаются без фаски.
    """
    if working is None:
        raise OperationError(NO_CHAMFER_BASE)
    import manifold3d

    mesh = _read(working, "Рабочая копия")
    bottom, top = mesh.bounds[:, 2]
    if size >= top - bottom:
        raise OperationError(CHAMFER_TOO_HIGH)
    solid = _solid(mesh, "Рабочая копия", "Снятие фаски")
    # Сечение режет диагонали треугольников стенок и даёт лишние вершины на прямых рёбрах у углов.
    section = solid.slice(bottom + _CHAMFER_MARGIN / 10).simplify(_CHAMFER_MARGIN / 10)
    outlines = [np.asarray(p, dtype=float) for p in section.to_polygons()]
    outlines = [outline for outline in outlines if _area(outline) > 0]
    if not outlines:
        raise OperationError(NO_BOTTOM)
    kept = manifold3d.Manifold.batch_boolean(
        [_chamfer_loft(outline, size, bottom) for outline in outlines], manifold3d.OpType.Add
    )
    low, high = mesh.bounds[0, :2] - 1, mesh.bounds[1, :2] + 1
    slab = manifold3d.Manifold.cube([*(high - low), size + 1.5 * _CHAMFER_MARGIN]).translate(
        [*low, bottom - _CHAMFER_MARGIN]
    )
    return _stl(_trimesh(solid - (slab - kept), "Снятие фаски"))


def _area(polygon):
    x, y = polygon[:, 0], polygon[:, 1]
    return 0.5 * np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y)


def _chamfer_loft(outline, size, bottom):
    """Тело, которое остаётся от полосы фаски под контуром: каждое ребро уходит внутрь под 45°."""
    import manifold3d

    edges = np.roll(outline, -1, axis=0) - outline
    keep = np.linalg.norm(edges, axis=1) > 1e-9
    outline, edges = outline[keep], edges[keep]
    directions = edges / np.linalg.norm(edges, axis=1)[:, None]
    inward = np.stack([-directions[:, 1], directions[:, 0]], axis=1)
    previous = np.roll(inward, 1, axis=0)
    # Сдвиг вершины, при котором оба её ребра отходят внутрь на единицу: угол остаётся острым, с усом.
    shift = (previous + inward) / (1 + np.sum(previous * inward, axis=1))[:, None]
    low_depth, high_depth = size + _CHAMFER_MARGIN, -_CHAMFER_MARGIN
    low, high = outline + low_depth * shift, outline + high_depth * shift
    low_edges = np.roll(low, -1, axis=0) - low
    if np.any(np.sum(low_edges * edges, axis=1) <= 0) or not np.isclose(
        manifold3d.CrossSection([low]).area(), _area(low), rtol=1e-6
    ):
        raise OperationError(CHAMFER_TOO_WIDE)
    count = len(outline)
    vertices = np.vstack(
        [np.column_stack([low, np.full(count, bottom - _CHAMFER_MARGIN)]),
         np.column_stack([high, np.full(count, bottom + size + _CHAMFER_MARGIN)])]
    )
    ring = np.arange(count)
    following = np.roll(ring, -1)
    sides = np.vstack(
        [np.column_stack([ring, following, following + count]), np.column_stack([ring, following + count, ring + count])]
    )
    floor = np.asarray(manifold3d.triangulate([low]))[:, ::-1]
    ceiling = np.asarray(manifold3d.triangulate([high])) + count
    loft = manifold3d.Manifold(
        manifold3d.Mesh64(vert_properties=vertices, tri_verts=np.vstack([sides, floor, ceiling]).astype(np.uint64))
    )
    if loft.status() != manifold3d.Error.NoError:
        raise OperationError(CHAMFER_TOO_WIDE)
    return loft


NO_SOCKET_BASE = "Нет геометрии для гнёзд: подключите ноду с моделью."
SOCKETS_BROKEN = "Вырезание гнёзд дало сетку, которая не является многообразием. Проверьте модель выреза."

# Общий объём, меньше которого касание копий выреза не считается пересечением, мм³.
_OVERLAP_VOLUME = 1e-3

# Сторона габарита: название, ось нормали, конец габарита (0 — минимум), поворот выреза вокруг Z,
# при котором его ось X смотрит внутрь модели.
_SIDES = (("−X", 0, 0, 0), ("+X", 0, 1, 180), ("−Y", 1, 0, 90), ("+Y", 1, 1, -90))


def _mm(value):
    return f"{value:.2f}".rstrip("0").rstrip(".").replace(".", ",")


def cut_side_sockets(working, cutter, per_side):
    """Вычесть копии выреза по всем четырём боковым граням габарита рабочей копии, per_side штук на сторону.

    Гнёзда делят сторону на равные отрезки и стоят в их серединах.

    Координаты выреза: X — глубина от грани внутрь, Y — вдоль стороны от оси гнезда, Z — высота над дном.
    """
    if working is None:
        raise OperationError(NO_SOCKET_BASE)
    import manifold3d

    mesh = _read(working, "Рабочая копия")
    cut = _read(cutter, "Модель выреза")
    low, high = mesh.bounds
    size = high - low
    depth = cut.bounds[1, 0]
    for name, normal, _, _ in _SIDES:
        across = size[normal]
        if depth >= across / 2:
            raise OperationError(
                f"Глубина выреза {_mm(depth)} мм не меньше половины размера модели поперёк стороны {name} "
                f"({_mm(across)} мм). "
                "Возьмите вырез мельче."
            )
    placements = []
    for name, normal, end, turn in _SIDES:
        along = 1 - normal
        pitch = size[along] / per_side
        for k in range(per_side):
            spot = low.copy()
            spot[normal] = high[normal] if end else low[normal]
            spot[along] = low[along] + pitch / 2 + k * pitch
            matrix = trimesh.transformations.rotation_matrix(np.radians(turn), (0, 0, 1))
            matrix[:3, 3] = spot
            placements.append((name, matrix[:3]))
    solid = _solid(mesh, "Рабочая копия", "Вырезание гнёзд")
    socket = _solid(cut, "Модель выреза", "Вырезание гнёзд")
    copies = [(name, socket.transform(matrix)) for name, matrix in placements]
    _check_overlaps(copies)
    result = manifold3d.Manifold.batch_boolean([solid, *(copy for _, copy in copies)], manifold3d.OpType.Subtract)
    if result.status() != manifold3d.Error.NoError:
        raise OperationError(SOCKETS_BROKEN)
    return _stl(_trimesh(result, "Вырезание гнёзд"))


def _check_overlaps(copies):
    boxes = [np.asarray(copy.bounding_box()).reshape(2, 3) for _, copy in copies]
    for i, (first, one) in enumerate(copies):
        for j in range(i + 1, len(copies)):
            second, other = copies[j]
            if np.any(boxes[i][1] <= boxes[j][0]) or np.any(boxes[j][1] <= boxes[i][0]):
                continue
            if (one ^ other).volume() > _OVERLAP_VOLUME:
                place = f"на стороне {first}" if first == second else f"в углу {first} и {second}"
                raise OperationError(f"Вырезы пересекаются {place}. Уменьшите количество или возьмите вырез уже.")


def _read(stl_bytes, title):
    try:
        mesh = load_mesh(stl_bytes)
    except GeometryError as error:
        raise OperationError(f"{title}: {error.message}") from None
    # В STL у каждого треугольника свои вершины, движку нужна общая сетка.
    mesh.merge_vertices()
    return mesh


def _placement(position, rotation):
    x, y, z = np.radians(np.asarray(rotation, dtype=float))
    turn = trimesh.transformations.euler_matrix(x, y, z, "sxyz")
    turn[:3, 3] = position
    return turn


def _solid(mesh, title, action="Объединение"):
    # Импорт движка отложен: библиотеке без редактора он не нужен.
    import manifold3d

    failure = OperationError(
        f"{action} не удалось: {title.lower()} не замкнута. Исправьте STL и замените файл в каталоге."
    )
    try:
        solid = manifold3d.Manifold(
            manifold3d.Mesh64(
                vert_properties=np.asarray(mesh.vertices, dtype=np.float64),
                tri_verts=np.asarray(mesh.faces, dtype=np.uint64),
            )
        )
    except manifold3d.ManifoldError:
        raise failure from None
    # Без этой проверки пустое тело дало бы в объединении только второй операнд.
    if solid.status() != manifold3d.Error.NoError or solid.is_empty():
        raise failure
    return solid


def _union(first, second):
    return _trimesh(first + second, "Объединение")


def _trimesh(solid, action):
    result = solid.to_mesh64()
    if not len(result.tri_verts):
        raise OperationError(f"{action} не удалось: результат пуст.")
    return trimesh.Trimesh(vertices=result.vert_properties[:, :3], faces=result.tri_verts, process=False)


def _stl(mesh):
    return mesh.export(file_type="stl")
