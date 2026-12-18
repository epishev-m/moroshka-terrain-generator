import unittest

from floor_grid import build, cells_of, layout


class FloorGridTest(unittest.TestCase):
    def test_single_socket_per_exposed_edge(self):
        from floor_grid import recipe
        base=dict(size_mm=[152.4,152.4,8],relief_allowance_mm=1.748,
                  edge_centers_mm=[10,40,60.8,90.8,111.6,141.6])
        socket=dict(bottom_mm=1,height_mm=3,depth_half_width_mm=[[0,1],[3,1]])
        data=recipe(base,socket,None,'X')
        body,count=build(data)
        self.assertEqual(count,4)
        self.assertEqual(build(dict(data,decor=[[8]]))[1],0)
        pair=dict(data,rows=[[1],[1]],top_ports=[[0,0]])
        model,n=build(pair)
        self.assertEqual(n,3)
        self.assertTrue(model.isInside((1,76.2,2)))
        self.assertFalse(model.isInside((1,25.4,2)))
        self.assertEqual(build(dict(data,decor=[[8]],offsets_mm=[12.7,38.1]))[1],8)
        for edge in (1,49.8):
            for x,y in [(edge,25.4),(25.4,edge)]:
                self.assertFalse(body.isInside((x,y,2)))
            for x,y in [(edge,12.7),(38.1,edge)]:
                self.assertTrue(body.isInside((x,y,2)))
        self.assertEqual(build(recipe(base,socket,None,'XXX/X.X/XXX'))[1],16)

    def test_custom_library(self):
        import tempfile
        from pathlib import Path
        import floor_library as library
        import geometry
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root/'decor/custom/123_Hatch.stl'
            path.parent.mkdir(parents=True)
            geometry.box(4,5,20,20,1,1.25).exportStl(str(path))
            recipe = dict(decor=[[123]])
            models = library.resolve(root,recipe,True)
            self.assertEqual(library.previews(root)[0]['name'],'Hatch')
            for value, expected in zip(models[123].bounding_box(),(15.4,15.4,8.,35.4,35.4,9.25)):
                self.assertAlmostEqual(value,expected)
            dest = root/'tile.stl'
            geometry.box(25.4,25.4,50.8,50.8,0,8).exportStl(str(dest))
            qa = {}
            library.fs.apply_surface(models,dest,recipe['decor'],qa)
            self.assertEqual(qa['size_mm'],[50.8,50.8,9.25])
            geometry.box(4,5,20,20,1,1).exportStl(str(path))
            with self.assertRaises(ValueError):
                library.resolve(root,recipe,False)
            geometry.box(4,5,20,20,1,10).exportStl(str(path))
            with self.assertRaises(ValueError):
                library.resolve(root,recipe,True)

    def test_stl_edge_orientation(self):
        import numpy as np
        from floor_surface import Manifold, check_edges, stl_triangles
        cube = Manifold.cube((2,2,2))
        faces = cube.to_mesh().tri_verts.copy()
        check_edges(faces)
        with self.assertRaises(ValueError):
            check_edges(np.vstack([faces, faces]))
        faces[0] = faces[0, ::-1]
        with self.assertRaises(ValueError):
            check_edges(faces)
        pair = Manifold.compose([cube, cube.translate((2,2,0))])
        triangles = stl_triangles(pair)
        vertices, ids = np.unique(triangles.reshape(-1,3), axis=0, return_inverse=True)
        self.assertEqual(len(vertices),16)
        check_edges(ids.reshape(-1,3))

    def test_side_recess_retains_internal_rib(self):
        from floor_surface import Manifold, decorative_recesses, SIDE_CELLS, P
        cube = Manifold.cube
        blank = cube((P,P,9.748))
        pocket = cube((6,12,4)).translate((3,19,6.618))
        rib = cube((2,6,1)).translate((5,22,6.618))
        underside = cube((6,12,8.02)).translate((42,19,0))
        cell = (blank - pocket - underside) + rib
        for i in SIDE_CELLS:
            obj = cell.translate((P*(i%3),P*(2-i//3),0))
            cuts = decorative_recesses(obj,i)
            self.assertEqual(len(cuts),1)
            self.assertAlmostEqual(cuts[0].volume(),6*12*(8.05-6.618)-2*6)

    def test_local_center(self):
        import tempfile
        from pathlib import Path
        import cadquery as cq
        import floor_surface as surface
        import geometry
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = surface.source(root)
            source.parent.mkdir(parents=True)
            block = cq.Workplane('XY').box(152.4,152.4,9.748,centered=False).val()
            for offset in (55.8,96.6):
                for x,y in [(76.2,offset),(offset,76.2)]:
                    block = block.cut(geometry.box(x,y,4,4,1.73,9))
            for x in (71,76,81):
                block = block.cut(geometry.box(x,76,2,12,5.582,5))
            block.exportStl(str(source))
            import floor_library as library
            library.extract(root)
            source.rename(root/'offline.stl')
            self.assertEqual(len(library.previews(root)),9)
            dest=root/'tile.stl'
            geometry.box(25.4,25.4,50.8,50.8,0,8).exportStl(str(dest))
            qa={}
            models = library.resolve(root,dict(decor=[[8]]),True)
            surface.apply_surface(models,dest,[[8]],qa)
            result=surface.solid(surface.stl(dest))
            self.assertEqual(qa['top_sockets'],4)
            for z in (2,5.581):
                self.assertEqual(len(result.slice(z).to_polygons()),5)
            for z in (5.583,7.99,8.01,9.5):
                self.assertEqual(len(result.slice(z).to_polygons()),8)
            self.assertEqual(len(result.slice(1).to_polygons()),1)

    def test_decor(self):
        data = dict(rows=[[1,0],[1,1]], pitch_mm=50.8, height_mm=8,
                    relief_allowance_mm=1.748, offsets_mm=[10,40],
                    socket=dict(bottom_mm=1, height_mm=3, depth_half_width_mm=[[0,1],[3,1]]))
        with self.assertRaises(ValueError):
            build(dict(data, decor=[[1,1],[2,3]]))
        body, count = build(dict(data, decor=[[1,0],[2,3]]))
        self.assertEqual(count, 16)
        self.assertAlmostEqual(body.BoundingBox().zmax, 9.748)
        self.assertTrue(body.isInside((25,78.7,9)))
        self.assertFalse(body.isInside((25,27.9,9)))
        self.assertTrue(body.isInside((76.2,27.9,9)))
        self.assertFalse(body.isInside((78.7,25,9)))
        self.assertFalse(body.isInside((1,10,2)))

    def test_corner(self):
        body, count = build(dict(rows=layout(None, 'X./XX'), pitch_mm=20, height_mm=6,
                                 offsets_mm=[5, 15], socket=dict(bottom_mm=1, height_mm=3,
                                 depth_half_width_mm=[[0, 1], [3, 1]])))
        self.assertEqual(count, 16)
        self.assertTrue(body.isValid())
        self.assertAlmostEqual(body.Volume(), 3*20*20*6 - 16*3*2*3)
        for point in [(30,30,1), (19,25,2), (25,19,2), (1,5,2)]:
            self.assertFalse(body.isInside(point))
        for point in [(19,5,2), (5,19,2), (19,25,5)]:
            self.assertTrue(body.isInside(point))

    def test_layout(self):
        self.assertEqual(layout((2,1), None), [[1,1]])
        self.assertEqual(len(cells_of(layout(None, 'XXX/X.X/XXX'), 50)), 8)
        for shape in ['X./.X', 'X.X', 'XXXX', 'XX/X', 'XA', '...', 'X./X.', 'XXX/X.X/XX.']:
            with self.subTest(shape=shape), self.assertRaises(ValueError):
                cells_of(layout(None, shape), 50)
