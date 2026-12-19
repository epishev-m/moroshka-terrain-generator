from django.test import TestCase

from library import services
from library.models import Collection, Component, Product, StlModel, Tag, TagGroup, TechnicalGroup
from library.services import LibraryError

from .test_models import make_model, make_component, make_product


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

    def test_delete_is_blocked_by_collection_or_product(self):
        """Сценарий: удалить группу со связанной коллекцией или изделием."""
        collection = services.create_collection("Катакомбы", self.group.pk)
        with self.assertRaises(LibraryError) as blocked:
            services.delete_technical_group(self.group.pk)
        self.assertEqual(blocked.exception.dependencies, ["Коллекция «Катакомбы»"])

        services.delete_collection(collection.pk)
        tile = make_product("Каменная кладка", self.group)
        with self.assertRaises(LibraryError) as blocked:
            services.delete_technical_group(self.group.pk)
        self.assertEqual(blocked.exception.dependencies, ["Изделие «Каменная кладка»"])

        self.assertTrue(TechnicalGroup.objects.filter(pk=self.group.pk).exists())
        tile.refresh_from_db()
        self.assertEqual(tile.technical_group, self.group)

    def test_delete_without_links_keeps_models_and_components(self):
        """Сценарий: удалить группу без связей при наличии моделей и компонентов."""
        component = make_component("Ревизионный люк")
        spare = make_model("Заготовка")
        services.delete_technical_group(self.group.pk)
        self.assertFalse(TechnicalGroup.objects.exists())
        self.assertTrue(Component.objects.filter(pk=component.pk).exists())
        self.assertEqual(set(StlModel.objects.all()), {component.model, spare})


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
        """Сценарий: перенести непустую коллекцию в другую группу."""
        tile = make_product(group=self.standard, collections=[self.collection])

        with self.assertRaises(LibraryError):
            services.update_collection(self.collection.pk, "Новое имя", self.compact.pk)

        self.collection.refresh_from_db()
        self.assertEqual(self.collection.technical_group, self.standard)
        self.assertEqual(self.collection.name, "Катакомбы")
        self.assertEqual(list(self.collection.products.all()), [tile])

    def test_emptied_collection_moves_and_tile_stays(self):
        """Сценарий: исключить последнее изделие и перенести коллекцию."""
        tile = make_product(group=self.standard, collections=[self.collection])
        tile.collections.remove(self.collection)

        services.update_collection(self.collection.pk, "Катакомбы", self.compact.pk)

        self.collection.refresh_from_db()
        tile.refresh_from_db()
        self.assertEqual(self.collection.technical_group, self.compact)
        self.assertEqual(tile.technical_group, self.standard)

    def test_deleting_non_empty_collection_keeps_tiles_and_other_links(self):
        """Сценарий: удалить коллекцию из двух изделий, одно входит ещё в одну."""
        other = services.create_collection("Склеп", self.standard.pk)
        first = make_product("Первая", self.standard, collections=[self.collection, other])
        second = make_product("Вторая", self.standard, collections=[self.collection])

        services.delete_collection(self.collection.pk)

        self.assertEqual(list(first.collections.all()), [other])
        without_collection = services.find_resources("products", without_collection=True)
        self.assertEqual(list(without_collection), [second])
        self.assertEqual(Product.objects.count(), 2)


class TagTests(TestCase):
    def setUp(self):
        self.material = services.create_tag_group("Материал")
        self.condition = services.create_tag_group("Состояние")
        self.metal = services.create_tag("Металл", self.material.pk)
        group = services.create_technical_group("Стандарт")
        self.tile = make_product("Бронеплита", group)
        self.element = make_component("Ревизионный люк")
        self.model = make_model("Заготовка")
        self.resources = (self.tile, self.element, self.model)
        self.other_tag = services.create_tag("Sci-Fi", services.create_tag_group("Сеттинг").pk)
        for resource in self.resources:
            resource.tags.set([self.metal, self.other_tag])

    def tagged(self, tag):
        return {*tag.products.all(), *tag.components.all(), *tag.stl_models.all()}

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
        self.assertEqual(self.tagged(moved), set(self.resources))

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
        self.assertEqual(self.tagged(self.metal), set(self.resources))
        self.assertEqual(self.tagged(twin), {self.element})

        services.update_tag(self.metal.pk, "Металл ржавый", self.condition.pk)
        self.assertEqual(self.condition.tags.count(), 2)

    def test_delete_removes_tag_from_resources_only(self):
        """Сценарий: подтвердить удаление тега, назначенного изделию, компоненту и модели."""
        self.assertEqual(len(services.tag_usage(self.metal.pk)), 3)

        services.delete_tag(self.metal.pk)

        self.assertFalse(Tag.objects.filter(pk=self.metal.pk).exists())
        for resource in self.resources:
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
