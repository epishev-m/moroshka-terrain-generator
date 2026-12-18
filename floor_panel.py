"""Reproducible reliefs for the custom STL library, in millimetres."""
import json
import random
from pathlib import Path
from tempfile import TemporaryDirectory

from manifold3d import CrossSection, Manifold

import floor_library
import floor_surface
from geometry import require


def generate(seed, depth, style):
    require(type(seed) is int and 0 <= seed <= 999999, 'Номер варианта от 0 до 999999')
    require(type(depth) is int and 0 < depth/10 < 9.748, 'Глубина должна помещаться в толщину плитки')
    require(type(style) is int and 0 <= style <= 3, 'Неизвестный тип панели')
    rng = random.Random(seed)
    top = 1.748 if depth/10 < 1.748 else 9.748
    floor = top - depth / 10
    body = Manifold.cube((50, 50, floor))
    split = rng.randint(18, 32)
    for x, w in [(0, split), (split, 50-split)]:
        seam = rng.randint(17, 33)
        for y, h in [(0, seam), (seam, 50-seam)]:
            a, b = w/2-.6, h/2-.6
            c = rng.choice([1.5, 2.5, 3.5])
            outline = [(-a+c,-b),(a-c,-b),(a,-b+c),(a,b-c),
                       (a-c,b),(-a+c,b),(-a,b-c),(-a,-b+c)]
            overlap = min(.1,floor/2)
            plate = CrossSection([outline]).extrude(top-floor+overlap).translate((0,0,floor-overlap))
            def disk(radius, sides=32):
                return Manifold.cylinder(10, radius, circular_segments=sides).translate((0,0,floor))

            # Recessed hex fasteners keep the top plane unchanged.
            seat = disk(1.45) - disk(.85, 6)
            for dx in (-1, 1):
                for dy in (-1, 1):
                    plate -= seat.translate((dx*(a-3.3), dy*(b-3.3), 0))
            kind = style or rng.randint(1, 3)
            if kind == 1:
                for sign in (-1, 1):
                    plate -= Manifold.cube((1.1, 2*b-4, 10)).translate((sign*1.6-.55, 2-b, floor))
            elif kind == 2:
                count = int((b-2)//2)
                for j in range(-count, count+1):
                    plate -= Manifold.cube((2*a-10.6, 1, 10)).translate((5.3-a, 2*j-.5, floor))
            else:
                radius = min(a,b)-4
                plate -= disk(radius) - disk(radius-1)
                plate -= Manifold.cube((radius, 1.2, 10)).translate((-radius/2,-.6,floor))
            body += plate.translate((x+w/2, y+h/2, 0))
    return floor_surface.stl_triangles(body.simplify(.00001))


def save(root, params, triangles):
    _, items = floor_library.assets(root)
    folder = root/'decor'/'custom'
    folder.mkdir(parents=True, exist_ok=True)
    reserved = {p.stem.split('_')[0] for p in folder.glob('*.json')}
    number = next((i for i in range(100, 1000000) if i not in items and str(i) not in reserved), None)
    require(number is not None, 'Нет свободных номеров декора')
    name = f'ИИ_{number}' if 'recipe' in params or 'concept' in params else 'Панель_{style}_{seed}_{depth}'.format(**params)
    dest = folder/f'{number}_{name}.stl'
    with TemporaryDirectory(dir=folder) as tmp:
        path = Path(tmp)/dest.name
        floor_surface.write_stl(path, triangles)
        obj = floor_library.load_asset(number, path)
        preview = floor_library.preview(number, name, obj)
        with dest.with_suffix('.json').open('x', encoding='utf8') as file:
            json.dump(dict(version=1, **params), file)
        path.rename(dest)
    return preview
