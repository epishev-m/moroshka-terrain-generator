from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.test import TestCase

from library.models import Collection, Resource, Tag, TagGroup, TechnicalGroup, normalize_name


def make_resource(**fields):
    """Запись ресурса без файлов: тестам моделей хватает имён в полях."""
    defaults = dict(
        name="Плита",
        stl="stl/test.stl",
        stl_original_name="test.stl",
        stl_sha256="0" * 64,
        size_x_mm=49.8,
        size_y_mm=49.8,
        size_z_mm=5.0,
        preview="previews/test.png",
    )
    defaults.update(fields)
    if defaults.get("kind", Resource.Kind.TILE) == Resource.Kind.TILE:
        defaults.setdefault("kind", Resource.Kind.TILE)
        defaults.setdefault("cell_shape", Resource.CellShape.RECTANGLE)
    return Resource.objects.create(**defaults)


class NormalizedNameTests(TestCase):
    def test_cyrillic_case_and_spaces_are_normalized(self):
        self.assertEqual(normalize_name("  МЕТАЛЛ   ржавый "), "металл ржавый")

    def test_save_keeps_normalized_name_in_sync(self):
        group = TagGroup.objects.create(name="  Материал ")
        self.assertEqual(group.name, "Материал")
        self.assertEqual(group.name_normalized, "материал")

        group.name = "Сеттинг"
        group.save(update_fields=["name"])
        group.refresh_from_db()
        self.assertEqual(group.name_normalized, "сеттинг")


class TagTests(TestCase):
    def setUp(self):
        self.material = TagGroup.objects.create(name="Материал")
        Tag.objects.create(name="Металл", group=self.material)

    def test_duplicate_name_in_group_is_rejected_regardless_of_case(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Tag.objects.create(name="металл", group=self.material)
        with self.assertRaises(ValidationError):
            Tag(name="МЕТАЛЛ", group=self.material, name_normalized="металл").validate_constraints()

    def test_same_name_in_another_group_gets_its_own_id(self):
        other = TagGroup.objects.create(name="Состояние")
        tag = Tag.objects.create(name="Металл", group=other)
        self.assertEqual(Tag.objects.filter(name_normalized="металл").count(), 2)
        self.assertNotEqual(tag.pk, self.material.tags.get().pk)

    def test_group_with_tags_cannot_be_deleted(self):
        with self.assertRaises(ProtectedError):
            self.material.delete()


class ResourceTests(TestCase):
    def setUp(self):
        self.group = TechnicalGroup.objects.create(name="Стандарт")

    def test_tile_requires_technical_group(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            make_resource(kind=Resource.Kind.TILE)

    def test_only_tile_has_group(self):
        for kind in (Resource.Kind.ELEMENT, Resource.Kind.TEMPLATE, Resource.Kind.CUTTER):
            with self.subTest(kind), self.assertRaises(IntegrityError), transaction.atomic():
                make_resource(kind=kind, technical_group=self.group)
        self.assertTrue(make_resource(kind=Resource.Kind.TEMPLATE).is_template)
        element = make_resource(kind=Resource.Kind.ELEMENT)
        self.assertFalse(element.is_tile)

    def test_only_element_links_to_cutter(self):
        cutter = make_resource(kind=Resource.Kind.CUTTER)
        element = make_resource(kind=Resource.Kind.ELEMENT, cutter=cutter)
        with self.assertRaises(IntegrityError), transaction.atomic():
            make_resource(kind=Resource.Kind.CUTTER, cutter=cutter)
        with self.assertRaises(IntegrityError), transaction.atomic():
            make_resource(technical_group=self.group, cutter=cutter)
        with self.assertRaises(IntegrityError), transaction.atomic():
            make_resource(kind=Resource.Kind.CUTTER, technical_group=self.group)

        cutter.delete()

        element.refresh_from_db()
        self.assertIsNone(element.cutter)

    def test_tile_in_two_collections_is_one_record(self):
        tile = make_resource(technical_group=self.group)
        first = Collection.objects.create(name="Катакомбы", technical_group=self.group)
        second = Collection.objects.create(name="Склеп", technical_group=self.group)
        tile.collections.set([first, second])

        tile.collections.remove(first)

        self.assertEqual(Resource.objects.count(), 1)
        self.assertEqual(list(second.tiles.all()), [tile])

    def test_group_with_collection_or_tile_cannot_be_deleted(self):
        collection = Collection.objects.create(name="Катакомбы", technical_group=self.group)
        with self.assertRaises(ProtectedError):
            self.group.delete()
        collection.delete()
        make_resource(technical_group=self.group)
        with self.assertRaises(ProtectedError):
            self.group.delete()

    def test_deleting_collection_keeps_tiles(self):
        collection = Collection.objects.create(name="Катакомбы", technical_group=self.group)
        tile = make_resource(technical_group=self.group)
        tile.collections.add(collection)

        collection.delete()

        self.assertTrue(Resource.objects.filter(pk=tile.pk, collections__isnull=True).exists())
