import unittest
import tempfile
from pathlib import Path
import numpy as np
import floor_panel
import floor_surface


class PanelTest(unittest.TestCase):
    def test_deep_panel_preserves_ports(self):
        cube = floor_surface.Manifold.cube
        socket = cube((10,8,5.4)).translate((10,0,1.4))
        blank = cube((50.8,50.8,8)) - socket
        top = cube((10,4,9)).translate((20,3,1.73))
        sample = cube((50.8,50.8,9.748)) - top
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root/'tile.stl'
            floor_surface.write_stl(path,floor_surface.stl_triangles(blank))
            params = dict(seed=432,depth=55,style=1)
            k = floor_panel.save(root,params,floor_panel.generate(**params))['id']
            models = floor_panel.floor_library.resolve(root,dict(decor=[[k]]),True)
            models[8] = sample
            qa = {}
            floor_surface.apply_surface(models,path,[[k]],qa,[[0,0]])
            result = floor_surface.solid(floor_surface.stl(path))
            self.assertLess((result ^ socket).volume(),.0001)
            self.assertLess((result ^ top).volume(),.0001)
            self.assertGreater((blank - result - top).volume(),1)
            self.assertEqual(qa['size_mm'],[50.8,50.8,9.748])

    def test_styles(self):
        for style in range(4):
            for depth in (4,14):
                with self.subTest(style=style, depth=depth):
                    tri = floor_panel.generate(123, depth, style)
                    np.testing.assert_allclose(tri.max((0,1)), [50,50,1.748])
                    np.testing.assert_allclose(tri.min((0,1)), [0,0,0])
                    self.assertTrue(np.isclose(tri[:,:,2],1.748-depth/10).any())
                    self.assertEqual(len(floor_surface.solid(tri).decompose()),1)

    def test_repeatable(self):
        t = floor_panel.generate(42,10,0)
        np.testing.assert_array_equal(t, floor_panel.generate(42,10,0))
        self.assertFalse(np.array_equal(t, floor_panel.generate(43,10,0)))
