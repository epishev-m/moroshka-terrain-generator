from django.test import TestCase

from library import services
from library.models import Product
from library.services import LibraryError

from .test_models import make_product


class NameTests(TestCase):
    def test_name_is_required_and_trimmed(self):
        with self.assertRaises(LibraryError):
            services.create_collection("   ")
        with self.assertRaises(LibraryError):
            services.create_collection("я" * 201)
        collection = services.create_collection("  Стандарт  ", "  описание ")
        self.assertEqual((collection.name, collection.description), ("Стандарт", "описание"))


class CollectionTests(TestCase):
    def setUp(self):
        self.collection = services.create_collection("Катакомбы", "Сырой камень")

    def test_name_and_description_are_editable(self):
        services.update_collection(self.collection.pk, "Склеп", "")
        self.collection.refresh_from_db()
        self.assertEqual((self.collection.name, self.collection.description), ("Склеп", ""))

    def test_non_empty_collection_can_change_collection(self):
        tile = make_product(collections=[self.collection])

        services.update_collection(self.collection.pk, "Новое имя")
        self.collection.refresh_from_db()
        self.assertEqual(self.collection.name, "Новое имя")
        self.assertEqual(list(self.collection.products.all()), [tile])

    def test_deleting_non_empty_collection_keeps_tiles_and_other_links(self):
        """Сценарий: удалить коллекцию из двух изделий, одно входит ещё в одну."""
        other = services.create_collection("Склеп")
        first = make_product("Первая", collections=[self.collection, other])
        second = make_product("Вторая", collections=[self.collection])

        services.delete_collection(self.collection.pk)

        self.assertEqual(list(first.collections.all()), [other])
        without_collection = services.find_resources("products", without_collection=True)
        self.assertEqual(list(without_collection), [second])
        self.assertEqual(Product.objects.count(), 2)
