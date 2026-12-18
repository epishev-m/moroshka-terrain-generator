"""Правила справочников. Сценарии приёмки — docs/library.md."""

from django.test import TestCase

from library import services
from library.models import Collection, Resource, Tag, TagGroup, TechnicalGroup
from library.services import LibraryError

from .test_models import make_resource


class NameTests(TestCase):
    def test_name_is_required_and_trimmed(self):
        with self.assertRaises(LibraryError):
            services.create_technical_group("   ")
        with self.assertRaises(LibraryError):
            services.create_tag_group("я" * 201)
        group = services.create_technical_group("  Стандарт  ", "  описание ")
        self.assertEqual((group.name, group.description), ("Стандарт", "описание"))


class TechnicalGroupTests(TestCase):
    def setUp(self):
        self.group = services.create_technical_group("Стандарт")

    def test_name_and_description_are_editable(self):
        services.update_technical_group(self.group.pk, "Компакт", "Малые плитки")
        self.group.refresh_from_db()
        self.assertEqual((self.group.name, self.group.description), ("Компакт", "Малые плитки"))
        self.assertEqual(self.group.name_normalized, "компакт")

    def test_delete_is_blocked_by_collection_or_tile(self):
        """Сценарий: удалить группу со связанной коллекцией или ресурсом."""
        collection = services.create_collection("Катакомбы", self.group.pk)
        with self.assertRaises(LibraryError) as blocked:
            services.delete_technical_group(self.group.pk)
        self.assertEqual(blocked.exception.dependencies, ["Коллекция «Катакомбы»"])

        services.delete_collection(collection.pk)
        tile = make_resource(name="Каменная кладка", technical_group=self.group)
        with self.assertRaises(LibraryError) as blocked:
            services.delete_technical_group(self.group.pk)
        self.assertEqual(blocked.exception.dependencies, ["Плитка «Каменная кладка»"])

        self.assertTrue(TechnicalGroup.objects.filter(pk=self.group.pk).exists())
        tile.refresh_from_db()
        self.assertEqual(tile.technical_group, self.group)

    def test_delete_without_links_keeps_common_resources(self):
        """Сценарий: удалить группу без связей при наличии общих ресурсов."""
        element = make_resource(name="Ревизионный люк", kind=Resource.Kind.ELEMENT)
        services.delete_technical_group(self.group.pk)
        self.assertFalse(TechnicalGroup.objects.exists())
        self.assertTrue(Resource.objects.filter(pk=element.pk).exists())


class CollectionTests(TestCase):
    def setUp(self):
        self.standard = services.create_technical_group("Стандарт")
        self.compact = services.create_technical_group("Компакт")
        self.collection = services.create_collection("Катакомбы", self.standard.pk, "Сырой камень")

    def test_technical_group_is_required(self):
        for missing in ("", None, "abc", 9999):
            with self.subTest(missing), self.assertRaises(LibraryError):
                services.create_collection("Склеп", missing)
        self.assertEqual(Collection.objects.count(), 1)

    def test_name_and_description_are_editable(self):
        services.update_collection(self.collection.pk, "Склеп", self.standard.pk, "")
        self.collection.refresh_from_db()
        self.assertEqual((self.collection.name, self.collection.description), ("Склеп", ""))

    def test_non_empty_collection_cannot_change_group(self):
        """Сценарий: перенести непустую коллекцию в другую техническую группу."""
        tile = make_resource(technical_group=self.standard)
        tile.collections.add(self.collection)

        with self.assertRaises(LibraryError):
            services.update_collection(self.collection.pk, "Новое имя", self.compact.pk)

        self.collection.refresh_from_db()
        self.assertEqual(self.collection.technical_group, self.standard)
        self.assertEqual(self.collection.name, "Катакомбы")
        self.assertEqual(list(self.collection.tiles.all()), [tile])

    def test_emptied_collection_moves_and_tile_stays(self):
        """Сценарий: исключить последнюю плитку и перенести коллекцию."""
        tile = make_resource(technical_group=self.standard)
        tile.collections.add(self.collection)
        tile.collections.remove(self.collection)

        services.update_collection(self.collection.pk, "Катакомбы", self.compact.pk)

        self.collection.refresh_from_db()
        tile.refresh_from_db()
        self.assertEqual(self.collection.technical_group, self.compact)
        self.assertEqual(tile.technical_group, self.standard)

    def test_deleting_non_empty_collection_keeps_tiles_and_other_links(self):
        """Сценарий: удалить коллекцию из двух плиток, одна входит ещё в одну."""
        other = services.create_collection("Склеп", self.standard.pk)
        first = make_resource(name="Первая", technical_group=self.standard)
        second = make_resource(name="Вторая", technical_group=self.standard)
        first.collections.set([self.collection, other])
        second.collections.set([self.collection])

        services.delete_collection(self.collection.pk)

        self.assertEqual(list(first.collections.all()), [other])
        without_collection = Resource.objects.filter(collections__isnull=True)
        self.assertEqual(list(without_collection), [second])


class TagTests(TestCase):
    def setUp(self):
        self.material = services.create_tag_group("Материал")
        self.condition = services.create_tag_group("Состояние")
        self.metal = services.create_tag("Металл", self.material.pk)
        group = services.create_technical_group("Стандарт")
        self.tile = make_resource(name="Бронеплита", technical_group=group)
        self.element = make_resource(name="Ревизионный люк", kind=Resource.Kind.ELEMENT)
        self.other_tag = services.create_tag("Sci-Fi", services.create_tag_group("Сеттинг").pk)
        for resource in (self.tile, self.element):
            resource.tags.set([self.metal, self.other_tag])

    def test_duplicate_in_group_is_rejected(self):
        """Сценарий: повторно создать тег «Металл» в группе «Материал»."""
        for name in ("Металл", " металл ", "МЕТАЛЛ"):
            with self.subTest(name), self.assertRaises(LibraryError):
                services.create_tag(name, self.material.pk)
        self.assertEqual(self.material.tags.count(), 1)

    def test_same_name_in_another_group_is_a_separate_tag(self):
        """Сценарий: создать тег «Металл» в другой группе."""
        twin = services.create_tag("Металл", self.condition.pk)
        self.assertNotEqual(twin.pk, self.metal.pk)
        self.assertEqual(twin.group, self.condition)

    def test_group_is_required(self):
        with self.assertRaises(LibraryError):
            services.create_tag("Дерево", "")

    def test_rename_within_group(self):
        services.create_tag("Дерево", self.material.pk)
        with self.assertRaises(LibraryError):
            services.update_tag(self.metal.pk, "дерево", self.material.pk)
        services.update_tag(self.metal.pk, "металл", self.material.pk)
        self.metal.refresh_from_db()
        self.assertEqual(self.metal.name, "металл")

    def test_move_to_group_where_name_is_free(self):
        """Сценарий: у тега меняется только группа."""
        services.update_tag(self.metal.pk, "Металл", self.condition.pk)

        moved = Tag.objects.get(name="Металл")
        self.assertEqual(moved.pk, self.metal.pk)
        self.assertEqual(moved.group, self.condition)
        self.assertEqual(set(moved.resources.all()), {self.tile, self.element})

    def test_move_to_group_with_same_name_is_blocked(self):
        """Сценарий: оба тега остаются в своих группах и сохраняют связи."""
        twin = services.create_tag("металл", self.condition.pk)
        self.element.tags.add(twin)

        with self.assertRaises(LibraryError) as blocked:
            services.update_tag(self.metal.pk, "Металл", self.condition.pk)
        self.assertIn("Переименуйте", blocked.exception.message)

        self.metal.refresh_from_db()
        twin.refresh_from_db()
        self.assertEqual(self.metal.group, self.material)
        self.assertEqual(twin.group, self.condition)
        self.assertEqual(set(self.metal.resources.all()), {self.tile, self.element})
        self.assertEqual(list(twin.resources.all()), [self.element])

        services.update_tag(self.metal.pk, "Металл ржавый", self.condition.pk)
        self.assertEqual(self.condition.tags.count(), 2)

    def test_delete_removes_tag_from_resources_only(self):
        """Сценарий: подтвердить удаление тега, назначенного плитке и элементу."""
        services.delete_tag(self.metal.pk)

        self.assertFalse(Tag.objects.filter(pk=self.metal.pk).exists())
        for resource in (self.tile, self.element):
            self.assertEqual(list(resource.tags.all()), [self.other_tag])

    def test_group_is_deleted_only_when_empty(self):
        """Сценарий: удалить группу с тегом, перенести тег, повторить удаление."""
        with self.assertRaises(LibraryError):
            services.delete_tag_group(self.material.pk)
        self.assertTrue(TagGroup.objects.filter(pk=self.material.pk).exists())

        services.update_tag(self.metal.pk, "Металл", self.condition.pk)
        services.delete_tag_group(self.material.pk)

        self.assertFalse(TagGroup.objects.filter(pk=self.material.pk).exists())
        self.metal.refresh_from_db()
        self.assertEqual(self.metal.group, self.condition)

    def test_tag_group_can_be_renamed(self):
        services.rename_tag_group(self.material.pk, "Материалы")
        self.material.refresh_from_db()
        self.assertEqual(self.material.name, "Материалы")
