from django.test import TestCase

from editor import services
from editor.models import Flow
from library.services import LibraryError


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
