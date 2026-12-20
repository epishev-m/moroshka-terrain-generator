"""Правила редактора.

При нарушении правила функция бросает LibraryError и ничего не меняет.
Если флоу с переданным идентификатором нет, наружу уходит Flow.DoesNotExist.
"""

import math
import uuid

from django.db import transaction

from library.models import StlModel
from library.services import LibraryError, clean_name

from .models import Flow

START = "start"
RESULT = "result"
MODEL = "model"

NODE_TYPES = {
    START: {"input": False, "output": True},
    RESULT: {"input": True, "output": False},
    MODEL: {"input": True, "output": True},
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
    if node["type"] == MODEL:
        _check_model(params)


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


def catalog_models(graph):
    """Модели каталога, на которые ссылаются ноды. Удалённых моделей в ответе нет."""
    ids = {node["params"].get("model_id") for node in graph.get("nodes", []) if node["type"] == MODEL}
    found = StlModel.objects.filter(pk__in=ids - {None})
    return {str(model.pk): {"name": model.name, "url": model.viewer_url} for model in found}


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


@transaction.atomic
def delete_flow(flow_id):
    Flow.objects.select_for_update().get(pk=flow_id).delete()
