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
from library.models import Resource
from library.services import DuplicateSTL, LibraryError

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


class MediaCase(TestCase):
    """STL и превью пишутся во временный каталог, а не в data/."""

    def setUp(self):
        super().setUp()
        self.media = tempfile.mkdtemp()
        self.enterContext(override_settings(MEDIA_ROOT=self.media))
        self.addCleanup(shutil.rmtree, self.media, ignore_errors=True)

    def stored_files(self):
        return sorted(p.name for p in Path(self.media).rglob("*") if p.is_file())


class ImportServiceTests(MediaCase):
    def setUp(self):
        super().setUp()
        self.group = services.create_technical_group("Стандарт")

    def import_tile(self, stl_bytes, **fields):
        fields.setdefault("technical_group_id", self.group.pk)
        return self.import_resource(stl_bytes, kind=Resource.Kind.TILE, **fields)

    def import_resource(self, stl_bytes, **fields):
        defaults = dict(stl_name="model.stl", preview_png=PNG, name="Плита")
        return services.import_resource(services.check_stl(stl_bytes), **{**defaults, **fields})

    def test_file_is_stored_byte_for_byte_and_measured_along_its_axes(self):
        """Сценарий: асимметричная модель, повёрнутая и смещённая от начала координат."""
        mesh = trimesh.creation.box(extents=(30, 10, 4))
        mesh.apply_transform(trimesh.transformations.rotation_matrix(np.pi / 2, (0, 0, 1)))
        mesh.apply_translation((120, -40, 7))
        original = mesh.export(file_type="stl")

        tile = self.import_tile(original)

        with tile.stl.open("rb") as stored:
            self.assertEqual(stored.read(), original)
        with tile.preview.open("rb") as stored:
            self.assertEqual(stored.read(), PNG)
        sizes = (tile.size_x_mm, tile.size_y_mm, tile.size_z_mm)
        np.testing.assert_allclose(sizes, (10, 30, 4), atol=1e-4)
        self.assertEqual(tile.cell_shape, Resource.CellShape.RECTANGLE)

    def test_duplicate_is_found_by_content_not_by_name(self):
        """Сценарии: переименованная копия и файл с тем же именем и другим содержимым."""
        first = self.import_tile(box_stl(), stl_name="floor.stl")

        copy = services.check_stl(box_stl())
        self.assertEqual(copy.duplicates, [first])
        with self.assertRaises(DuplicateSTL):
            services.import_resource(
                copy, kind="tile", stl_name="renamed.stl", preview_png=PNG, name="Копия",
                technical_group_id=self.group.pk,
            )
        self.assertEqual(Resource.objects.count(), 1)

        other = services.check_stl(box_stl(extents=(20, 20, 5)))
        self.assertEqual(other.duplicates, [])

    def test_confirmed_duplicate_becomes_a_separate_resource(self):
        """Сценарий: продолжить импорт после предупреждения о дубликате."""
        first = self.import_tile(box_stl(), name="Первая")
        before = Resource.objects.values().get(pk=first.pk)

        second = self.import_tile(box_stl(), name="Вторая", allow_duplicate=True)

        self.assertNotEqual(second.pk, first.pk)
        self.assertNotEqual(second.stl.name, first.stl.name)
        self.assertEqual(Resource.objects.values().get(pk=first.pk), before)
        self.assertEqual(len(self.stored_files()), 4)

    def test_unreadable_and_empty_files_are_rejected(self):
        """Сценарий: нечитаемый STL и STL без геометрии."""
        for data, reason in ((b"not an stl", "не удалось прочитать"), (EMPTY_STL, "нет геометрии")):
            with self.subTest(reason), self.assertRaises(LibraryError) as rejected:
                services.check_stl(data)
            self.assertIn(reason, rejected.exception.message)
        self.assertFalse(Resource.objects.exists())

    def test_geometry_problems_are_warnings_and_bytes_are_kept(self):
        """Сценарий: незамкнутая поверхность, самопересечения, нормали, несвязанные части."""
        for problem in ("open_surface", "self_intersections", "normals", "disconnected_parts"):
            with self.subTest(problem):
                original = problem_stl(problem)
                tile = self.import_tile(original, name=problem)
                codes = [w["code"] for w in tile.geometry_report["warnings"]]
                self.assertIn(problem, codes)
                self.assertTrue(tile.geometry_warnings)
                with tile.stl.open("rb") as stored:
                    self.assertEqual(stored.read(), original)

    def test_tile_with_collections_tags_and_template_flag(self):
        collection = services.create_collection("Катакомбы", self.group.pk)
        tag = services.create_tag("Камень", services.create_tag_group("Материал").pk)

        tile = self.import_tile(
            box_stl(), collection_ids=[collection.pk], tag_ids=[str(tag.pk)], is_template=True
        )
        bare = self.import_tile(box_stl(extents=(20, 20, 5)), is_template=True)

        self.assertEqual(list(tile.collections.all()), [collection])
        self.assertEqual(list(tile.tags.all()), [tag])
        templates_without_collection = Resource.objects.filter(
            is_template=True, collections__isnull=True
        )
        self.assertEqual(list(templates_without_collection), [bare])

    def test_collection_of_another_group_cannot_be_assigned(self):
        """Сценарий: назначить плитке коллекцию другой группы."""
        foreign = services.create_collection("Орбита", services.create_technical_group("Компакт").pk)
        with self.assertRaises(LibraryError):
            self.import_tile(box_stl(), collection_ids=[foreign.pk])
        self.assertFalse(Resource.objects.exists())
        self.assertEqual(self.stored_files(), [])

    def test_tile_needs_group_and_element_ignores_tile_fields(self):
        with self.assertRaises(LibraryError):
            self.import_tile(box_stl(), technical_group_id="")

        element = self.import_resource(
            box_stl(), kind="element", technical_group_id=self.group.pk, is_template=True
        )
        self.assertIsNone(element.technical_group)
        self.assertFalse(element.is_template)

    def test_preview_name_and_known_tags_are_required(self):
        for fields in ({"preview_png": b""}, {"preview_png": b"<svg/>"}, {"name": " "}, {"tag_ids": [999]}):
            with self.subTest(fields), self.assertRaises(LibraryError):
                self.import_tile(box_stl(), **fields)
        self.assertFalse(Resource.objects.exists())

    def test_files_are_removed_when_saving_fails(self):
        with mock.patch.object(Resource, "save", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                self.import_tile(box_stl())
        self.assertEqual(self.stored_files(), [])


class ImportPageTests(MediaCase):
    def setUp(self):
        super().setUp()
        self.group = services.create_technical_group("Стандарт")

    def upload(self, url_name, stl_bytes, file_name="floor.stl", preview=PNG, **fields):
        data = {"kind": "tile", **fields}
        if stl_bytes is not None:
            data["stl"] = SimpleUploadedFile(file_name, stl_bytes)
        if preview:
            data["preview"] = SimpleUploadedFile("preview.png", preview)
        return self.client.post(reverse(f"library:{url_name}"), data)

    def save(self, stl_bytes, **fields):
        fields.setdefault("technical_group_id", self.group.pk)
        fields.setdefault("name", "Плита")
        return self.upload("resource_import", stl_bytes, **fields)

    def test_page_opens_with_kind_from_catalog_tab(self):
        response = self.client.get(reverse("library:resource_import"), {"kind": "element"})
        self.assertContains(response, '<option value="element" selected>')
        self.assertContains(response, "three.module.min.js")
        self.assertContains(response, reverse("library:catalog") + "?type=modules")

    def test_page_from_templates_tab_presets_template_flag(self):
        page = self.client.get(reverse("library:resource_import"), {"template": "1"})
        self.assertContains(page, 'name="preset_template" value="1"')
        checked = 'name="is_template" value="1" checked'
        self.assertContains(self.upload("resource_import_check", box_stl(), preset_template="1"), checked)
        self.assertNotContains(self.upload("resource_import_check", box_stl()), checked)

    def test_check_shows_size_and_form_without_size_inputs(self):
        """Сценарий: плитка 49,8 × 49,8 × 5 мм, ручной ввод размеров недоступен."""
        response = self.upload("resource_import_check", box_stl(), file_name="Каменная кладка.stl")
        self.assertContains(response, "49,8 × 49,8 × 5 мм")
        self.assertContains(response, 'value="Каменная кладка"')
        self.assertContains(response, "замечаний не нашла")
        self.assertNotContains(response, "size_")
        self.assertFalse(Resource.objects.exists())

    def test_check_shows_reason_for_rejected_files(self):
        for data, reason in (
            (b"not an stl", "не удалось прочитать"),
            (EMPTY_STL, "нет геометрии"),
            (None, "Выберите файл STL"),
        ):
            with self.subTest(reason):
                response = self.upload("resource_import_check", data)
                self.assertContains(response, reason)
                self.assertNotContains(response, 'name="name"')
                self.assertContains(self.save(data), reason)
        self.assertFalse(Resource.objects.exists())

    def test_warning_is_visible_before_saving_and_on_the_card(self):
        stl = problem_stl("open_surface")
        self.assertContains(self.upload("resource_import_check", stl), "Поверхность не замкнута")

        response = self.save(stl)
        card = self.client.get(response["HX-Redirect"])
        self.assertContains(card, "Поверхность не замкнута")
        self.assertContains(card, "не подтверждают физическую посадку")

    def test_save_redirects_to_card_with_measured_size(self):
        response = self.save(box_stl(), name="Каменная кладка", is_template="1")
        tile = Resource.objects.get()
        self.assertEqual(response["HX-Redirect"], reverse("library:resource_detail", args=[tile.pk]))

        card = self.client.get(response["HX-Redirect"])
        self.assertContains(card, "Каменная кладка")
        self.assertContains(card, "49,8 × 49,8 × 5 мм")
        self.assertContains(card, "Без коллекции")
        self.assertNotContains(card, "<input")

        templates = reverse("library:catalog") + "?type=templates"
        self.assertContains(card, f'href="{templates}" class="on"')
        self.assertContains(self.client.get(templates), "Каменная кладка")
        self.assertNotContains(
            self.client.get(reverse("library:catalog") + "?type=models"), "Каменная кладка"
        )

    def test_duplicate_warning_links_to_existing_card_and_allows_separate_import(self):
        """Сценарии: открыть существующий ресурс или продолжить импорт."""
        self.save(box_stl(), name="Исходная")
        first = Resource.objects.get()
        card_url = reverse("library:resource_detail", args=[first.pk])

        check = self.upload("resource_import_check", box_stl(), file_name="renamed.stl")
        self.assertContains(check, card_url)
        self.assertContains(check, "Импортировать отдельно")

        refused = self.save(box_stl(), name="Копия")
        self.assertContains(refused, "уже есть в библиотеке")
        self.assertEqual(Resource.objects.count(), 1)

        self.save(box_stl(), name="Копия", allow_duplicate="1")
        self.assertEqual(Resource.objects.count(), 2)

        other = self.upload("resource_import_check", box_stl(extents=(20, 20, 5)), file_name="floor.stl")
        self.assertNotContains(other, "уже есть в библиотеке")

    def test_refused_save_keeps_entered_values(self):
        response = self.save(box_stl(), preview=None, name="Моя плита", description="Черновик")
        self.assertContains(response, "Превью не получено")
        self.assertContains(response, 'value="Моя плита"')
        self.assertContains(response, "Черновик")
        self.assertContains(response, f'<option value="{self.group.pk}" selected>')

    def test_preview_and_download_return_stored_bytes(self):
        stl = box_stl()
        self.save(stl, file_name="Плита пола.stl")
        tile = Resource.objects.get()

        preview = self.client.get(reverse("library:resource_preview", args=[tile.pk]))
        self.assertEqual(b"".join(preview.streaming_content), PNG)

        download = self.client.get(reverse("library:resource_download", args=[tile.pk]))
        self.assertEqual(b"".join(download.streaming_content), stl)
        self.assertIn("attachment", download["Content-Disposition"])


class BatchImportPageTests(MediaCase):
    def setUp(self):
        super().setUp()
        self.group = services.create_technical_group("Стандарт")

    def send(self, stl_bytes, file_name, preview=PNG, **fields):
        data = {"kind": "tile", "technical_group_id": self.group.pk, **fields}
        data["stl"] = SimpleUploadedFile(file_name, stl_bytes)
        if preview:
            data["preview"] = SimpleUploadedFile("preview.png", preview)
        return self.client.post(reverse("library:resource_import_item"), data)

    def test_import_page_offers_one_file_while_batch_is_switched_off(self):
        page = self.client.get(reverse("library:resource_import"))
        self.assertNotContains(page, "multiple")

    def test_common_fields_have_no_name_and_description(self):
        services.create_tag("Камень", services.create_tag_group("Материал").pk)
        response = self.client.get(reverse("library:resource_import_batch"))
        self.assertContains(response, 'name="technical_group_id"')
        self.assertContains(response, "Камень")
        self.assertNotContains(response, 'name="name"')
        self.assertNotContains(response, 'name="description"')

    def test_each_file_becomes_a_resource_with_common_properties(self):
        """Сценарий: три STL одной отправкой с общей группой, коллекцией и тегом."""
        collection = services.create_collection("Катакомбы", self.group.pk)
        tag = services.create_tag("Камень", services.create_tag_group("Материал").pk)
        originals = {f"Плита {size}.stl": box_stl(extents=(size, size, 5)) for size in (20, 30, 40)}

        for file_name, stl in originals.items():
            response = self.send(
                stl, file_name, collections=[collection.pk], tags=[tag.pk], is_template="1"
            )
            tile = Resource.objects.get(name=file_name.removesuffix(".stl"))
            self.assertContains(response, reverse("library:resource_detail", args=[tile.pk]))
            with tile.stl.open("rb") as stored:
                self.assertEqual(stored.read(), stl)
            self.assertEqual(tile.technical_group, self.group)
            self.assertEqual(list(tile.collections.all()), [collection])
            self.assertEqual(list(tile.tags.all()), [tag])
            self.assertTrue(tile.is_template)
        self.assertEqual(Resource.objects.count(), 3)

    def test_rejected_file_does_not_stop_the_others(self):
        """Сценарий: среди файлов есть нечитаемый и файл с замечаниями."""
        self.assertContains(self.send(b"not an stl", "broken.stl"), "не удалось прочитать")
        self.assertContains(self.send(box_stl(), "no-preview.stl", preview=None), "Превью не получено")
        self.assertFalse(Resource.objects.exists())

        warned = self.send(problem_stl("open_surface"), "open.stl")
        self.assertContains(warned, "Поверхность не замкнута")
        self.send(box_stl(), "good.stl")
        self.assertEqual(sorted(Resource.objects.values_list("name", flat=True)), ["good", "open"])

    def test_duplicate_is_skipped_until_confirmed(self):
        """Сценарий: файл уже есть в библиотеке или повторяется среди выбранных."""
        self.send(box_stl(), "floor.stl")
        first = Resource.objects.get()

        skipped = self.send(box_stl(), "copy.stl")
        self.assertContains(skipped, reverse("library:resource_detail", args=[first.pk]))
        self.assertContains(skipped, "Импортировать отдельно")
        self.assertEqual(Resource.objects.count(), 1)

        self.send(box_stl(), "copy.stl", allow_duplicate="1")
        self.assertEqual(sorted(Resource.objects.values_list("name", flat=True)), ["copy", "floor"])

    def test_element_ignores_tile_fields(self):
        self.send(box_stl(), "Люк.stl", kind="element", is_template="1")
        element = Resource.objects.get()
        self.assertEqual(element.kind, Resource.Kind.ELEMENT)
        self.assertIsNone(element.technical_group)
