from django.test import TestCase

from editor import services
from editor.models import Flow
from library import services as library
from library.services import LibraryError
from library.tests.test_models import make_model


class FlowTests(TestCase):
    def test_flow_is_created_by_name(self):
        flow = services.create_flow("  Каменный   пол ")
        self.assertEqual(flow.name, "Каменный пол")
        self.assertEqual(list(Flow.objects.all()), [flow])

    def test_name_follows_library_rules(self):
        flow = services.create_flow("Пол")
        for name in ("   ", "я" * 201):
            with self.subTest(name=name[:3]):
                with self.assertRaises(LibraryError):
                    services.create_flow(name)
                with self.assertRaises(LibraryError):
                    services.rename_flow(flow.pk, name)
        self.assertEqual([f.name for f in Flow.objects.all()], ["Пол"])

    def test_flow_is_renamed(self):
        flow = services.create_flow("Пол")
        services.rename_flow(flow.pk, " Стена ")
        flow.refresh_from_db()
        self.assertEqual(flow.name, "Стена")

    def test_flow_is_deleted(self):
        flow = services.create_flow("Пол")
        other = services.create_flow("Стена")
        services.delete_flow(flow.pk)
        self.assertEqual(list(Flow.objects.all()), [other])

    def test_missing_flow_is_reported(self):
        with self.assertRaises(Flow.DoesNotExist):
            services.rename_flow(404, "Пол")
        with self.assertRaises(Flow.DoesNotExist):
            services.delete_flow(404)


def node(node_id, kind, source=None, **params):
    return {"id": node_id, "type": kind, "x": 10, "y": -20.5, "input": source, "params": params}


def graph(*nodes, view=None):
    return {"view": view, "nodes": list(nodes)}


def start(node_id="s", name="Старт"):
    return node(node_id, "start", name=name)


class GraphTests(TestCase):
    def test_new_flow_has_single_start(self):
        nodes = services.create_flow("Пол").graph["nodes"]
        self.assertEqual([(n["type"], n["input"], n["params"]) for n in nodes], [("start", None, {"name": "Старт"})])

    def test_new_flow_graph_is_valid(self):
        flow = services.create_flow("Пол")
        services.save_graph(flow.pk, flow.graph)

    def test_valid_graph_is_stored_as_sent(self):
        flow = services.create_flow("Пол")
        sent = graph(
            start(name="Варианты"),
            node("a", "result", "s"),
            node("b", "result", "s"),
            node("free", "result"),
            view={"x": 12.5, "y": -40, "scale": 0.8},
        )
        services.save_graph(flow.pk, sent)
        flow.refresh_from_db()
        self.assertEqual(flow.graph, sent)

    def test_invalid_graph_is_rejected_and_nothing_is_stored(self):
        flow = services.create_flow("Пол")
        before = flow.graph
        cases = {
            "неизвестный тип": graph(start(), node("a", "effect", "s")),
            "вход у старта": graph(start(), start("t") | {"input": "s"}),
            "выход у результата": graph(start(), node("a", "result", "s"), node("b", "result", "a")),
            "два входа": graph(start(), start("t"), node("a", "result", ["s", "t"])),
            "связь с собой": graph(node("a", "result", "a")),
            "вход от неизвестной ноды": graph(start(), node("a", "result", "нет")),
            "повтор идентификатора": graph(start(), start()),
            "пустой идентификатор": graph(start("")),
            "нет координат": graph({k: v for k, v in start().items() if k != "x"}),
            "координата не число": graph(start() | {"x": "10"}),
            "бесконечная координата": graph(start() | {"y": float("inf")}),
            "старт без имени": graph(start(name="  ")),
            "нода не объект": graph("start"),
            "ноды не список": {"view": None, "nodes": {}},
            "нет нод": {"view": None},
            "граф не объект": [],
            "нулевой масштаб": graph(start(), view={"x": 0, "y": 0, "scale": 0}),
            "холст без положения": graph(start(), view={"scale": 1}),
        }
        for label, sent in cases.items():
            with self.subTest(label):
                with self.assertRaises(LibraryError):
                    services.save_graph(flow.pk, sent)
                flow.refresh_from_db()
                self.assertEqual(flow.graph, before)

    def test_saving_graph_of_missing_flow_is_reported(self):
        with self.assertRaises(Flow.DoesNotExist):
            services.save_graph(404, graph(start()))

    def test_cycle_is_named_in_refusal(self):
        flow = services.create_flow("Пол")
        looped = graph(node("a", "result", "c"), node("b", "result", "a"), node("c", "result", "b"))
        with self.assertRaisesMessage(LibraryError, "цикл"):
            services.save_graph(flow.pk, looped)


class NodeDisplayTests(TestCase):
    def test_collapsed_state_and_block_lists_are_stored_and_returned(self):
        flow = services.create_flow("Пол")
        shown = node("a", "result", "s") | {"collapsed": True, "hidden": ["rot"], "open": ["pos", "scale"]}
        plain = node("b", "result", "s") | {"collapsed": False, "hidden": [], "open": []}
        sent = graph(start(), shown, plain, node("old", "result"))
        services.save_graph(flow.pk, sent)
        flow.refresh_from_db()
        self.assertEqual(flow.graph, sent)

    def test_new_start_is_expanded_with_no_hidden_or_open_blocks(self):
        (first,) = services.create_flow("Пол").graph["nodes"]
        self.assertEqual((first["collapsed"], first["hidden"], first["open"]), (False, [], []))

    def test_malformed_display_state_is_rejected(self):
        flow = services.create_flow("Пол")
        before = flow.graph
        cases = {
            "свёрнутость не флажок": {"collapsed": 1},
            "скрытые блоки не список": {"hidden": "pos"},
            "раскрытые блоки не список": {"open": {"pos": True}},
            "блок не строка": {"hidden": [3]},
            "пустое имя блока": {"open": [""]},
            "блок повторяется": {"hidden": ["pos", "pos"]},
        }
        for label, display in cases.items():
            with self.subTest(label):
                with self.assertRaises(LibraryError):
                    services.save_graph(flow.pk, graph(start(), node("a", "result", "s") | display))
                flow.refresh_from_db()
                self.assertEqual(flow.graph, before)


def model(node_id, source=None, **params):
    return node(node_id, "model", source, **{"model_id": None, "position": [0, 0, 0], "rotation": [0, 0, 0]} | params)


class ModelNodeTests(TestCase):
    def test_model_is_accepted_at_start_middle_and_end_of_chain(self):
        flow = services.create_flow("Пол")
        sent = graph(
            start(),
            model("a", "s", model_id=7),
            model("b", "a", model_id=7, position=[10, -2.5, 0], rotation=[90, 0, 45.5]),
            model("c", "b"),
            node("r", "result", "b"),
        )
        services.save_graph(flow.pk, sent)
        flow.refresh_from_db()
        self.assertEqual(flow.graph, sent)

    def test_invalid_model_params_are_rejected(self):
        flow = services.create_flow("Пол")
        before = flow.graph
        cases = {
            "нет положения": node("a", "model", model_id=None, rotation=[0, 0, 0]),
            "нет поворота": node("a", "model", model_id=None, position=[0, 0, 0]),
            "нет ссылки на модель": node("a", "model", position=[0, 0, 0], rotation=[0, 0, 0]),
            "две координаты": model("a", position=[0, 0]),
            "четыре угла": model("a", rotation=[0, 0, 0, 0]),
            "положение не список": model("a", position={"x": 0, "y": 0, "z": 0}),
            "координата строкой": model("a", position=[0, "1", 0]),
            "бесконечный угол": model("a", rotation=[0, float("inf"), 0]),
            "угол флажком": model("a", rotation=[0, True, 0]),
            "идентификатор строкой": model("a", model_id="7"),
            "дробный идентификатор": model("a", model_id=7.5),
            "идентификатор флажком": model("a", model_id=True),
            "нулевой идентификатор": model("a", model_id=0),
        }
        for label, broken in cases.items():
            with self.subTest(label):
                with self.assertRaises(LibraryError):
                    services.save_graph(flow.pk, graph(start(), broken))
                flow.refresh_from_db()
                self.assertEqual(flow.graph, before)

    def test_flow_does_not_block_deleting_its_model(self):
        flow = services.create_flow("Пол")
        plate = make_model("Плита")
        sent = graph(start(), model("a", "s", model_id=plate.pk, position=[1, 2, 3]))
        services.save_graph(flow.pk, sent)
        library.delete_model(plate.pk)
        flow.refresh_from_db()
        self.assertEqual(flow.graph, sent)
        services.save_graph(flow.pk, sent)

    def test_catalog_models_describe_only_models_that_still_exist(self):
        plate = make_model("Плита")
        gone = make_model("Стена")
        sent = graph(start(), model("a", "s", model_id=plate.pk), model("b", "a", model_id=gone.pk), model("c", "b"))
        library.delete_model(gone.pk)
        self.assertEqual(
            services.catalog_models(sent), {str(plate.pk): {"name": "Плита", "url": plate.viewer_url}}
        )
