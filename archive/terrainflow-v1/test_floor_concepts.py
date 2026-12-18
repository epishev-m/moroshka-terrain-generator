import base64
import unittest
from unittest.mock import patch

import numpy as np

import floor_concepts as fc
from floor_surface import solid


def sample(x):
    return dict(layers=[
        dict(depth=2,width=0,points=[1,4,36,4,46,16,40,44,5,39]),
        dict(depth=1,width=14,points=[x,21]),
        dict(depth=3,width=2,points=[0,25,10,26,22,32,50,32]),
        dict(depth=.3,width=-3,points=[7,8,33,8,32,38])])


class Concepts(unittest.TestCase):
    def test_create(self):
        recipes=[sample(x) for x in (11,18,24,31)]
        with patch.object(fc,'ask_json',return_value=dict(concepts=recipes)) as ask:
            cards=fc.create('Industrial deck')
            ask.assert_called_once()
            self.assertIn('Industrial deck',ask.call_args.args[0])
        self.assertEqual(len(cards),4)
        for card in cards:
            self.assertTrue(base64.b64decode(card['preview']).startswith(b'\x89PNG'))
            tri=fc.generate(card['recipe'])
            obj=solid(tri)
            self.assertEqual(len(obj.decompose()),1)
            np.testing.assert_allclose(obj.bounding_box(),[0,0,0,50,50,9.748])
            self.assertAlmostEqual(obj.slice(5).area(),2500)
            self.assertLess(obj.slice(9).area(),2400)

    def test_invalid(self):
        for bad in [dict(points=[1]),dict(points=[True,4]),dict(depth=10),dict(code='pass')]:
            recipe=sample(11)
            recipe['layers'][0].update(bad)
            with self.assertRaises(ValueError):
                fc.generate(recipe)
        with patch.object(fc,'ask_json',return_value=dict(concepts=[])):
            with self.assertRaises(ValueError):
                fc.create('Deck')
