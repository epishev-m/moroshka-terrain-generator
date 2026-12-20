"""Операции редактора над рабочей копией. Рабочая копия — байты STL, пустая — None."""

import numpy as np
import trimesh

from .analysis import GeometryError, _load


class OperationError(Exception):
    """Операцию нельзя выполнить на этой геометрии. Текст показывается оператору."""


def place_model(working, model, position, rotation):
    """Объединить рабочую копию с моделью, поставленной в положение и поворот.

    Поворот идёт вокруг осей X, Y, Z начала координат STL в этом порядке, затем смещение.
    """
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
        raise OperationError("Вырез совпадает с основой компонента. Смените или отключите вырез.")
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


def _read(stl_bytes, title):
    try:
        mesh = _load(stl_bytes)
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
    united = (first + second).to_mesh64()
    if not len(united.tri_verts):
        raise OperationError("Объединение не удалось: результат пуст.")
    return trimesh.Trimesh(vertices=united.vert_properties[:, :3], faces=united.tri_verts, process=False)


def _stl(mesh):
    return mesh.export(file_type="stl")
