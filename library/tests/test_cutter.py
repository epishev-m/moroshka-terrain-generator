from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.urls import reverse

from library import services
from library.models import CatalogType, Resource
from library.services import LibraryError

from .test_import import EMPTY_STL, PNG, MediaCase, box_stl, problem_stl
from .test_models import make_resource

# Рамка лежит в координатах плитки, вырез выступает за её контур и поднимается выше.
FRAME = box_stl(extents=(50.8, 50.8, 1.8), offset=(25.4, 25.4, 8.85))
CUTTER = box_stl(extents=(51.8, 51.8, 3.95), offset=(25.4, 25.4, 10.023))
OTHER_CUTTER = box_stl(extents=(40, 40, 2), offset=(25.4, 25.4, 9))
CUTTER_PNG = services.PNG_SIGNATURE + b"cutter preview"


def stored(resource):
    with resource.stl.open("rb") as file:
        return file.read()


class CutterCase(MediaCase):
    def make(self, cutter=CUTTER, kind=Resource.Kind.ELEMENT, stl=FRAME, **fields):
        defaults = dict(stl_name="frame_element.stl", preview_png=PNG, name="Рамка")
        if cutter:
            defaults.update(
                cutter_check=services.check_cutter(cutter),
                cutter_name="frame_cutter.stl",
                cutter_preview_png=CUTTER_PNG,
            )
        return services.import_resource(services.check_stl(stl), kind=kind, **{**defaults, **fields})

    def make_cutter(self, stl=OTHER_CUTTER, name="Малый вырез"):
        return self.make(cutter=None, kind=Resource.Kind.CUTTER, stl=stl, name=name)


class CutterServiceTests(CutterCase):
    def test_module_import_creates_linked_cutter_resource(self):
        """Сценарий: импортировать модуль с вырезом."""
        module = self.make()

        cutter = module.cutter
        self.assertEqual((cutter.kind, cutter.name), (Resource.Kind.CUTTER, "Рамка — вырез"))
        self.assertEqual(cutter.catalog_type, CatalogType.CUTTERS)
        self.assertEqual(stored(cutter), CUTTER)
        self.assertEqual(stored(module), FRAME)
        self.assertEqual(cutter.stl_original_name, "frame_cutter.stl")
        self.assertEqual(cutter.stl_sha256, services.check_stl(CUTTER).sha256)
        self.assertEqual(
            [round(v, 2) for v in (cutter.size_x_mm, cutter.size_y_mm, cutter.size_z_mm)],
            [51.8, 51.8, 3.95],
        )
        with cutter.preview.open("rb") as preview:
            self.assertEqual(preview.read(), CUTTER_PNG)
        self.assertEqual(list(cutter.modules.all()), [module])
        self.assertEqual(Resource.objects.count(), 2)
        self.assertEqual(len(self.stored_files()), 4)

    def test_cutter_takes_its_own_name_and_description(self):
        module = self.make(cutter_title="  Вырез под рамку ", cutter_description=" Глубина 6 мм ")
        self.assertEqual((module.cutter.name, module.cutter.description), ("Вырез под рамку", "Глубина 6 мм"))

    def test_long_module_name_still_fits_cutter_name(self):
        module = self.make(name="Р" * services.NAME_MAX_LENGTH)
        self.assertEqual(len(module.cutter.name), services.NAME_MAX_LENGTH)
        self.assertTrue(module.cutter.name.endswith(" — вырез"))

    def test_cutter_file_is_taken_only_with_a_module(self):
        self.assertIsNone(self.make(cutter=None).cutter)

        group = services.create_technical_group("Стандарт")
        tile = self.make(
            kind=Resource.Kind.TILE, technical_group_id=group.pk, name="Плита", allow_duplicate=True
        )
        lone = self.make(kind=Resource.Kind.CUTTER, stl=OTHER_CUTTER, name="Вырез")
        self.assertIsNone(tile.cutter)
        self.assertIsNone(lone.cutter)
        self.assertEqual(Resource.objects.filter(kind=Resource.Kind.CUTTER).count(), 1)

    def test_module_with_cutter_needs_both_previews(self):
        with self.assertRaises(LibraryError):
            self.make(cutter_preview_png=b"")
        self.assertFalse(Resource.objects.exists())
        self.assertEqual(self.stored_files(), [])

    def test_unreadable_cutter_is_rejected_and_problems_are_warnings(self):
        """Сценарий: вырез нечитаемый, без геометрии или с незамкнутой поверхностью."""
        for data, reason in ((b"not an stl", "не удалось прочитать"), (EMPTY_STL, "нет геометрии")):
            with self.subTest(reason), self.assertRaises(LibraryError) as rejected:
                services.check_cutter(data)
            self.assertIn("Вырез", rejected.exception.message)
            self.assertIn(reason, rejected.exception.message)

        module = self.make(cutter=problem_stl("open_surface"))
        self.assertTrue(module.cutter.geometry_warnings)
        self.assertEqual(module.geometry_warnings, [])
        self.assertEqual(stored(module.cutter), problem_stl("open_surface"))

    def test_cutter_is_relinked_and_unlinked_without_touching_files(self):
        """Сценарий: привязать к модулю другой вырез, затем отвязать."""
        module = self.make()
        first = module.cutter
        other = self.make_cutter()
        files = self.stored_files()

        services.set_cutter(module.pk, other.pk)
        module.refresh_from_db()
        self.assertEqual(module.cutter, other)

        services.remove_cutter(module.pk)
        module.refresh_from_db()
        self.assertIsNone(module.cutter)
        self.assertEqual(Resource.objects.filter(pk__in=[first.pk, other.pk]).count(), 2)
        self.assertEqual(self.stored_files(), files)

    def test_one_cutter_serves_several_modules(self):
        first = self.make()
        second = self.make(cutter=None, name="Вторая рамка", allow_duplicate=True)
        services.set_cutter(second.pk, first.cutter.pk)
        self.assertEqual(set(first.cutter.modules.all()), {first, second})

    def test_only_module_takes_only_cutter(self):
        group = services.create_technical_group("Стандарт")
        module = self.make()
        cutter = module.cutter
        tile = self.make(
            cutter=None, kind=Resource.Kind.TILE, technical_group_id=group.pk, allow_duplicate=True
        )
        for target, chosen in ((tile, cutter), (cutter, cutter), (module, tile), (module, 0), (module, "")):
            with self.subTest(target=target.kind, chosen=chosen), self.assertRaises(LibraryError):
                services.set_cutter(target.pk, getattr(chosen, "pk", chosen))
        for pk in (tile.pk, cutter.pk):
            with self.assertRaises(IntegrityError), transaction.atomic():
                Resource.objects.filter(pk=pk).update(cutter=cutter)
        module.refresh_from_db()
        self.assertEqual(module.cutter, cutter)

    def test_deleting_module_keeps_cutter_and_deleting_cutter_keeps_module(self):
        """Сценарий: удалить модуль с вырезом, затем удалить вырез другого модуля."""
        module = self.make()
        cutter = module.cutter
        services.replace_stl(module.pk, services.check_stl(box_stl()), stl_name="n.stl", preview_png=PNG)
        module.refresh_from_db()
        self.assertEqual(module.cutter, cutter)

        services.delete_resource(module.pk)
        self.assertEqual(Resource.objects.get(), cutter)
        self.assertEqual(len(self.stored_files()), 2)

        other = self.make(cutter=None, name="Другая", allow_duplicate=True)
        services.set_cutter(other.pk, cutter.pk)
        services.delete_resource(cutter.pk)
        other.refresh_from_db()
        self.assertIsNone(other.cutter)
        self.assertEqual(len(self.stored_files()), 2)

    def test_cutters_have_their_own_catalog_type(self):
        module = self.make()
        self.assertEqual(list(services.find_resources(catalog_type=CatalogType.CUTTERS)), [module.cutter])
        self.assertEqual(list(services.find_resources(catalog_type=CatalogType.MODULES)), [module])
        self.assertEqual(services.library_summary()["cutters"], 1)
        self.assertEqual(services.library_summary()["elements"], 1)

    def test_missing_preview_is_added_once(self):
        cutter = make_resource(kind=Resource.Kind.CUTTER, preview="", stl_sha256="a" * 64)
        with self.assertRaises(LibraryError):
            services.add_missing_preview(cutter.pk, b"not a png")

        services.add_missing_preview(cutter.pk, CUTTER_PNG)
        services.add_missing_preview(cutter.pk, PNG)

        cutter.refresh_from_db()
        with cutter.preview.open("rb") as preview:
            self.assertEqual(preview.read(), CUTTER_PNG)
        self.assertEqual(len(self.stored_files()), 1)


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
            data["cutter_preview"] = SimpleUploadedFile("preview.png", CUTTER_PNG)
        headers = {"HX-Trigger": trigger} if trigger else {}
        return self.client.post(reverse(f"library:{url_name}"), data, headers=headers)

    def card(self, resource, **params):
        return self.client.get(reverse("library:resource_detail", args=[resource.pk]), params)

    def post_card(self, resource, action, **fields):
        url = reverse("library:resource_detail", args=[resource.pk])
        return self.client.post(url, {"action": action, **fields})

    def test_import_window_offers_cutter_file_only_for_module(self):
        url = reverse("library:catalog")
        self.assertContains(self.client.get(url, {"type": "modules"}), 'id="import-cutter"')
        for catalog_type in ("models", "templates", "cutters"):
            self.assertNotContains(self.client.get(url, {"type": catalog_type}), 'id="import-cutter"')

    def test_check_shows_cutter_report_and_keeps_typed_name(self):
        checked = self.upload("resource_import_check")
        self.assertContains(checked, "51,8 × 51,8 × 3,95 мм")
        self.assertContains(checked, 'value="frame_element"')

        after_cutter = self.upload("resource_import_check", trigger="import-cutter", name="Моя рамка")
        self.assertContains(after_cutter, 'value="Моя рамка"')
        self.assertContains(after_cutter, '<dd class="file-row">frame_element.stl <label for="import-stl"')
        self.assertContains(after_cutter, '<dd class="file-row">frame_cutter.stl <label for="import-cutter"')
        self.assertContains(after_cutter, 'id="import-cutter-title" maxlength="200" value="frame_cutter"')

        after_module = self.upload("resource_import_check", cutter_title="Свой вырез")
        self.assertContains(after_module, 'value="Свой вырез"')
        self.assertFalse(Resource.objects.exists())

    def test_check_names_resources_with_the_same_cutter_file(self):
        existing = self.make_cutter(stl=CUTTER, name="Прежний вырез")
        report = self.upload("resource_import_check", trigger="import-cutter").content.decode()
        cutter_part = report[report.index('id="import-cutter-report"'):]
        self.assertIn("Такой файл уже есть в библиотеке.", cutter_part)
        self.assertIn(f"Прежний вырез</a> · Вырез · ID {existing.pk}", cutter_part)

    def test_import_saves_module_and_its_cutter_resource(self):
        """Сценарий: импортировать модуль с вырезом через форму."""
        response = self.upload("resource_import")
        module = Resource.objects.get(kind=Resource.Kind.ELEMENT)
        cutter = Resource.objects.get(kind=Resource.Kind.CUTTER)
        self.assertEqual(response["HX-Redirect"], reverse("library:resource_detail", args=[module.pk]))
        self.assertEqual(module.cutter, cutter)
        self.assertEqual(stored(cutter), CUTTER)

        card = self.card(module)
        model_url = reverse("library:resource_model", args=[cutter.pk])
        self.assertContains(card, f'data-model="{model_url}?v={cutter.stl_sha256[:12]}">Вырез</button>')
        self.assertContains(card, f'href="{reverse("library:resource_detail", args=[cutter.pk])}"')
        self.assertContains(card, "frame_cutter.stl")
        self.assertContains(card, "51,8 × 51,8 × 3,95 мм")

        cutter_card = self.card(cutter)
        self.assertContains(cutter_card, '<h2 id="resource-title">Вырез</h2>')
        self.assertContains(cutter_card, 'value="Рамка — вырез"')
        self.assertContains(cutter_card, f'href="{reverse("library:resource_detail", args=[module.pk])}"')
        self.assertNotContains(cutter_card, "viewer-tabs")
        listing = self.client.get(reverse("library:catalog"), {"type": "cutters"})
        self.assertEqual(list(listing.context["resources"]), [cutter])
        self.assertContains(listing, 'name="group" value="', count=0)

    def test_lone_cutter_is_imported_as_resource(self):
        response = self.upload("resource_import", cutter=None, kind="cutter", name="Вырез рамки")
        cutter = Resource.objects.get()
        self.assertEqual(cutter.kind, Resource.Kind.CUTTER)
        self.assertEqual(response["HX-Redirect"], reverse("library:resource_detail", args=[cutter.pk]))
        self.assertContains(self.card(cutter), "Вырез не привязан ни к одному модулю.")

    def test_bad_cutter_blocks_import_and_tile_ignores_cutter(self):
        """Сценарий: нечитаемый вырез при импорте."""
        for url_name in ("resource_import_check", "resource_import"):
            response = self.upload(url_name, cutter=b"not an stl")
            self.assertContains(response, "Вырез: Файл не удалось прочитать как STL.")
        self.assertFalse(Resource.objects.exists())
        self.assertEqual(self.stored_files(), [])

        group = services.create_technical_group("Стандарт")
        self.upload("resource_import", cutter=b"not an stl", kind="tile", technical_group_id=group.pk)
        self.assertEqual(Resource.objects.get().kind, Resource.Kind.TILE)

    def test_cutter_warning_is_shown_before_saving_and_on_cards(self):
        """Сценарий: вырез с незамкнутой поверхностью."""
        warning = "Поверхность не замкнута."
        checked = self.upload("resource_import_check", cutter=problem_stl("open_surface"))
        self.assertContains(checked, f"Вырез: {warning}")
        self.assertFalse(Resource.objects.exists())

        self.upload("resource_import", cutter=problem_stl("open_surface"))
        for resource in Resource.objects.all():
            self.assertContains(self.card(resource), warning)

    def test_card_links_changes_and_unlinks_cutter(self):
        """Сценарии: привязать вырез в карточке модуля, выбрать другой, отвязать."""
        module = self.make(cutter=None)
        self.assertContains(self.card(module), "Привязать вырез")
        self.assertContains(self.card(module, mode="set_cutter"), "?type=cutters#import")
        self.assertNotContains(self.card(module), "viewer-tabs")

        first, second = self.make_cutter(), self.make_cutter(CUTTER, "Большой вырез")
        choice = self.card(module, mode="set_cutter")
        for cutter in (first, second):
            self.assertContains(choice, f'<option value="{cutter.pk}">')
        self.assertNotContains(choice, f'<option value="{module.pk}"')

        url = reverse("library:resource_detail", args=[module.pk])
        self.assertRedirects(self.post_card(module, "set_cutter", cutter_id=first.pk), url)
        self.assertContains(self.card(module, mode="set_cutter"), f'<option value="{first.pk}" selected>')

        self.assertContains(self.post_card(module, "set_cutter"), "Выберите вырез. Ресурс не изменён.")
        self.assertContains(
            self.post_card(module, "set_cutter", cutter_id=module.pk), "Выберите вырез. Ресурс не изменён."
        )
        self.post_card(module, "set_cutter", cutter_id=second.pk)
        module.refresh_from_db()
        self.assertEqual(module.cutter, second)

        self.assertRedirects(self.post_card(module, "remove_cutter"), url)
        module.refresh_from_db()
        self.assertIsNone(module.cutter)
        self.assertEqual(Resource.objects.filter(kind=Resource.Kind.CUTTER).count(), 2)

    def test_cutter_card_lists_modules_and_detaches_one(self):
        first = self.make()
        first.description = "Рамка под плитку"
        first.save()
        cutter = first.cutter
        second = self.make(cutter=None, name="Вторая рамка", allow_duplicate=True)
        services.set_cutter(second.pk, cutter.pk)

        card = self.card(cutter).content.decode()
        start = card.index('<div class="linked-modules">')
        block = card[start:card.index('<div class="panel stage">')]
        self.assertLess(card.index("?mode=delete"), start)
        self.assertIn("<dd>Рамка</dd>", block)
        self.assertIn("<dd>Рамка под плитку</dd>", block)
        self.assertEqual(block.count("<dt>Описание</dt>"), 1)
        self.assertNotIn("<input", block)
        for module in (first, second):
            self.assertIn(f'href="{reverse("library:resource_detail", args=[module.pk])}"', block)
            self.assertIn(f'name="module_id" value="{module.pk}"', block)

        url = reverse("library:resource_detail", args=[cutter.pk])
        self.assertRedirects(self.post_card(cutter, "detach_module", module_id=first.pk), url)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertIsNone(first.cutter)
        self.assertEqual(second.cutter, cutter)

        other = self.make_cutter()
        services.set_cutter(first.pk, other.pk)
        self.assertContains(
            self.post_card(cutter, "detach_module", module_id=first.pk),
            "Модуль уже не привязан к этому вырезу. Ресурс не изменён.",
        )
        first.refresh_from_db()
        self.assertEqual(first.cutter, other)

    def test_delete_confirmations_name_what_stays(self):
        module = self.make()
        self.assertContains(self.card(module, mode="delete"), "Вырез «Рамка — вырез» останется в каталоге.")
        self.assertContains(self.card(module.cutter, mode="delete"), "Модули останутся без выреза: «Рамка».")

        self.assertRedirects(
            self.post_card(module.cutter, "delete"), f"{reverse('library:catalog')}?type=cutters"
        )
        self.assertEqual(Resource.objects.get(), module)

    def test_module_card_edits_cutter_name_and_description(self):
        module = self.make()
        card = self.card(module)
        self.assertContains(card, 'name="cutter_title" id="resource-cutter-title" required maxlength="200" value="Рамка — вырез"')

        fields = dict(name="Рамка", cutter_title="Вырез рамки", cutter_description="Под рамку 2 дюйма")
        self.post_card(module, "update", **fields)
        cutter = Resource.objects.get(kind=Resource.Kind.CUTTER)
        self.assertEqual((cutter.name, cutter.description), ("Вырез рамки", "Под рамку 2 дюйма"))

        rejected = self.post_card(module, "update", name="Новая рамка", cutter_title=" ")
        self.assertContains(rejected, 'value="Новая рамка"')
        module.refresh_from_db()
        cutter.refresh_from_db()
        self.assertEqual((module.name, cutter.name), ("Рамка", "Вырез рамки"))

    def test_card_deletes_cutter_after_confirmation(self):
        module = self.make()
        cutter = module.cutter
        other = self.make(cutter=None, name="Вторая рамка", allow_duplicate=True)
        services.set_cutter(other.pk, cutter.pk)

        self.assertContains(self.card(module), "?mode=delete_cutter#cutter")
        confirm = self.card(module, mode="delete_cutter")
        self.assertContains(confirm, "Удалить вырез «Рамка — вырез» из библиотеки?")
        self.assertContains(confirm, "«Вторая рамка»")
        self.assertTrue(Resource.objects.filter(pk=cutter.pk).exists())

        url = reverse("library:resource_detail", args=[module.pk])
        self.assertRedirects(self.post_card(module, "delete_cutter"), url)
        self.assertFalse(Resource.objects.filter(pk=cutter.pk).exists())
        for resource in (module, other):
            resource.refresh_from_db()
            self.assertIsNone(resource.cutter)
        self.assertNotIn(f"{cutter.stl_sha256}.stl", self.stored_files())
        self.assertContains(self.post_card(module, "delete_cutter"), "У модуля нет выреза. Ресурс не изменён.")

    def test_other_kinds_have_no_cutter_panel(self):
        group = services.create_technical_group("Стандарт")
        tile = self.make(cutter=None, kind=Resource.Kind.TILE, technical_group_id=group.pk)
        for resource in (tile, self.make_cutter()):
            self.assertNotContains(self.card(resource), 'id="cutter"')

    def test_card_without_preview_asks_browser_for_one(self):
        cutter = make_resource(kind=Resource.Kind.CUTTER, preview="", stl_sha256="a" * 64, name="Старый")
        url = reverse("library:resource_preview", args=[cutter.pk])
        self.assertContains(self.card(cutter), f'data-preview-url="{url}"')
        self.assertEqual(self.client.get(url).status_code, 404)
        listing = self.client.get(reverse("library:catalog"), {"type": "cutters"})
        self.assertNotContains(listing, url)

        self.assertEqual(self.client.post(url, {}).status_code, 400)
        sent = self.client.post(url, {"preview": SimpleUploadedFile("preview.png", CUTTER_PNG)})
        self.assertEqual(sent.status_code, 204)
        self.assertEqual(b"".join(self.client.get(url).streaming_content), CUTTER_PNG)
        self.assertNotContains(self.card(cutter), "data-preview-url")
