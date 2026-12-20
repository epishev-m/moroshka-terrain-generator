"""Правила редактора.

При нарушении правила функция бросает LibraryError и ничего не меняет.
Если флоу с переданным идентификатором нет, наружу уходит Flow.DoesNotExist.
"""

import logging
import math
import uuid
from collections import namedtuple

from django.core.files.storage import default_storage
from django.db import transaction

from library.models import CatalogType, Component, StlModel
from library.services import LibraryError, clean_name, find_resources

from .models import Flow, NodeState

logger = logging.getLogger(__name__)

START = "start"
RESULT = "result"
MODEL = "model"
COMPONENT = "component"

CUT_FROM_COMPONENT = "component"
CUT_NONE = "none"
CUT_MODEL = "model"
CUT_MODES = (CUT_FROM_COMPONENT, CUT_NONE, CUT_MODEL)

Instance = namedtuple("Instance", "component base cutter")


class NoBase(LibraryError):
    def __init__(self, component):
        super().__init__("Нет основы.")
        self.component = component

NODE_TYPES = {
    START: {"input": False, "output": True},
    RESULT: {"input": True, "output": False},
    MODEL: {"input": True, "output": True},
    COMPONENT: {"input": True, "output": True},
}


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


def _check_cut(params):
    cut = params.get("cut")
    model_id = params.get("cut_model_id")
    known = isinstance(cut, str) and cut in CUT_MODES
    if not known or not _is_reference(model_id) or (model_id is None) == (cut == CUT_MODEL):
        raise LibraryError("Режим выреза записан неверно.")


def _check_instance(params):
    if "component_id" not in params or not _is_reference(params["component_id"]):
        raise LibraryError("Ссылка ноды на компонент записана неверно.")
    _check_cut(params)


def _check_result(params):
    texts = all(isinstance(params.get(key, ""), str) for key in ("model_name", "model_description"))
    if not texts or not _is_reference(params.get("saved_model")):
        raise LibraryError("Параметры «Результата» записаны неверно.")
    _check_result_product(params)


def _check_result_product(params):
    texts = all(isinstance(params.get(key, ""), str) for key in ("product_name", "product_description"))
    collections = params.get("product_collections", [])
    chosen = (
        isinstance(collections, list)
        and all(pk is not None and _is_reference(pk) for pk in collections)
        and len(set(collections)) == len(collections)
    )
    if not texts or not chosen or not isinstance(params.get("product", False), bool):
        raise LibraryError("Свойства изделия в «Результате» записаны неверно.")


def _check_display(node):
    # Графы, сохранённые до появления этих полей, остаются допустимыми.
    if not isinstance(node.get("collapsed", False), bool):
        raise LibraryError("Свёрнутость ноды записана неверно.")
    for key in ("hidden", "open"):
        blocks = node.get(key, [])
        named = isinstance(blocks, list) and all(isinstance(block, str) and block for block in blocks)
        if not named or len(set(blocks)) != len(blocks):
            raise LibraryError("Блоки ноды записаны неверно.")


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
    if node["type"] == RESULT:
        _check_result(params)
    if node["type"] == MODEL:
        _check_model(params)
    if node["type"] == COMPONENT:
        _check_instance(params)
        _check_placement(params)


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
        if not NODE_TYPES[node["type"]]["input"]:
            raise LibraryError("У «Старта» нет входа.")
        if not NODE_TYPES[by_id[source]["type"]]["output"]:
            raise LibraryError("У «Результата» нет выхода.")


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
    ids = {params.get("model_id") for params in _of_type(graph, MODEL)}
    ids |= {params.get("cut_model_id") for params in _of_type(graph, COMPONENT)}
    for component in _components(graph):
        ids |= {component.model_id, component.cutter_id}
    return _model_entries(StlModel.objects.filter(pk__in=ids - {None}))


def saved_models(graph):
    """Модели, сохранённые из «Результатов» последними. Удалённых моделей в ответе нет."""
    ids = {params.get("saved_model") for params in _of_type(graph, RESULT)}
    return {
        str(model.pk): {"name": model.name, "page": model.get_absolute_url()}
        for model in StlModel.objects.filter(pk__in=ids - {None})
    }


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
        cutter = StlModel.objects.filter(pk=params["cut_model_id"]).first()
        if cutter is None:
            raise LibraryError("Модель выреза удалена из каталога. Выберите заново.")
        if cutter == component.model:
            raise LibraryError("Вырез совпадает с основой компонента. Смените или отключите вырез.")
    return Instance(component, component.model, cutter)


def instance_catalog(params):
    """Проверить выбор компонента и выреза в ноде и описать ресурсы, нужные её предварительному виду."""
    _check_instance(params)
    component, base, cutter = resolve_instance(params)
    models = {model for model in (base, component.cutter, cutter) if model is not None}
    return {"components": _component_entries([component]), "models": _model_entries(models)}


@transaction.atomic
def save_graph(flow_id, graph):
    flow = Flow.objects.select_for_update().get(pk=flow_id)
    check_graph(graph)
    flow.graph = graph
    flow.save(update_fields=["graph", "updated_at"])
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


def result_path(output):
    return f"editor/results/{output}.stl"


def discard_results(outputs):
    """Удалить файлы результатов операций, на которые не ссылается ни одна нода ни одного флоу."""
    outputs = set(outputs) - {""}
    used = set(NodeState.objects.filter(output__in=outputs).values_list("output", flat=True))
    for output in outputs - used:
        try:
            default_storage.delete(result_path(output))
        except OSError:
            # Файл может быть открыт просмотром: кэш переживёт лишний файл.
            logger.warning("Результат %s не удалён", output, exc_info=True)


def delete_flow(flow_id):
    with transaction.atomic():
        flow = Flow.objects.select_for_update().get(pk=flow_id)
        outputs = set(flow.node_states.values_list("output", flat=True))
        flow.delete()
    discard_results(outputs)
