import io
import json
from unittest import mock

import numpy as np
import trimesh
from django.urls import reverse

import geometry
from editor import calculation, services
from editor.models import NodeState
from library import services as library
from library.tests.test_import import PNG, MediaCase, box_stl, problem_stl, stored

from .test_services import graph, node, start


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

    def test_component_node_stops_its_branch_until_its_operation_exists(self):
        model = self.import_model(box_stl())
        instance = node(
            "c", "component", "a", component_id=None, cut="component", cut_model_id=None,
            position=[0, 0, 0], rotation=[0, 0, 0],
        )
        self.save(start(), model_node("a", "s", model), instance, node("r", "result", "c"))
        self.run_all()
        self.assertEqual(self.kinds(), {"s": "actual", "a": "actual", "c": "error", "r": "blocked"})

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
            self.assertTrue(calculation.start(other.pk))
        for job in jobs:
            job()
        self.assertEqual(set(self.kinds().values()), {"actual"})
        with mock.patch.object(calculation, "_spawn", jobs.append):
            self.assertTrue(calculation.start(self.flow.pk))
        jobs[-1]()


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

    def test_run_starts_calculation_of_all_starts(self):
        self.chain()
        with mock.patch.object(calculation, "_spawn", lambda job: job()):
            response = self.client.post(reverse("editor:flow_run", args=[self.flow.pk]))
        self.assertEqual(self.polled(response)["r"]["state"], "actual")
        self.assertNotContains(response, "load delay")

    def test_poll_repeats_until_started_calculation_ends(self):
        self.chain()
        jobs = []
        with mock.patch.object(calculation, "_spawn", jobs.append):
            response = self.client.post(reverse("editor:flow_run", args=[self.flow.pk]))
        self.assertContains(response, "load delay")
        jobs[0]()
        response = self.client.get(reverse("editor:flow_states", args=[self.flow.pk]))
        self.assertNotContains(response, "load delay")
        self.assertEqual(self.polled(response)["r"]["state"], "actual")

    def test_missing_flow_and_foreign_result_are_not_found(self):
        self.chain()
        self.run_all()
        name = self.states()["r"]["url"].rsplit("/", 2)[-2]
        other = services.create_flow("Стена")
        self.assertEqual(self.client.get(reverse("editor:flow_states", args=[404])).status_code, 404)
        self.assertEqual(self.client.post(reverse("editor:flow_run", args=[404])).status_code, 404)
        self.assertEqual(self.client.get(reverse("editor:flow_result", args=[other.pk, name])).status_code, 404)
        self.assertEqual(self.client.get(reverse("editor:flow_run", args=[self.flow.pk])).status_code, 405)
