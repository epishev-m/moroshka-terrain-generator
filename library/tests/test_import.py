import shutil
import tempfile
from pathlib import Path
from unittest import mock

import numpy as np
import trimesh
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from library import services
from library.models import Component, Product, StlModel
from library.services import DuplicateSTL, LibraryError, ModelSource

PNG = services.PNG_SIGNATURE + b"synthetic preview"
EMPTY_STL = b"\0" * 80 + b"\0\0\0\0"


def box_stl(extents=(49.8, 49.8, 5), offset=(0, 0, 0)):
    mesh = trimesh.creation.box(extents=extents)
    mesh.apply_translation(offset)
    return mesh.export(file_type="stl")


def problem_stl(problem):
    box = trimesh.creation.box(extents=(10, 10, 10))
    if problem == "open_surface":
        box.update_faces(np.arange(len(box.faces)) >= 2)
    elif problem == "normals":
        box.invert()
    elif problem == "self_intersections":
        box = trimesh.util.concatenate([box, box.copy().apply_translation((4, 4, 4))])
    elif problem == "disconnected_parts":
        box = trimesh.util.concatenate([box, box.copy().apply_translation((30, 0, 0))])
    return box.export(file_type="stl")


def stored(model):
    with model.stl.open("rb") as file:
        return file.read()


def file_source(stl_bytes, stl_name="model.stl", preview_png=PNG, **fields):
    return ModelSource(
        check=services.check_stl(stl_bytes), stl_name=stl_name, preview_png=preview_png, **fields
    )


class MediaCase(TestCase):
    """STL и превью пишутся во временный каталог, а не в data/."""

    def setUp(self):
        super().setUp()
        self.media = tempfile.mkdtemp()
        self.enterContext(override_settings(MEDIA_ROOT=self.media))
        self.addCleanup(shutil.rmtree, self.media, ignore_errors=True)
        self.group = services.create_technical_group("Стандарт")

    def stored_files(self):
        return sorted(p.name for p in Path(self.media).rglob("*") if p.is_file())

    def import_model(self, stl_bytes=None, **fields):
        defaults = dict(stl_name="model.stl", preview_png=PNG, name="Модель")
        check = services.check_stl(box_stl() if stl_bytes is None else stl_bytes)
        return services.import_model(check, **{**defaults, **fields})

    def create_product(self, source, **fields):
        defaults = dict(name="Плита")
        return services.create_product(source=source, **{**defaults, **fields})

    def counts(self):
        return StlModel.objects.count(), Product.objects.count(), Component.objects.count()


class ImportModelServiceTests(MediaCase):
    def test_file_is_stored_byte_for_byte_and_measured_along_its_axes(self):
        """Сценарий: асимметричная модель, повёрнутая и смещённая от начала координат."""
        mesh = trimesh.creation.box(extents=(30, 10, 4))
        mesh.apply_transform(trimesh.transformations.rotation_matrix(np.pi / 2, (0, 0, 1)))
        mesh.apply_translation((120, -40, 7))
        original = mesh.export(file_type="stl")

        model = self.import_model(original)

        self.assertEqual(stored(model), original)
        with model.preview.open("rb") as file:
            self.assertEqual(file.read(), PNG)
        np.testing.assert_allclose(model.size_mm, (10, 30, 4), atol=1e-4)

    def test_duplicate_is_found_by_content_not_by_name(self):
        """Сценарии: переименованная копия и файл с тем же именем и другим содержимым."""
        first = self.import_model(stl_name="floor.stl")

        copy = services.check_stl(box_stl())
        self.assertEqual(copy.duplicates, [first])
        with self.assertRaises(DuplicateSTL):
            services.import_model(copy, stl_name="renamed.stl", preview_png=PNG, name="Копия")
        self.assertEqual(StlModel.objects.count(), 1)

        other = services.check_stl(box_stl(extents=(20, 20, 5)))
        self.assertEqual(other.duplicates, [])

    def test_confirmed_duplicate_becomes_a_separate_model(self):
        """Сценарий: продолжить импорт после предупреждения о дубликате."""
        first = self.import_model(name="Первая")
        before = StlModel.objects.values().get(pk=first.pk)

        second = self.import_model(name="Вторая", allow_duplicate=True)

        self.assertNotEqual(second.pk, first.pk)
        self.assertNotEqual(second.stl.name, first.stl.name)
        self.assertEqual(StlModel.objects.values().get(pk=first.pk), before)
        self.assertEqual(len(self.stored_files()), 4)

    def test_unreadable_and_empty_files_are_rejected(self):
        """Сценарий: нечитаемый STL и STL без геометрии."""
        for data, reason in ((b"not an stl", "не удалось прочитать"), (EMPTY_STL, "нет геометрии")):
            with self.subTest(reason), self.assertRaises(LibraryError) as rejected:
                services.check_stl(data)
            self.assertIn(reason, rejected.exception.message)
        self.assertEqual(self.counts(), (0, 0, 0))

    def test_geometry_problems_are_warnings_and_bytes_are_kept(self):
        """Сценарий: незамкнутая поверхность, самопересечения, нормали, несвязанные части."""
        for problem in ("open_surface", "self_intersections", "normals", "disconnected_parts"):
            with self.subTest(problem):
                original = problem_stl(problem)
                model = self.import_model(original, name=problem)
                codes = [w["code"] for w in model.geometry_report["warnings"]]
                self.assertIn(problem, codes)
                self.assertTrue(model.geometry_warnings)
                self.assertEqual(stored(model), original)

    def test_model_takes_description(self):
        model = self.import_model(description="  Заготовка ")
        self.assertEqual(model.description, "Заготовка")

    def test_preview_name_are_required(self):
        for fields in ({"preview_png": b""}, {"preview_png": b"<svg/>"}, {"name": " "}):
            with self.subTest(fields), self.assertRaises(LibraryError):
                self.import_model(**fields)
        self.assertFalse(StlModel.objects.exists())
        self.assertEqual(self.stored_files(), [])

    def test_files_are_removed_when_saving_fails(self):
        with mock.patch.object(StlModel, "save", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                self.import_model()
        self.assertEqual(self.stored_files(), [])


class CreateProductServiceTests(MediaCase):
    def test_uploaded_file_becomes_a_model_named_after_the_product(self):
        """Сценарий: создать изделие, загрузив новый файл."""
        collection = services.create_collection("Катакомбы", self.group.pk)
        original = box_stl()

        product = self.create_product(
            file_source(original, "floor.stl"),
            name="Каменная кладка",
            description="Сырой камень",
            collection_ids=[collection.pk],
        )

        model = product.model
        self.assertEqual(self.counts(), (1, 1, 0))
        self.assertEqual((model.name, model.description), ("Каменная кладка", ""))
        self.assertEqual(stored(model), original)
        self.assertEqual(model.stl_original_name, "floor.stl")
        self.assertEqual(product.description, "Сырой камень")
        self.assertEqual(list(product.collections.all()), [collection])
        self.assertEqual(product.cell_shape, Product.CellShape.RECTANGLE)
        self.assertEqual(services.model_usage(model.pk).dependencies, ["Изделие «Каменная кладка»"])

    def test_chosen_model_is_linked_without_new_models(self):
        """Сценарии: изделие из модели каталога и два изделия на одной модели."""
        model = self.import_model(name="Пол")
        before = StlModel.objects.values().get(pk=model.pk), self.stored_files()

        first = self.create_product(ModelSource(model_id=model.pk), name="Первая")
        second = self.create_product(ModelSource(model_id=str(model.pk)), name="Вторая")

        self.assertEqual(self.counts(), (1, 2, 0))
        self.assertEqual((first.model, second.model), (model, model))
        self.assertEqual((StlModel.objects.values().get(pk=model.pk), self.stored_files()), before)
        self.assertEqual(services.model_usage(model.pk).products, [second, first])

    def test_copy_of_existing_file_needs_a_decision(self):
        """Сценарии: при дубликате использовать существующую модель или продолжить импорт."""
        existing = self.import_model(name="Пол")
        before = StlModel.objects.values().get(pk=existing.pk)

        with self.assertRaises(DuplicateSTL):
            self.create_product(file_source(box_stl(), "copy.stl"))
        self.assertEqual(self.counts(), (1, 0, 0))
        self.assertEqual(len(self.stored_files()), 2)

        reused = self.create_product(ModelSource(model_id=existing.pk), name="На существующей")
        self.assertEqual(reused.model, existing)
        self.assertEqual(StlModel.objects.count(), 1)

        separate = self.create_product(
            file_source(box_stl(), "copy.stl", allow_duplicate=True), name="На отдельной"
        )
        self.assertNotEqual(separate.model, existing)
        self.assertEqual(separate.model.name, "На отдельной")
        self.assertEqual(StlModel.objects.values().get(pk=existing.pk), before)
        self.assertEqual(self.counts(), (2, 2, 0))

    def test_product_needs_only_a_name(self):
        product = services.create_product(name="Плита")
        self.assertIsNone(product.model_id)

    def test_invalid_model_source_is_rejected(self):
        for source in (ModelSource(), ModelSource(model_id=""), ModelSource(model_id=999)):
            with self.subTest(source):
                with self.assertRaises(LibraryError):
                    self.create_product(source)
                with self.assertRaises(LibraryError):
                    services.create_component(source=source, name="Люк")
        self.assertEqual(self.counts(), (0, 0, 0))

    def test_product_can_join_collections_of_different_groups(self):
        first = services.create_collection("Склеп", self.group.pk)
        other = services.create_collection("Орбита", services.create_technical_group("Компакт").pk)
        product = self.create_product(file_source(box_stl()), collection_ids=[first.pk, other.pk])
        self.assertCountEqual(product.collections.all(), [first, other])

    def test_refusal_leaves_neither_product_nor_model_nor_files(self):
        for fields in ({"collection_ids": [999]}, {"name": " "}):
            with self.subTest(fields), self.assertRaises(LibraryError):
                self.create_product(file_source(box_stl()), **fields)
        with self.assertRaises(LibraryError):
            self.create_product(file_source(box_stl(), preview_png=b""))
        # Сбой после записи файла и модели: откатывается всё вместе с файлами.
        with mock.patch.object(Product, "save", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                self.create_product(file_source(box_stl()))
        self.assertEqual(self.counts(), (0, 0, 0))
        self.assertEqual(self.stored_files(), [])


class ImportPageCase(MediaCase):
    catalog_type = "models"

    def upload(self, url_name, stl_bytes=None, file_name="floor.stl", preview=PNG, headers=None, **fields):
        data = {"type": self.catalog_type, **fields}
        if stl_bytes is not None:
            data["stl"] = SimpleUploadedFile(file_name, stl_bytes)
            if preview:
                data["preview"] = SimpleUploadedFile("preview.png", preview)
        return self.client.post(reverse(f"library:{url_name}"), data, headers=headers)

    def check(self, stl_bytes=None, trigger="import-stl", **fields):
        return self.upload(
            "resource_import_check", stl_bytes, headers={"HX-Trigger": trigger}, **fields
        )

    def save(self, stl_bytes=None, **fields):
        fields.setdefault("name", "Плита")
        return self.upload("resource_import", stl_bytes, **fields)

    def card(self, resource):
        return self.client.get(resource.get_absolute_url())


class ImportModelPageTests(ImportPageCase):
    def test_check_shows_size_and_form_without_size_inputs(self):
        response = self.check(box_stl(), file_name="Каменная кладка.stl")
        self.assertContains(response, "49,8 × 49,8 × 5 мм")
        self.assertContains(response, 'value="Каменная кладка"')
        for name in ("Замкнутая поверхность", "Без самопересечений", "Нормали наружу", "Цельная модель"):
            self.assertContains(response, f"</svg>{name}</li>")
        self.assertContains(response, '<div id="import-report" hx-swap-oob="innerHTML">')
        for text in ("size_", "technical_group_id", 'name="collections"', "data-pick-open"):
            self.assertNotContains(response, text)
        self.assertFalse(StlModel.objects.exists())

    def test_rejected_files_show_reason_and_create_nothing(self):
        """Сценарий: поочерёдно импортировать нечитаемый STL и STL без геометрии."""
        for data, reason in (
            (b"not an stl", "не удалось прочитать"),
            (EMPTY_STL, "нет геометрии"),
            (None, "Выберите файл STL"),
        ):
            with self.subTest(reason):
                response = self.check(data)
                self.assertContains(response, reason)
                self.assertNotContains(response, 'name="name"')
                self.assertContains(self.save(data), reason)
        self.assertEqual(self.counts(), (0, 0, 0))
        self.assertEqual(self.stored_files(), [])

    def test_each_warning_is_visible_before_saving_and_on_the_card(self):
        """Сценарий: сохранить STL с каждым из четырёх замечаний к геометрии."""
        for problem in ("open_surface", "self_intersections", "normals", "disconnected_parts"):
            with self.subTest(problem):
                stl = problem_stl(problem)
                codes = [w.code for w in services.check_stl(stl).report.warnings]
                self.assertIn(problem, codes)
                texts = services.check_stl(stl).report.warnings
                before = self.check(stl)
                response = self.save(stl, name=problem)
                model = StlModel.objects.get(name=problem)
                card = self.client.get(response["HX-Redirect"])
                self.assertTrue(model.geometry_warnings)
                self.assertEqual(len(texts), len(model.geometry_warnings))
                for text in model.geometry_warnings:
                    self.assertContains(before, text)
                    self.assertContains(card, text)
                self.assertEqual(stored(model), stl)

    def test_saved_model_is_listed_only_on_the_models_tab(self):
        """Сценарий: импортировать STL на вкладке «Модели» и открыть карточку."""
        response = self.save(box_stl(), name="Каменная кладка")
        model = StlModel.objects.get()
        self.assertEqual(response["HX-Redirect"], reverse("library:model_detail", args=[model.pk]))

        card = self.card(model)
        self.assertContains(card, "Каменная кладка")
        self.assertContains(card, "49,8 × 49,8 × 5 мм")
        self.assertNotContains(card, "Использование")
        for text in ("Форма клетки", "<dt>Размер</dt>", "technical_group_id", 'name="collections"', "size_"):
            self.assertNotContains(card, text)

        catalog = reverse("library:catalog")
        self.assertContains(card, f'href="{catalog}?type=models" class="on"')
        self.assertContains(self.client.get(f"{catalog}?type=models"), "Каменная кладка")
        for other in ("products", "components"):
            self.assertNotContains(self.client.get(f"{catalog}?type={other}"), "Каменная кладка")
        self.assertEqual(self.counts(), (1, 0, 0))

    def test_duplicate_warning_links_to_existing_card_and_allows_separate_import(self):
        """Сценарии: открыть существующую модель или продолжить импорт; то же имя с другим содержимым."""
        self.save(box_stl(), name="Исходная")
        first = StlModel.objects.get()
        before = StlModel.objects.values().get()

        check = self.check(box_stl(), file_name="renamed.stl")
        self.assertContains(check, "уже есть в библиотеке")
        self.assertContains(check, f'href="{first.get_absolute_url()}"')
        self.assertContains(check, "Импортировать отдельно")
        self.assertNotContains(check, "data-use-model")
        self.assertContains(self.card(first), "Исходная")
        self.assertEqual(StlModel.objects.count(), 1)

        refused = self.save(box_stl(), name="Копия")
        self.assertContains(refused, "уже есть в библиотеке")
        self.assertEqual(StlModel.objects.count(), 1)

        self.save(box_stl(), name="Копия", allow_duplicate="1")
        self.assertEqual(StlModel.objects.count(), 2)
        self.assertEqual(StlModel.objects.values().get(pk=first.pk), before)

        other = self.check(box_stl(extents=(20, 20, 5)), file_name="floor.stl")
        self.assertNotContains(other, "уже есть в библиотеке")

    def test_refused_save_keeps_entered_values(self):
        response = self.save(box_stl(), preview=None, name="Моя модель", description="Черновик")
        self.assertContains(response, "Превью не получено")
        self.assertContains(response, 'value="Моя модель"')
        self.assertContains(response, "Черновик")

    def test_model_id_is_not_an_import_on_the_models_tab(self):
        model = self.import_model()
        self.assertContains(self.save(model_id=model.pk), "Выберите файл STL")
        self.assertEqual(StlModel.objects.count(), 1)

    def test_preview_file_and_download_return_stored_bytes(self):
        stl = box_stl()
        self.save(stl, file_name="Плита пола.stl")
        model = StlModel.objects.get()

        preview = self.client.get(reverse("library:model_preview", args=[model.pk]))
        self.assertEqual(b"".join(preview.streaming_content), PNG)
        inline = self.client.get(reverse("library:model_file", args=[model.pk]))
        self.assertEqual(b"".join(inline.streaming_content), stl)
        self.assertNotIn("attachment", inline.get("Content-Disposition", ""))

        download = self.client.get(reverse("library:model_download", args=[model.pk]))
        self.assertEqual(b"".join(download.streaming_content), stl)
        self.assertIn("attachment", download["Content-Disposition"])

    def test_unknown_type_is_not_found(self):
        self.catalog_type = "cutters"
        self.assertEqual(self.check(box_stl()).status_code, 404)
        self.assertEqual(self.save(box_stl()).status_code, 404)


class CreateProductPageTests(ImportPageCase):
    catalog_type = "products"

    def test_new_product_window_opens_whole(self):
        page = self.client.get(reverse("library:catalog") + "?type=products")
        self.assertContains(page, '<div class="panel stage">')
        self.assertContains(page, '<button id="import-save" class="primary with-icon">')
        self.assertNotContains(page, "Выберите модель или загрузите файл STL.")
        html = page.content.decode()
        self.assertLess(html.index('id="import-description"'), html.index('id="import-stl"'))
        self.assertNotContains(page, 'id="import-cutter-field"')

    def test_new_product_shows_plain_model_name_without_collections(self):
        services.create_collection("Склеп", self.group.pk)
        model = self.import_model(name="Плита")
        selected = self.check(model_id=model.pk, trigger="import-model-id")
        self.assertContains(selected, "<span>Плита</span>")
        for response in (selected, self.check(box_stl())):
            self.assertNotContains(response, 'name="collections"')
            self.assertNotContains(response, 'href="')
            self.assertNotContains(response, "ID ")
        self.assertContains(self.check(box_stl()), "data-use-model")

    def test_create_without_groups_or_collections(self):
        services.delete_technical_group(self.group.pk)
        self.save(box_stl(), name="Плита")
        product = Product.objects.get()
        self.assertFalse(product.collections.exists())
        self.assertNotContains(self.card(product), "technical_group_id")

    def test_measured_size_is_shown_on_model_and_product_cards(self):
        """Сценарий: модель 49,8 × 49,8 × 5 мм и изделие со ссылкой на неё."""
        model = self.import_model(name="Пол")
        chosen = self.check(model_id=model.pk, trigger="import-model-id")
        self.assertContains(chosen, "49,8 × 49,8 × 5 мм")
        self.assertContains(chosen, 'data-suggested-name="Пол"')
        self.assertContains(chosen, 'data-remove-model')
        self.assertNotContains(chosen, 'name="technical_group_id"')

        self.save(model_id=model.pk, name="Плита")
        product = Product.objects.get()
        for card in (self.card(model), self.card(product)):
            self.assertContains(card, "49,8 × 49,8 × 5 мм")
            self.assertNotContains(card, "size_")

    def test_upload_creates_model_and_product(self):
        """Сценарий: создать изделие, загрузив новый файл."""
        original = box_stl()
        response = self.save(original, name="Каменная кладка", description="Сырой камень")

        product = Product.objects.get()
        model = StlModel.objects.get()
        self.assertEqual(response["HX-Redirect"], reverse("library:product_detail", args=[product.pk]))
        self.assertEqual(product.model, model)
        self.assertEqual((model.name, model.description), ("Каменная кладка", ""))
        self.assertEqual(stored(model), original)

        model_card = self.card(model)
        self.assertContains(model_card, f'href="{product.get_absolute_url()}" title="Открыть карточку изделия"')
        self.assertContains(model_card, '<h3 class="caption">Изделия</h3>')
        self.assertNotContains(model_card, '<h3 class="caption">Компоненты</h3>')
        product_card = self.card(product)
        self.assertContains(product_card, '<dd class="file-row">Каменная кладка')
        self.assertContains(product_card, f'href="{model.get_absolute_url()}" title="Открыть карточку модели"')
        self.assertContains(product_card, model.viewer_url)
        self.assertNotContains(product_card, "Форма клетки")
        self.assertNotContains(product_card, "<dt>Размер</dt>")
        # Файл модели заменяют и скачивают только в её карточке.
        self.assertNotContains(product_card, 'id="resource-stl"')
        self.assertNotContains(product_card, reverse("library:model_download", args=[model.pk]))

    def test_chosen_model_creates_only_the_product(self):
        """Сценарии: изделие из модели каталога; два изделия на одной модели."""
        model = self.import_model(name="Пол")
        files = self.stored_files()

        self.save(model_id=model.pk, name="Первая")
        self.save(model_id=model.pk, name="Вторая")

        self.assertEqual(self.counts(), (1, 2, 0))
        self.assertEqual(self.stored_files(), files)
        card = self.card(model)
        for product in Product.objects.all():
            self.assertEqual(product.model, model)
            self.assertContains(card, f"<dd>{product.name}</dd>")
            self.assertContains(card, f'href="{product.get_absolute_url()}" title="Открыть карточку изделия"')
        catalog = reverse("library:catalog")
        self.assertContains(self.client.get(f"{catalog}?type=products"), 'class="card"', count=2)
        self.assertContains(self.client.get(f"{catalog}?type=models"), 'class="card"', count=1)

    def test_copy_of_existing_file_offers_existing_model_or_separate_import(self):
        """Сценарии: при дубликате использовать существующую модель или продолжить импорт."""
        existing = self.import_model(name="Пол")
        before = StlModel.objects.values().get()

        check = self.check(box_stl(), file_name="copy.stl")
        self.assertContains(check, "уже есть в библиотеке")
        self.assertContains(check, f'data-use-model="{existing.pk}" data-slot="model"')
        self.assertContains(check, 'name="allow_duplicate" value="1"')

        refused = self.save(box_stl(), name="Без решения")
        self.assertContains(refused, "уже есть в библиотеке")
        self.assertEqual(self.counts(), (1, 0, 0))

        self.save(model_id=existing.pk, name="На существующей")
        self.assertEqual(Product.objects.get().model, existing)
        self.assertEqual(StlModel.objects.count(), 1)

        self.save(box_stl(), name="На отдельной", allow_duplicate="1")
        separate = Product.objects.get(name="На отдельной").model
        self.assertNotEqual(separate, existing)
        self.assertEqual(StlModel.objects.values().get(pk=existing.pk), before)

    def test_product_without_model_opens_its_card(self):
        response = self.save(name="Плита", model_id="")
        product = Product.objects.get(name="Плита")
        self.assertIsNone(product.model_id)
        self.assertEqual(response["HX-Redirect"], product.get_absolute_url())
        self.assertContains(self.card(product), "Модель изделия не выбрана")
        self.assertEqual(self.stored_files(), [])

    def test_blank_name_and_stale_model_are_rejected(self):
        self.assertContains(self.save(name="  "), "Укажите название.")
        self.assertContains(self.save(model_id=999), "Выбранная модель не найдена")
        self.assertEqual(self.counts(), (0, 0, 0))

    def test_refused_save_keeps_entered_values_and_creates_nothing(self):
        response = self.save(box_stl(), preview=None, name="Моя плита", description="Черновик")
        self.assertContains(response, "Превью не получено")
        # Поля изделия остаются в форме вне областей замены HTMX.
        self.assertNotContains(response, 'id="import-name"')
        self.assertNotContains(response, 'id="import-description"')
        self.assertNotContains(response, "technical_group_id")
        self.assertEqual(self.counts(), (0, 0, 0))
        self.assertEqual(self.stored_files(), [])


class BatchImportPageTests(ImportPageCase):
    catalog_type = "products"

    def send(self, stl_bytes, file_name, **fields):
        return self.upload("resource_import_item", stl_bytes, file_name, **fields)

    def test_import_window_offers_one_file_while_batch_is_switched_off(self):
        for catalog_type in ("products", "models", "components"):
            page = self.client.get(reverse("library:catalog"), {"type": catalog_type})
            self.assertNotContains(page, "multiple")

    def test_common_fields_have_no_name_and_description(self):
        batch = reverse("library:resource_import_batch")
        response = self.client.get(batch, {"type": "products"})
        self.assertNotContains(response, 'name="technical_group_id"')
        self.assertNotContains(response, 'name="name"')
        self.assertNotContains(response, 'name="description"')
        self.assertNotContains(self.client.get(batch, {"type": "components"}), "technical_group_id")
        self.assertEqual(self.client.get(batch).status_code, 404)

    def test_each_file_becomes_a_model_and_a_product(self):
        """Сценарий: три STL одной отправкой."""
        originals = {f"Плита {size}.stl": box_stl(extents=(size, size, 5)) for size in (20, 30, 40)}

        for file_name, stl in originals.items():
            response = self.send(stl, file_name)
            product = Product.objects.get(name=file_name.removesuffix(".stl"))
            self.assertContains(response, reverse("library:product_detail", args=[product.pk]))
            self.assertEqual(stored(product.model), stl)
            self.assertEqual(product.model.name, product.name)
            self.assertFalse(product.collections.exists())
            self.assertNotContains(response, "ID ")
        self.assertEqual(self.counts(), (3, 3, 0))

    def test_rejected_file_does_not_stop_the_others(self):
        """Сценарий: среди файлов есть нечитаемый и файл с незамкнутой поверхностью."""
        self.assertContains(self.send(b"not an stl", "broken.stl"), "не удалось прочитать")
        self.assertContains(self.send(box_stl(), "no-preview.stl", preview=None), "Превью не получено")
        self.assertEqual(self.counts(), (0, 0, 0))
        self.assertEqual(self.stored_files(), [])

        warned = self.send(problem_stl("open_surface"), "open.stl")
        self.assertContains(warned, "Поверхность не замкнута")
        self.send(box_stl(), "good.stl")
        self.assertEqual(sorted(Product.objects.values_list("name", flat=True)), ["good", "open"])

    def test_duplicate_is_skipped_until_confirmed(self):
        """Сценарий: копия уже импортированного STL и «Импортировать отдельно»."""
        self.send(box_stl(), "floor.stl")
        first = StlModel.objects.get()

        skipped = self.send(box_stl(), "copy.stl")
        self.assertContains(skipped, reverse("library:model_detail", args=[first.pk]))
        self.assertContains(skipped, "Импортировать отдельно")
        self.assertEqual(self.counts(), (1, 1, 0))

        self.send(box_stl(), "copy.stl", allow_duplicate="1")
        self.assertEqual(sorted(StlModel.objects.values_list("name", flat=True)), ["copy", "floor"])
        self.assertEqual(self.counts(), (2, 2, 0))

    def test_models_and_components_tabs_create_their_own_resources(self):
        self.catalog_type = "models"
        self.send(box_stl(), "Заготовка.stl")
        self.assertEqual(StlModel.objects.get().name, "Заготовка")
        self.assertEqual(self.counts(), (1, 0, 0))

        self.catalog_type = "components"
        self.send(box_stl(extents=(10, 10, 2)), "Люк.stl")
        component = Component.objects.get()
        self.assertEqual((component.name, component.model.name, component.cutter), ("Люк", "Люк", None))
