from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.urls import reverse

from library import services
from library.models import Resource
from library.services import LibraryError

from .test_import import EMPTY_STL, PNG, MediaCase, box_stl, problem_stl

# Рамка лежит в координатах плитки, вырез выступает за её контур и поднимается выше.
FRAME = box_stl(extents=(50.8, 50.8, 1.8), offset=(25.4, 25.4, 8.85))
CUTTER = box_stl(extents=(51.8, 51.8, 3.95), offset=(25.4, 25.4, 10.023))
OTHER_CUTTER = box_stl(extents=(40, 40, 2), offset=(25.4, 25.4, 9))


class CutterCase(MediaCase):
    def make(self, cutter=CUTTER, kind=Resource.Kind.ELEMENT, **fields):
        defaults = dict(stl_name="frame_element.stl", preview_png=PNG, name="Рамка")
        if cutter:
            fields.update(cutter_check=services.check_cutter(cutter), cutter_name="frame_cutter.stl")
        return services.import_resource(services.check_stl(FRAME), kind=kind, **{**defaults, **fields})

    def cutter_bytes(self, resource):
        with resource.cutter.open("rb") as stored:
            return stored.read()


class CutterServiceTests(CutterCase):
    def test_element_keeps_cutter_byte_for_byte_with_its_own_report(self):
        """Сценарий: импортировать элемент с вырезом."""
        element = self.make()

        self.assertEqual(self.cutter_bytes(element), CUTTER)
        with element.stl.open("rb") as stored:
            self.assertEqual(stored.read(), FRAME)
        self.assertEqual(element.cutter_original_name, "frame_cutter.stl")
        self.assertEqual(element.cutter_sha256, services.check_stl(CUTTER).sha256)
        self.assertEqual([round(v, 2) for v in element.cutter_report["size_mm"]], [51.8, 51.8, 3.95])
        self.assertEqual([round(v, 1) for v in (element.size_x_mm, element.size_z_mm)], [50.8, 1.8])
        self.assertEqual(len(self.stored_files()), 3)

    def test_element_without_cutter_and_tile_that_drops_it(self):
        bare = self.make(cutter=None)
        self.assertFalse(bare.cutter)
        self.assertEqual(bare.cutter_report, {})

        group = services.create_technical_group("Стандарт")
        tile = self.make(
            kind=Resource.Kind.TILE, technical_group_id=group.pk, name="Плита", allow_duplicate=True
        )
        self.assertFalse(tile.cutter)
        with self.assertRaises(LibraryError):
            services.set_cutter(tile.pk, services.check_cutter(CUTTER), stl_name="c.stl")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Resource.objects.filter(pk=tile.pk).update(cutter="cutters/x.stl")

    def test_unreadable_cutter_is_rejected_and_problems_are_warnings(self):
        """Сценарий: вырез нечитаемый, без геометрии или с незамкнутой поверхностью."""
        for data, reason in ((b"not an stl", "не удалось прочитать"), (EMPTY_STL, "нет геометрии")):
            with self.subTest(reason), self.assertRaises(LibraryError) as rejected:
                services.check_cutter(data)
            self.assertIn("Вырез", rejected.exception.message)
            self.assertIn(reason, rejected.exception.message)

        element = self.make(cutter=problem_stl("open_surface"))
        self.assertTrue(element.cutter_warnings)
        self.assertEqual(element.geometry_warnings, [])
        self.assertEqual(self.cutter_bytes(element), problem_stl("open_surface"))

    def test_cutter_is_replaced_and_removed_without_touching_the_element(self):
        """Сценарий: заменить вырез элемента, затем удалить его."""
        element = self.make()
        before = Resource.objects.values("stl", "stl_sha256", "preview", "geometry_report").get()

        services.set_cutter(element.pk, services.check_cutter(OTHER_CUTTER), stl_name="new.stl")

        element.refresh_from_db()
        self.assertEqual(self.cutter_bytes(element), OTHER_CUTTER)
        self.assertEqual(element.cutter_original_name, "new.stl")
        self.assertEqual(len(self.stored_files()), 3)

        services.remove_cutter(element.pk)

        element.refresh_from_db()
        self.assertFalse(element.cutter)
        self.assertEqual((element.cutter_sha256, element.cutter_report), ("", {}))
        self.assertEqual(
            Resource.objects.values("stl", "stl_sha256", "preview", "geometry_report").get(), before
        )
        self.assertEqual(len(self.stored_files()), 2)

    def test_replacing_stl_keeps_cutter_and_deleting_element_removes_it(self):
        element = self.make()
        services.replace_stl(
            element.pk, services.check_stl(box_stl()), stl_name="new.stl", preview_png=PNG
        )
        element.refresh_from_db()
        self.assertEqual(self.cutter_bytes(element), CUTTER)

        services.delete_resource(element.pk)
        self.assertEqual(self.stored_files(), [])


class CutterPageTests(CutterCase):
    def upload(self, url_name, cutter=CUTTER, trigger=None, **fields):
        data = {
            "kind": "element",
            "name": "Рамка",
            "stl": SimpleUploadedFile("frame_element.stl", FRAME),
            "preview": SimpleUploadedFile("preview.png", PNG),
            **fields,
        }
        if cutter is not None:
            data["cutter"] = SimpleUploadedFile("frame_cutter.stl", cutter)
        headers = {"HX-Trigger": trigger} if trigger else {}
        return self.client.post(reverse(f"library:{url_name}"), data, headers=headers)

    def card(self, element, **params):
        return self.client.get(reverse("library:resource_detail", args=[element.pk]), params)

    def post_card(self, element, action, cutter=None):
        data = {"action": action}
        if cutter is not None:
            data["cutter"] = SimpleUploadedFile("new_cutter.stl", cutter)
        return self.client.post(reverse("library:resource_detail", args=[element.pk]), data)

    def test_import_page_offers_cutter_only_for_element(self):
        url = reverse("library:resource_import")
        self.assertContains(self.client.get(url, {"kind": "element"}), 'id="import-cutter" accept=".stl"\n')
        self.assertContains(self.client.get(url), 'id="import-cutter" accept=".stl" disabled')

    def test_check_shows_cutter_report_and_keeps_typed_name(self):
        checked = self.upload("resource_import_check")
        self.assertContains(checked, "51,8 × 51,8 × 3,95 мм")
        self.assertContains(checked, 'value="frame_element"')

        after_cutter = self.upload("resource_import_check", trigger="import-cutter", name="Моя рамка")
        self.assertContains(after_cutter, 'value="Моя рамка"')
        self.assertFalse(Resource.objects.exists())

    def test_import_saves_element_with_cutter(self):
        """Сценарий: импортировать элемент с вырезом через форму."""
        response = self.upload("resource_import")
        element = Resource.objects.get()
        self.assertEqual(response["HX-Redirect"], reverse("library:resource_detail", args=[element.pk]))
        self.assertEqual(self.cutter_bytes(element), CUTTER)

        card = self.card(element)
        cutter_url = reverse("library:resource_cutter", args=[element.pk])
        self.assertContains(card, f'data-cutter="{cutter_url}?v={element.cutter_sha256[:12]}"')
        self.assertContains(card, '<button type="button" data-model="cutter">Вырез</button>')
        self.assertContains(card, "frame_cutter.stl")
        self.assertContains(card, "51,8 × 51,8 × 3,95 мм")

    def test_bad_cutter_blocks_import_and_tile_ignores_cutter(self):
        """Сценарий: нечитаемый вырез при импорте."""
        for url_name in ("resource_import_check", "resource_import"):
            response = self.upload(url_name, cutter=b"not an stl")
            self.assertContains(response, "Вырез: Файл не удалось прочитать как STL.")
        self.assertFalse(Resource.objects.exists())
        self.assertEqual(self.stored_files(), [])

        group = services.create_technical_group("Стандарт")
        self.upload("resource_import", cutter=b"not an stl", kind="tile", technical_group_id=group.pk)
        self.assertFalse(Resource.objects.get().cutter)

    def test_cutter_warning_is_shown_before_saving_and_on_card(self):
        """Сценарий: вырез с незамкнутой поверхностью."""
        warning = "Поверхность не замкнута."
        checked = self.upload("resource_import_check", cutter=problem_stl("open_surface"))
        self.assertContains(checked, f"Вырез: {warning}")
        self.assertFalse(Resource.objects.exists())

        self.upload("resource_import", cutter=problem_stl("open_surface"))
        self.assertContains(self.card(Resource.objects.get()), warning)

    def test_cutter_is_served_for_viewer_and_download(self):
        element = self.make()
        url = reverse("library:resource_cutter", args=[element.pk])
        self.assertEqual(b"".join(self.client.get(url).streaming_content), CUTTER)
        download = self.client.get(url, {"download": "1"})
        self.assertIn('attachment; filename="frame_cutter.stl"', download["Content-Disposition"])

        bare = self.make(cutter=None, name="Без выреза", allow_duplicate=True)
        self.assertEqual(self.client.get(reverse("library:resource_cutter", args=[bare.pk])).status_code, 404)
        self.assertNotContains(self.card(bare), "data-cutter")
        self.assertNotContains(self.card(bare), "viewer-tabs")
        self.assertContains(self.card(bare), "Добавить вырез")

    def test_card_adds_replaces_and_removes_cutter(self):
        """Сценарии: добавить вырез в карточке, отклонить нечитаемый, удалить с подтверждением."""
        element = self.make(cutter=None)

        self.assertRedirects(
            self.post_card(element, "set_cutter", CUTTER),
            reverse("library:resource_detail", args=[element.pk]),
        )
        element.refresh_from_db()
        self.assertEqual(self.cutter_bytes(element), CUTTER)

        rejected = self.post_card(element, "set_cutter", EMPTY_STL)
        self.assertContains(rejected, "Вырез: В файле нет геометрии. Ресурс не изменён.")
        self.assertContains(self.post_card(element, "set_cutter"), "Выберите файл выреза.")
        element.refresh_from_db()
        self.assertEqual(self.cutter_bytes(element), CUTTER)

        self.assertContains(self.card(element, mode="delete_cutter"), "Удалить вырез «new_cutter.stl»?")
        element.refresh_from_db()
        self.assertTrue(element.cutter)

        self.post_card(element, "delete_cutter")
        element.refresh_from_db()
        self.assertFalse(element.cutter)
        self.assertEqual(len(self.stored_files()), 2)

    def test_tile_card_has_no_cutter_panel(self):
        group = services.create_technical_group("Стандарт")
        tile = self.make(cutter=None, kind=Resource.Kind.TILE, technical_group_id=group.pk)
        self.assertNotContains(self.card(tile), "Вырез")
