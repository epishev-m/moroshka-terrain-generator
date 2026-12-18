from unittest import mock

import numpy as np
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from library import services
from library.models import Resource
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
        found = services.find_resources(without_collection=True, templates_only=True)
        self.assertEqual([r.pk for r in found], [tile.pk])
        self.assertEqual(self.stored_files(), files)
        self.assertEqual(Resource.objects.get(pk=tile.pk).stl_sha256, row["stl_sha256"])

        self.update(tile, is_template=False)
        self.assertFalse(services.find_resources(templates_only=True))

    def test_element_gets_several_tags_of_one_group(self):
        """Сценарий: назначить «Металл» и «Дерево» одному элементу."""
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
