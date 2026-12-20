import json

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from editor import calculation, saving, services
from library import services as library
from library.models import Product, StlModel
from library.services import LibraryError
from library.tests.test_import import PNG, box_stl, problem_stl, stored

from .test_calculation import CalculationCase, model_node
from .test_services import graph, node, start


def result(source="a", name="Плита пола", description="", **params):
    return node("r", "result", source, model_name=name, model_description=description, **params)


class SaveResultCase(CalculationCase):
    def branch(self, position=(0, 0, 0), **fields):
        self.source = getattr(self, "source", None) or self.import_model(box_stl((10, 10, 10)), name="Исходная")
        self.save(start(), model_node("a", "s", self.source, position), result(**fields))

    def saved_id(self):
        self.flow.refresh_from_db()
        return next(n for n in self.flow.graph["nodes"] if n["id"] == "r")["params"].get("saved_model")

    def store(self, **fields):
        return saving.save_result(self.flow.pk, "r", **{"preview_png": PNG, **fields})

    def refused(self, **fields):
        before = StlModel.objects.count()
        with self.assertRaises(LibraryError) as caught:
            self.store(**fields)
        self.assertEqual(StlModel.objects.count(), before)
        self.assertIsNone(self.saved_id())
        return caught.exception


class SaveResultTests(SaveResultCase):
    def test_actual_result_becomes_catalog_model(self):
        self.branch(position=(5, 0, 0), name="  Плита   пола ", description=" Для подвала ")
        self.run_all()
        model = self.store()
        self.assertEqual((model.name, model.description), ("Плита пола", "Для подвала"))
        self.assertEqual(stored(model), calculation.result_bytes(self.flow.pk, "r"))
        with model.preview.open("rb") as file:
            self.assertEqual(file.read(), PNG)
        self.assertEqual([round(size, 3) for size in (model.size_x_mm, model.size_y_mm, model.size_z_mm)], [10, 10, 10])
        self.assertEqual(self.saved_id(), model.pk)
        self.assertEqual(StlModel.objects.count(), 2)
        self.assertEqual(Product.objects.count(), 0)
        self.assertEqual(self.kinds()["r"], "actual")

    def test_name_and_preview_are_required(self):
        self.branch(name="   ")
        self.run_all()
        self.assertIn("название", self.refused().message)
        self.branch()
        self.run_all()
        self.assertIn("Превью", self.refused(preview_png=b"").message)
        self.assertEqual(len([name for name in self.stored_files() if name.endswith(".png")]), 1)

    def test_result_that_is_not_calculated_cannot_be_saved(self):
        self.branch()
        self.assertIn("актуальный", self.refused().message)

    def test_stale_result_cannot_be_saved(self):
        self.branch()
        self.run_all()
        self.branch(position=(1, 0, 0))
        self.assertIn("актуальный", self.refused().message)

    def test_result_is_stale_after_source_stl_is_replaced(self):
        self.branch()
        self.run_all()
        library.replace_stl(
            self.source.pk, library.check_stl(box_stl((4, 4, 4))), stl_name="new.stl", preview_png=PNG
        )
        self.assertIn("актуальный", self.refused().message)

    def test_failed_and_blocked_results_cannot_be_saved(self):
        self.save(start(), model_node("a", "s", None), result())
        self.run_all()
        self.assertEqual(self.kinds()["r"], "blocked")
        self.assertIn("актуальный", self.refused().message)

    def test_result_right_after_start_cannot_be_saved(self):
        self.save(start(), result(source="s"))
        self.run_all()
        self.assertIn("геометрии", self.refused().message)

    def test_only_result_node_of_the_flow_is_saved(self):
        self.branch()
        self.run_all()
        for node_id in ("a", "нет"):
            with self.assertRaises(LibraryError):
                saving.save_result(self.flow.pk, node_id, preview_png=PNG)
        self.assertEqual(StlModel.objects.count(), 1)

    def test_geometry_warnings_do_not_block_saving(self):
        self.source = self.import_model(problem_stl("disconnected_parts"), name="Две части")
        self.branch()
        self.run_all()
        shown = self.states()["r"]["warnings"]
        self.assertTrue(shown)
        model = self.store()
        self.assertTrue(model.geometry_report["warnings"])
        card = self.client.get(model.get_absolute_url())
        self.assertContains(card, shown[0])

    def test_duplicate_offers_existing_model_until_separate_one_is_confirmed(self):
        self.branch(position=(5, 0, 0))
        self.run_all()
        first = self.store()
        with self.assertRaises(saving.DuplicateResult) as caught:
            self.store()
        self.assertEqual(caught.exception.duplicates, [first])
        self.assertEqual(StlModel.objects.count(), 2)
        self.assertEqual(self.saved_id(), first.pk)
        separate = self.store(allow_duplicate=True)
        self.assertNotEqual(separate.pk, first.pk)
        self.assertNotEqual(separate.stl.name, first.stl.name)
        self.assertEqual(stored(separate), stored(first))
        self.assertEqual(self.saved_id(), separate.pk)

    def test_saving_again_after_change_creates_second_model(self):
        self.branch(position=(5, 0, 0))
        self.run_all()
        first = self.store()
        first_bytes = stored(first)
        self.branch(position=(0, 7, 0), name="Плита сдвинутая", saved_model=first.pk)
        self.run_all()
        second = self.store()
        self.assertEqual(self.saved_id(), second.pk)
        self.assertEqual(StlModel.objects.count(), 3)
        first.refresh_from_db()
        self.assertEqual((first.name, stored(first)), ("Плита пола", first_bytes))
        self.assertNotEqual(stored(second), first_bytes)

    def test_catalog_model_keeps_no_link_to_flow(self):
        self.branch(position=(5, 0, 0))
        self.run_all()
        model = self.store()
        services.delete_flow(self.flow.pk)
        model.refresh_from_db()
        self.assertTrue(stored(model))
        related = [field.related_model._meta.label for field in StlModel._meta.related_objects]
        self.assertFalse([label for label in related if label.startswith("editor.")])


class ResultParamsTests(SaveResultCase):
    def test_malformed_result_params_are_refused_by_autosave(self):
        for params in ({"model_name": 5}, {"model_description": None}, {"saved_model": "7"}, {"saved_model": 0}):
            with self.subTest(params=params):
                with self.assertRaises(LibraryError):
                    services.save_graph(self.flow.pk, graph(start(), node("r", "result", "s", **params)))

    def test_result_without_params_stays_valid(self):
        services.save_graph(self.flow.pk, graph(start(), node("r", "result", "s")))


class SaveResultPageTests(SaveResultCase):
    def post(self, preview=PNG, **fields):
        url = reverse("editor:flow_save_result", args=[self.flow.pk, "r"])
        return self.client.post(url, {"preview": SimpleUploadedFile("preview.png", preview), **fields})

    def test_saving_result_creates_model_and_page_links_to_it(self):
        self.branch(position=(5, 0, 0))
        self.run_all()
        answer = self.post()
        self.assertEqual(answer.status_code, 200)
        model = StlModel.objects.exclude(pk=self.source.pk).get()
        self.assertEqual(answer.json()["model"], {"id": model.pk, "name": "Плита пола", "page": model.get_absolute_url()})
        page = self.client.get(self.flow.get_absolute_url())
        saved = json.loads(page.content.decode().split('id="flow-saved" type="application/json">')[1].split("</script>")[0])
        self.assertEqual(saved, {str(model.pk): {"name": "Плита пола", "page": model.get_absolute_url()}})
        self.assertNotContains(page, "проверен")

    def test_duplicate_answer_lists_existing_models_and_confirmation_creates_separate_one(self):
        self.branch(position=(5, 0, 0))
        self.run_all()
        first = self.post().json()["model"]
        answer = self.post()
        self.assertEqual(answer.status_code, 409)
        self.assertEqual(answer.json()["duplicates"], [first])
        self.assertEqual(StlModel.objects.count(), 2)
        self.assertEqual(self.post(allow_duplicate="1").status_code, 200)
        self.assertEqual(StlModel.objects.count(), 3)

    def test_refusal_is_explained(self):
        self.branch()
        answer = self.post()
        self.assertEqual(answer.status_code, 400)
        self.assertIn("актуальный", answer.json()["error"])
        self.assertEqual(self.client.get(reverse("editor:flow_save_result", args=[self.flow.pk, "r"])).status_code, 405)
        self.assertEqual(self.client.post(reverse("editor:flow_save_result", args=[404, "r"])).status_code, 404)
