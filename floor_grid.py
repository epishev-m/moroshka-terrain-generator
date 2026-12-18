"""Cell-based floor blanks. Recipe rows run north to south."""
import math
import cadquery as cq

from floor_coupon import socket_tool
from geometry import box, require
from floor_surface import FIRST

GRID_SOCKET_MM = 25.4


# Existing plate/armor/rib shapes. Local centre offsets, width, length,
# corner cut and fraction of the available relief. IDs are stable in recipes.
PATTERNS = [
    [],
    [[0, 0, 47, 47, 6, 1]],
    [[0, y, 46, 4, 1, 1] for y in range(-20, 21, 5)],
    [[x, 0, 4, 46, 1, 1] for x in range(-20, 21, 5)],
]


def decor_map(rows, decor):
    if decor is None:
        return [[0 for _ in row] for row in rows]
    require(isinstance(decor, list) and len(decor) == len(rows) and all(
        isinstance(line, list) and len(line) == len(row) and all(
            type(k) is int and (0 <= k < FIRST+9 or 100 <= k <= 999999) and (on or k == 0)
            for k, on in zip(line, row)) for line, row in zip(decor, rows)),
        'Проверьте размер карты декора, номера рисунков и пустые клетки')
    return decor


def decorate_floor(body, data, decor):
    if not any(map(any, decor)):
        return body
    p, h, rise = data['pitch_mm'], data['height_mm'], data['relief_allowance_mm']
    parts = []
    for y, row in enumerate(reversed(decor)):
        for x, kind in enumerate(row):
            if kind >= FIRST:
                continue  # Applied after STL tessellation.
            for dx, dy, w, length, corner, fraction in PATTERNS[kind]:
                require(max(abs(dx)*2+w, abs(dy)*2+length) < p and rise > 0,
                        'Декор выходит за пределы клетки')
                parts.append(box((x+.5)*p+dx, (y+.5)*p+dy, w, length,
                                 h, rise*fraction, corner))
    return body.fuse(*parts).clean() if parts else body


def layout(size, shape):
    if size is not None:
        w, h = size
        require(1 <= w <= 3 and 1 <= h <= 3, 'A1 mini: 1-3 клетки по каждой оси')
        rows = [[1] * w for _ in range(h)]
    else:
        require(set(shape) <= set('Xx./'), 'Используйте X для клетки, . для пустоты и / между рядами')
        rows = [[int(c != '.') for c in line] for line in shape.split('/')]
    return rows


def recipe(base, socket, size, shape):
    pitch = 50.8
    rows = layout(size, shape)
    # User-defined central slot for the new grid system.
    return dict(rows=rows, pitch_mm=pitch, height_mm=base['size_mm'][2],
                relief_allowance_mm=base['relief_allowance_mm'], offsets_mm=[GRID_SOCKET_MM],
                socket={k: socket[k] for k in ('bottom_mm','height_mm','depth_half_width_mm')})


def cells_of(rows, pitch):
    require(rows and rows[0] and 0 < pitch and max(len(rows), len(rows[0])) * pitch <= 180,
            'Пустая сетка или превышен стол A1 mini 180 мм')
    require(all(len(row) == len(rows[0]) and all(v in (0, 1) for v in row) for row in rows),
            'Ряды должны быть одной длины и состоять из 0 и 1')
    cells = {(x, y) for y, row in enumerate(reversed(rows)) for x, v in enumerate(row) if v}
    require(any(rows[0]) and any(rows[-1]) and any(r[0] for r in rows) and any(r[-1] for r in rows),
            'Уберите пустые крайние строки и столбцы')
    seen = set()
    todo = [min(cells)]
    while todo:
        x, y = todo.pop()
        if (x, y) in seen:
            continue
        seen.add((x, y))
        adjacent = {(x-1,y), (x+1,y), (x,y-1), (x,y+1)}
        todo.extend((adjacent & cells) - seen)
        for dx in (-1, 1):
            for dy in (-1, 1):
                require((x+dx,y+dy) not in cells or (x+dx,y) in cells or (x,y+dy) in cells,
                        'Клетки касаются только углами')
    require(seen == cells, 'Все клетки должны соединяться сторонами')
    return sorted(cells)


def build(data):
    p, h = data['pitch_mm'], data['height_mm']
    cells = cells_of(data['rows'], p)
    decor = decor_map(data['rows'], data.get('decor'))
    block = cq.Workplane('XY').box(p, p, h, centered=False).val()
    blocks = [block.translate((x*p, y*p, 0)) for x, y in cells]
    body = blocks[0].fuse(*blocks[1:]).clean() if len(blocks) > 1 else blocks[0]
    tool = socket_tool(data['socket'], (p, p, h))
    removed = block.intersect(tool.translate((0, p/2, 0))).Volume()
    # B2 has one top socket on each side, aligned with the central slot.
    top = {tuple(rc) for rc in data.get('top_ports', [])}
    tools = []
    for angle, dx, dy in [(0,-1,0), (90,0,-1), (180,1,0), (270,0,1)]:
        rotated = tool.rotate((0,0,0), (0,0,1), angle)
        for x, y in cells:
            if (x+dx, y+dy) in cells:
                continue
            row = len(decor)-1-y
            has_top = decor[row][x] == 8 or (row,x) in top
            for u in data['offsets_mm']:
                if has_top and u == GRID_SOCKET_MM:
                    continue
                require(0 < u < p, 'Гнездо вне клетки')
                tx = (x + max(dx, 0))*p + abs(dy)*u
                ty = (y + max(dy, 0))*p + abs(dx)*u
                tools.append(rotated.translate((tx, ty, 0)))
    result = body.cut(*tools) if tools else body
    require(math.isclose(len(cells)*p*p*h - result.Volume(), removed*len(tools), abs_tol=1e-5),
            'Пересечение гнёзд или выход за край')
    return decorate_floor(result, data, decor), len(tools)
