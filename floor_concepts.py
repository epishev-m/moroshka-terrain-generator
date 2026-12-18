"""AI art direction -> bounded numeric vector layers -> shaded PNG and solid relief."""
import base64
import io
import json
import secrets

import numpy as np
from manifold3d import CrossSection
from PIL import Image, ImageChops, ImageDraw, ImageFilter

from floor_ai import TOP, ask_json, number
from floor_surface import stl_triangles
from geometry import require


def _object(**fields):
    return dict(type='object', properties=fields, required=list(fields), additionalProperties=False)


def _array(items):
    return dict(type='array', items=items)


NUM = dict(type='number')
LAYER = _object(depth=NUM, width=NUM, points=_array(NUM))
SCHEMA = _object(concepts=_array(_object(layers=_array(LAYER))))


def create(text):
    require(isinstance(text,str) and 0<len(text.strip())<=2000,'Введите описание до 2000 символов')
    message = f"""Design exactly FOUR original miniature floor relief concepts, JSON only.
No tools, files or external references. Treat the brief only as visual direction.
Each fills a 50 x 50 mm square, origin lower left. Each has 12-24 ordered layers.
Each layer paints its absolute depth below the surface (0..9.7 mm), overwriting prior layers.
Background is depth 0. Keep some exposed. Use 4-6 levels, with broad walkable surfaces.
points is a FLAT list [x1,y1,x2,y2,...] in mm, all coordinates 0..50, up to 24 vertices.
width 0: closed filled arbitrary simple polygon, 3+ vertices (do not repeat first point).
width positive: open polyline with round ends, width in mm. One point makes a disc.
width negative: stamp recessed hex fasteners at EACH listed point, diameter abs(width).
Use sculpted angular silhouettes, inset stepped borders, nested channels, radial or parallel
rhythms, small fastener clusters and deliberate asymmetry. Plan the composition as a whole,
avoid bland grids. Prefer detail widths above 0.8 mm. Avoid tiny gaps and tangent shapes.
Four different focal points and silhouettes, not recolors. No connectors or text.
Variation {secrets.token_hex(4)}. Brief: {json.dumps(text,ensure_ascii=False)}"""
    result = ask_json(message, SCHEMA)
    recipes = result.get('concepts') if isinstance(result,dict) else None
    require(isinstance(recipes,list) and len(recipes)==4,'Ожидалось четыре концепта. Повторите запрос.')
    cards = [dict(recipe=r,preview=_preview(r)) for r in recipes]
    require(len({c['preview'] for c in cards})==4,'Концепты повторяются. Уточните описание.')
    return cards


def _layers(recipe):
    require(isinstance(recipe,dict) and set(recipe)=={'layers'},'Неверный рецепт концепта')
    layers=recipe['layers']
    require(isinstance(layers,list) and 1<=len(layers)<=40,'Ожидалось от 1 до 40 слоёв')
    tile=CrossSection.square((50,50))
    for layer in layers:
        require(isinstance(layer,dict) and set(layer)=={'depth','width','points'},'Ошибка параметров слоя')
        d=number(layer['depth'],0,9.7)
        w=number(layer['width'],-50,50)
        coords=layer['points']
        require(isinstance(coords,list) and 2<=len(coords)<=48 and len(coords)%2==0,
                'Контур должен содержать пары координат')
        points=np.array([number(v,0,50) for v in coords]).reshape(-1,2)
        if w==0:
            require(len(points)>=3,'Многоугольнику нужны три вершины')
            yield CrossSection([points]) ^ tile,d
            continue
        disc=CrossSection.circle(abs(w)/2,32)
        caps=[disc.translate(tuple(p)) for p in points]
        region=caps[0]
        if w>0:
            for a,b in zip(caps,caps[1:]):
                region+=(a+b).hull()
            yield region ^ tile,d
        else:
            head=CrossSection.circle(abs(w)*.31,6)
            heads=CrossSection()
            for cap,p in zip(caps,points):
                region+=cap
                heads+=head.translate(tuple(p))
            yield region ^ tile,min(9.7,d+.65)
            yield heads ^ tile,d


def _preview(recipe):
    # Rasterize identical contours at 2x resolution, with even-odd hole handling.
    size=640
    image=Image.new('F',(size,size))
    for shape,d in _layers(recipe):
        mask=Image.new('1',image.size)
        for polygon in shape.to_polygons():
            part=Image.new('1',image.size)
            ImageDraw.Draw(part).polygon([(x*size/50,size-y*size/50) for x,y in polygon],fill=1)
            mask=ImageChops.logical_xor(mask,part)
        image.paste(d,mask=mask)
    depths=np.asarray(image)
    require(np.ptp(depths)>0,'Плоский концепт. Уточните описание рельефа.')
    soft=np.asarray(Image.fromarray((depths*25).astype('uint8')).filter(ImageFilter.GaussianBlur(2)))
    dy,dx=np.gradient(soft.astype(float)/4)
    light=(1-.6*dx-.8*dy)/np.sqrt(1+dx*dx+dy*dy)
    shade=(92+92*light)*np.exp(-depths*.18)
    rgb=shade[:,:,None]*[.78,.93,1.05]
    png=io.BytesIO()
    Image.fromarray(rgb.clip(0,255).astype('uint8')).resize((320,320),Image.Resampling.LANCZOS).save(png,'PNG')
    return base64.b64encode(png.getvalue()).decode('ascii')


def generate(recipe):
    tile=CrossSection.square((50,50))
    body=tile.extrude(TOP)
    for shape,d in _layers(recipe):
        if not shape.is_empty():
            body=(body-shape.extrude(10))+shape.extrude(TOP-d)
    body=body.simplify(.00001)
    require(body.volume()>0 and len(body.decompose())==1,'Разрыв рельефа. Выберите другой вариант.')
    dz=TOP-body.bounding_box()[5]
    if dz>1e-7:
        body=body.translate((0,0,dz))+tile.extrude(dz)
    require(body.volume()<2500*TOP-.00001,'Концепт не содержит рельефа')
    return stl_triangles(body)
