import json

from editor import calculation, saving
from library import services as library
from library.models import Component, StlModel
from library.services import LibraryError, ModelSource
from library.tests.test_import import PNG, box_stl, stored

from .test_calculation import CalculationCase, model_node
from .test_services import component as component_node
from .test_services import node, start


class ReconciliationCase(CalculationCase):
    def setUp(self):
        super().setUp()
        self.floor = self.import_model(box_stl((20, 20, 10)), name="Пол")
        self.part = self.import_model(box_stl((2, 2, 20)), name="Стойка")
        self.cutout = self.import_model(box_stl((6, 6, 30)), name="Проём")
        self.slot = self.import_model(box_stl((4, 4, 30)), name="Паз")
        self.hatch = Component.objects.create(name="Люк", model=self.part, cutter=self.cutout)

    def instance(self, node_id="c", source="a", **params):
        return component_node(node_id, source, **{"component_id": self.hatch.pk} | params)

    def save_branches(self, **params):
        """Ветка с экземпляром компонента и независимая ветка второго старта."""
        self.save(
            start(),
            model_node("a", "s", self.floor),
            self.instance(**params),
            node("r", "result", "c", model_name="Пол с люком"),
            start("s2", "Второй"),
            model_node("d", "s2", self.slot),
            node("r2", "result", "d", model_name="Паз отдельно"),
        )

    def replace(self, model, size):
        library.replace_stl(model.pk, library.check_stl(box_stl(size)), stl_name="new.stl", preview_png=PNG)

    def graph(self):
        self.flow.refresh_from_db()
        return json.dumps(self.flow.graph, sort_keys=True)

    def opened(self):
        page = self.client.get(self.flow.get_absolute_url())
        found = page.content.decode().split('<script id="flow-states-data" type="application/json">')[1]
        return json.loads(found.split("</script>")[0])

    def refused(self, node_id):
        before = StlModel.objects.count()
        with self.assertRaises(LibraryError):
            saving.save_result(self.flow.pk, node_id, preview_png=PNG)
        self.assertEqual(StlModel.objects.count(), before)


class StaleResultTests(ReconciliationCase):
    def test_replaced_stl_of_shared_model_makes_every_branch_using_it_stale_and_unsaveable(self):
        self.save(
            start(),
            model_node("a", "s", self.floor),
            node("r", "result", "a", model_name="Пол"),
            start("s2", "Второй"),
            model_node("b", "s2", self.floor, (5, 0, 0)),
            node("r2", "result", "b", model_name="Пол со сдвигом"),
            start("s3", "Третий"),
            model_node("d", "s3", self.slot),
            node("r3", "result", "d", model_name="Паз"),
        )
        self.run_all()
        self.replace(self.floor, (20, 20, 12))
        self.refused("r")
        self.refused("r2")
        kinds = self.kinds()
        self.assertEqual([kinds[key] for key in ("a", "r", "b", "r2")], ["stale"] * 4)
        self.assertEqual([kinds[key] for key in ("s", "s2", "d", "r3")], ["actual"] * 4)
        self.assertEqual(saving.save_result(self.flow.pk, "r3", preview_png=PNG).name, "Паз")

    def test_base_change_makes_branches_with_instances_stale(self):
        self.save_branches()
        self.run_all()
        library.set_component_model(self.hatch.pk, ModelSource(model_id=self.slot.pk))
        kinds = self.kinds()
        self.assertEqual([kinds[key] for key in ("a", "c", "r")], ["actual", "stale", "stale"])
        self.assertEqual([kinds[key] for key in ("d", "r2")], ["actual", "actual"])
        self.refused("r")

    def test_unlinked_catalog_cutout_activates_each_nodes_fallback(self):
        self.save(
            start(),
            model_node("a", "s", self.floor),
            self.instance("c1"),
            node("r1", "result", "c1"),
            self.instance("c2", cut="none"),
            node("r2", "result", "c2"),
            self.instance("c3", cut="model", cut_model_id=self.slot.pk),
            node("r3", "result", "c3"),
        )
        self.run_all()
        library.remove_component_cutter(self.hatch.pk)
        self.assertEqual(
            self.kinds(),
            {"s": "actual", "a": "actual", "c1": "stale", "r1": "stale",
             "c2": "stale", "r2": "stale", "c3": "stale", "r3": "stale"},
        )
        self.run_all()
        self.assertEqual(set(self.kinds().values()), {"actual"})
        self.assertAlmostEqual(self.result_mesh("r1").volume, 4000 + 40, places=2)
        self.assertAlmostEqual(self.result_mesh("r3").volume, 4000 - 160 + 80, places=2)

    def test_rename_of_model_or_component_keeps_results_actual(self):
        self.save_branches()
        self.run_all()
        for model in (self.floor, self.part, self.cutout):
            library.update_model(model.pk, name=model.name + " новый")
        library.update_component(self.hatch.pk, name="Люк круглый", description="Описание")
        self.assertEqual(set(self.kinds().values()), {"actual"})
        self.assertEqual(saving.save_result(self.flow.pk, "r", preview_png=PNG).name, "Пол с люком")


class LostReferenceTests(ReconciliationCase):
    def test_deleted_model_asks_to_choose_again_and_keeps_graph(self):
        gone = self.import_model(box_stl((3, 3, 3)), name="Удаляемая")
        self.save(
            start(),
            model_node("a", "s", self.floor),
            model_node("b", "a", gone, (1, 2, 3)),
            node("r", "result", "b", model_name="Пол"),
        )
        self.run_all()
        before = self.graph()
        library.delete_model(gone.pk)
        states = self.opened()
        self.assertEqual({key: state["state"] for key, state in states.items()},
                         {"s": "actual", "a": "actual", "b": "error", "r": "blocked"})
        self.assertEqual(states["b"]["error"], "Модель удалена из каталога. Выберите заново.")
        self.assertEqual(self.graph(), before)
        self.refused("r")
        self.run_all()
        self.assertEqual(self.states()["b"]["error"], "Модель удалена из каталога. Выберите заново.")
        self.assertEqual(self.graph(), before)

    def test_deleted_component_asks_to_choose_again_and_keeps_graph(self):
        self.save_branches(cut="none", position=[1, 2, 3])
        self.run_all()
        before = self.graph()
        library.delete_component(self.hatch.pk)
        states = self.opened()
        self.assertEqual((states["c"]["state"], states["r"]["state"]), ("error", "blocked"))
        self.assertEqual(states["c"]["error"], "Компонент удалён из каталога. Выберите заново.")
        self.assertEqual((states["d"]["state"], states["r2"]["state"]), ("actual", "actual"))
        self.assertEqual(self.graph(), before)
        self.refused("r")

    def test_deleted_resource_is_reported_before_the_first_run(self):
        self.save_branches()
        library.delete_component(self.hatch.pk)
        kinds = self.kinds()
        self.assertEqual([kinds[key] for key in ("s", "a", "c", "r", "d")],
                         ["preview", "preview", "error", "blocked", "preview"])

    def test_node_without_choice_waits_for_settings(self):
        self.save(start(), model_node("a", "s", None), self.instance("c", "a", component_id=None))
        self.assertEqual(set(self.kinds().values()), {"preview"})

    def test_deleted_manual_cutout_is_a_lost_reference_without_fallback_to_component_cutout(self):
        library.remove_component_cutter(self.hatch.pk)
        gone = self.import_model(box_stl((3, 3, 30)), name="Удаляемая")
        self.save_branches(cut="model", cut_model_id=gone.pk)
        self.run_all()
        before = self.graph()
        library.delete_model(gone.pk)
        states = self.opened()
        self.assertEqual((states["c"]["state"], states["r"]["state"]), ("error", "blocked"))
        self.assertEqual(states["c"]["error"], "Модель выреза удалена из каталога. Выберите заново.")
        self.run_all()
        self.assertEqual(self.kinds()["c"], "error")
        self.assertIsNone(calculation.result_bytes(self.flow.pk, "c"))
        self.assertEqual(self.graph(), before)
        self.refused("r")


class BaseTests(ReconciliationCase):
    def test_unlinked_base_stops_branch_before_subtraction_with_link_to_component(self):
        for params in ({}, {"cut": "model", "cut_model_id": self.slot.pk}):
            with self.subTest(params):
                library.set_component_model(self.hatch.pk, ModelSource(model_id=self.part.pk))
                self.save_branches(position=[3, 0, 0], **params)
                self.run_all()
                before = self.graph()
                library.remove_component_model(self.hatch.pk)
                states = self.opened()
                self.assertEqual((states["c"]["state"], states["r"]["state"]), ("error", "blocked"))
                self.assertEqual(states["c"]["error"], "Нет основы.")
                self.assertEqual(states["c"]["link"], self.hatch.get_absolute_url())
                self.assertEqual((states["a"]["state"], states["r2"]["state"]), ("actual", "actual"))
                self.refused("r")
                self.run_all()
                states = self.states()
                self.assertEqual((states["c"]["state"], states["r"]["state"]), ("error", "blocked"))
                self.assertEqual(states["c"]["link"], self.hatch.get_absolute_url())
                self.assertIsNone(calculation.result_bytes(self.flow.pk, "c"))
                self.assertEqual(self.graph(), before)

    def test_branch_is_recalculated_with_same_instance_settings_after_base_is_assigned(self):
        self.save_branches(position=[30, 0, 0], cut="none")
        self.run_all()
        library.remove_component_model(self.hatch.pk)
        self.run_all()
        before = self.graph()
        library.set_component_model(self.hatch.pk, ModelSource(model_id=self.slot.pk))
        self.assertEqual((self.kinds()["c"], self.kinds()["r"]), ("stale", "stale"))
        self.run_all()
        self.assertEqual(set(self.kinds().values()), {"actual"})
        self.assertEqual(self.graph(), before)
        mesh = self.result_mesh("r")
        self.assertAlmostEqual(mesh.bounds[1][0], 32, places=3)
        self.assertAlmostEqual(mesh.volume, 4000 + 480, places=2)
        self.assertNotIn("link", self.states()["c"])

    def test_cutout_that_became_the_base_blocks_operation_and_other_branches_stay_available(self):
        library.remove_component_cutter(self.hatch.pk)
        self.save_branches(cut="model", cut_model_id=self.slot.pk)
        self.run_all()
        library.set_component_model(self.hatch.pk, ModelSource(model_id=self.slot.pk))
        states = self.opened()
        self.assertEqual((states["c"]["state"], states["r"]["state"]), ("error", "blocked"))
        self.assertEqual(states["c"]["error"], "Вырез совпадает с основой компонента. Смените или отключите вырез.")
        self.refused("r")
        self.save_branches(cut="model", cut_model_id=self.slot.pk, position=[0, 0, 0])
        self.replace(self.slot, (4, 4, 20))
        self.run_all()
        kinds = self.kinds()
        self.assertEqual([kinds[key] for key in ("c", "r", "d", "r2")], ["error", "blocked", "actual", "actual"])
        self.assertEqual(saving.save_result(self.flow.pk, "r2", preview_png=PNG).name, "Паз отдельно")

    def test_catalog_stl_stays_byte_for_byte_through_reconciliation(self):
        models = (self.floor, self.part, self.cutout, self.slot)
        before = [stored(model) for model in models]
        self.save_branches()
        self.run_all()
        library.remove_component_model(self.hatch.pk)
        self.opened()
        self.run_all()
        for model in models:
            model.refresh_from_db()
        self.assertEqual([stored(model) for model in models], before)
