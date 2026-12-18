import unittest

from floor_coupon import coupon
from floor_tile import tile


class CouponTest(unittest.TestCase):
    def test_flat_tile(self):
        socket = dict(bottom_mm=1, height_mm=3, depth_half_width_mm=[[0, 2], [4, 2]])
        profile = dict(size_mm=[30, 30, 6], edge_centers_mm=[8, 21])
        body = tile(profile, socket)
        self.assertAlmostEqual(body.Volume(), 30 * 30 * 6 - 8 * 4 * 4 * 3)
        for u in profile["edge_centers_mm"]:
            for x, y in [(1, u), (29, u), (u, 1), (u, 29)]:
                self.assertFalse(body.isInside((x, y, 2)))
                self.assertTrue(body.isInside((x, y, 5)))
        for centers in [[3], [8, 9], [1]]:
            with self.assertRaises(ValueError):
                tile(dict(profile, edge_centers_mm=centers), socket)

    def test_synthetic_stepped_socket(self):
        body = coupon(dict(size_mm=[10, 12, 8], bottom_mm=2, height_mm=3,
                           depth_half_width_mm=[[0, 3], [2, 3], [2, 2], [6, 2]]))
        self.assertAlmostEqual(body.Volume(), 960 - (12 + 16) * 3)
        for y in (-2.5, 2.5):
            self.assertFalse(body.isInside((1, y, 3)))
            self.assertTrue(body.isInside((3, y, 3)))
        for point in [(1, 0, 1), (1, 0, 6), (7, 0, 3)]:
            self.assertTrue(body.isInside(point))
