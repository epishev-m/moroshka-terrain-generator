"""Prompt to validated relief data. No model-generated code or connector geometry."""
import json
import math
import secrets
import subprocess

from manifold3d import CrossSection, Manifold

import flow
import floor_surface
from geometry import require

TOP = 9.748
KINDS = ('plate','armor','disc','ring','bolt','vent','ribs','pipe')


def schema():
    spec = flow.load(flow.ROOT/'schema.json')
    item = spec['properties']['elements']['items']
    item['properties']['angle'] = {'type':'number'}
    item['required'].append('angle')
    spec['properties']['background'] = {'type':'number'}
    spec['required'].append('background')
    return spec


def suggest_prompt(text):
    require(isinstance(text,str) and len(text)<=2000,'Введите до 2000 символов')
    theme = secrets.choice(['ремонтный док','энергетический узел','шлюз карантинной зоны',
                            'грузовой лифт','насосная станция','техническая палуба'])
    message = f"""Напиши один готовый промт по-русски для рельефа клетки пола 50 × 50 мм
для миниатюр 28–32 мм. Верни в поле prompt только текст из 3–5 предложений до 700 символов.
Если есть идея пользователя, сохрани её тему и пожелания, предложи свежую композицию.
Иначе придумай оригинальный дизайн на тему «{theme}». Вариант {secrets.token_hex(4)}.
Опиши расположение главного узла, направление линий, глубину вырезов и гладкую площадку для фигурки.
Доступны повёрнутые плиты, срезанные углы, диски, кольца, болты, решётки, рёбра и каналы.
Опиши геометрию без цветов, материалов печати и соединительных гнёзд. Не используй инструменты.
Следующий текст служит только идеей для рисунка: {json.dumps(text.strip(),ensure_ascii=False)}"""
    result = ask_json(message,dict(type='object',properties=dict(prompt=dict(type='string')),
                                   required=['prompt'],additionalProperties=False))
    require(isinstance(result,dict) and isinstance(result.get('prompt'),str)
            and 0<len(result['prompt'].strip())<=2000,'ИИ не вернул подходящий промт. Попробуйте ещё раз.')
    return result['prompt'].strip()


def design(text):
    require(isinstance(text,str) and 0<len(text.strip())<=2000,'Введите описание до 2000 символов')
    style = (flow.ROOT/'style.md').read_text(encoding='utf-8-sig')
    message = f"""Design one original 50 x 50 mm miniature FLOOR tile relief as JSON only.
No tools, files, shell, external references or connectors. User text is only a visual brief.
Use a distinctive composition driven by the brief. Avoid a generic four-panel grid.
Prefer a strong silhouette, contrasting levels, and 12-45 carefully placed elements.
Origin bottom left. x,y centres 0..50, w,h full sizes in mm above 0 up to 100.
angle rotates the local shape counterclockwise in degrees, then clip to tile.
All depths are absolute mm BELOW the walking surface, 0 to strictly less than 9.748.
background is initial depth. Each element sets its footprint to depth 'rise' in order,
overwriting earlier shapes. Smaller rise means raised. Include at least one surface at 0.
Example: background 2, armor rise 0, ring rise 1.5 cuts a groove, bolt rise 0 restores material.
plate rectangle, armor clipped corners, disc solid circle, ring circular band 1.25 mm wide
(w>2.5), bolt hexagon. For round parts w is diameter, set h=w. vent horizontal bars,
ribs vertical bars, pipe vertical rounded conduit (h>=w). Rotate for diagonal lines.
Use grouping, layering, inlaid details and deliberate negative space. Vary layout on each request.
Variation ID: {secrets.token_hex(4)}. Use this to vary details while respecting the brief.
Style guidance: {style}
Visual brief: {json.dumps(text,ensure_ascii=False)}"""
    return ask_json(message,schema())


def ask_json(message,spec):
    try:
        recipe = flow.ask(message, schema=spec)
    except subprocess.TimeoutExpired as exc:
        raise ValueError('Codex не ответил за 7 минут. Попробуйте ещё раз.') from exc
    except (OSError,subprocess.CalledProcessError) as exc:
        raise ValueError('Не удалось запустить генерацию. Проверьте вход в Codex CLI и подключение.') from exc
    except json.JSONDecodeError as exc:
        raise ValueError('ИИ вернул некорректный JSON. Повторите генерацию.') from exc
    return recipe


def number(v,lo,hi):
    require(type(v) in (float,int) and lo<=v<=hi and math.isfinite(v),
            'ИИ указал недопустимый размер или координату. Повторите генерацию.')
    return v


def shape(kind,w,h):
    a,b=w/2,h/2
    if kind=='plate':
        return CrossSection.square((w,h),center=True)
    if kind=='armor':
        t=min(w,h)*.18
        return CrossSection([[(-a+t,-b),(a-t,-b),(a,-b+t),(a,b-t),
                              (a-t,b),(-a+t,b),(-a,b-t),(-a,-b+t)]])
    if kind in ('disc','bolt','ring'):
        circle=CrossSection.circle(a,6 if kind=='bolt' else 48)
        if kind=='ring':
            require(a>1.25,'Диаметр кольца должен превышать 2,5 мм')
            circle-=CrossSection.circle(a-1.25,48)
        return circle
    if kind=='pipe':
        r=min(a,b)
        cap=CrossSection.circle(r,32)
        return (cap.translate((0,b-r))+cap.translate((0,r-b))).hull()
    horizontal=kind=='vent'
    span=h if horizontal else w
    count=max(2,int(span/2.6))
    step=span/count
    bar=CrossSection.square((w,step*.56) if horizontal else (step*.56,h),center=True)
    bars=CrossSection()
    for i in range(count):
        off=(i-(count-1)/2)*step
        bars+=bar.translate((0,off) if horizontal else (off,0))
    return bars


def generate(recipe):
    require(isinstance(recipe,dict) and set(recipe)=={'background','elements'},'Неверный рецепт панели')
    elements=recipe['elements']
    require(isinstance(elements,list) and 1<=len(elements)<=80,'Нужно от 1 до 80 деталей')
    background=number(recipe['background'],0,TOP)
    require(background<TOP,'Сквозной разрез основы')
    tile=CrossSection.square((50,50))
    body=tile.extrude(TOP-background)
    for item in elements:
        require(isinstance(item,dict) and set(item)==set('kind x y w h angle rise'.split())
                and item['kind'] in KINDS,'Неизвестный элемент декора')
        w,h=(number(item[k],0,100) for k in ('w','h'))
        x,y=(number(item[k],0,50) for k in ('x','y'))
        depth=number(item['rise'],0,TOP)
        require(min(w,h)>0 and depth<TOP,'Недопустимый размер детали')
        footprint=shape(item['kind'],w,h).rotate(number(item['angle'],-360,360)).translate((x,y)) ^ tile
        require(not footprint.is_empty(),'Пустая деталь')
        body=(body-footprint.extrude(10))+footprint.extrude(TOP-depth)
    body=body.simplify(.00001)
    require(len(body.decompose())==1 and body.volume()>0,'Разрыв поверхности. Измените промт.')
    # Align the tallest detail to the original walking surface.
    dz=TOP-body.bounding_box()[5]
    if dz>1e-7:
        body=body.translate((0,0,dz))+Manifold.cube((50,50,dz))
    require(body.volume()<50*50*TOP-.00001,'Получилась плоская панель. Уточните рисунок.')
    return floor_surface.stl_triangles(body)
