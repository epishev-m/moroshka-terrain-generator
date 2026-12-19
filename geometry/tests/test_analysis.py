import struct
import unittest

import numpy as np
import trimesh

from geometry import GeometryError, analyze, passed_checks, warning_text


def stl(mesh):
    return mesh.export(file_type="stl")


def box(extents=(10, 10, 10), offset=(0, 0, 0)):
    mesh = trimesh.creation.box(extents=extents)
    mesh.apply_translation(offset)
    return mesh


def codes(report):
    return [warning.code for warning in report.warnings]


class MeasureTests(unittest.TestCase):
    def test_clean_box_has_size_and_no_warnings(self):
        report = analyze(stl(box((49.8, 49.8, 5))))
        self.assertEqual(report.warnings, ())
        self.assertEqual(report.triangle_count, 12)
        np.testing.assert_allclose(report.size_mm, (49.8, 49.8, 5), atol=1e-4)

    def test_size_is_measured_along_original_axes(self):
        """Повёрнутая и смещённая модель: габариты по осям файла, без выравнивания."""
        mesh = box((30, 10, 4))
        mesh.apply_transform(trimesh.transformations.rotation_matrix(np.pi / 2, (0, 0, 1)))
        mesh.apply_translation((120, -40, 7))
        np.testing.assert_allclose(analyze(stl(mesh)).size_mm, (10, 30, 4), atol=1e-4)

    def test_ascii_stl_is_read(self):
        report = analyze(box().export(file_type="stl_ascii").encode())
        self.assertEqual((report.triangle_count, report.warnings), (12, ()))

    def test_report_is_json_ready(self):
        mesh = box()
        mesh.update_faces(np.arange(len(mesh.faces)) != 0)
        data = analyze(stl(mesh)).to_dict()
        self.assertEqual(data["triangle_count"], 11)
        self.assertEqual(data["warnings"], [{"code": "open_surface", "count": 3}])
        self.assertIn("3", warning_text(**data["warnings"][0]))

    def test_passed_checks_leave_out_the_failed_one(self):
        mesh = box()
        mesh.update_faces(np.arange(len(mesh.faces)) != 0)
        self.assertEqual(len(passed_checks(analyze(stl(box())).warnings)), 4)
        self.assertNotIn("Замкнутая поверхность", passed_checks(analyze(stl(mesh)).warnings))


class RejectTests(unittest.TestCase):
    def assert_rejected(self, data, code):
        with self.assertRaises(GeometryError) as rejected:
            analyze(data)
        self.assertEqual(rejected.exception.code, code)
        self.assertTrue(rejected.exception.message)

    def test_unreadable(self):
        whole = stl(box())
        for data in (b"", b"not an stl at all", bytes(range(256)) * 10, whole[:-20]):
            with self.subTest(data[:12]):
                self.assert_rejected(data, GeometryError.UNREADABLE)

    def test_no_geometry(self):
        binary = b"\0" * 80 + struct.pack("<I", 0)
        for data in (binary, b"solid empty\nendsolid empty\n"):
            with self.subTest(data[-12:]):
                self.assert_rejected(data, GeometryError.EMPTY)


class WarningTests(unittest.TestCase):
    def test_open_surface(self):
        mesh = box()
        mesh.update_faces(np.arange(len(mesh.faces)) >= 2)
        self.assertEqual(codes(analyze(stl(mesh))), ["open_surface"])

    def test_self_intersections(self):
        mesh = trimesh.util.concatenate([box(), box(offset=(4, 4, 4))])
        self.assertEqual(codes(analyze(stl(mesh))), ["self_intersections", "disconnected_parts"])

    def test_inverted_normals(self):
        mesh = box()
        mesh.invert()
        self.assertEqual(codes(analyze(stl(mesh))), ["normals"])

    def test_inconsistent_winding(self):
        mesh = box()
        faces = mesh.faces.copy()
        faces[0] = faces[0][::-1]
        self.assertEqual(codes(analyze(stl(trimesh.Trimesh(mesh.vertices, faces, process=False)))), ["normals"])

    def test_disconnected_parts(self):
        mesh = trimesh.util.concatenate([box(), box(offset=(30, 0, 0)), box(offset=(0, 30, 0))])
        report = analyze(stl(mesh))
        self.assertEqual(report.warnings[0].count, 3)
        self.assertEqual(codes(report), ["disconnected_parts"])

    def test_inverted_part_next_to_a_correct_one(self):
        flipped = box(offset=(30, 0, 0))
        flipped.invert()
        mesh = trimesh.util.concatenate([box((20, 20, 20)), flipped])
        self.assertEqual(codes(analyze(stl(mesh))), ["normals", "disconnected_parts"])

    def test_inner_cavity_is_not_a_normals_problem(self):
        cavity = box((4, 4, 4))
        cavity.invert()
        mesh = trimesh.util.concatenate([box((20, 20, 20)), cavity])
        self.assertEqual(codes(analyze(stl(mesh))), ["disconnected_parts"])
