import re
from unittest import mock

import numpy as np
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from library import services
from library.models import CatalogType, Resource
from library.services import LibraryError

from .test_import import EMPTY_STL, PNG, MediaCase, box_stl, problem_stl

NEW_PNG = services.PNG_SIGNATURE + b"preview after replacement"


class ResourceCase(MediaCase):
    def setUp(self):
        super().setUp()
        self.standard = services.create_technical_group("Стандарт")
        self.compact = services.create_technical_group("Компакт")
        self.catacombs = services.create_collection("Катакомбы", self.standard.pk)
        self.crypt = services.create_collection("Склеп", self.standard.pk)

    def make(self, stl_bytes=None, kind=Resource.Kind.TILE, **fields):
        if kind == Resource.Kind.TILE:
            fields.setdefault("technical_group_id", self.standard.pk)
        defaults = dict(stl_name="floor.stl", preview_png=PNG, name="Плита")
        check = services.check_stl(stl_bytes or box_stl())
        return services.import_resource(check, kind=kind, **{**defaults, **fields})

    def update(self, resource, **changes):
        """Правка формой карточки: неизменённые поля уходят с текущими значениями."""
        fields = dict(
            name=resource.name,
            description=resource.description,
            tag_ids=[tag.pk for tag in resource.tags.all()],
            technical_group_id=resource.technical_group_id,
            collection_ids=[collection.pk for collection in resource.collections.all()],
            is_template=resource.is_template,
        )
        return services.update_resource(resource.pk, **{**fields, **changes})

    def snapshot(self, resource):
        row = Resource.objects.values().get(pk=resource.pk)
        return row, self.stored_files()


class UpdateResourceTests(ResourceCase):
    def test_properties_change_without_touching_the_file(self):
        tile = self.make()
        row, files = self.snapshot(tile)
        tag = services.create_tag("Камень", services.create_tag_group("Материал").pk)

        self.update(
            tile, name="  Каменная кладка ", description=" Сырой камень ", tag_ids=[str(tag.pk)],
            collection_ids=[self.catacombs.pk], is_template=True,
        )

        tile.refresh_from_db()
        self.assertEqual((tile.name, tile.description), ("Каменная кладка", "Сырой камень"))
        self.assertEqual(tile.name_normalized, "каменная кладка")
        self.assertTrue(tile.is_template)
        self.assertEqual(list(tile.tags.all()), [tag])
        self.assertEqual(list(tile.collections.all()), [self.catacombs])
        after, files_after = self.snapshot(tile)
        for field in ("stl", "stl_sha256", "preview", "size_x_mm", "geometry_report"):
            self.assertEqual(after[field], row[field])
        self.assertEqual(files_after, files)

    def test_group_change_is_blocked_while_tile_is_in_a_collection(self):
        """Сценарий: исключить плитку из одной из двух коллекций и сменить группу."""
        tile = self.make(collection_ids=[self.catacombs.pk, self.crypt.pk])
        self.update(tile, collection_ids=[self.crypt.pk])

        with self.assertRaises(LibraryError) as blocked:
            self.update(tile, technical_group_id=self.compact.pk, collection_ids=[])

        self.assertIn("исключите", blocked.exception.message)
        tile.refresh_from_db()
        self.assertEqual(tile.technical_group, self.standard)
        self.assertEqual(list(tile.collections.all()), [self.crypt])

    def test_tile_without_collections_moves_to_another_group(self):
        """Сценарий: исключить плитку из последней коллекции и сменить группу."""
        tile = self.make(collection_ids=[self.crypt.pk])
        self.update(tile, collection_ids=[])
        self.update(tile, technical_group_id=self.compact.pk)

        found = services.find_resources(
            technical_group_ids=[self.compact.pk], without_collection=True
        )
        self.assertEqual([r.pk for r in found], [tile.pk])
        self.assertFalse(services.find_resources(technical_group_ids=[self.standard.pk], kind="tile"))

    def test_leaving_one_of_two_collections_keeps_the_same_tile_in_the_other(self):
        """Сценарий: добавить плитку в две коллекции своей группы, затем убрать из первой."""
        tile = self.make()
        self.update(tile, collection_ids=[self.catacombs.pk, self.crypt.pk])
        self.assertEqual(services.find_resources(collection_ids=[self.catacombs.pk, self.crypt.pk]).count(), 1)

        self.update(tile, collection_ids=[self.crypt.pk])

        self.assertEqual([r.pk for r in services.find_resources(collection_ids=[self.crypt.pk])], [tile.pk])
        self.assertFalse(services.find_resources(collection_ids=[self.catacombs.pk]))
        self.assertEqual(Resource.objects.count(), 1)

    def test_collection_of_another_group_cannot_be_assigned(self):
        """Сценарий: назначить плитке коллекцию другой группы."""
        foreign = services.create_collection("Орбита", self.compact.pk)
        tile = self.make(collection_ids=[self.crypt.pk])

        for group in (self.standard, self.compact):
            with self.subTest(group.name), self.assertRaises(LibraryError):
                self.update(tile, technical_group_id=group.pk, collection_ids=[foreign.pk])

        tile.refresh_from_db()
        self.assertEqual(tile.technical_group, self.standard)
        self.assertEqual(list(tile.collections.all()), [self.crypt])

    def test_template_flag_toggles_on_a_tile_without_collection(self):
        """Сценарий: плитку без коллекции отметить шаблоном."""
        tile = self.make()
        row, files = self.snapshot(tile)

        self.update(tile, is_template=True)
        found = services.find_resources(
            catalog_type=CatalogType.TEMPLATES, without_collection=True
        )
        self.assertEqual([r.pk for r in found], [tile.pk])
        self.assertFalse(services.find_resources(catalog_type=CatalogType.MODELS))
        self.assertEqual(self.stored_files(), files)
        self.assertEqual(Resource.objects.get(pk=tile.pk).stl_sha256, row["stl_sha256"])

        self.update(tile, is_template=False)
        self.assertFalse(services.find_resources(catalog_type=CatalogType.TEMPLATES))
        self.assertEqual(services.find_resources(catalog_type=CatalogType.MODELS).get().pk, tile.pk)

    def test_element_gets_several_tags_of_one_group(self):
        """Сценарий: назначить «Металл» и «Дерево» одному модулю."""
        material = services.create_tag_group("Материал")
        metal = services.create_tag("Металл", material.pk)
        wood = services.create_tag("Дерево", material.pk)
        hatch = self.make(kind=Resource.Kind.ELEMENT, name="Люк")

        self.update(hatch, tag_ids=[metal.pk, wood.pk])

        self.assertEqual(set(hatch.tags.all()), {metal, wood})
        for chosen in ([metal.pk], [wood.pk], [metal.pk, wood.pk]):
            with self.subTest(chosen):
                self.assertEqual([r.pk for r in services.find_resources(tag_ids=chosen)], [hatch.pk])

    def test_element_ignores_tile_fields(self):
        hatch = self.make(kind=Resource.Kind.ELEMENT, name="Люк")
        self.update(
            hatch, technical_group_id=self.standard.pk, collection_ids=[self.crypt.pk], is_template=True
        )
        hatch.refresh_from_db()
        self.assertIsNone(hatch.technical_group)
        self.assertFalse(hatch.is_template)
        self.assertFalse(hatch.collections.exists())

    def test_invalid_input_changes_nothing(self):
        tile = self.make(collection_ids=[self.crypt.pk])
        row, _ = self.snapshot(tile)
        for changes in ({"name": "  "}, {"tag_ids": [999]}, {"collection_ids": ["x"]}, {"technical_group_id": ""}):
            with self.subTest(changes), self.assertRaises(LibraryError):
                self.update(tile, description="Новое", **changes)
        self.assertEqual(self.snapshot(tile)[0], row)
        self.assertEqual(list(tile.collections.all()), [self.crypt])


class ReplaceSTLTests(ResourceCase):
    def replace(self, resource, stl_bytes, **fields):
        defaults = dict(stl_name="new.stl", preview_png=NEW_PNG)
        return services.replace_stl(resource.pk, services.check_stl(stl_bytes), **{**defaults, **fields})

    def test_replacement_keeps_identity_and_refreshes_derived_data(self):
        """Сценарий: заменить файл плитки, входящей в две коллекции."""
        tag = services.create_tag("Камень", services.create_tag_group("Материал").pk)
        tile = self.make(
            name="Кладка", description="Сырой камень", tag_ids=[tag.pk], is_template=True,
            collection_ids=[self.catacombs.pk, self.crypt.pk],
        )
        replacement = problem_stl("open_surface")

        self.replace(tile, replacement)

        fresh = Resource.objects.get(pk=tile.pk)
        self.assertEqual((fresh.name, fresh.description, fresh.is_template), ("Кладка", "Сырой камень", True))
        self.assertEqual(list(fresh.tags.all()), [tag])
        self.assertEqual(set(fresh.collections.all()), {self.catacombs, self.crypt})
        for collection in (self.catacombs, self.crypt):
            found = services.find_resources(collection_ids=[collection.pk]).get()
            self.assertEqual(found.stl_sha256, fresh.stl_sha256)
        with fresh.stl.open("rb") as stored:
            self.assertEqual(stored.read(), replacement)
        with fresh.preview.open("rb") as stored:
            self.assertEqual(stored.read(), NEW_PNG)
        self.assertNotEqual(fresh.stl_sha256, tile.stl_sha256)
        self.assertEqual(fresh.stl_original_name, "new.stl")
        np.testing.assert_allclose((fresh.size_x_mm, fresh.size_y_mm, fresh.size_z_mm), (10, 10, 10), atol=1e-4)
        self.assertEqual([w["code"] for w in fresh.geometry_report["warnings"]], ["open_surface"])
        self.assertEqual(self.stored_files(), sorted([f"{fresh.stl_sha256}.stl", f"{fresh.stl_sha256}.png"]))

    def test_unreadable_and_empty_files_leave_the_resource_untouched(self):
        """Сценарий: заменить STL нечитаемым файлом или файлом без геометрии."""
        tile = self.make()
        before = self.snapshot(tile)
        for data in (b"not an stl", EMPTY_STL):
            with self.subTest(data[:10]), self.assertRaises(LibraryError):
                self.replace(tile, data)
        self.assertEqual(self.snapshot(tile), before)

    def test_missing_preview_or_failed_save_leaves_the_resource_untouched(self):
        tile = self.make()
        before = self.snapshot(tile)

        with self.assertRaises(LibraryError):
            self.replace(tile, box_stl(extents=(20, 20, 5)), preview_png=b"")
        with mock.patch.object(Resource, "save", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                self.replace(tile, box_stl(extents=(20, 20, 5)))

        self.assertEqual(self.snapshot(tile), before)

    def test_replacing_with_the_same_content_keeps_one_pair_of_files(self):
        tile = self.make()
        self.replace(tile, box_stl())
        fresh = Resource.objects.get(pk=tile.pk)
        self.assertEqual(fresh.stl_sha256, tile.stl_sha256)
        self.assertEqual(len(self.stored_files()), 2)
        with fresh.stl.open("rb") as stored:
            self.assertEqual(stored.read(), box_stl())

    def test_twin_resource_keeps_its_own_file(self):
        first = self.make(name="Первая")
        twin = self.make(name="Вторая", allow_duplicate=True)

        self.replace(first, box_stl(extents=(20, 20, 5)))

        twin.refresh_from_db()
        with twin.stl.open("rb") as stored:
            self.assertEqual(stored.read(), box_stl())


class DeleteResourceTests(ResourceCase):
    def test_delete_removes_files_and_links_only_of_this_resource(self):
        """Сценарий: подтвердить удаление ресурса."""
        tag = services.create_tag("Камень", services.create_tag_group("Материал").pk)
        tile = self.make(tag_ids=[tag.pk], collection_ids=[self.catacombs.pk, self.crypt.pk])
        other = self.make(box_stl(extents=(20, 20, 5)), name="Другая", collection_ids=[self.crypt.pk])

        services.delete_resource(tile.pk)

        self.assertEqual(list(Resource.objects.all()), [other])
        self.assertFalse(services.find_resources(collection_ids=[self.catacombs.pk]))
        self.assertEqual(list(self.crypt.tiles.all()), [other])
        self.assertEqual(tag.resources.count(), 0)
        self.assertEqual(self.stored_files(), sorted([f"{other.stl_sha256}.stl", f"{other.stl_sha256}.png"]))

    def test_missing_resource_raises_does_not_exist(self):
        with self.assertRaises(Resource.DoesNotExist):
            services.delete_resource(999)


class ResourcePageTests(ResourceCase):
    def url(self, resource, name="resource_detail"):
        return reverse(f"library:{name}", args=[resource.pk])

    def post_update(self, resource, **changes):
        data = {
            "action": "update",
            "name": resource.name,
            "description": resource.description,
            "technical_group_id": resource.technical_group_id or "",
            "tags": [tag.pk for tag in resource.tags.all()],
            "collections": [collection.pk for collection in resource.collections.all()],
            **changes,
        }
        return self.client.post(self.url(resource), data)

    def test_card_is_a_window_over_the_list_of_its_type(self):
        tile = self.make()
        template = self.make(box_stl(extents=(20, 20, 5)), name="Заготовка", is_template=True)
        card = self.client.get(self.url(tile))
        self.assertContains(card, 'id="resource-dialog"')
        self.assertContains(card, 'id="resource-viewer"')
        self.assertContains(card, f"{self.url(tile, 'resource_model')}?v={tile.stl_sha256[:12]}")
        self.assertContains(card, "resource.js")
        self.assertContains(card, "49,8 × 49,8 × 5 мм")
        self.assertContains(card, "?mode=delete")
        self.assertContains(card, self.url(tile, "resource_download"))
        self.assertContains(card, 'id="resource-close" href="/library/?type=models"')
        self.assertEqual(list(card.context["resources"]), [tile])
        # Окно на странице одно: импорт открывается из списка без карточки.
        self.assertNotContains(card, "import-dialog")
        self.assertNotContains(card, "import.js")
        self.assertContains(self.client.get(self.url(template)), 'href="/library/?type=templates"')

    def test_model_address_returns_stored_bytes_inline(self):
        tile = self.make()
        response = self.client.get(self.url(tile, "resource_model"))
        self.assertEqual(b"".join(response.streaming_content), box_stl())
        self.assertNotIn("attachment", response.get("Content-Disposition", ""))

    def test_edit_form_shows_current_values_and_no_size_inputs(self):
        tag = services.create_tag("Камень", services.create_tag_group("Материал").pk)
        tile = self.make(name="Кладка", tag_ids=[tag.pk], collection_ids=[self.crypt.pk], is_template=True)

        form = self.client.get(self.url(tile))

        self.assertContains(form, 'value="Кладка"')
        self.assertContains(form, f'<option value="{self.standard.pk}" selected>')
        self.assertContains(form, f'name="collections" value="{self.crypt.pk}" checked')
        self.assertNotContains(form, f'name="collections" value="{self.catacombs.pk}" checked')
        self.assertContains(form, f'name="tags" value="{tag.pk}" checked')
        self.assertContains(form, 'name="is_template" value="1" checked')
        self.assertNotContains(form, "size_")

    def test_element_form_has_no_tile_fields(self):
        hatch = self.make(kind=Resource.Kind.ELEMENT, name="Люк")
        form = self.client.get(self.url(hatch))
        self.assertNotContains(form, "technical_group_id")
        self.assertNotContains(form, "is_template")

        self.post_update(hatch, name="Ревизионный люк")
        hatch.refresh_from_db()
        self.assertEqual(hatch.name, "Ревизионный люк")

    def test_update_saves_and_returns_to_the_card(self):
        tile = self.make()
        response = self.post_update(
            tile, name="Кладка", description="Сырой камень", collections=[self.crypt.pk], is_template="1"
        )
        self.assertRedirects(response, self.url(tile))
        card = self.client.get(self.url(tile))
        self.assertContains(card, "Кладка")
        self.assertContains(card, "Сырой камень")
        self.assertContains(card, "Склеп")
        self.assertContains(card, "◇ Шаблон")

    def test_save_on_closing_goes_to_the_list_of_the_saved_type(self):
        tile = self.make()
        self.assertContains(self.client.get(self.url(tile)), 'id="unsaved-dialog"')
        response = self.post_update(tile, name="Кладка", is_template="1", then="close")
        self.assertRedirects(response, reverse("library:catalog") + "?type=templates")
        tile.refresh_from_db()
        self.assertEqual(tile.name, "Кладка")

    def test_blocked_group_change_reopens_the_form_with_reason_and_entered_values(self):
        """Сценарий: сменить группу плитки, пока она входит в коллекцию."""
        tile = self.make(collection_ids=[self.crypt.pk])

        response = self.post_update(
            tile, name="Новое имя", technical_group_id=self.compact.pk, collections=[]
        )

        self.assertContains(response, "нельзя сменить")
        self.assertContains(response, 'value="Новое имя"')
        self.assertContains(response, f'<option value="{self.compact.pk}" selected>')
        tile.refresh_from_db()
        self.assertEqual((tile.name, tile.technical_group), ("Плита", self.standard))
        self.assertEqual(list(tile.collections.all()), [self.crypt])

    def test_delete_asks_first_and_cancel_keeps_the_resource(self):
        """Сценарий: отменить удаление, затем повторить и подтвердить."""
        tile = self.make(collection_ids=[self.catacombs.pk, self.crypt.pk])
        files = self.stored_files()

        confirm = self.client.get(self.url(tile), {"mode": "delete"})
        self.assertContains(confirm, "Удалить «Плита» из библиотеки?")
        self.assertContains(confirm, 'name="action" value="delete"')
        # Отмена — это ссылка на карточку: запроса на удаление нет.
        self.assertContains(self.client.get(self.url(tile)), "Плита")
        self.assertTrue(Resource.objects.filter(pk=tile.pk).exists())
        self.assertEqual(self.stored_files(), files)

        response = self.client.post(self.url(tile), {"action": "delete"})

        self.assertRedirects(response, reverse("library:catalog") + "?type=models")
        self.assertFalse(Resource.objects.exists())
        self.assertEqual(self.stored_files(), [])
        self.assertEqual(self.client.get(self.url(tile)).status_code, 404)
        for collection in (self.catacombs, self.crypt):
            page = self.client.get(reverse("library:catalog"), {"collection": collection.pk})
            self.assertNotContains(page, "Плита")

    def test_unknown_action_and_missing_resource(self):
        tile = self.make()
        self.assertEqual(self.client.post(self.url(tile), {"action": "explode"}).status_code, 400)
        for name in ("resource_detail", "resource_model"):
            self.assertEqual(self.client.get(reverse(f"library:{name}", args=[999])).status_code, 404)


class ReplaceInCardTests(ResourceCase):
    """Файл заменяют в окне карточки: проверка при выборе, замена при сохранении."""

    def files(self, stl_bytes, preview=NEW_PNG, file_name="new.stl"):
        data = {}
        if stl_bytes is not None:
            data["stl"] = SimpleUploadedFile(file_name, stl_bytes)
        if preview:
            data["preview"] = SimpleUploadedFile("preview.png", preview)
        return data

    def check(self, resource, stl_bytes):
        url = reverse("library:resource_replace_check", args=[resource.pk])
        return self.client.post(url, self.files(stl_bytes))

    def save(self, resource, stl_bytes, **extra):
        properties = {
            "action": "update",
            "name": resource.name,
            "description": resource.description,
            "technical_group_id": resource.technical_group_id or "",
            "collections": [collection.pk for collection in resource.collections.all()],
        }
        files = self.files(stl_bytes, **{k: extra.pop(k) for k in ("preview", "file_name") if k in extra})
        url = reverse("library:resource_detail", args=[resource.pk])
        return self.client.post(url, {**properties, **extra, **files})

    def card_html(self, resource):
        """Карточка без токенов CSRF: они свои у каждого ответа."""
        card = self.client.get(reverse("library:resource_detail", args=[resource.pk]))
        return re.sub(r'name="csrfmiddlewaretoken" value="\w+"', "", card.content.decode())

    def test_card_offers_file_choice_instead_of_a_separate_page(self):
        tile = self.make()
        card = self.client.get(reverse("library:resource_detail", args=[tile.pk]))
        self.assertContains(card, 'id="resource-stl"')
        self.assertContains(card, reverse("library:resource_replace_check", args=[tile.pk]))
        self.assertContains(card, "floor.stl")

    def test_check_shows_new_size_and_warnings_without_changing_the_resource(self):
        tile = self.make()
        before = self.snapshot(tile)

        response = self.check(tile, problem_stl("open_surface"))

        self.assertContains(response, "new.stl")
        self.assertContains(response, "10 × 10 × 10 мм")
        self.assertContains(response, "Поверхность не замкнута")
        self.assertContains(response, "data-keep-file")
        self.assertEqual(self.snapshot(tile), before)

    def test_check_tells_about_same_content_and_other_resources(self):
        tile = self.make(name="Первая")
        other = self.make(box_stl(extents=(20, 20, 5)), name="Вторая")

        same = self.check(tile, box_stl())
        self.assertContains(same, "совпадает с текущим")
        self.assertNotContains(same, "у других ресурсов")

        taken = self.check(tile, box_stl(extents=(20, 20, 5)))
        self.assertContains(taken, "у других ресурсов")
        self.assertContains(taken, reverse("library:resource_detail", args=[other.pk]))

    def test_rejected_files_show_reason_and_keep_everything(self):
        """Сценарий: заменить STL нечитаемым файлом или файлом без геометрии."""
        tile = self.make(problem_stl("normals"))
        before = self.snapshot(tile)
        card_before = self.card_html(tile)

        for data, reason in ((b"not an stl", "не удалось прочитать"), (EMPTY_STL, "нет геометрии")):
            with self.subTest(reason=reason):
                checked = self.check(tile, data)
                self.assertContains(checked, reason)
                self.assertContains(checked, "Ресурс не изменён")
                self.assertContains(checked, "floor.stl")
                saved = self.save(tile, data, name="Другое имя")
                self.assertContains(saved, reason)
        self.assertContains(self.check(tile, None), "Выберите файл STL")

        self.assertEqual(self.snapshot(tile), before)
        self.assertEqual(self.card_html(tile), card_before)
        preview = self.client.get(reverse("library:resource_preview", args=[tile.pk]))
        self.assertEqual(b"".join(preview.streaming_content), PNG)

    def test_save_without_preview_is_refused(self):
        tile = self.make()
        before = self.snapshot(tile)
        response = self.save(tile, box_stl(extents=(20, 20, 5)), preview=None, name="Другое имя")
        self.assertContains(response, "Превью не получено")
        self.assertEqual(self.snapshot(tile), before)

    def test_blocked_property_change_keeps_the_old_file(self):
        tile = self.make(collection_ids=[self.crypt.pk])
        before = self.snapshot(tile)
        response = self.save(tile, box_stl(extents=(20, 20, 5)), technical_group_id=self.compact.pk, collections=[])
        self.assertContains(response, "нельзя сменить")
        self.assertEqual(self.snapshot(tile), before)

    def test_save_replaces_the_file_and_properties_together(self):
        tile = self.make(collection_ids=[self.catacombs.pk, self.crypt.pk])
        replacement = problem_stl("open_surface")

        response = self.save(tile, replacement, file_name="Новая плита.stl", name="Новая плита")

        card_url = reverse("library:resource_detail", args=[tile.pk])
        self.assertRedirects(response, card_url)
        card = self.client.get(card_url)
        self.assertContains(card, 'value="Новая плита"')
        self.assertContains(card, "10 × 10 × 10 мм")
        self.assertContains(card, "Поверхность не замкнута")
        self.assertContains(card, "Новая плита.stl")
        self.assertEqual(set(Resource.objects.get(pk=tile.pk).collections.all()), {self.catacombs, self.crypt})
        model = self.client.get(reverse("library:resource_model", args=[tile.pk]))
        self.assertEqual(b"".join(model.streaming_content), replacement)
        preview = self.client.get(reverse("library:resource_preview", args=[tile.pk]))
        self.assertEqual(b"".join(preview.streaming_content), NEW_PNG)
        self.assertEqual(len(self.stored_files()), 2)
