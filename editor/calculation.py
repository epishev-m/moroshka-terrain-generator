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
from .services import CHAMFER, COMPONENT, CUT_NONE, MODEL, MOUNT_HOLES, PRODUCT_RESULT, RESULT, START, NoBase, catalog_components, dependencies, resolve_instance, resolve_links

logger = logging.getLogger(__name__)

# Меняется вместе с изменением операций, чтобы прежние результаты устарели.
KEY_VERSION = 2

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
    # run(working, params, read, linked) возвращает байты STL или None для пустой копии.
    # linked — рабочие копии связанных параметров по имени параметра.
    run: Callable = lambda working, params, read, linked: working
    # Сверка ссылок ноды с каталогом: бросает CalculationError. Нода без выбора ошибкой каталога не считается.
    check: Callable = lambda params: None
    reports: bool = False


def _vector(values):
    return [float(value) for value in values]


LINKED_EMPTY = "Связанная нода не дала модели: её рабочая копия пуста."


def _run_model(working, params, read, linked):
    if "model_id" in linked:
        if linked["model_id"] is None:
            raise CalculationError(LINKED_EMPTY)
        model = linked["model_id"]
    elif params["model_id"] is None:
        raise CalculationError("Выберите модель из каталога.")
    else:
        model = read(params["model_id"])
    return geometry.place_model(working, model, params["position"], params["rotation"])


def _run_mount_holes(working, params, read, linked):
    if "model_id" in linked:
        if linked["model_id"] is None:
            raise CalculationError(LINKED_EMPTY)
        cutter = linked["model_id"]
    elif params["model_id"] is None:
        raise CalculationError("Выберите вырез гнезда из каталога.")
    else:
        cutter = read(params["model_id"])
    return geometry.cut_side_sockets(working, cutter, params["per_side"])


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
    if params["component_id"] is None:
        return [params.get("base_model_id"), params["cut_model_id"]]
    try:
        instance = _instance(params)
    except CalculationError:
        return [None, None]
    return [instance.base.pk, instance.cutter and instance.cutter.pk]


def _check_component(params):
    if params["component_id"] is not None:
        _instance(params)


def _run_component(working, params, read, linked):
    if params["component_id"] is None:
        parts = []
        for role in ("base", "cut"):
            key = f"{role}_model_id"
            part = linked.get(key)
            if key in linked and part is None:
                raise CalculationError(LINKED_EMPTY)
            if part is None and params.get(key) is not None:
                part = read(params[key])
            parts.append(part)
        if parts[0] is None:
            raise CalculationError("Выберите компонент из каталога.")
        return geometry.place_component(working, *parts, params["position"], params["rotation"])
    instance = _instance(params)
    if "cut_model_id" in linked:
        cutter = linked["cut_model_id"]
    else:
        cutter = read(instance.cutter.pk) if instance.cutter else None
    return geometry.place_component(
        working,
        read(instance.base.pk),
        cutter,
        params["position"],
        params["rotation"],
    )


OPERATIONS = {
    START: Operation(run=lambda working, params, read, linked: None),
    RESULT: Operation(reports=True),
    PRODUCT_RESULT: Operation(reports=True),
    MODEL: Operation(
        reads=lambda params: [params["model_id"]],
        settings=lambda params: {"position": _vector(params["position"]), "rotation": _vector(params["rotation"])},
        run=_run_model,
        check=_check_model,
    ),
    COMPONENT: Operation(
        reads=_instance_models,
        settings=lambda params: {
            "base_model_id": params.get("base_model_id"),
            "component_id": params["component_id"],
            "cut": params["cut"],
            "cut_model_id": params["cut_model_id"],
            "position": _vector(params["position"]),
            "rotation": _vector(params["rotation"]),
        },
        run=_run_component,
        check=_check_component,
    ),
    CHAMFER: Operation(
        settings=lambda params: {"size": float(params["size"])},
        run=lambda working, params, read, linked: geometry.chamfer_bottom(working, params["size"]),
    ),
    MOUNT_HOLES: Operation(
        reads=lambda params: [params["model_id"]],
        settings=lambda params: {"per_side": params["per_side"], "model_id": params["model_id"]},
        run=_run_mount_holes,
        check=_check_model,
    ),
}


def _local(node):
    """Параметры, по которым нода обращается к каталогу. Связанный вырез каталог не читает."""
    if "cut_model_id" in node.get("links", {}):
        return node["params"] | {"cut": CUT_NONE}
    return node["params"]


def _chains(graph, starts):
    children = {}
    for node in graph["nodes"]:
        children.setdefault(node.get("input"), []).append(node)
    found = list(starts)
    for node in found:
        found.extend(children.get(node["id"], []))
    return {node["id"] for node in found}


def _ordered(graph, targets=None):
    """Ноды, достижимые от стартов, после всех нод, от которых зависят. targets — идентификаторы стартов.

    Ветки targets тянут за собой ноды других веток, связанные с ними через параметры.
    """
    by_id = {node["id"]: node for node in graph["nodes"]}
    starts = [node for node in graph["nodes"] if node["type"] == START]
    reachable = _chains(graph, starts)
    wanted = reachable if targets is None else _chains(graph, [n for n in starts if n["id"] in targets])
    order, seen = [], set()

    # Ноды без основного входа считаются, если от них через параметры зависит нода цепочки старта.
    def visit(node_id):
        if node_id in seen or node_id not in by_id:
            return
        seen.add(node_id)
        for source in dependencies(by_id[node_id]):
            visit(source)
        order.append(by_id[node_id])

    for node in graph["nodes"]:
        if node["id"] in wanted:
            visit(node["id"])
    return order


def _component_graph(graph):
    graph = resolve_links(graph)
    catalog = catalog_components(graph)
    nodes = []
    for node in graph["nodes"]:
        component = catalog.get(str(node["params"].get("component_id"))) if node["type"] == COMPONENT else None
        if component:
            params = dict(node["params"])
            links = dict(node.get("links", {}))
            if component["cutter"]:
                params.update(cut="component", cut_model_id=None)
                links.pop("cut_model_id", None)
            if component["base"]:
                links.pop("base_model_id", None)
                params.pop("base_model_id", None)
            elif params.get("base_model_id") or "base_model_id" in links:
                params["component_id"] = None
                if component["cutter"]:
                    params.update(cut="model", cut_model_id=component["cutter"])
            node = {**node, "params": params, "links": links}
        nodes.append(node)
    return {**graph, "nodes": nodes}


def node_keys(graph):
    """Ключи кэша нод по текущим хешам каталога. У ноды вне цепочки старта ключа нет."""
    graph = _component_graph(graph)
    order = _ordered(graph)
    ids = {model_id for node in order for model_id in OPERATIONS[node["type"]].reads(_local(node))}
    hashes = dict(StlModel.objects.filter(pk__in=ids - {None}).values_list("pk", "stl_sha256"))
    keys = {}
    for node in order:
        operation = OPERATIONS[node["type"]]
        parts = [
            KEY_VERSION,
            node["type"],
            operation.settings(node["params"]),
            keys.get(node.get("input")),
            [hashes.get(model_id) for model_id in operation.reads(_local(node))],
            [[key, keys.get(source)] for key, source in sorted(node.get("links", {}).items())],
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


def _compute(node, key, source_output, linked):
    """Выполнить операцию ноды. Возвращает ключ файла рабочей копии и отчёт проверки."""
    operation = OPERATIONS[node["type"]]
    if operation.reports:
        working = results.read(source_output)
        return source_output, geometry.analyze(working).to_dict() if working else {}
    if _cached(key):
        return key, {}
    copies = {name: results.read(output) for name, output in linked.items()}
    result = operation.run(results.read(source_output), _local(node), _read_model, copies)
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
    _prepare(flow_id, targets)()


def _prepare(flow_id, targets):
    graph = _component_graph(Flow.objects.get(pk=flow_id).graph)
    order = _ordered(graph, targets)
    keys = node_keys(graph)
    stored = {state.node_id: state for state in NodeState.objects.filter(flow_id=flow_id)}
    cached = {
        node["id"]: stored[node["id"]] for node in order if _is_actual(stored.get(node["id"]), keys[node["id"]])
    }
    orphans = {stored[node["id"]].output for node in order if node["id"] in stored}
    with transaction.atomic():
        for node in order:
            NodeState.objects.update_or_create(
                flow_id=flow_id,
                node_id=node["id"],
                defaults={"state": NodeState.RUNNING, "key": keys[node["id"]], "output": cached[node["id"]].output if node["id"] in cached else "", "error": "", "report": {}},
            )
    return lambda: _execute(flow_id, order, keys, cached, orphans)


def _execute(flow_id, order, keys, cached, orphans):
    outputs = {}
    for node in order:
        key = keys[node["id"]]
        source = node.get("input")
        links = node.get("links", {})
        fields = {"state": NodeState.DONE}
        # Файл и ссылка на него пишутся порознь: между ними его не должна удалить очистка другого флоу.
        held = (key, outputs.get(source, ""), *(outputs.get(linked, "") for linked in links.values()))
        with results.holding(*held):
            if any(dependency not in outputs for dependency in dependencies(node)):
                fields["state"] = NodeState.BLOCKED
            elif node["id"] in cached:
                previous = cached[node["id"]]
                outputs[node["id"]] = previous.output
                fields.update(output=previous.output, report=previous.report)
            else:
                try:
                    linked = {name: outputs[linked] for name, linked in links.items()}
                    fields["output"], fields["report"] = _compute(node, key, outputs.get(source, ""), linked)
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
            OPERATIONS[node["type"]].check(_local(node))
        except CalculationError as error:
            errors[node["id"]] = error
    return errors


def _after(graph, sources):
    """Ноды, которые через вход или связи параметров зависят от ноды из sources."""
    by_id = {node["id"]: node for node in graph["nodes"]}
    memo = {}

    def depends(node_id):
        if node_id not in memo:
            memo[node_id] = False
            memo[node_id] = any(
                source in sources or depends(source) for source in dependencies(by_id[node_id]) if source in by_id
            )
        return memo[node_id]

    return {node_id for node_id in by_id if depends(node_id)}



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
    graph = _component_graph(flow.graph)
    errors = _catalog_errors(graph)
    halted = _after(graph, errors)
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
    """Вернуть начальные состояния нод или None, если расчёт уже идёт."""
    flow = Flow.objects.get(pk=flow_id)
    with _active_lock:
        if flow_id in _active:
            return None
        _active.add(flow_id)

    try:
        execute = _prepare(flow_id, targets)
        initial_states = node_states(flow)
    except Exception:
        with _active_lock:
            _active.discard(flow_id)
        raise

    def job():
        try:
            execute()
        except Flow.DoesNotExist:
            pass
        finally:
            NodeState.objects.filter(flow_id=flow_id, state=NodeState.RUNNING).update(state=NodeState.INTERRUPTED)
            with _active_lock:
                _active.discard(flow_id)
            if threading.current_thread() is not threading.main_thread():
                connection.close()

    _spawn(job)
    return initial_states
