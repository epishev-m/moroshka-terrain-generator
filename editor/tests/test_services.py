from unittest import mock

from django.test import TestCase

from editor import services
from editor.models import Flow
from library import services as library
from library.services import LibraryError
from library.models import Component
from library.tests.test_models import make_component, make_model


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
        shown = node("a", "result", "s") | {"collapsed": True, "hidden": ["rot"], "open": ["pos", "scale"], "width": 360, "height": 420}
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
            "ширина не число": {"width": "300"},
            "ширина не больше нуля": {"width": 0},
            "высота не число": {"height": True},
            "высота не больше нуля": {"height": -5},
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


def component(node_id, source=None, **params):
    defaults = {"component_id": None, "cut": "component", "cut_model_id": None, "position": [0, 0, 0], "rotation": [0, 0, 0]}
    return node(node_id, "component", source, **defaults | params)


class ChamferNodeTests(TestCase):
    def test_chamfer_after_model_or_component_is_stored(self):
        flow = services.create_flow("Пол")
        sent = graph(
            start(),
            model("a", "s", model_id=7),
            node("f", "chamfer", "a", size=0.5),
            component("c", "f", component_id=3),
            node("g", "chamfer", "c", size=1),
            linked(model("m", "s"), model_id="g"),
        )
        services.save_graph(flow.pk, sent)
        flow.refresh_from_db()
        self.assertEqual(flow.graph, sent)

    def test_invalid_chamfer_is_rejected(self):
        flow = services.create_flow("Пол")
        before = flow.graph
        cases = {
            "нет размера": node("f", "chamfer", "a"),
            "нулевой размер": node("f", "chamfer", "a", size=0),
            "отрицательный размер": node("f", "chamfer", "a", size=-1),
            "размер строкой": node("f", "chamfer", "a", size="0.5"),
            "сразу после старта": node("f", "chamfer", "s", size=0.5),
        }
        for label, broken in cases.items():
            with self.subTest(label):
                with self.assertRaises(LibraryError):
                    services.save_graph(flow.pk, graph(start(), model("a", "s", model_id=7), broken))
                flow.refresh_from_db()
                self.assertEqual(flow.graph, before)


def mount_holes(node_id, source=None, **params):
    return node(node_id, "mount_holes", source, **{"per_side": 2, "model_id": None} | params)


class MountHolesNodeTests(TestCase):
    def test_mount_holes_after_model_or_component_are_stored(self):
        flow = services.create_flow("Пол")
        sent = graph(
            start(),
            start("t", "Вырез"),
            model("p", "t", model_id=5),
            model("a", "s", model_id=7),
            mount_holes("h", "a", model_id=5),
            component("c", "h", component_id=3),
            linked(mount_holes("g", "c", per_side=3), model_id="p"),
            linked(model("m", "s"), model_id=("h", "model_id")),
            node("r", "result", "g"),
        )
        services.save_graph(flow.pk, sent)
        flow.refresh_from_db()
        self.assertEqual(flow.graph, sent)

    def test_catalog_models_include_the_cutter(self):
        cutter = make_model("Гнездо")
        sent = graph(start(), model("a", "s", model_id=7), mount_holes("h", "a", model_id=cutter.pk))
        self.assertEqual(services.catalog_models(sent), {str(cutter.pk): {"name": "Гнездо", "url": cutter.viewer_url}})

    def test_invalid_mount_holes_are_rejected(self):
        flow = services.create_flow("Пол")
        before = flow.graph
        cases = {
            "нет числа": node("h", "mount_holes", "a", model_id=None),
            "ноль на стороне": mount_holes("h", "a", per_side=0),
            "дробное число": mount_holes("h", "a", per_side=1.5),
            "число строкой": mount_holes("h", "a", per_side="2"),
            "число флажком": mount_holes("h", "a", per_side=True),
            "нет ссылки на вырез": node("h", "mount_holes", "a", per_side=2),
            "вырез строкой": mount_holes("h", "a", model_id="5"),
            "вырез каталога при связи": linked(mount_holes("h", "a", model_id=5), model_id="a"),
            "компонент в вырезе": linked(mount_holes("h", "a"), model_id="k"),
            "сразу после старта": mount_holes("h", "s"),
        }
        for label, broken in cases.items():
            with self.subTest(label):
                with self.assertRaises(LibraryError):
                    services.save_graph(
                        flow.pk, graph(start(), model("a", "s", model_id=7), component("k", "s"), broken)
                    )
                flow.refresh_from_db()
                self.assertEqual(flow.graph, before)


class ComponentNodeTests(TestCase):
    def test_instance_params_are_stored_and_returned(self):
        flow = services.create_flow("Пол")
        sent = graph(
            start(),
            component("a", "s"),
            component("b", "a", component_id=3, cut="none", position=[1, 2.5, -3], rotation=[0, 90, 0]),
            component("c", "b", component_id=3, cut="model", cut_model_id=8),
            node("r", "result", "c"),
        )
        services.save_graph(flow.pk, sent)
        flow.refresh_from_db()
        self.assertEqual(flow.graph, sent)

    def test_invalid_instance_params_are_rejected(self):
        flow = services.create_flow("Пол")
        before = flow.graph
        cases = {
            "нет ссылки на компонент": node("a", "component", cut="none", cut_model_id=None, position=[0, 0, 0], rotation=[0, 0, 0]),
            "идентификатор строкой": component("a", component_id="3"),
            "нет режима выреза": node("a", "component", component_id=None, position=[0, 0, 0], rotation=[0, 0, 0]),
            "неизвестный режим выреза": component("a", cut="auto"),
            "режим выреза списком": component("a", cut=["none"]),
            "другая модель без модели": component("a", cut="model"),
            "модель выреза строкой": component("a", cut="model", cut_model_id="8"),
            "модель при вырезе из компонента": component("a", cut_model_id=8),
            "модель без выреза": component("a", cut="none", cut_model_id=8),
            "две координаты": component("a", position=[0, 0]),
            "нет поворота": node("a", "component", component_id=None, cut="none", cut_model_id=None, position=[0, 0, 0]),
        }
        for label, broken in cases.items():
            with self.subTest(label):
                with self.assertRaises(LibraryError):
                    services.save_graph(flow.pk, graph(start(), broken))
                flow.refresh_from_db()
                self.assertEqual(flow.graph, before)

    def test_flow_does_not_block_deleting_its_component(self):
        flow = services.create_flow("Пол")
        hatch = make_component("Люк")
        sent = graph(start(), component("a", "s", component_id=hatch.pk))
        services.save_graph(flow.pk, sent)
        library.delete_component(hatch.pk)
        services.save_graph(flow.pk, sent)
        self.assertEqual(services.catalog_components(sent), {})

    def test_graph_stays_savable_when_catalog_base_becomes_the_chosen_cutout(self):
        flow = services.create_flow("Пол")
        hatch = make_component("Люк")
        sent = graph(start(), component("a", "s", component_id=hatch.pk, cut="model", cut_model_id=hatch.model_id))
        services.save_graph(flow.pk, sent)
        flow.refresh_from_db()
        self.assertEqual(flow.graph, sent)


def instance(component_id, cut="component", cut_model_id=None):
    return {"component_id": component_id, "cut": cut, "cut_model_id": cut_model_id}


class InstanceTests(TestCase):
    def test_component_choice_lists_components_by_name_and_marks_those_without_base(self):
        hatch = make_component("Люк")
        empty = Component.objects.create(name="Заготовка люка")
        only_cutout = Component.objects.create(name="Люк без детали", cutter=make_model("Проём"))
        make_component("Решётка")
        found = services.find_components("  ЛЮК ")
        self.assertEqual(set(found), {hatch, empty, only_cutout})
        self.assertEqual({item.name for item in found if item.model_id is None}, {"Заготовка люка", "Люк без детали"})
        self.assertEqual(services.find_components("").count(), 4)

    def test_empty_component_and_component_with_only_cutout_cannot_be_chosen(self):
        empty = Component.objects.create(name="Заготовка люка")
        only_cutout = Component.objects.create(name="Люк без детали", cutter=make_model("Проём"))
        for bare in (empty, only_cutout):
            for cut in ("component", "none"):
                with self.subTest(bare.name, cut=cut), self.assertRaisesMessage(LibraryError, "Нет основы"):
                    services.resolve_instance(instance(bare.pk, cut))
        with self.assertRaisesMessage(LibraryError, "Нет основы"):
            services.resolve_instance(instance(only_cutout.pk, "model", make_model("Круг").pk))

    def test_cutout_follows_the_mode_of_the_instance(self):
        opening = make_model("Проём")
        circle = make_model("Круг")
        hatch = make_component("Люк", cutter=opening)
        plain = make_component("Панель")
        self.assertEqual(services.resolve_instance(instance(hatch.pk)), (hatch, hatch.model, opening))
        self.assertEqual(services.resolve_instance(instance(plain.pk)), (plain, plain.model, None))
        self.assertEqual(services.resolve_instance(instance(hatch.pk, "none")), (hatch, hatch.model, None))
        self.assertEqual(services.resolve_instance(instance(hatch.pk, "model", circle.pk)), (hatch, hatch.model, circle))

    def test_base_of_the_component_is_refused_as_its_cutout(self):
        hatch = make_component("Люк", cutter=make_model("Проём"))
        with self.assertRaisesMessage(LibraryError, "Смените или отключите вырез"):
            services.resolve_instance(instance(hatch.pk, "model", hatch.model_id))

    def test_base_of_another_component_is_accepted_as_cutout(self):
        hatch = make_component("Люк")
        grate = make_component("Решётка")
        self.assertEqual(services.resolve_instance(instance(hatch.pk, "model", grate.model_id)).cutter, grate.model)

    def test_choosing_cutout_in_node_leaves_catalog_component_unchanged(self):
        opening = make_model("Проём")
        hatch = make_component("Люк", cutter=opening)
        services.instance_catalog(instance(hatch.pk, "model", make_model("Круг").pk))
        services.instance_catalog(instance(hatch.pk, "none"))
        hatch.refresh_from_db()
        self.assertEqual(hatch.cutter, opening)

    def test_lost_references_are_reported_without_falling_back_to_catalog_cutout(self):
        hatch = make_component("Люк", cutter=make_model("Проём"))
        circle = make_model("Круг")
        lost = instance(hatch.pk, "model", circle.pk)
        library.delete_model(circle.pk)
        with self.assertRaisesMessage(LibraryError, "Модель выреза удалена"):
            services.resolve_instance(lost)
        with self.assertRaisesMessage(LibraryError, "Компонент удалён"):
            services.resolve_instance(instance(hatch.pk + 100))
        with self.assertRaisesMessage(LibraryError, "Выберите компонент"):
            services.resolve_instance(instance(None))

    def test_malformed_instance_is_refused_before_catalog_lookup(self):
        hatch = make_component("Люк")
        for broken in (instance(hatch.pk, "auto"), instance(hatch.pk, "model"), instance("x"), instance(hatch.pk, "none", 5)):
            with self.subTest(broken), self.assertRaises(LibraryError):
                services.instance_catalog(broken)

    def test_instance_catalog_describes_component_and_models_the_preview_needs(self):
        opening = make_model("Проём")
        circle = make_model("Круг")
        hatch = make_component("Люк", cutter=opening)
        entry = {"name": "Люк", "url": hatch.get_absolute_url(), "base": hatch.model_id, "cutter": opening.pk}
        described = lambda *models: {str(m.pk): {"name": m.name, "url": m.viewer_url} for m in models}
        self.assertEqual(
            services.instance_catalog(instance(hatch.pk)),
            {"components": {str(hatch.pk): entry}, "models": described(hatch.model, opening)},
        )
        self.assertEqual(
            services.instance_catalog(instance(hatch.pk, "model", circle.pk)),
            {"components": {str(hatch.pk): entry}, "models": described(hatch.model, opening, circle)},
        )

    def test_flow_catalog_covers_components_bases_and_cutouts_that_still_exist(self):
        opening = make_model("Проём")
        circle = make_model("Круг")
        gone = make_model("Квадрат")
        plate = make_model("Плита")
        hatch = make_component("Люк", cutter=opening)
        bare = Component.objects.create(name="Заготовка люка")
        sent = graph(
            start(),
            model("m", "s", model_id=plate.pk),
            component("a", "m", component_id=hatch.pk),
            component("b", "a", component_id=hatch.pk, cut="model", cut_model_id=circle.pk),
            component("c", "b", component_id=bare.pk, cut="model", cut_model_id=gone.pk),
            component("d", "c"),
        )
        library.delete_model(gone.pk)
        self.assertEqual(
            services.catalog_components(sent),
            {
                str(hatch.pk): {"name": "Люк", "url": hatch.get_absolute_url(), "base": hatch.model_id, "cutter": opening.pk},
                str(bare.pk): {"name": "Заготовка люка", "url": bare.get_absolute_url(), "base": None, "cutter": None},
            },
        )
        self.assertEqual(
            set(services.catalog_models(sent)), {str(m.pk) for m in (plate, hatch.model, opening, circle)}
        )



def linked(item, **links):
    """Строка — выход ноды, пара (нода, параметр) — выход параметра."""
    written = {key: {"node": v} if isinstance(v, str) else {"node": v[0], "param": v[1]} for key, v in links.items()}
    return item | {"links": written}


class ParameterLinkTests(TestCase):
    def test_model_parameters_fed_from_model_output_are_stored_and_returned(self):
        flow = services.create_flow("Пол")
        sent = graph(
            start(),
            start("t", "Вырез"),
            model("p", "t", model_id=7),
            linked(model("a", "s"), model_id="p"),
            linked(component("b", "a", component_id=3, cut="model"), cut_model_id="p"),
            linked(model("c", "b"), model_id="p"),
        )
        services.save_graph(flow.pk, sent)
        flow.refresh_from_db()
        self.assertEqual(flow.graph, sent)

    def test_broken_parameter_links_are_rejected(self):
        flow = services.create_flow("Пол")
        before = flow.graph
        cases = {
            "связи не словарь": [linked(model("a"), model_id="m") | {"links": ["m"]}],
            "компонент в параметре модели": [component("k", "s"), linked(model("a"), model_id="k")],
            "модель в параметре компонента": [linked(component("k"), component_id="m")],
            "от старта": [linked(model("a"), model_id="s")],
            "вырез от старта": [linked(component("b", component_id=3, cut="model"), cut_model_id="s")],
            "чужой параметр": [linked(model("a"), position="m")],
            "вырез у модели": [linked(model("a"), cut_model_id="m")],
            "у результата": [linked(node("r", "result"), model_id="m")],
            "нет ноды": [linked(model("a"), model_id="x")],
            "модель каталога при связи": [linked(model("a", model_id=7), model_id="m")],
            "вырез не в режиме модели": [linked(component("b"), cut_model_id="m")],
            "вырез каталога при связи": [linked(component("b", cut="model", cut_model_id=7), cut_model_id="m")],
            "пустой вырез без связи": [component("b", cut="model")],
            "цикл через параметр": [linked(model("a", "s"), model_id="b"), model("b", "a")],
            "связь на себя": [linked(model("a", "s"), model_id="a")],
        }
        for label, nodes in cases.items():
            with self.subTest(label):
                with self.assertRaises(LibraryError):
                    services.save_graph(flow.pk, graph(start(), model("m", "s", model_id=7), *nodes))
                flow.refresh_from_db()
                self.assertEqual(flow.graph, before)

    def test_link_is_allowed_by_data_of_the_output_not_by_node_type(self):
        flow = services.create_flow("Пол")
        future = {"input": None, "output": services.MODEL_DATA}
        other = {"input": None, "output": "текстура"}
        with mock.patch.dict(services.NODE_TYPES, {"future": future, "other": other}):
            services.save_graph(flow.pk, graph(start(), node("f", "future"), linked(model("a", "s"), model_id="f")))
            with self.assertRaisesMessage(LibraryError, "Выход ноды отдаёт не те данные"):
                services.save_graph(flow.pk, graph(start(), node("o", "other"), linked(model("a", "s"), model_id="o")))
            with self.assertRaisesMessage(LibraryError, "Выход ноды отдаёт не те данные"):
                services.save_graph(flow.pk, graph(node("o", "other"), node("r", "result", "o")))

    def test_parameter_output_feeds_parameter_of_another_node(self):
        flow = services.create_flow("Пол")
        sent = graph(
            start(),
            model("p", "s", model_id=7),
            linked(model("a", "p"), model_id=("p", "model_id")),
            linked(component("b", "a", component_id=3, cut="model"), cut_model_id=("a", "model_id")),
        )
        services.save_graph(flow.pk, sent)
        flow.refresh_from_db()
        self.assertEqual(flow.graph, sent)

    def test_component_parameter_passes_catalog_reference_through_links(self):
        sent = graph(start(), component("a", "s", component_id=3),
                     linked(component("b"), component_id="a"),
                     linked(component("c"), component_id=("b", "component_id")))
        services.check_graph(sent)
        resolved = services.resolve_links(sent)
        self.assertEqual(resolved["nodes"][-1]["params"]["component_id"], 3)
        with self.assertRaises(LibraryError):
            services.check_graph(graph(start(), model("m", "s"),
                                       linked(component("b"), component_id=("m", "model_id"))))

    def test_broken_parameter_output_links_are_rejected(self):
        flow = services.create_flow("Пол")
        cases = {
            "у параметра нет выхода": [model("m", "s"), linked(model("a"), model_id=("m", "position"))],
            "у результата нет параметров": [node("r", "result", "s"), linked(model("a"), model_id=("r", "model_id"))],
            "лишнее поле": [model("m", "s"), linked(model("a"), model_id="m") | {"links": {"model_id": {"node": "m", "x": 1}}}],
            "параметр на себя": [linked(model("a", "s"), model_id=("a", "model_id"))],
            "кольцо параметров": [
                linked(model("a", "s"), model_id=("b", "model_id")),
                linked(model("b", "s"), model_id=("a", "model_id")),
            ],
        }
        for label, nodes in cases.items():
            with self.subTest(label):
                with self.assertRaises(LibraryError):
                    services.save_graph(flow.pk, graph(start(), *nodes))

    def test_parameter_output_does_not_depend_on_the_working_copy_of_its_node(self):
        flow = services.create_flow("Пол")
        sent = graph(start(), model("p", "s", model_id=7), linked(component("b", "p", component_id=3, cut="model"), cut_model_id=("p", "model_id")))
        services.save_graph(flow.pk, sent)
        within_chain = graph(start(), model("p", "b", model_id=7), linked(component("b", "s", component_id=3, cut="model"), cut_model_id=("p", "model_id")))
        services.save_graph(flow.pk, within_chain)

    def test_links_are_resolved_to_catalog_value_or_node_output(self):
        resolved = services.resolve_links(
            graph(
                start(),
                model("p", "s", model_id=7),
                linked(model("a", "p"), model_id=("p", "model_id")),
                linked(model("b", "a"), model_id=("a", "model_id")),
                linked(model("c", "b"), model_id="p"),
                linked(model("d", "c"), model_id=("c", "model_id")),
                component("k", "s", component_id=3),
                linked(model("e", "s"), model_id=("k", "cut_model_id")),
            )
        )
        by_id = {item["id"]: item for item in resolved["nodes"]}
        self.assertEqual((by_id["b"]["params"]["model_id"], by_id["b"]["links"]), (7, {}))
        self.assertEqual(by_id["d"]["links"], {"model_id": "p"})
        self.assertEqual((by_id["e"]["params"]["model_id"], by_id["e"]["links"]), (None, {}))
