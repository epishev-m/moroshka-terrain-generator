from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.test import TestCase

from library.models import Collection, Component, Product, StlModel, TechnicalGroup, normalize_name

_hashes = iter(range(1, 10**6))


def make_model(name="Модель", **fields):
    """Запись модели без файлов: тестам правил хватает имён в полях."""
    defaults = dict(
        name=name,
        stl="stl/test.stl",
        stl_original_name="test.stl",
        stl_sha256=f"{next(_hashes):064x}",
        size_x_mm=49.8,
        size_y_mm=49.8,
        size_z_mm=5.0,
        preview="previews/test.png",
    )
    return StlModel.objects.create(**{**defaults, **fields})


def make_product(name="Плита", model=None, collections=()):
    product = Product.objects.create(name=name, model=model or make_model(name))
    product.collections.set(collections)
    return product


def make_component(name="Люк", model=None, cutter=None):
    component = Component.objects.create(name=name, model=model or make_model(name), cutter=cutter)
    return component


class NormalizedNameTests(TestCase):
    def test_cyrillic_case_and_spaces_are_normalized(self):
        self.assertEqual(normalize_name("  МЕТАЛЛ   ржавый "), "металл ржавый")

    def test_save_keeps_normalized_name_in_sync(self):
        group = TechnicalGroup.objects.create(name="  Материал ")
        self.assertEqual(group.name, "Материал")
        self.assertEqual(group.name_normalized, "материал")

        group.name = "Сеттинг"
        group.save(update_fields=["name"])
        group.refresh_from_db()
        self.assertEqual(group.name_normalized, "сеттинг")


class EntityTests(TestCase):
    def setUp(self):
        self.group = TechnicalGroup.objects.create(name="Стандарт")

    def test_product_without_group_can_lose_its_model(self):
        product = make_product()
        product.model = None
        product.save()
        product.refresh_from_db()
        self.assertIsNone(product.preview_model)
        self.assertEqual(product.cell_shape, Product.CellShape.RECTANGLE)

    def test_component_may_have_no_cutter_and_lose_its_part_model(self):
        """Сценарий: отвязать модель детали."""
        component = make_component()
        self.assertIsNone(component.cutter)
        component.model = None
        component.save()
        self.assertIsNone(Component.objects.get().model)

    def test_database_rejects_cutter_equal_to_part(self):
        """Сценарий: назначить вырезом компонента его же модель детали."""
        model = make_model()
        with self.assertRaises(IntegrityError), transaction.atomic():
            Component.objects.create(name="Люк", model=model, cutter=model)

    def test_referenced_model_is_protected(self):
        part, cutter, floor = make_model("Деталь"), make_model("Вырез"), make_model("Пол")
        make_component(model=part, cutter=cutter)
        make_product(model=floor)
        for model in (part, cutter, floor):
            with self.subTest(model.name), self.assertRaises(ProtectedError):
                model.delete()

    def test_model_has_no_group_collections_or_kind(self):
        fields = {field.name for field in StlModel._meta.get_fields()}
        self.assertFalse(fields & {"kind", "technical_group", "collections", "cell_shape", "cutter"})

    def test_product_in_two_collections_is_one_record(self):
        first = Collection.objects.create(name="Катакомбы", technical_group=self.group)
        second = Collection.objects.create(name="Склеп", technical_group=self.group)
        product = make_product(collections=[first, second])

        product.collections.remove(first)

        self.assertEqual(Product.objects.count(), 1)
        self.assertEqual(list(second.products.all()), [product])

    def test_group_with_collection_cannot_be_deleted(self):
        collection = Collection.objects.create(name="Катакомбы", technical_group=self.group)
        with self.assertRaises(ProtectedError):
            self.group.delete()
        collection.delete()
        product = make_product()
        self.group.delete()
        product.refresh_from_db()

    def test_deleting_collection_keeps_products(self):
        collection = Collection.objects.create(name="Катакомбы", technical_group=self.group)
        product = make_product(collections=[collection])

        collection.delete()

        self.assertTrue(Product.objects.filter(pk=product.pk, collections__isnull=True).exists())
