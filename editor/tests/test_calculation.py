import io
import json
import shutil
from pathlib import Path
from unittest import mock

import numpy as np
import trimesh
from django.urls import reverse

import geometry
from editor import calculation, results, services
from editor.models import Flow, NodeState
from library import services as library
from library.models import Component
from library.tests.test_import import PNG, MediaCase, box_stl, problem_stl, stored

from .test_services import component as component_node
from .test_services import graph, node, start
from .test_services import linked as services_linked


def model_node(node_id, source, model, position=(0, 0, 0), rotation=(0, 0, 0)):
    return node(
        node_id, "model", source, model_id=model and model.pk, position=list(position), rotation=list(rotation)
    )


class CalculationCase(MediaCase):
    def setUp(self):
        super().setUp()
        self.flow = services.create_flow("Пол")

    def save(self, *nodes):
        services.save_graph(self.flow.pk, graph(*nodes))

    def run_all(self):
        calculation.calculate(self.flow.pk)

    def states(self):
        self.flow.refresh_from_db()
        return calculation.node_states(self.flow)

    def kinds(self):
        return {node_id: state["state"] for node_id, state in self.states().items()}

    def result_mesh(self, node_id):
        mesh = trimesh.load_mesh(io.BytesIO(calculation.result_bytes(self.flow.pk, node_id)), file_type="stl")
        mesh.merge_vertices()
        return mesh

    def chain(self, second_position=(5, 0, 0)):
        self.first = self.import_model(box_stl((10, 10, 10)), name="Первая")
        self.second = self.import_model(box_stl((10, 10, 4)), name="Вторая")
        self.save(
            start(),
            model_node("a", "s", self.first),
            model_node("b", "a", self.second, second_position),
            node("r", "result", "b"),
        )


class CalculateTests(CalculationCase):
    def test_result_output_feeds_chain_and_model_parameter(self):
        source = self.import_model(box_stl((10, 10, 4)), name="Плита")
        self.save(
            start(),
            model_node("a", "s", source),
            node("r", "result", "a", model_name="Плита"),
            node("next", "result", "r", model_name="Копия"),
            services_linked(model_node("linked", "s", None), model_id="r"),
        )
        self.run_all()
        self.assertEqual(set(self.kinds().values()), {"actual"})
        self.assertEqual(calculation.result_bytes(self.flow.pk, "next"), calculation.result_bytes(self.flow.pk, "r"))
        np.testing.assert_allclose(self.result_mesh("linked").bounds, self.result_mesh("r").bounds)

    def test_nodes_show_preview_before_first_run(self):
        self.chain()
        self.assertEqual(set(self.kinds().values()), {"preview"})

    def test_result_right_after_start_is_calculated_empty(self):
        self.save(start(), node("r", "result", "s"))
        self.run_all()
        states = self.states()
        self.assertEqual(self.kinds(), {"s": "actual", "r": "actual"})
        self.assertTrue(states["r"]["empty"])
        self.assertIsNone(states["r"]["url"])
        self.assertIsNone(calculation.result_bytes(self.flow.pk, "r"))

    def test_second_model_is_united_with_first_at_its_offset(self):
        self.chain()
        self.run_all()
        self.assertEqual(self.kinds(), {"s": "actual", "a": "actual", "b": "actual", "r": "actual"})
        np.testing.assert_allclose(self.result_mesh("a").bounds, [(-5, -5, -5), (5, 5, 5)], atol=1e-4)
        mesh = self.result_mesh("r")
        np.testing.assert_allclose(mesh.bounds, [(-5, -5, -5), (10, 5, 5)], atol=1e-4)
        self.assertAlmostEqual(mesh.volume, 1200, places=2)
        self.assertTrue(mesh.is_watertight)

    def test_result_gets_geometry_report_of_the_branch(self):
        self.chain()
        self.run_all()
        state = self.states()["r"]
        self.assertFalse(state["empty"])
        self.assertEqual(state["size_mm"], [15, 10, 10])
        self.assertEqual(state["warnings"], [])

    def test_report_warnings_are_shown_in_result(self):
        model = self.import_model(problem_stl("disconnected_parts"))
        self.save(start(), model_node("a", "s", model), node("r", "result", "a"))
        self.run_all()
        self.assertEqual(self.states()["r"]["warnings"], [geometry.warning_text("disconnected_parts", 2)])

    def test_catalog_stl_stays_byte_for_byte(self):
        self.chain()
        before = stored(self.first), stored(self.second)
        self.run_all()
        self.first.refresh_from_db()
        self.second.refresh_from_db()
        self.assertEqual((stored(self.first), stored(self.second)), before)

    def test_parameter_change_makes_only_dependent_nodes_stale(self):
        self.chain()
        self.run_all()
        self.save(
            start(),
            model_node("a", "s", self.first),
            model_node("b", "a", self.second, (7, 0, 0)),
            node("r", "result", "b"),
        )
        self.assertEqual(self.kinds(), {"s": "actual", "a": "actual", "b": "stale", "r": "stale"})
        self.run_all()
        self.assertEqual(set(self.kinds().values()), {"actual"})
        np.testing.assert_allclose(self.result_mesh("r").bounds, [(-5, -5, -5), (12, 5, 5)], atol=1e-4)

    def test_canvas_only_changes_keep_results_actual(self):
        self.chain()
        self.run_all()
        self.flow.refresh_from_db()
        moved = self.flow.graph
        moved["view"] = {"x": 5, "y": 5, "scale": 2}
        for item in moved["nodes"]:
            item["x"] += 100
            item["collapsed"] = True
        moved["nodes"][0]["params"]["name"] = "Другое имя"
        services.save_graph(self.flow.pk, moved)
        self.assertEqual(set(self.kinds().values()), {"actual"})

    def test_catalog_rename_keeps_result_and_stl_replacement_makes_it_stale(self):
        self.chain()
        self.run_all()
        library.update_model(self.second.pk, name="Новое имя")
        self.assertEqual(set(self.kinds().values()), {"actual"})
        library.replace_stl(
            self.second.pk, library.check_stl(box_stl((3, 3, 3))), stl_name="new.stl", preview_png=PNG
        )
        self.assertEqual(self.kinds(), {"s": "actual", "a": "actual", "b": "stale", "r": "stale"})

    def test_repeated_run_does_not_recalculate_actual_nodes(self):
        self.chain()
        self.run_all()
        with (
            mock.patch.object(geometry, "place_model", wraps=geometry.place_model) as place,
            mock.patch.object(geometry, "analyze", wraps=geometry.analyze) as analyze,
        ):
            self.run_all()
            self.assertEqual((place.call_count, analyze.call_count), (0, 0))
            self.save(
                start(),
                model_node("a", "s", self.first),
                model_node("b", "a", self.second, (7, 0, 0)),
                node("r", "result", "b"),
            )
            self.run_all()
            self.assertEqual((place.call_count, analyze.call_count), (1, 1))

    def test_autosave_keeps_calculation_state(self):
        self.chain()
        self.run_all()
        before = self.states()
        services.save_graph(self.flow.pk, self.flow.graph)
        self.assertEqual(self.states(), before)

    def test_nodes_are_shown_as_calculating_during_the_run(self):
        self.chain()
        seen = []
        place = geometry.place_model

        def spy(*args):
            seen.append(self.kinds())
            return place(*args)

        with mock.patch.object(calculation.geometry, "place_model", side_effect=spy):
            self.run_all()
        self.assertEqual(seen[0], {"s": "actual", "a": "running", "b": "running", "r": "running"})
        self.assertEqual(seen[1], {"s": "actual", "a": "actual", "b": "running", "r": "running"})

    def test_interrupted_calculation_needs_a_run_after_server_start(self):
        self.chain()
        self.run_all()
        NodeState.objects.filter(flow=self.flow, node_id__in=["b", "r"]).update(state=NodeState.RUNNING)
        self.assertEqual(self.kinds()["b"], "running")
        calculation.reset_interrupted()
        self.assertEqual(self.kinds(), {"s": "actual", "a": "actual", "b": "stale", "r": "stale"})
        self.run_all()
        self.assertEqual(set(self.kinds().values()), {"actual"})

    def test_failed_union_of_open_model_is_an_error_not_an_empty_result(self):
        solid = self.import_model(box_stl((10, 10, 10)), name="Замкнутая")
        opened = self.import_model(problem_stl("open_surface"), name="Открытая")
        self.save(
            start(),
            model_node("a", "s", solid),
            model_node("b", "a", opened),
            node("r", "result", "b"),
            start("s2", "Второй"),
            model_node("c", "s2", solid),
            node("r2", "result", "c"),
        )
        self.run_all()
        states = self.states()
        self.assertEqual(
            self.kinds(),
            {"s": "actual", "a": "actual", "b": "error", "r": "blocked", "s2": "actual", "c": "actual", "r2": "actual"},
        )
        self.assertIn("не замкнута", states["b"]["error"])
        self.assertIsNone(states["b"]["url"])
        self.assertIsNone(calculation.result_bytes(self.flow.pk, "r"))

    def test_node_without_model_is_an_error(self):
        gone = self.import_model(box_stl(), name="Удаляемая")
        self.save(start(), model_node("a", "s", None), start("s2", "Второй"), model_node("b", "s2", gone))
        library.delete_model(gone.pk)
        self.run_all()
        states = self.states()
        self.assertEqual((states["a"]["state"], states["b"]["state"]), ("error", "error"))
        self.assertEqual(states["a"]["error"], "Выберите модель из каталога.")
        self.assertEqual(states["b"]["error"], "Модель удалена из каталога. Выберите заново.")

    def test_unconnected_nodes_are_not_calculated(self):
        model = self.import_model(box_stl())
        self.save(start(), model_node("a", None, model), node("r", "result", "a"))
        self.run_all()
        self.assertEqual(self.kinds(), {"s": "actual", "a": "preview", "r": "preview"})

    def test_only_target_starts_are_calculated(self):
        model = self.import_model(box_stl())
        self.save(start(), model_node("a", "s", model), start("s2", "Второй"), model_node("b", "s2", model))
        calculation.calculate(self.flow.pk, {"s2"})
        self.assertEqual(self.kinds(), {"s": "preview", "a": "preview", "s2": "actual", "b": "actual"})

    def test_one_calculation_per_flow_at_a_time(self):
        self.chain()
        jobs = []
        with mock.patch.object(calculation, "_spawn", jobs.append):
            self.assertTrue(calculation.start(self.flow.pk))
            self.assertFalse(calculation.start(self.flow.pk))
            other = services.create_flow("Стена")
            self.assertIsNotNone(calculation.start(other.pk))
        for job in jobs:
            job()
        self.assertEqual(set(self.kinds().values()), {"actual"})
        with mock.patch.object(calculation, "_spawn", jobs.append):
            self.assertTrue(calculation.start(self.flow.pk))
        jobs[-1]()


class ComponentCase(CalculationCase):
    def setUp(self):
        super().setUp()
        self.floor = self.import_model(box_stl((20, 20, 10)), name="Пол")
        self.part = self.import_model(box_stl((2, 2, 20)), name="Стойка")
        self.cutout = self.import_model(box_stl((6, 6, 30)), name="Проём")
        self.hatch = Component.objects.create(name="Люк", model=self.part, cutter=self.cutout)

    def instance(self, source="a", **params):
        return component_node("c", source, **{"component_id": self.hatch.pk} | params)

    def save_chain(self, **params):
        self.save(start(), model_node("a", "s", self.floor), self.instance(**params), node("r", "result", "c"))

    def error(self, **params):
        self.save_chain(**params)
        self.run_all()
        self.assertEqual(self.kinds(), {"s": "actual", "a": "actual", "c": "error", "r": "blocked"})
        self.assertIsNone(calculation.result_bytes(self.flow.pk, "c"))
        return self.states()["c"]["error"]


class ComponentCalculationTests(ComponentCase):
    def test_cutout_is_subtracted_and_base_is_united(self):
        self.save_chain()
        self.run_all()
        self.assertEqual(set(self.kinds().values()), {"actual"})
        mesh = self.result_mesh("r")
        np.testing.assert_allclose(mesh.bounds, [(-10, -10, -10), (10, 10, 10)], atol=1e-4)
        self.assertAlmostEqual(mesh.volume, 4000 - 360 + 80, places=2)
        self.assertTrue(mesh.is_watertight)
        self.assertEqual(self.states()["r"]["size_mm"], [20, 20, 20])

    def test_component_right_after_start_gives_only_the_base(self):
        self.save(start(), self.instance("s", position=[5, 0, 0]), node("r", "result", "c"))
        self.run_all()
        self.assertEqual(self.kinds(), {"s": "actual", "c": "actual", "r": "actual"})
        mesh = self.result_mesh("r")
        np.testing.assert_allclose(mesh.bounds, [(4, -1, -10), (6, 1, 10)], atol=1e-4)
        self.assertAlmostEqual(mesh.volume, 80, places=2)

    def test_base_is_united_without_subtraction_when_there_is_no_cutout(self):
        plain = Component.objects.create(name="Стойка", model=self.part)
        for params in ({"component_id": plain.pk, "cut": "none"}, {"component_id": plain.pk}):
            with self.subTest(params):
                self.save_chain(**params)
                self.run_all()
                self.assertAlmostEqual(self.result_mesh("r").volume, 4000 + 40, places=2)

    def test_catalog_cutout_takes_precedence_over_fallback(self):
        slot = self.import_model(box_stl((4, 4, 30)), name="Паз")
        self.save_chain(cut="model", cut_model_id=slot.pk)
        self.run_all()
        self.assertAlmostEqual(self.result_mesh("r").volume, 4000 - 360 + 80, places=2)

    def test_missing_component_base_uses_node_parameter_with_catalog_cutout(self):
        library.remove_component_model(self.hatch.pk)
        self.save_chain(base_model_id=self.part.pk)
        self.run_all()
        self.assertAlmostEqual(self.result_mesh("r").volume, 4000 - 360 + 80, places=2)

    def test_manual_component_uses_only_shared_placement(self):
        self.save_chain(component_id=None, base_model_id=self.part.pk,
                        cut="model", cut_model_id=self.cutout.pk,
                        base_position=[30, 0, 0], cut_rotation=[90, 0, 0])
        self.run_all()
        self.assertAlmostEqual(self.result_mesh("r").volume, 4000 - 360 + 80, places=2)

    def test_placement_moves_base_and_cutout_together(self):
        self.save_chain(position=[30, 0, 0])
        self.run_all()
        mesh = self.result_mesh("r")
        np.testing.assert_allclose(mesh.bounds, [(-10, -10, -10), (31, 10, 10)], atol=1e-4)
        self.assertAlmostEqual(mesh.volume, 4000 + 80, places=2)
        self.save_chain(rotation=[90, 0, 0])
        self.run_all()
        mesh = self.result_mesh("r")
        np.testing.assert_allclose(mesh.bounds, [(-10, -10, -5), (10, 10, 5)], atol=1e-4)
        self.assertAlmostEqual(mesh.volume, 4000 - 6 * 20 * 6 + 2 * 20 * 2, places=2)

    def test_cutout_equal_to_base_is_an_error_in_the_node(self):
        library.remove_component_cutter(self.hatch.pk)
        self.assertIn("совпадает с основой", self.error(cut="model", cut_model_id=self.part.pk))
        copy = self.import_model(box_stl((2, 2, 20)), name="Копия стойки", allow_duplicate=True)
        self.assertIn("совпадает с основой", self.error(cut="model", cut_model_id=copy.pk))

    def test_failed_operation_on_open_mesh_is_an_error_not_an_empty_result(self):
        library.remove_component_cutter(self.hatch.pk)
        opened = self.import_model(problem_stl("open_surface"), name="Открытая")
        self.assertIn("модель выреза не замкнута", self.error(cut="model", cut_model_id=opened.pk))

    def test_unresolved_instance_is_an_error_in_the_node(self):
        library.remove_component_cutter(self.hatch.pk)
        blank = Component.objects.create(name="Заготовка", cutter=self.cutout)
        gone = self.import_model(box_stl((3, 3, 3)), name="Удаляемая")
        self.assertEqual(self.error(component_id=None), "Выберите компонент из каталога.")
        self.assertEqual(self.error(component_id=blank.pk), "Нет основы.")
        self.save_chain(cut="model", cut_model_id=gone.pk)
        library.delete_model(gone.pk)
        self.run_all()
        self.assertEqual(self.states()["c"]["error"], "Модель выреза удалена из каталога. Выберите заново.")

    def test_cut_mode_or_placement_change_makes_node_and_dependents_stale(self):
        library.remove_component_cutter(self.hatch.pk)
        slot = self.import_model(box_stl((4, 4, 30)), name="Паз")
        changes = (
            {"cut": "none"},
            {"cut": "model", "cut_model_id": slot.pk},
            {"position": [1, 0, 0]},
            {"rotation": [0, 0, 45]},
        )
        for params in changes:
            with self.subTest(params):
                self.save_chain()
                self.run_all()
                self.save_chain(**params)
                self.assertEqual(self.kinds(), {"s": "actual", "a": "actual", "c": "stale", "r": "stale"})

    def test_catalog_change_of_base_or_cutout_makes_node_stale(self):
        self.save_chain()
        self.run_all()
        library.update_component(self.hatch.pk, name="Люк круглый")
        self.assertEqual(set(self.kinds().values()), {"actual"})
        library.remove_component_cutter(self.hatch.pk)
        self.assertEqual(self.kinds(), {"s": "actual", "a": "actual", "c": "stale", "r": "stale"})
        self.run_all()
        self.assertAlmostEqual(self.result_mesh("r").volume, 4000 + 40, places=2)
        library.replace_stl(
            self.part.pk, library.check_stl(box_stl((2, 2, 30))), stl_name="part.stl", preview_png=PNG
        )
        self.assertEqual(self.kinds(), {"s": "actual", "a": "actual", "c": "stale", "r": "stale"})

    def test_catalog_stl_stays_byte_for_byte(self):
        models = (self.floor, self.part, self.cutout)
        before = [stored(model) for model in models]
        self.save_chain(position=[1, 2, 3], rotation=[10, 20, 30])
        self.run_all()
        for model in models:
            model.refresh_from_db()
        self.assertEqual([stored(model) for model in models], before)


class ChamferCalculationTests(CalculationCase):
    def setUp(self):
        super().setUp()
        self.plate = self.import_model(box_stl((20, 20, 5)), name="Плита")

    def save_chain(self, size=1):
        self.save(start(), model_node("a", "s", self.plate), node("f", "chamfer", "a", size=size), node("r", "result", "f"))

    def test_chamfer_is_cut_from_working_copy(self):
        self.save_chain()
        self.run_all()
        self.assertEqual(set(self.kinds().values()), {"actual"})
        mesh = self.result_mesh("r")
        self.assertTrue(mesh.is_watertight)
        self.assertAlmostEqual(mesh.volume, 20 * 20 * 5 - (400 - (324 + 4 * 361 + 400) / 6), places=3)

    def test_size_change_makes_chamfer_and_dependents_stale(self):
        self.save_chain()
        self.run_all()
        self.save_chain(size=0.5)
        self.assertEqual(self.kinds(), {"s": "actual", "a": "actual", "f": "stale", "r": "stale"})

    def test_chamfer_that_does_not_fit_is_an_error_in_the_node(self):
        self.save_chain(size=11)
        self.run_all()
        states = self.states()
        self.assertEqual((states["f"]["state"], states["r"]["state"]), ("error", "blocked"))
        self.assertIn("Уменьшите размер", states["f"]["error"])

    def test_catalog_stl_stays_byte_for_byte(self):
        self.save_chain()
        before = stored(self.plate)
        self.run_all()
        self.plate.refresh_from_db()
        self.assertEqual(stored(self.plate), before)


class MountHolesCalculationTests(CalculationCase):
    def setUp(self):
        super().setUp()
        self.tile = self.import_model(box_stl((101.6, 101.6, 10)), name="Плитка")
        # Брусок 4 × 6 × 3 в координатах выреза: устье при X = 0, ось гнезда при Y = 0.
        self.cutter = self.import_model(box_stl((4, 6, 3), offset=(2, 0, 3.5)), name="Гнездо")

    def save_chain(self, per_side=4, cutter=None, tile=None):
        cutter = cutter or self.cutter
        self.save(
            start(),
            model_node("a", "s", tile or self.tile),
            node("h", "mount_holes", "a", per_side=per_side, model_id=cutter and cutter.pk),
            node("r", "result", "h"),
        )

    def test_sockets_are_cut_from_working_copy(self):
        self.save_chain()
        self.run_all()
        self.assertEqual(set(self.kinds().values()), {"actual"})
        mesh = self.result_mesh("r")
        self.assertTrue(mesh.is_watertight)
        self.assertAlmostEqual(mesh.volume, self.result_mesh("a").volume - 16 * 4 * 6 * 3, places=3)

    def test_catalog_stl_stays_byte_for_byte(self):
        before = stored(self.tile), stored(self.cutter)
        self.save_chain()
        self.run_all()
        self.tile.refresh_from_db()
        self.cutter.refresh_from_db()
        self.assertEqual((stored(self.tile), stored(self.cutter)), before)

    def test_count_or_cutter_change_makes_node_and_dependents_stale(self):
        other = self.import_model(box_stl((3, 6, 3), offset=(1.5, 0, 3.5)), name="Мелкое гнездо")
        for change in ({"per_side": 2}, {"cutter": other}):
            with self.subTest(change=list(change)):
                self.save_chain()
                self.run_all()
                self.save_chain(**change)
                self.assertEqual(self.kinds(), {"s": "actual", "a": "actual", "h": "stale", "r": "stale"})

    def test_overlapping_sockets_are_an_error_in_the_node(self):
        self.save_chain(per_side=17)
        self.run_all()
        states = self.states()
        self.assertEqual((states["h"]["state"], states["r"]["state"]), ("error", "blocked"))
        self.assertIn("Вырезы пересекаются на стороне −X", states["h"]["error"])

    def test_each_missing_input_has_its_own_message(self):
        gone = self.import_model(box_stl((4, 6, 2), offset=(2, 0, 3)), name="Удаляемое гнездо")
        self.save(
            start(),
            node("e", "result", "s"),
            node("empty", "mount_holes", "e", per_side=2, model_id=self.cutter.pk),
            model_node("a", "s", self.tile),
            node("unset", "mount_holes", "a", per_side=2, model_id=None),
            node("lost", "mount_holes", "a", per_side=2, model_id=gone.pk),
            services_linked(node("void", "mount_holes", "a", per_side=2, model_id=None), model_id="e"),
        )
        library.delete_model(gone.pk)
        self.run_all()
        states = self.states()
        errors = {key: states[key]["error"] for key in ("empty", "unset", "lost", "void")}
        self.assertEqual({states[key]["state"] for key in errors}, {"error"})
        self.assertIn("Нет геометрии для гнёзд", errors["empty"])
        self.assertEqual(errors["unset"], "Выберите вырез гнезда из каталога.")
        self.assertEqual(errors["lost"], calculation.MODEL_LOST)
        self.assertEqual(errors["void"], calculation.LINKED_EMPTY)
        self.assertEqual(len(set(errors.values())), 4)


class ParameterLinkCalculationTests(ComponentCase):
    def test_model_parameter_takes_working_copy_of_linked_node(self):
        self.save(
            start(),
            start("t", "Деталь"),
            model_node("p", "t", self.part),
            model_node("q", "p", self.part, (4, 0, 0)),
            services_linked(model_node("a", "s", None, (0, 0, 100)), model_id="q"),
            node("r", "result", "a"),
        )
        self.run_all()
        self.assertEqual(set(self.kinds().values()), {"actual"})
        np.testing.assert_allclose(self.result_mesh("r").bounds, [(-1, -1, 90), (5, 1, 110)], atol=1e-4)

    def test_cutout_parameter_takes_working_copy_of_linked_node(self):
        library.remove_component_cutter(self.hatch.pk)
        slot = self.import_model(box_stl((4, 4, 30)), name="Паз")
        self.save(
            start(),
            start("t", "Паз"),
            model_node("p", "t", slot),
            model_node("a", "s", self.floor),
            services_linked(self.instance(cut="model"), cut_model_id="p"),
            node("r", "result", "c"),
        )
        self.run_all()
        self.assertAlmostEqual(self.result_mesh("r").volume, 4000 - 160 + 80, places=2)

    def test_running_one_start_calculates_linked_nodes_of_other_start(self):
        self.save(
            start(),
            start("t", "Деталь"),
            model_node("p", "t", self.part),
            services_linked(model_node("a", "s", None), model_id="p"),
        )
        calculation.calculate(self.flow.pk, {"s"})
        self.assertEqual(self.kinds(), {"s": "actual", "t": "actual", "p": "actual", "a": "actual"})

    def test_linked_node_without_input_is_calculated(self):
        self.save(
            start(),
            model_node("p", None, self.part),
            services_linked(model_node("a", "s", None), model_id="p"),
        )
        self.run_all()
        self.assertEqual(self.kinds(), {"s": "actual", "p": "actual", "a": "actual"})

    def test_parameter_output_gives_catalog_model_or_what_came_to_parameter(self):
        self.save(
            start(),
            start("t", "Деталь"),
            model_node("p", "t", self.part, (4, 0, 0)),
            services_linked(model_node("a", "s", None, (0, 0, 100)), model_id=("p", "model_id")),
            services_linked(model_node("b", "s", None, (0, 0, 50)), model_id="p"),
            services_linked(model_node("c", "a", None, (0, 0, -100)), model_id=("b", "model_id")),
            node("r", "result", "a"),
            node("q", "result", "c"),
        )
        self.run_all()
        np.testing.assert_allclose(self.result_mesh("r").bounds, [(-1, -1, 90), (1, 1, 110)], atol=1e-4)
        np.testing.assert_allclose(self.result_mesh("q").bounds, [(-1, -1, -110), (5, 1, 110)], atol=1e-4)

    def test_error_in_linked_node_blocks_node(self):
        self.save(
            start(),
            model_node("p", "s", None),
            services_linked(model_node("b", "s", None), model_id="p"),
        )
        self.run_all()
        self.assertEqual(self.kinds()["b"], "blocked")

    def test_change_in_linked_chain_makes_node_stale(self):
        self.save(start(), start("t"), model_node("p", "t", self.part), services_linked(model_node("a", "s", None), model_id="p"))
        self.run_all()
        self.save(start(), start("t"), model_node("p", "t", self.part, (1, 0, 0)), services_linked(model_node("a", "s", None), model_id="p"))
        self.assertEqual(self.kinds()["a"], "stale")


class CalculationPageTests(CalculationCase):
    def polled(self, response):
        found = response.content.decode().split('<script id="flow-states-data" type="application/json">')[1]
        return json.loads(found.split("</script>")[0])

    def test_flow_page_has_run_button_and_states(self):
        self.chain()
        page = self.client.get(self.flow.get_absolute_url())
        self.assertContains(page, "Запустить всё")
        self.assertContains(page, f'hx-post="{reverse("editor:flow_run", args=[self.flow.pk])}"')
        self.assertEqual(self.polled(page)["a"]["state"], "preview")
        self.assertNotContains(page, "load delay")

    def test_poll_returns_node_states(self):
        self.chain()
        self.run_all()
        url = reverse("editor:flow_states", args=[self.flow.pk])
        states = self.polled(self.client.get(url))
        self.assertEqual({key: value["state"] for key, value in states.items()}, self.kinds())
        self.assertEqual(states["r"]["size_mm"], [15, 10, 10])
        file = self.client.get(states["r"]["url"])
        self.assertEqual(b"".join(file.streaming_content), calculation.result_bytes(self.flow.pk, "r"))

    def test_poll_repeats_while_calculation_is_running(self):
        self.chain()
        self.run_all()
        url = reverse("editor:flow_states", args=[self.flow.pk])
        self.assertNotContains(self.client.get(url), "load delay")
        NodeState.objects.filter(flow=self.flow, node_id="b").update(state=NodeState.RUNNING)
        self.assertContains(self.client.get(url), f'hx-get="{url}" hx-trigger="load delay:1s"')

    def test_fast_repeat_run_shows_progress_before_final_states(self):
        self.chain()
        self.run_all()
        with mock.patch.object(calculation, "_spawn", lambda job: job()):
            response = self.client.post(reverse("editor:flow_run", args=[self.flow.pk]))
        self.assertEqual({value["state"] for value in self.polled(response).values()}, {"running"})
        self.assertContains(response, "load delay")
        final = self.client.get(reverse("editor:flow_states", args=[self.flow.pk]))
        self.assertEqual(self.polled(final)["r"]["state"], "actual")
        self.assertNotContains(final, "load delay")

    def test_poll_repeats_until_started_calculation_ends(self):
        self.chain()
        self.run_all()
        jobs = []
        with mock.patch.object(calculation, "_spawn", jobs.append):
            response = self.client.post(reverse("editor:flow_run", args=[self.flow.pk]))
        self.assertContains(response, "load delay")
        self.assertEqual({value["state"] for value in self.polled(response).values()}, {"running"})
        jobs[0]()
        response = self.client.get(reverse("editor:flow_states", args=[self.flow.pk]))
        self.assertNotContains(response, "load delay")
        self.assertEqual(self.polled(response)["r"]["state"], "actual")

    def test_run_during_active_calculation_is_reported(self):
        self.chain()
        url = reverse("editor:flow_run", args=[self.flow.pk])
        jobs = []
        with mock.patch.object(calculation, "_spawn", jobs.append):
            self.assertNotIn("HX-Trigger", self.client.post(url).headers)
            refused = self.client.post(url)
        self.assertEqual(refused.headers["HX-Trigger"], "run-refused")
        self.assertContains(refused, "load delay")
        self.assertEqual(len(jobs), 1)
        jobs[0]()

    def test_missing_flow_and_foreign_result_are_not_found(self):
        self.chain()
        self.run_all()
        name = self.states()["r"]["url"].rsplit("/", 2)[-2]
        other = services.create_flow("Стена")
        self.assertEqual(self.client.get(reverse("editor:flow_states", args=[404])).status_code, 404)
        self.assertEqual(self.client.post(reverse("editor:flow_run", args=[404])).status_code, 404)
        self.assertEqual(self.client.get(reverse("editor:flow_result", args=[other.pk, name])).status_code, 404)
        self.assertEqual(self.client.get(reverse("editor:flow_run", args=[self.flow.pk])).status_code, 405)


class StartRunTests(CalculationCase):
    def results(self):
        return {path.stem for path in Path(self.media, "editor", "results").glob("*.stl")}

    def output(self, node_id, flow=None):
        return NodeState.objects.get(flow=flow or self.flow, node_id=node_id).output

    def fork(self, second=None):
        if not hasattr(self, "solid"):
            self.solid = self.import_model(box_stl((10, 10, 10)), name="Замкнутая")
            self.low = self.import_model(box_stl((10, 10, 4)), name="Низкая")
        self.save(
            start(),
            model_node("a", "s", self.solid),
            model_node("b", "a", second or self.low, (5, 0, 0)),
            node("r", "result", "b"),
            model_node("c", "a", self.low, (0, 5, 0)),
            node("r2", "result", "c"),
            start("s2", "Второй"),
            model_node("d", "s2", self.solid),
        )

    def test_start_button_calculates_all_its_branches_and_no_other_start(self):
        self.fork()
        with mock.patch.object(calculation, "_spawn", lambda job: job()):
            response = self.client.post(reverse("editor:flow_run", args=[self.flow.pk]), {"start": "s"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self.kinds(),
            {"s": "actual", "a": "actual", "b": "actual", "r": "actual", "c": "actual", "r2": "actual",
             "s2": "preview", "d": "preview"},
        )
        np.testing.assert_allclose(self.result_mesh("r").bounds, [(-5, -5, -5), (10, 5, 5)], atol=1e-4)
        np.testing.assert_allclose(self.result_mesh("r2").bounds, [(-5, -5, -5), (5, 10, 5)], atol=1e-4)

    def test_run_of_one_start_keeps_results_of_other_starts(self):
        self.fork()
        calculation.calculate(self.flow.pk, {"s2"})
        before = self.output("d")
        calculation.calculate(self.flow.pk, {"s"})
        self.assertEqual(set(self.kinds().values()), {"actual"})
        self.assertEqual(self.output("d"), before)

    def test_common_part_of_branches_is_calculated_once(self):
        self.fork()
        with mock.patch.object(geometry, "place_model", wraps=geometry.place_model) as place:
            calculation.calculate(self.flow.pk, {"s"})
        self.assertEqual(place.call_count, 3)

    def test_same_chain_in_another_start_is_calculated_once(self):
        solid = self.import_model(box_stl((10, 10, 10)))
        self.save(start(), model_node("a", "s", solid), start("s2", "Второй"), model_node("b", "s2", solid))
        with mock.patch.object(geometry, "place_model", wraps=geometry.place_model) as place:
            self.run_all()
        self.assertEqual(place.call_count, 1)
        self.assertEqual(self.kinds(), {"s": "actual", "a": "actual", "s2": "actual", "b": "actual"})

    def test_error_blocks_dependent_nodes_and_independent_branch_is_calculated(self):
        opened = self.import_model(problem_stl("open_surface"), name="Открытая")
        self.fork(second=opened)
        calculation.calculate(self.flow.pk, {"s"})
        states = self.states()
        self.assertEqual(
            self.kinds(),
            {"s": "actual", "a": "actual", "b": "error", "r": "blocked", "c": "actual", "r2": "actual",
             "s2": "preview", "d": "preview"},
        )
        self.assertIn("не замкнута", states["b"]["error"])
        self.assertEqual(states["r2"]["size_mm"], [10, 15, 10])

    def test_every_node_after_error_is_blocked(self):
        opened = self.import_model(problem_stl("open_surface"), name="Открытая")
        solid = self.import_model(box_stl((10, 10, 10)), name="Замкнутая")
        self.save(
            start(),
            model_node("a", "s", solid),
            model_node("b", "a", opened),
            model_node("c", "b", solid, (5, 0, 0)),
            node("r", "result", "c"),
        )
        self.run_all()
        self.assertEqual(self.kinds(), {"s": "actual", "a": "actual", "b": "error", "c": "blocked", "r": "blocked"})

    def test_blocked_nodes_are_calculated_after_error_is_fixed(self):
        opened = self.import_model(problem_stl("open_surface"), name="Открытая")
        self.fork(second=opened)
        calculation.calculate(self.flow.pk, {"s"})
        self.fork()
        calculation.calculate(self.flow.pk, {"s"})
        self.assertEqual(self.kinds()["r"], "actual")
        np.testing.assert_allclose(self.result_mesh("r").bounds, [(-5, -5, -5), (10, 5, 5)], atol=1e-4)

    def test_blocked_nodes_are_calculated_after_catalog_stl_is_fixed(self):
        opened = self.import_model(problem_stl("open_surface"), name="Открытая")
        self.fork(second=opened)
        calculation.calculate(self.flow.pk, {"s"})
        library.replace_stl(
            opened.pk, library.check_stl(box_stl((10, 10, 6))), stl_name="fixed.stl", preview_png=PNG
        )
        self.assertEqual((self.kinds()["b"], self.kinds()["r"]), ("stale", "stale"))
        calculation.calculate(self.flow.pk, {"s"})
        self.assertEqual((self.kinds()["b"], self.kinds()["r"]), ("actual", "actual"))

    def test_deleting_flow_deletes_its_results(self):
        self.fork()
        self.run_all()
        self.assertEqual(len(self.results()), 3)
        services.delete_flow(self.flow.pk)
        self.assertEqual(self.results(), set())

    def test_result_shared_with_another_flow_survives_deletion(self):
        self.fork()
        self.run_all()
        other = services.create_flow("Стена")
        services.save_graph(other.pk, graph(start(), model_node("x", "s", self.solid), node("y", "result", "x")))
        calculation.calculate(other.pk)
        other.refresh_from_db()
        shared = self.output("x", other)
        self.assertEqual(shared, self.output("a"))
        services.delete_flow(self.flow.pk)
        self.assertEqual(self.results(), {shared})
        self.assertEqual(calculation.node_states(other)["y"]["size_mm"], [10, 10, 10])
        self.assertIsNotNone(calculation.result_bytes(other.pk, "y"))
        services.delete_flow(other.pk)
        self.assertEqual(self.results(), set())

    def test_recalculation_drops_replaced_results(self):
        self.fork()
        self.run_all()
        kept = {self.output("a"), self.output("c")}
        self.save(
            start(),
            model_node("a", "s", self.solid),
            model_node("b", "a", self.low, (7, 0, 0)),
            node("r", "result", "b"),
            model_node("c", "a", self.low, (0, 5, 0)),
            node("r2", "result", "c"),
        )
        self.run_all()
        self.assertEqual(self.results(), kept | {self.output("b")})

    def test_flow_deleted_during_calculation_leaves_no_results(self):
        self.fork()

        place_model = geometry.place_model

        def place(*args):
            if Flow.objects.filter(pk=self.flow.pk).exists():
                services.delete_flow(self.flow.pk)
            return place_model(*args)

        with mock.patch.object(geometry, "place_model", side_effect=place):
            calculation.calculate(self.flow.pk)
        self.assertEqual(self.results(), set())

    def test_deleted_cache_requires_recalculation(self):
        self.chain()
        self.run_all()
        url = self.states()["r"]["url"]
        shutil.rmtree(Path(self.media, "editor", "results"))
        self.assertEqual(self.kinds(), {"s": "actual", "a": "stale", "b": "stale", "r": "stale"})
        self.assertIsNone(calculation.result_bytes(self.flow.pk, "r"))
        self.assertEqual(self.client.get(url).status_code, 404)
        self.run_all()
        self.assertEqual(set(self.kinds().values()), {"actual"})
        np.testing.assert_allclose(self.result_mesh("r").bounds, [(-5, -5, -5), (10, 5, 5)], atol=1e-4)

    def test_removing_nodes_from_graph_drops_their_states_and_results(self):
        self.fork()
        self.run_all()
        kept = {self.output("a"), self.output("b")}
        self.save(
            start(),
            model_node("a", "s", self.solid),
            model_node("b", "a", self.low, (5, 0, 0)),
            node("r", "result", "b"),
        )
        self.assertEqual(
            set(NodeState.objects.filter(flow=self.flow).values_list("node_id", flat=True)), {"s", "a", "b", "r"}
        )
        self.assertEqual(self.results(), kept)
        self.assertEqual(set(self.kinds().values()), {"actual"})

    def test_cleanup_by_another_flow_keeps_result_being_recorded(self):
        self.fork()
        store = results.store

        def store_then_foreign_cleanup(key, stl_bytes):
            store(key, stl_bytes)
            results.discard({key})

        with mock.patch.object(results, "store", side_effect=store_then_foreign_cleanup):
            self.run_all()
        self.assertEqual(set(self.kinds().values()) - {"preview"}, {"actual"})
        self.assertEqual(len(self.results()), 3)
        np.testing.assert_allclose(self.result_mesh("r").bounds, [(-5, -5, -5), (10, 5, 5)], atol=1e-4)

    def test_unreferenced_result_is_dropped_once_nothing_records_it(self):
        with results.holding("k"):
            results.store("k", b"stl")
            results.discard({"k"})
            self.assertEqual(self.results(), {"k"})
        results.discard({"k"})
        self.assertEqual(self.results(), set())
