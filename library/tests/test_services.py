from django.test import TestCase

from library import services
from library.models import Collection, Component, Product, StlModel, TechnicalGroup
from library.services import LibraryError

from .test_models import make_model, make_component, make_product


class NameTests(TestCase):
    def test_name_is_required_and_trimmed(self):
        with self.assertRaises(LibraryError):
            services.create_technical_group("   ")
        with self.assertRaises(LibraryError):
            services.create_technical_group("я" * 201)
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

    def test_delete_is_blocked_by_collection(self):
        """Сценарий: удалить группу со связанной коллекцией."""
        collection = services.create_collection("Катакомбы", self.group.pk)
        with self.assertRaises(LibraryError) as blocked:
            services.delete_technical_group(self.group.pk)
        self.assertEqual(blocked.exception.dependencies, ["Коллекция «Катакомбы»"])

        services.delete_collection(collection.pk)
        tile = make_product("Каменная кладка")
        services.delete_technical_group(self.group.pk)
        tile.refresh_from_db()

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

    def test_non_empty_collection_can_change_group(self):
        """Сценарий: перенести непустую коллекцию в другую группу."""
        tile = make_product(collections=[self.collection])

        services.update_collection(self.collection.pk, "Новое имя", self.compact.pk)
        self.collection.refresh_from_db()
        self.assertEqual(self.collection.technical_group, self.compact)
        self.assertEqual(self.collection.name, "Новое имя")
        self.assertEqual(list(self.collection.products.all()), [tile])

    def test_emptied_collection_moves_and_tile_stays(self):
        """Сценарий: исключить последнее изделие и перенести коллекцию."""
        tile = make_product(collections=[self.collection])
        tile.collections.remove(self.collection)

        services.update_collection(self.collection.pk, "Катакомбы", self.compact.pk)

        self.collection.refresh_from_db()
        tile.refresh_from_db()
        self.assertEqual(self.collection.technical_group, self.compact)
        self.assertFalse(tile.collections.exists())

    def test_deleting_non_empty_collection_keeps_tiles_and_other_links(self):
        """Сценарий: удалить коллекцию из двух изделий, одно входит ещё в одну."""
        other = services.create_collection("Склеп", self.standard.pk)
        first = make_product("Первая", collections=[self.collection, other])
        second = make_product("Вторая", collections=[self.collection])

        services.delete_collection(self.collection.pk)

        self.assertEqual(list(first.collections.all()), [other])
        without_collection = services.find_resources("products", without_collection=True)
        self.assertEqual(list(without_collection), [second])
        self.assertEqual(Product.objects.count(), 2)
