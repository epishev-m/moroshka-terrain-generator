import io
import unittest

import numpy as np
import trimesh

from geometry import OperationError, place_model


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
