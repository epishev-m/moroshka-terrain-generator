"""Правила редактора.

При нарушении правила функция бросает LibraryError и ничего не меняет.
Если флоу с переданным идентификатором нет, наружу уходит Flow.DoesNotExist.
"""

import math
import uuid
from collections import namedtuple

from django.db import transaction

import geometry
from library.models import CatalogType, Component, StlModel
from library.services import LibraryError, clean_name, find_resources

from . import results
from .models import Flow

START = "start"
RESULT = "result"
PRODUCT_RESULT = "product_result"
MODEL = "model"
COMPONENT = "component"
CHAMFER = "chamfer"
MOUNT_HOLES = "mount_holes"

CUT_FROM_COMPONENT = "component"
CUT_NONE = "none"
CUT_MODEL = "model"
CUT_MODES = (CUT_FROM_COMPONENT, CUT_NONE, CUT_MODEL)

Instance = namedtuple("Instance", "component base cutter")


class NoBase(LibraryError):
    def __init__(self, component):
        super().__init__("Нет основы.")
        self.component = component

# Вид данных на портах. Связь допустима, когда выход отдаёт то, что принимает вход или параметр,
# поэтому новая нода с выходом MODEL_DATA сразу годится для любого параметра «Модель».
MODEL_DATA = "model"
COMPONENT_DATA = "component"
# Начало цепочки: пустая рабочая копия, а не модель.
START_DATA = "start"
CHAIN = (START_DATA, MODEL_DATA, COMPONENT_DATA)

# Данные, которые нода принимает на вход, и данные, которые отдаёт с выхода. None — порта нет.
NODE_TYPES = {
    START: {"input": None, "output": START_DATA},
    PRODUCT_RESULT: {"input": CHAIN, "output": MODEL_DATA},
    RESULT: {"input": CHAIN, "output": MODEL_DATA},
    MODEL: {"input": CHAIN, "output": MODEL_DATA},
    COMPONENT: {"input": CHAIN, "output": COMPONENT_DATA},
    CHAMFER: {"input": (MODEL_DATA, COMPONENT_DATA), "output": MODEL_DATA},
    MOUNT_HOLES: {"input": (MODEL_DATA, COMPONENT_DATA), "output": MODEL_DATA},
}

# Параметры, которые можно завести связью, и данные, которые они принимают.
# Параметр со входом отдаёт с выхода своё значение: модель каталога или то, что пришло на вход.
PARAM_LINKS = {MODEL: {"model_id": (MODEL_DATA,)}, MOUNT_HOLES: {"model_id": (MODEL_DATA,)}, COMPONENT: {"component_id": (COMPONENT_DATA,), "base_model_id": (MODEL_DATA,), "cut_model_id": (MODEL_DATA,)}}


def _new_graph():
    start = {
        "id": uuid.uuid4().hex,
        "type": START,
        "x": 0,
        "y": 0,
        "input": None,
        "collapsed": False,
        "hidden": [],
        "open": [],
        "params": {"name": "Старт"},
    }
    return {"view": None, "nodes": [start]}


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _check_view(view):
    if view is None:
        return
    if not isinstance(view, dict) or not all(_is_number(view.get(key)) for key in ("x", "y", "scale")):
        raise LibraryError("Положение холста записано неверно.")
    if view["scale"] <= 0:
        raise LibraryError("Масштаб холста должен быть больше нуля.")


def _is_vector(value):
    return isinstance(value, list) and len(value) == 3 and all(_is_number(item) for item in value)


def _is_reference(value):
    return value is None or (isinstance(value, int) and not isinstance(value, bool) and value > 0)


def _check_placement(params):
    if not _is_vector(params.get("position")):
        raise LibraryError("Положение задаётся тремя числами в миллиметрах.")
    if not _is_vector(params.get("rotation")):
        raise LibraryError("Поворот задаётся тремя углами в градусах.")


def _check_model(params):
    if "model_id" not in params or not _is_reference(params["model_id"]):
        raise LibraryError("Ссылка ноды на модель записана неверно.")
    _check_placement(params)


# Связанный вырез берёт модель со связи, поэтому своей ссылки на каталог у него нет.
def _check_cut(params, linked=False):
    cut = params.get("cut")
    model_id = params.get("cut_model_id")
    known = isinstance(cut, str) and cut in CUT_MODES
    chosen = model_id is not None or linked
    if not known or not _is_reference(model_id) or chosen != (cut == CUT_MODEL) or (linked and model_id is not None):
        raise LibraryError("Режим выреза записан неверно.")


def _check_instance(params, linked=False):
    if "component_id" not in params or not _is_reference(params["component_id"]):
        raise LibraryError("Ссылка ноды на компонент записана неверно.")
    if not _is_reference(params.get("base_model_id")):
        raise LibraryError("Неверная ссылка на модель основы.")
    _check_cut(params, linked)


# Связь параметра: {"node": id} — выход ноды, {"node": id, "param": имя} — выход параметра этой ноды.
def _is_link(link):
    named = isinstance(link, dict) and isinstance(link.get("node"), str) and set(link) <= {"node", "param"}
    return named and isinstance(link.get("param", ""), str)


def _check_param_links(node):
    links = node.get("links", {})
    allowed = PARAM_LINKS.get(node["type"], {})
    if not isinstance(links, dict) or not all(key in allowed and _is_link(link) for key, link in links.items()):
        raise LibraryError("Связи параметров ноды записаны неверно.")


def _check_result(params):
    texts = all(isinstance(params.get(key, ""), str) for key in ("model_name", "model_description"))
    if not texts or not _is_reference(params.get("saved_model")):
        raise LibraryError("Параметры ноды результата записаны неверно.")


def _check_display(node):
    # Графы, сохранённые до появления этих полей, остаются допустимыми.
    if not isinstance(node.get("collapsed", False), bool):
        raise LibraryError("Свёрнутость ноды записана неверно.")
    for key in ("hidden", "open"):
        blocks = node.get(key, [])
        named = isinstance(blocks, list) and all(isinstance(block, str) and block for block in blocks)
        if not named or len(set(blocks)) != len(blocks):
            raise LibraryError("Блоки ноды записаны неверно.")
    for key in ("width", "height"):
        size = node.get(key)
        if size is not None and (not _is_number(size) or size <= 0):
            raise LibraryError("Размер ноды записан неверно.")


def _check_node(node):
    if not isinstance(node, dict):
        raise LibraryError("Нода записана неверно.")
    if not isinstance(node.get("id"), str) or not node["id"]:
        raise LibraryError("У ноды нет идентификатора.")
    if node.get("type") not in NODE_TYPES:
        raise LibraryError("Неизвестный тип ноды.")
    if not _is_number(node.get("x")) or not _is_number(node.get("y")):
        raise LibraryError("У ноды нет положения на холсте.")
    source = node.get("input")
    if source is not None and not isinstance(source, str):
        raise LibraryError("Вход ноды принимает одну связь.")
    _check_display(node)
    params = node.get("params")
    if not isinstance(params, dict):
        raise LibraryError("Параметры ноды записаны неверно.")
    if node["type"] == START and not (isinstance(params.get("name"), str) and params["name"].strip()):
        raise LibraryError("Укажите имя старта.")
    if node["type"] in (RESULT, PRODUCT_RESULT):
        _check_result(params)
    if node["type"] == MODEL:
        _check_model(params)
    _check_param_links(node)
    if node["type"] == MODEL and "model_id" in node.get("links", {}) and params["model_id"] is not None:
        raise LibraryError("Связанная модель не ссылается на каталог.")
    if node["type"] == COMPONENT:
        _check_instance(params, "cut_model_id" in node.get("links", {}))
        _check_placement(params)
    if node["type"] == CHAMFER and not (_is_number(params.get("size")) and params["size"] > 0):
        raise LibraryError("Размер фаски должен быть больше нуля.")
    if node["type"] == MOUNT_HOLES:
        _check_mount_holes(params, "model_id" in node.get("links", {}))


def _check_mount_holes(params, linked):
    count = params.get("per_side")
    if not isinstance(count, int) or isinstance(count, bool) or count < 1:
        raise LibraryError("Число отверстий на стороне должно быть целым и не меньше 1.")
    if "model_id" not in params or not _is_reference(params["model_id"]):
        raise LibraryError("Ссылка ноды на вырез гнезда записана неверно.")
    if linked and params["model_id"] is not None:
        raise LibraryError("Связанный вырез гнезда не ссылается на каталог.")


def _check_links(nodes):
    by_id = {node["id"]: node for node in nodes}
    if len(by_id) != len(nodes):
        raise LibraryError("Идентификаторы нод повторяются.")
    for node in nodes:
        source = node.get("input")
        if source is None:
            continue
        if source not in by_id:
            raise LibraryError("Связь ведёт от ноды, которой нет в графе.")
        seen = {node["id"]}
        while source is not None:
            if source in seen:
                raise LibraryError("Связи образуют цикл.")
            seen.add(source)
            source = by_id[source].get("input") if source in by_id else None
    for node in nodes:
        source = node.get("input")
        if source is None:
            continue
        if NODE_TYPES[node["type"]]["input"] is None:
            raise LibraryError("У «Старта» нет входа.")
        _check_data(by_id[source], NODE_TYPES[node["type"]]["input"])
    for node in nodes:
        for key, link in node.get("links", {}).items():
            source = by_id.get(link["node"])
            if source is None:
                raise LibraryError("Связь параметра ведёт от ноды, которой нет в графе.")
            accepted = PARAM_LINKS[node["type"]][key]
            if "param" not in link:
                _check_data(source, accepted)
            elif link["param"] not in PARAM_LINKS.get(source["type"], {}):
                raise LibraryError("У параметра, от которого ведёт связь, нет выхода.")
            elif not set(PARAM_LINKS[source["type"]][link["param"]]).intersection(accepted):
                raise LibraryError("Выход ноды отдаёт не те данные, что принимает вход.")
    _check_acyclic(by_id)


def _check_data(source, accepted):
    given = NODE_TYPES[source["type"]]["output"]
    if given not in accepted:
        raise LibraryError("Выход ноды отдаёт не те данные, что принимает вход.")


def _value_sources(by_id, node_id, key):
    """Вершины, от которых зависит значение параметра: нода для выхода ноды, (нода, параметр) для выхода параметра."""
    link = by_id[node_id].get("links", {}).get(key)
    if link is None:
        return []
    return [(link["node"], link["param"]) if "param" in link else link["node"]]


def _check_acyclic(by_id):
    done, path = set(), set()

    def visit(vertex):
        if vertex in done:
            return
        if vertex in path:
            raise LibraryError("Связи образуют цикл.")
        path.add(vertex)
        if isinstance(vertex, tuple):
            following = _value_sources(by_id, *vertex)
        else:
            node = by_id[vertex]
            following = [node["input"]] if node.get("input") is not None else []
            for key in node.get("links", {}):
                following += _value_sources(by_id, vertex, key)
        for other in following:
            visit(other)
        path.discard(vertex)
        done.add(vertex)

    for node_id in by_id:
        visit(node_id)


def resolve_links(graph):
    """Граф, где каждая связь параметра доведена до источника значения.

    Значение из каталога записывается в параметр, а связь снимается. Связь с выходом ноды
    остаётся как {параметр: id ноды}. Граф должен пройти check_graph; уже разрешённый граф не меняется.
    """
    by_id = {node["id"]: node for node in graph["nodes"]}

    def origin(node, key):
        link = node.get("links", {}).get(key)
        if link is None:
            if key == "cut_model_id" and node["params"]["cut"] != CUT_MODEL:
                return None, None
            return None, node["params"].get(key)
        if isinstance(link, str):
            return link, None
        if key == "component_id":
            return origin(by_id[link["node"]], key)
        if "param" not in link:
            return link["node"], None
        return origin(by_id[link["node"]], link["param"])

    nodes = []
    for node in graph["nodes"]:
        links = node.get("links")
        if not links:
            nodes.append(node)
            continue
        params, resolved = dict(node["params"]), {}
        for key in links:
            source, value = origin(node, key)
            if source is not None:
                resolved[key] = source
            else:
                params[key] = value
        nodes.append({**node, "params": params, "links": resolved})
    return {**graph, "nodes": nodes}


def dependencies(node):
    """Ноды, чьи рабочие копии нужны ноде. Связи параметров должны быть разрешены resolve_links."""
    links = list(node.get("links", {}).values())
    return ([node["input"]] if node.get("input") is not None else []) + links


def check_graph(graph):
    if not isinstance(graph, dict) or not isinstance(graph.get("nodes"), list):
        raise LibraryError("Граф записан неверно.")
    _check_view(graph.get("view"))
    for node in graph["nodes"]:
        _check_node(node)
    _check_links(graph["nodes"])


def _of_type(graph, node_type):
    return [node["params"] for node in graph.get("nodes", []) if node["type"] == node_type]


def _model_entries(models):
    return {str(model.pk): {"name": model.name, "url": model.viewer_url} for model in models}


def _component_entries(components):
    return {
        str(component.pk): {
            "name": component.name,
            "url": component.get_absolute_url(),
            "base": component.model_id,
            "cutter": component.cutter_id,
        }
        for component in components
    }


def _components(graph):
    ids = {params.get("component_id") for params in _of_type(graph, COMPONENT)}
    return Component.objects.filter(pk__in=ids - {None})


def catalog_models(graph):
    """Модели каталога, нужные нодам: свои, основы и вырезы компонентов. Удалённых моделей в ответе нет."""
    ids = {params.get("model_id") for params in _of_type(graph, MODEL) + _of_type(graph, MOUNT_HOLES)}
    ids |= {params.get("base_model_id") for params in _of_type(graph, COMPONENT)}
    ids |= {params.get("cut_model_id") for params in _of_type(graph, COMPONENT)}
    for component in _components(graph):
        ids |= {component.model_id, component.cutter_id}
    return _model_entries(StlModel.objects.filter(pk__in=ids - {None}))


def catalog_components(graph):
    """Компоненты каталога, на которые ссылаются ноды. Удалённых компонентов в ответе нет."""
    return _component_entries(_components(graph))


def find_components(query):
    return find_resources(CatalogType.COMPONENTS, query=query).select_related("model")


def resolve_instance(params):
    """Компонент, основа и вырез экземпляра по текущему каталогу. Вырез None, если вычитать нечего."""
    if params["component_id"] is None:
        raise LibraryError("Выберите компонент из каталога.")
    component = Component.objects.select_related("model", "cutter").filter(pk=params["component_id"]).first()
    if component is None:
        raise LibraryError("Компонент удалён из каталога. Выберите заново.")
    if component.model is None:
        raise NoBase(component)
    cutter = None
    if params["cut"] == CUT_FROM_COMPONENT:
        cutter = component.cutter
    elif params["cut"] == CUT_MODEL:
        if params["cut_model_id"] is None:
            raise LibraryError("Выберите модель выреза.")
        cutter = StlModel.objects.filter(pk=params["cut_model_id"]).first()
        if cutter is None:
            raise LibraryError("Модель выреза удалена из каталога. Выберите заново.")
        if cutter == component.model:
            raise LibraryError(geometry.CUTTER_IS_BASE)
    return Instance(component, component.model, cutter)


def instance_catalog(params):
    """Проверить выбор компонента и выреза в ноде и описать ресурсы, нужные её предварительному виду."""
    _check_instance(params)
    try:
        component, base, cutter = resolve_instance(params)
    except NoBase as error:
        component, base, cutter = error.component, None, None
    models = {model for model in (base, component.cutter, cutter) if model is not None}
    return {"components": _component_entries([component]), "models": _model_entries(models)}


def save_graph(flow_id, graph):
    with transaction.atomic():
        flow = Flow.objects.select_for_update().get(pk=flow_id)
        check_graph(graph)
        bindings = {(n["id"], n["type"]): n["params"] for n in flow.graph["nodes"]}
        for node in graph["nodes"]:
            if node["type"] in (RESULT, PRODUCT_RESULT):
                previous = bindings.get((node["id"], node["type"]), {})
                for field in ("saved_model", "saved_product"):
                    node["params"].pop(field, None)
                    if previous.get(field):
                        node["params"][field] = previous[field]
        flow.graph = graph
        flow.save(update_fields=["graph", "updated_at"])
        removed = flow.node_states.exclude(node_id__in=[node["id"] for node in graph["nodes"]])
        outputs = set(removed.values_list("output", flat=True))
        removed.delete()
    results.discard(outputs)
    return flow


@transaction.atomic
def create_flow(name):
    return Flow.objects.create(name=clean_name(name), graph=_new_graph())


@transaction.atomic
def rename_flow(flow_id, name):
    flow = Flow.objects.select_for_update().get(pk=flow_id)
    flow.name = clean_name(name)
    flow.save(update_fields=["name", "updated_at"])
    return flow


def delete_flow(flow_id):
    with transaction.atomic():
        flow = Flow.objects.select_for_update().get(pk=flow_id)
        outputs = set(flow.node_states.values_list("output", flat=True))
        flow.delete()
    results.discard(outputs)
