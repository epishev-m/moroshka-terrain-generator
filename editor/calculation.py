"""Расчёт флоу (ADR 0001).

calculate выполняет расчёт синхронно и не знает, кто его запустил. start ставит его
в фоновый поток процесса. Состояния нод лежат в базе, результаты операций — в хранилище
файлами по ключу кэша.
"""

import hashlib
import json
import logging
import threading
from dataclasses import dataclass
from typing import Callable

from django.db import connection, transaction
from django.urls import reverse

import geometry
from library.models import StlModel
from library.services import LibraryError

from . import results
from .models import Flow, NodeState
from .services import COMPONENT, MODEL, RESULT, START, NoBase, resolve_instance

logger = logging.getLogger(__name__)

# Меняется вместе с изменением операций, чтобы прежние результаты устарели.
KEY_VERSION = 1

PREVIEW = "preview"
RUNNING = "running"
ACTUAL = "actual"
STALE = "stale"
ERROR = "error"
BLOCKED = "blocked"


MODEL_LOST = "Модель удалена из каталога. Выберите заново."


class CalculationError(Exception):
    """Ноду нельзя рассчитать. Текст показывается оператору в ноде, link ведёт к ресурсу, где ошибку устраняют."""

    def __init__(self, message, link=None):
        super().__init__(message)
        self.link = link


@dataclass(frozen=True)
class Operation:
    # Идентификаторы моделей каталога, STL которых читает операция, в постоянном порядке.
    reads: Callable = lambda params: []
    # Параметры, от которых зависит результат. Положение ноды на холсте сюда не входит.
    settings: Callable = lambda params: None
    # run(working, params, read) возвращает байты STL или None для пустой копии.
    run: Callable = lambda working, params, read: working
    # Сверка ссылок ноды с каталогом: бросает CalculationError. Нода без выбора ошибкой каталога не считается.
    check: Callable = lambda params: None
    reports: bool = False


def _vector(values):
    return [float(value) for value in values]


def _run_model(working, params, read):
    if params["model_id"] is None:
        raise CalculationError("Выберите модель из каталога.")
    return geometry.place_model(working, read(params["model_id"]), params["position"], params["rotation"])


def _check_model(params):
    if params["model_id"] is not None and not StlModel.objects.filter(pk=params["model_id"]).exists():
        raise CalculationError(MODEL_LOST)


def _instance(params):
    try:
        return resolve_instance(params)
    except NoBase as error:
        raise CalculationError(error.message, error.component.get_absolute_url()) from None
    except LibraryError as error:
        raise CalculationError(error.message) from None


def _instance_models(params):
    try:
        instance = _instance(params)
    except CalculationError:
        return [None, None]
    return [instance.base.pk, instance.cutter and instance.cutter.pk]


def _check_component(params):
    if params["component_id"] is not None:
        _instance(params)


def _run_component(working, params, read):
    instance = _instance(params)
    return geometry.place_component(
        working,
        read(instance.base.pk),
        read(instance.cutter.pk) if instance.cutter else None,
        params["position"],
        params["rotation"],
    )


OPERATIONS = {
    START: Operation(run=lambda working, params, read: None),
    RESULT: Operation(reports=True),
    MODEL: Operation(
        reads=lambda params: [params["model_id"]],
        settings=lambda params: {"position": _vector(params["position"]), "rotation": _vector(params["rotation"])},
        run=_run_model,
        check=_check_model,
    ),
    COMPONENT: Operation(
        reads=_instance_models,
        settings=lambda params: {
            "component_id": params["component_id"],
            "cut": params["cut"],
            "cut_model_id": params["cut_model_id"],
            "position": _vector(params["position"]),
            "rotation": _vector(params["rotation"]),
        },
        run=_run_component,
        check=_check_component,
    ),
}


def _ordered(graph, targets=None):
    """Ноды, достижимые от стартов, входная нода раньше зависимой. targets — идентификаторы стартов."""
    children = {}
    for node in graph["nodes"]:
        children.setdefault(node.get("input"), []).append(node)
    order = [
        node
        for node in graph["nodes"]
        if node["type"] == START and (targets is None or node["id"] in targets)
    ]
    for node in order:
        order.extend(children.get(node["id"], []))
    return order


def node_keys(graph):
    """Ключи кэша нод по текущим хешам каталога. У ноды вне цепочки старта ключа нет."""
    order = _ordered(graph)
    ids = {model_id for node in order for model_id in OPERATIONS[node["type"]].reads(node["params"])}
    hashes = dict(StlModel.objects.filter(pk__in=ids - {None}).values_list("pk", "stl_sha256"))
    keys = {}
    for node in order:
        operation = OPERATIONS[node["type"]]
        parts = [
            KEY_VERSION,
            node["type"],
            operation.settings(node["params"]),
            keys.get(node.get("input")),
            [hashes.get(model_id) for model_id in operation.reads(node["params"])],
        ]
        keys[node["id"]] = hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()
    return keys


def _read_model(model_id):
    model = StlModel.objects.filter(pk=model_id).first()
    if model is None:
        raise CalculationError(MODEL_LOST)
    with model.stl.open("rb") as file:
        return file.read()


def _cached(key):
    # Файл без записи о законченном расчёте мог остаться недописанным.
    return NodeState.objects.filter(state=NodeState.DONE, output=key).exists() and results.exists(key)


def _compute(node, key, source_output):
    """Выполнить операцию ноды. Возвращает ключ файла рабочей копии и отчёт проверки."""
    operation = OPERATIONS[node["type"]]
    if operation.reports:
        working = results.read(source_output)
        return source_output, geometry.analyze(working).to_dict() if working else {}
    if _cached(key):
        return key, {}
    result = operation.run(results.read(source_output), node["params"], _read_model)
    if result is None:
        return "", {}
    results.store(key, result)
    return key, {}


def _is_actual(state, key):
    # Кэш можно удалить: без файла результата нода требует пересчёта.
    return (
        state is not None and state.state == NodeState.DONE and state.key == key and results.exists(state.output)
    )


def calculate(flow_id, targets=None):
    """Рассчитать ветки стартов targets, без targets — все старты. Актуальные ноды пропускаются."""
    graph = Flow.objects.get(pk=flow_id).graph
    order = _ordered(graph, targets)
    keys = node_keys(graph)
    stored = {state.node_id: state for state in NodeState.objects.filter(flow_id=flow_id)}
    outputs = {
        node["id"]: stored[node["id"]].output for node in order if _is_actual(stored.get(node["id"]), keys[node["id"]])
    }
    pending = [node for node in order if node["id"] not in outputs]
    # Файлы прежних результатов пересчитываемых нод и файлы, чьё состояние записать не удалось.
    orphans = {stored[node["id"]].output for node in pending if node["id"] in stored}
    with transaction.atomic():
        for node in pending:
            NodeState.objects.update_or_create(
                flow_id=flow_id,
                node_id=node["id"],
                defaults={"state": NodeState.RUNNING, "key": keys[node["id"]], "output": "", "error": "", "report": {}},
            )
    for node in pending:
        key = keys[node["id"]]
        source = node.get("input")
        fields = {"state": NodeState.DONE}
        # Файл и ссылка на него пишутся порознь: между ними его не должна удалить очистка другого флоу.
        held = (key, outputs.get(source, ""))
        with results.holding(*held):
            if source is not None and source not in outputs:
                fields["state"] = NodeState.BLOCKED
            else:
                try:
                    fields["output"], fields["report"] = _compute(node, key, outputs.get(source, ""))
                    outputs[node["id"]] = fields["output"]
                except (CalculationError, geometry.OperationError, geometry.GeometryError) as error:
                    fields.update(state=NodeState.ERROR, error=str(error))
                except Exception:
                    logger.exception("Расчёт ноды %s флоу %s", node["id"], flow_id)
                    fields.update(state=NodeState.ERROR, error="Расчёт не удался из-за внутренней ошибки.")
            # Запись могла исчезнуть вместе с флоу или уйти новому расчёту: чужое состояние не трогаем.
            NodeState.objects.filter(
                flow_id=flow_id, node_id=node["id"], key=key, state=NodeState.RUNNING
            ).update(**fields)
        orphans.update(held)
    results.discard(orphans)


def _result_url(flow_id, output):
    return reverse("editor:flow_result", args=[flow_id, output]) if output else None


def _catalog_errors(graph):
    errors = {}
    for node in graph["nodes"]:
        try:
            OPERATIONS[node["type"]].check(node["params"])
        except CalculationError as error:
            errors[node["id"]] = error
    return errors


def _after(graph, sources):
    """Ноды, у которых выше по цепочке есть нода из sources."""
    inputs = {node["id"]: node.get("input") for node in graph["nodes"]}
    found = set()
    for node_id in inputs:
        source = inputs[node_id]
        while source is not None and source not in sources:
            source = inputs.get(source)
        if source is not None:
            found.add(node_id)
    return found


def _shown(flow_id, state, key, error=None, halted=False):
    if state is not None and state.state == NodeState.RUNNING:
        return {"state": RUNNING}
    if error is not None:
        shown = {"state": ERROR, "error": str(error), "url": None}
        return shown | {"link": error.link} if error.link else shown
    if halted:
        return {"state": BLOCKED}
    if state is None:
        return {"state": PREVIEW}
    if state.state == NodeState.INTERRUPTED or state.key != key:
        return {"state": STALE}
    if state.state == NodeState.BLOCKED:
        return {"state": BLOCKED}
    if state.state == NodeState.ERROR:
        return {"state": ERROR, "error": state.error, "url": None}
    if not results.exists(state.output):
        return {"state": STALE}
    shown = {"state": ACTUAL, "empty": not state.output, "url": _result_url(flow_id, state.output)}
    if state.report:
        shown["size_mm"] = state.report["size_mm"]
        shown["warnings"] = [geometry.warning_text(**warning) for warning in state.report["warnings"]]
    return shown


def node_states(flow):
    """Состояние каждой ноды графа для показа: сохранённый расчёт, сверенный с текущим каталогом.

    Ошибка ссылки на каталог видна сразу, без запуска, и блокирует ноды ниже по ветке.
    """
    keys = node_keys(flow.graph)
    stored = {state.node_id: state for state in flow.node_states.all()}
    errors = _catalog_errors(flow.graph)
    halted = _after(flow.graph, errors)
    return {
        node["id"]: _shown(
            flow.pk, stored.get(node["id"]), keys.get(node["id"]), errors.get(node["id"]), node["id"] in halted
        )
        for node in flow.graph["nodes"]
    }


def result_bytes(flow_id, node_id):
    """Рабочая копия после ноды с актуальным результатом. None: копия пуста или результата нет."""
    flow = Flow.objects.get(pk=flow_id)
    state = flow.node_states.filter(node_id=node_id).first()
    if not _is_actual(state, node_keys(flow.graph).get(node_id)):
        return None
    return results.read(state.output)


def open_result(flow_id, output):
    """Файл результата флоу по ключу. Чужой или неизвестный ключ, удалённый файл — NodeState.DoesNotExist."""
    known = NodeState.objects.filter(flow_id=flow_id, state=NodeState.DONE, output=output).exists()
    if not known or not results.exists(output):
        raise NodeState.DoesNotExist
    return results.open_file(output)


def reset_interrupted():
    """Вызывается при старте сервера: расчёт в потоке прежнего процесса уже не закончится."""
    NodeState.objects.filter(state=NodeState.RUNNING).update(state=NodeState.INTERRUPTED)


_active = set()
_active_lock = threading.Lock()


def is_running(flow_id, states):
    """Идёт ли расчёт флоу: в этом процессе до первой записи состояний или по состояниям нод."""
    with _active_lock:
        if flow_id in _active:
            return True
    return any(state["state"] == RUNNING for state in states.values())


def _spawn(job):
    threading.Thread(target=job, daemon=True).start()


def start(flow_id, targets=None):
    """False: расчёт этого флоу уже идёт, новый не запущен."""
    Flow.objects.get(pk=flow_id)
    with _active_lock:
        if flow_id in _active:
            return False
        _active.add(flow_id)

    def job():
        try:
            calculate(flow_id, targets)
        except Flow.DoesNotExist:
            pass
        finally:
            NodeState.objects.filter(flow_id=flow_id, state=NodeState.RUNNING).update(state=NodeState.INTERRUPTED)
            with _active_lock:
                _active.discard(flow_id)
            if threading.current_thread() is not threading.main_thread():
                connection.close()

    _spawn(job)
    return True
