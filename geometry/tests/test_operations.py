import io
import unittest

import numpy as np
import trimesh

from geometry import OperationError, chamfer_bottom, cut_side_sockets, place_component, place_model


def box_stl(extents=(10, 10, 10), offset=(0, 0, 0)):
    mesh = trimesh.creation.box(extents=extents)
    mesh.apply_translation(offset)
    return mesh.export(file_type="stl")


def open_box_stl():
    mesh = trimesh.creation.box(extents=(10, 10, 10))
    mesh.update_faces(np.arange(len(mesh.faces)) >= 2)
    return mesh.export(file_type="stl")


def read(stl_bytes):
    mesh = trimesh.load_mesh(io.BytesIO(stl_bytes), file_type="stl")
    mesh.merge_vertices()
    return mesh


class PlaceModelTests(unittest.TestCase):
    def assertBounds(self, mesh, low, high):
        np.testing.assert_allclose(mesh.bounds, [low, high], atol=1e-4)

    def test_model_on_empty_copy_is_the_placed_model(self):
        mesh = read(place_model(None, box_stl((10, 20, 30)), (5, 0, -2), (0, 0, 0)))
        self.assertBounds(mesh, (0, -10, -17), (10, 10, 13))
        self.assertAlmostEqual(mesh.volume, 6000, places=2)
        self.assertTrue(mesh.is_watertight)

    def test_rotation_turns_about_stl_origin_before_translation(self):
        model = box_stl((2, 2, 2), offset=(0, 10, 0))
        mesh = read(place_model(None, model, (100, 0, 0), (90, 0, 0)))
        self.assertBounds(mesh, (99, -1, 9), (101, 1, 11))

    def test_rotation_goes_about_x_then_y_then_z(self):
        model = box_stl((2, 2, 2), offset=(0, 10, 0))
        mesh = read(place_model(None, model, (0, 0, 0), (90, 0, 90)))
        self.assertBounds(mesh, (-1, -1, 9), (1, 1, 11))
        mesh = read(place_model(None, model, (0, 0, 0), (0, 90, 90)))
        self.assertBounds(mesh, (-11, -1, -1), (-9, 1, 1))

    def test_second_model_is_united_with_working_copy_at_its_offset(self):
        first = place_model(None, box_stl(), (0, 0, 0), (0, 0, 0))
        mesh = read(place_model(first, box_stl(), (5, 0, 0), (0, 0, 0)))
        self.assertBounds(mesh, (-5, -5, -5), (10, 5, 5))
        self.assertAlmostEqual(mesh.volume, 1500, places=2)
        self.assertTrue(mesh.is_watertight)

    def test_separate_models_stay_in_one_result(self):
        mesh = read(place_model(box_stl(), box_stl(), (30, 0, 0), (0, 0, 0)))
        self.assertBounds(mesh, (-5, -5, -5), (35, 5, 5))
        self.assertAlmostEqual(mesh.volume, 2000, places=2)

    def test_input_bytes_stay_untouched(self):
        working, model = box_stl(), box_stl((4, 4, 4))
        before = bytes(working), bytes(model)
        place_model(working, model, (3, 2, 1), (10, 20, 30))
        self.assertEqual((working, model), before)

    def test_open_model_is_placed_alone_but_cannot_be_united(self):
        alone = read(place_model(None, open_box_stl(), (1, 0, 0), (0, 0, 0)))
        self.assertBounds(alone, (-4, -5, -5), (6, 5, 5))
        with self.assertRaises(OperationError) as failure:
            place_model(box_stl(), open_box_stl(), (1, 0, 0), (0, 0, 0))
        self.assertIn("не замкнута", str(failure.exception))
        with self.assertRaises(OperationError):
            place_model(open_box_stl(), box_stl(), (1, 0, 0), (0, 0, 0))

    def test_unreadable_model_is_reported(self):
        with self.assertRaises(OperationError):
            place_model(None, b"not an stl", (0, 0, 0), (0, 0, 0))


class PlaceComponentTests(unittest.TestCase):
    def assertBounds(self, mesh, low, high):
        np.testing.assert_allclose(mesh.bounds, [low, high], atol=1e-4)

    def test_cutout_is_subtracted_and_base_is_united(self):
        floor = box_stl((20, 20, 10))
        base = box_stl((2, 2, 20))
        cutout = box_stl((6, 6, 30))
        mesh = read(place_component(floor, base, cutout, (0, 0, 0), (0, 0, 0)))
        self.assertBounds(mesh, (-10, -10, -10), (10, 10, 10))
        self.assertAlmostEqual(mesh.volume, 20 * 20 * 10 - 6 * 6 * 10 + 2 * 2 * 20, places=2)
        self.assertTrue(mesh.is_watertight)

    def test_component_on_empty_copy_is_the_placed_base_without_subtraction(self):
        mesh = read(place_component(None, box_stl((10, 20, 30)), box_stl((50, 50, 50)), (5, 0, -2), (0, 0, 0)))
        self.assertBounds(mesh, (0, -10, -17), (10, 10, 13))
        self.assertAlmostEqual(mesh.volume, 6000, places=2)
        self.assertTrue(mesh.is_watertight)

    def test_without_cutout_base_is_united_without_subtraction(self):
        mesh = read(place_component(box_stl((20, 20, 10)), box_stl((2, 2, 20)), None, (0, 0, 0), (0, 0, 0)))
        self.assertAlmostEqual(mesh.volume, 20 * 20 * 10 + 2 * 2 * 10, places=2)
        self.assertTrue(mesh.is_watertight)

    def test_placement_moves_base_and_cutout_together(self):
        floor = box_stl((40, 20, 10))
        base = box_stl((2, 2, 2), offset=(0, 4, 0))
        cutout = box_stl((4, 4, 4), offset=(0, 4, 0))
        mesh = read(place_component(floor, base, cutout, (10, 0, 0), (90, 0, 0)))
        self.assertBounds(mesh, (-20, -10, -5), (20, 10, 5))
        self.assertAlmostEqual(mesh.volume, 40 * 20 * 10 - 4 * 4 * 3 + 2 * 2 * 2, places=2)
        self.assertTrue(mesh.is_watertight)

    def test_cutout_equal_to_base_stops_before_subtraction(self):
        with self.assertRaises(OperationError) as failure:
            place_component(box_stl((20, 20, 10)), box_stl((4, 4, 4)), box_stl((4, 4, 4)), (0, 0, 0), (0, 0, 0))
        self.assertIn("совпадает с основой", str(failure.exception))

    def test_open_meshes_are_reported_instead_of_an_empty_result(self):
        floor, part = box_stl((20, 20, 10)), box_stl((2, 2, 20))
        with self.assertRaises(OperationError) as failure:
            place_component(floor, part, open_box_stl(), (0, 0, 0), (0, 0, 0))
        self.assertIn("Вычитание не удалось: модель выреза не замкнута", str(failure.exception))
        with self.assertRaises(OperationError) as failure:
            place_component(floor, open_box_stl(), None, (0, 0, 0), (0, 0, 0))
        self.assertIn("модель основы не замкнута", str(failure.exception))
        with self.assertRaises(OperationError):
            place_component(open_box_stl(), part, None, (0, 0, 0), (0, 0, 0))

    def test_cutout_swallowing_working_copy_leaves_the_base(self):
        mesh = read(place_component(box_stl((4, 4, 4)), box_stl((2, 2, 2)), box_stl((10, 10, 10)), (0, 0, 0), (0, 0, 0)))
        self.assertBounds(mesh, (-1, -1, -1), (1, 1, 1))
        self.assertTrue(mesh.is_watertight)

    def test_input_bytes_stay_untouched(self):
        working, base, cutout = box_stl((20, 20, 10)), box_stl((2, 2, 20)), box_stl((6, 6, 30))
        before = bytes(working), bytes(base), bytes(cutout)
        place_component(working, base, cutout, (3, 2, 1), (10, 20, 30))
        self.assertEqual((working, base, cutout), before)


def chamfered_volume(areas, size, height):
    """Объём тела с фаской по формуле призматоида: площади контура дна при сдвиге внутрь на size, size/2 и 0."""
    bottom, middle, top = areas
    return top * height - (top * size - size / 6 * (bottom + 4 * middle + top))


def l_plate_stl():
    long = trimesh.creation.box(extents=(20, 10, 5))
    long.apply_translation((10, 5, 0))
    wide = trimesh.creation.box(extents=(10, 20, 5))
    wide.apply_translation((5, 10, 0))
    return trimesh.boolean.union([long, wide], engine="manifold").export(file_type="stl")


def holed_plate_stl():
    plate, hole = trimesh.creation.box(extents=(20, 20, 5)), trimesh.creation.box(extents=(4, 4, 6))
    return trimesh.boolean.difference([plate, hole], engine="manifold").export(file_type="stl")


def bottom_area(mesh):
    bottom = mesh.bounds[0, 2]
    faces = (mesh.face_normals[:, 2] < -0.999) & np.isclose(mesh.triangles_center[:, 2], bottom, atol=1e-4)
    return mesh.area_faces[faces].sum()


class ChamferBottomTests(unittest.TestCase):
    def test_tile_gets_45_degree_chamfer_on_bottom_edges(self):
        mesh = read(chamfer_bottom(box_stl((152.4, 152.4, 10)), 0.5))
        self.assertTrue(mesh.is_watertight)
        np.testing.assert_allclose(mesh.bounds, [(-76.2, -76.2, -5), (76.2, 76.2, 5)], atol=1e-4)
        self.assertAlmostEqual(bottom_area(mesh), 151.4**2, delta=0.05)
        expected = chamfered_volume((151.4**2, 151.9**2, 152.4**2), 0.5, 10)
        self.assertAlmostEqual(mesh.volume, expected, delta=0.05)

    def test_geometry_above_chamfer_is_untouched(self):
        before = read(box_stl((30, 20, 10)))
        mesh = read(chamfer_bottom(box_stl((30, 20, 10)), 1))
        above = lambda m: sorted(map(tuple, np.round(m.vertices[m.vertices[:, 2] > -4 + 1e-6], 4)))
        self.assertEqual(above(mesh), above(before))

    def test_inner_corner_of_l_plate_is_chamfered_without_gap(self):
        mesh = read(chamfer_bottom(l_plate_stl(), 1))
        self.assertTrue(mesh.is_watertight)
        offset = lambda d: 2 * (20 - 2 * d) * (10 - 2 * d) - (10 - 2 * d) ** 2
        self.assertAlmostEqual(mesh.volume, chamfered_volume((offset(1), offset(0.5), offset(0)), 1, 5), places=3)

    def test_hole_in_bottom_keeps_its_edges(self):
        mesh = read(chamfer_bottom(holed_plate_stl(), 1))
        self.assertTrue(mesh.is_watertight)
        self.assertAlmostEqual(mesh.volume, chamfered_volume((18**2, 19**2, 20**2), 1, 5) - 4 * 4 * 5, places=3)

    def test_bottom_is_the_lowest_point_of_the_working_copy(self):
        mesh = read(chamfer_bottom(box_stl((10, 10, 10), offset=(0, 0, 40)), 1))
        self.assertAlmostEqual(bottom_area(mesh), 64, places=3)
        np.testing.assert_allclose(mesh.bounds[:, 2], (35, 45), atol=1e-4)

    def test_empty_working_copy_is_reported(self):
        with self.assertRaisesRegex(OperationError, "Нет геометрии для фаски"):
            chamfer_bottom(None, 0.5)

    def test_chamfer_that_does_not_fit_is_reported(self):
        with self.assertRaisesRegex(OperationError, "не меньше высоты"):
            chamfer_bottom(box_stl((10, 10, 2)), 2)
        with self.assertRaisesRegex(OperationError, "не помещается"):
            chamfer_bottom(box_stl((10, 10, 20)), 6)

    def test_open_working_copy_is_reported(self):
        with self.assertRaisesRegex(OperationError, "не замкнута"):
            chamfer_bottom(open_box_stl(), 0.5)

    def test_input_bytes_stay_untouched(self):
        working = box_stl((20, 20, 10))
        before = bytes(working)
        chamfer_bottom(working, 1)
        self.assertEqual(working, before)


# Вырез-брусок 4 × 6 × 3: устье при X = 0, ось гнезда при Y = 0, от 2 до 5 мм над дном.
SOCKET = (4, 6, 3)


def socket_stl():
    return box_stl(SOCKET, offset=(2, 0, 3.5))


class CutSideSocketsTests(unittest.TestCase):
    # Объём куба после записи в STL: координаты в нём одинарной точности.
    whole = read(box_stl((101.6, 101.6, 10))).volume

    def cut(self, per_side=4):
        return read(cut_side_sockets(box_stl((101.6, 101.6, 10)), socket_stl(), per_side))

    def inner_walls(self, mesh, normal, face, corner=-50.8):
        """Координаты вдоль стороны у вершин задних стенок гнёзд, отсчитанные от угла."""
        along = 1 - normal
        wall = mesh.vertices[np.isclose(mesh.vertices[:, normal], face)]
        return sorted({round(value - corner, 4) for value in wall[:, along]})

    def test_sockets_are_cut_per_side_on_every_side(self):
        mesh = self.cut()
        self.assertTrue(mesh.is_watertight)
        self.assertAlmostEqual(mesh.volume, self.whole - 16 * np.prod(SOCKET), places=3)
        np.testing.assert_allclose(mesh.bounds, [(-50.8, -50.8, -5), (50.8, 50.8, 5)], atol=1e-6)
        centres = [12.7 + 25.4 * k for k in range(4)]
        expected = sorted(round(c + d, 4) for c in centres for d in (-3, 3))
        for normal, face in ((0, -46.8), (0, 46.8), (1, -46.8), (1, 46.8)):
            with self.subTest(normal=normal, face=face):
                self.assertEqual(self.inner_walls(mesh, normal, face), expected)
        heights = mesh.vertices[np.isclose(mesh.vertices[:, 0], -46.8), 2]
        self.assertEqual(sorted({round(z, 4) for z in heights}), [-3, 0])

    def test_socket_count_follows_per_side(self):
        for per_side, count in ((1, 4), (2, 8), (6, 24)):
            with self.subTest(per_side=per_side):
                mesh = self.cut(per_side=per_side)
                self.assertTrue(mesh.is_watertight)
                self.assertAlmostEqual(mesh.volume, self.whole - count * np.prod(SOCKET), places=3)

    def test_each_side_is_split_by_its_own_length(self):
        working = box_stl((100, 50, 10))
        mesh = read(cut_side_sockets(working, socket_stl(), 2))
        self.assertAlmostEqual(mesh.volume, read(working).volume - 8 * np.prod(SOCKET), places=3)
        self.assertEqual(self.inner_walls(mesh, 1, -21, corner=-50), [22, 28, 72, 78])
        self.assertEqual(self.inner_walls(mesh, 0, -46, corner=-25), [9.5, 15.5, 34.5, 40.5])

    def test_neighbours_on_a_side_must_not_overlap(self):
        with self.assertRaises(OperationError) as failure:
            self.cut(per_side=17)
        self.assertIn("Вырезы пересекаются на стороне −X", str(failure.exception))

    def test_sockets_at_a_corner_must_not_overlap(self):
        wide = box_stl((4, 20, 3), offset=(2, 0, 3.5))
        with self.assertRaises(OperationError) as failure:
            cut_side_sockets(box_stl((25.4, 25.4, 10)), wide, 1)
        self.assertIn("Вырезы пересекаются в углу −X и −Y", str(failure.exception))

    def test_cutter_as_deep_as_half_the_model_is_reported(self):
        with self.assertRaises(OperationError) as failure:
            cut_side_sockets(box_stl((25.4, 50.8, 10)), box_stl((13, 6, 3), offset=(6.5, 0, 3.5)), 1)
        self.assertIn("Глубина выреза 13 мм", str(failure.exception))

    def test_empty_working_copy_is_reported(self):
        with self.assertRaises(OperationError) as failure:
            cut_side_sockets(None, socket_stl(), 2)
        self.assertIn("Нет геометрии для гнёзд", str(failure.exception))

    def test_open_cutter_is_reported(self):
        with self.assertRaises(OperationError) as failure:
            cut_side_sockets(box_stl((101.6, 101.6, 10)), open_box_stl(), 2)
        self.assertIn("модель выреза не замкнута", str(failure.exception))

    def test_input_bytes_stay_untouched(self):
        working, cutter = box_stl((50.8, 50.8, 10)), socket_stl()
        before = bytes(working), bytes(cutter)
        cut_side_sockets(working, cutter, 2)
        self.assertEqual((working, cutter), before)
