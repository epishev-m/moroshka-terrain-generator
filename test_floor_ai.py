import unittest
from unittest.mock import patch

import numpy as np

import floor_ai as ai
import floor_surface


class FloorAITest(unittest.TestCase):
    def test_suggest_prompt(self):
        with patch.object(ai.flow,'ask',return_value={'prompt':' Рельеф шлюза '}) as ask:
            self.assertEqual(ai.suggest_prompt(''),'Рельеф шлюза')
            ai.suggest_prompt('Космопорт')
            self.assertIn('Космопорт',ask.call_args.args[0])
            self.assertEqual(ask.call_args.kwargs['schema']['required'],['prompt'])
            for bad in [{},{'prompt':' '},{'prompt':42}]:
                ask.return_value=bad
                with self.assertRaises(ValueError):
                    ai.suggest_prompt('')
    def test_layers(self):
        disc = dict(kind='disc',x=25,y=25,w=20,h=20,angle=0,rise=0)
        groove = dict(disc,kind='plate',w=30,h=3,angle=45,rise=4)
        recipe = dict(background=2,elements=[disc,groove])
        triangles = ai.generate(recipe)
        np.testing.assert_array_equal(triangles,ai.generate(recipe))
        obj = floor_surface.solid(triangles)
        self.assertAlmostEqual(obj.bounding_box()[5],9.748,places=5)
        self.assertEqual(len(obj.slice(9).decompose()),2)
        self.assertEqual(len(obj.slice(5).decompose()),1)

    def test_motifs(self):
        elements = [dict(kind=k,w=7,h=10,x=5+i%4*12,y=10+25*(i//4),angle=i*15,rise=0)
                    for i,k in enumerate(ai.KINDS)]
        tri = ai.generate(dict(background=2.5,elements=elements))
        self.assertEqual(len(floor_surface.solid(tri).decompose()),1)

    def test_invalid_recipe(self):
        item = dict(kind='plate',x=15,y=25,w=20,h=20,angle=0,rise=0)
        for bad in [dict(kind='script'),dict(code='test'),dict(rise=10),dict(w=True),
                    dict(angle=float('nan')),dict(x='1+1')]:
            with self.assertRaises(ValueError):
                ai.generate(dict(background=2,elements=[{**item,**bad}]))

    def test_prompt(self):
        with patch.object(ai.flow,'ask',return_value={}) as ask:
            with self.assertRaises(ValueError):
                ai.design('  ')
            ai.design('Диагональная решётка')
            ask.assert_called_once()
            self.assertIn('Диагональная решётка',ask.call_args.args[0])
            self.assertIn('background',ask.call_args.kwargs['schema']['required'])
