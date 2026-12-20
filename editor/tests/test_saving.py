import shutil
from pathlib import Path
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from editor import calculation, saving, services
from library import services as library
from library.models import Product, StlModel
from library.services import LibraryError
from library.tests.test_import import PNG, box_stl, problem_stl, stored

from .test_calculation import CalculationCase, model_node
from .test_services import graph, node, start


def result(source="a", name="Тестовая модель", description="", **params):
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

    def post_status(self):
        url = reverse("editor:flow_save_result", args=[self.flow.pk, "r"])
        return self.client.post(url, {"preview": SimpleUploadedFile("preview.png", PNG)}).status_code


class SaveResultTests(SaveResultCase):
    def test_product_and_its_input_result_share_one_catalog_model(self):
        source = self.import_model(box_stl((10, 10, 10)), name="Source")
        output = result(name="Output model")
        product_node = node("p", services.PRODUCT_RESULT, "r", model_name="Output product")
        self.save(start(), model_node("a", "s", source), output, product_node)
        self.run_all()

        with self.assertRaisesMessage(LibraryError, "Сохраните модель для изделия."):
            saving.save_result(self.flow.pk, "p", preview_png=b"")
        self.assertEqual(StlModel.objects.count(), 1)
        self.assertFalse(Product.objects.exists())

        model = self.store()
        product = saving.save_result(self.flow.pk, "p", preview_png=b"")
        self.assertEqual(product.model_id, model.pk)
        self.assertEqual(model.name, "Output model")
        self.assertEqual(product.name, "Output product")
        self.assertEqual(StlModel.objects.count(), 2)
        self.assertEqual(Product.objects.count(), 1)

    def test_product_result_creates_and_updates_catalog_product(self):
        source = self.import_model(box_stl((10, 10, 10)), name="Источник")
        output = result(description="Описание результата")
        output.update(id="m")
        product_node = node("r", services.PRODUCT_RESULT, "m", **output["params"])
        self.save(start(), model_node("a", "s", source), output, product_node)
        self.run_all()
        model = saving.save_result(self.flow.pk, "m", preview_png=PNG)
        product = self.store()
        self.assertEqual(stored(product.model), calculation.result_bytes(self.flow.pk, "r"))
        self.assertEqual(product.description, "Описание результата")
        product_node["params"].update(model_name="Обновлённое изделие", saved_product=123456)
        self.save(start(), model_node("a", "s", source), output, product_node)
        self.assertEqual(self.post_status(), 200)
        product.refresh_from_db()
        self.assertEqual(product.name, "Обновлённое изделие")
        self.assertEqual(Product.objects.count(), 1)
        self.assertEqual(product.model_id, model.pk)
        self.assertIsNone(self.saved_id())
        self.assertEqual(StlModel.objects.count(), 2)

    def test_product_result_uses_model_selected_from_catalog(self):
        source = self.import_model(box_stl((10, 10, 10)), name="Source")
        self.save(
            start(),
            model_node("a", "s", source),
            node("r", services.PRODUCT_RESULT, "a", model_name="Product"),
        )
        self.run_all()

        product = self.store(preview_png=b"")
        self.assertEqual(product.model_id, source.pk)
        self.assertEqual(StlModel.objects.count(), 1)

    def test_product_result_requires_transformed_model_to_be_saved(self):
        source = self.import_model(box_stl((10, 10, 10)), name="Source")
        self.save(
            start(),
            model_node("a", "s", source, (5, 0, 0)),
            node("r", services.PRODUCT_RESULT, "a", model_name="Product"),
        )
        self.run_all()

        with self.assertRaisesMessage(LibraryError, "Сохраните модель для изделия."):
            self.store(preview_png=b"")
        self.assertEqual(StlModel.objects.count(), 1)
        self.assertFalse(Product.objects.exists())

    def test_actual_result_becomes_catalog_model(self):
        self.branch(position=(5, 0, 0), name="  Тестовая   модель ", description=" Описание результата ")
        self.run_all()
        model = self.store()
        self.assertEqual((model.name, model.description), ("Тестовая модель", "Описание результата"))
        self.assertEqual(stored(model), calculation.result_bytes(self.flow.pk, "r"))
        with model.preview.open("rb") as file:
            self.assertEqual(file.read(), PNG)
        self.assertEqual([round(size, 3) for size in (model.size_x_mm, model.size_y_mm, model.size_z_mm)], [10, 10, 10])
        self.assertEqual(self.saved_id(), model.pk)
        self.assertEqual(StlModel.objects.count(), 2)
        self.assertEqual(Product.objects.count(), 0)
        self.assertEqual(self.kinds()["r"], "actual")

    def test_name_and_preview_are_required(self):
        self.save(start(), node("r", "result", "s"))
        self.assertIn("название", self.refused().message)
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

    def test_result_with_deleted_cache_cannot_be_saved(self):
        self.branch()
        self.run_all()
        shutil.rmtree(Path(self.media, "editor", "results"))
        self.assertIn("актуальный", self.refused().message)
        self.assertEqual(self.post_status(), 400)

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

    def test_repeated_save_reuses_model_and_files(self):
        self.branch(position=(5, 0, 0))
        self.run_all()
        first = self.store()
        files = self.stored_files()
        self.assertEqual(self.store().pk, first.pk)
        self.assertEqual(self.stored_files(), files)

    def test_saving_changed_result_updates_the_same_model(self):
        self.branch(position=(5, 0, 0))
        self.run_all()
        first = self.store()
        first_bytes = stored(first)
        self.branch(position=(0, 7, 0), name="Плита сдвинутая", description="Новая")
        self.run_all()
        updated = self.store()
        self.assertEqual((updated.pk, self.saved_id()), (first.pk, first.pk))
        self.assertEqual(StlModel.objects.count(), 2)
        self.assertEqual((updated.name, updated.description), ("Плита сдвинутая", "Новая"))
        self.assertNotEqual(stored(updated), first_bytes)

    def test_supplied_model_id_cannot_overwrite_another_catalog_model(self):
        self.branch()
        self.branch(position=(5, 0, 0), saved_model=self.source.pk)
        self.run_all()
        self.assertNotEqual(self.store().pk, self.source.pk)

    def test_catalog_model_keeps_no_link_to_flow(self):
        self.branch(position=(5, 0, 0))
        self.run_all()
        model = self.store()
        services.delete_flow(self.flow.pk)
        model.refresh_from_db()
        self.assertTrue(stored(model))
        related = [field.related_model._meta.label for field in StlModel._meta.related_objects]
        self.assertFalse([label for label in related if label.startswith("editor.")])


    def test_failure_while_recording_saved_model_leaves_no_files(self):
        self.branch(position=(5, 0, 0))
        self.run_all()
        files = self.stored_files()
        with mock.patch.object(type(self.flow), "save", side_effect=LibraryError("Отказ")):
            self.refused()
        self.assertEqual(self.stored_files(), files)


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

    def test_saving_result_creates_model_without_displaying_catalog_link(self):
        self.branch(position=(5, 0, 0))
        self.run_all()
        answer = self.post()
        self.assertEqual(answer.status_code, 200)
        model = StlModel.objects.exclude(pk=self.source.pk).get()
        self.assertEqual(answer.json()["model"], {"id": model.pk, "name": "Тестовая модель", "page": model.get_absolute_url()})
        page = self.client.get(self.flow.get_absolute_url())
        self.assertNotContains(page, model.get_absolute_url())
        self.assertNotContains(page, "проверен")

    def test_outdated_preview_cannot_overwrite_model(self):
        self.branch(position=(5, 0, 0))
        self.run_all()
        self.assertEqual(self.post(result_url="/old/").status_code, 400)
        self.assertIsNone(self.saved_id())

    def test_legacy_product_flag_only_creates_a_model(self):
        self.branch(position=(5, 0, 0), product=True, product_name="")
        self.run_all()
        response = self.post()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.json()), {"model"})
        self.assertEqual(self.saved_id(), StlModel.objects.exclude(pk=self.source.pk).get().pk)
        self.assertFalse(Product.objects.exists())

    def test_refusal_is_explained(self):
        self.branch()
        answer = self.post()
        self.assertEqual(answer.status_code, 400)
        self.assertIn("актуальный", answer.json()["error"])
        self.assertEqual(self.client.get(reverse("editor:flow_save_result", args=[self.flow.pk, "r"])).status_code, 405)
        self.assertEqual(self.client.post(reverse("editor:flow_save_result", args=[404, "r"])).status_code, 404)
