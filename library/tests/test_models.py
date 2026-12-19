from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.test import TestCase

from library.models import Collection, Module, Product, StlModel, Tag, TagGroup, TechnicalGroup, normalize_name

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


def make_product(name="Плита", group=None, model=None, tags=(), collections=()):
    group = group or TechnicalGroup.objects.create(name="Группа")
    product = Product.objects.create(name=name, technical_group=group, model=model or make_model(name))
    product.tags.set(tags)
    product.collections.set(collections)
    return product


def make_module(name="Люк", model=None, cutter=None, tags=()):
    module = Module.objects.create(name=name, model=model or make_model(name), cutter=cutter)
    module.tags.set(tags)
    return module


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


class EntityTests(TestCase):
    def setUp(self):
        self.group = TechnicalGroup.objects.create(name="Стандарт")

    def test_product_requires_model_and_group(self):
        """Сценарий: изделие без модели создать нельзя."""
        with self.assertRaises(IntegrityError), transaction.atomic():
            Product.objects.create(name="Плита", technical_group=self.group)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Product.objects.create(name="Плита", model=make_model())
        product = make_product(group=self.group)
        self.assertEqual(product.cell_shape, Product.CellShape.RECTANGLE)

    def test_module_requires_part_model_and_may_have_no_cutter(self):
        """Сценарии: модуль без модели создать нельзя, деталь нельзя отвязать."""
        with self.assertRaises(IntegrityError), transaction.atomic():
            Module.objects.create(name="Люк")
        module = make_module()
        self.assertIsNone(module.cutter)
        module.model = None
        with self.assertRaises(IntegrityError), transaction.atomic():
            module.save()

    def test_database_rejects_cutter_equal_to_part(self):
        """Сценарий: назначить вырезом модуля его же модель детали."""
        model = make_model()
        with self.assertRaises(IntegrityError), transaction.atomic():
            Module.objects.create(name="Люк", model=model, cutter=model)

    def test_referenced_model_is_protected(self):
        part, cutter, floor = make_model("Деталь"), make_model("Вырез"), make_model("Пол")
        make_module(model=part, cutter=cutter)
        make_product(group=self.group, model=floor)
        for model in (part, cutter, floor):
            with self.subTest(model.name), self.assertRaises(ProtectedError):
                model.delete()

    def test_model_has_no_group_collections_or_kind(self):
        fields = {field.name for field in StlModel._meta.get_fields()}
        self.assertFalse(fields & {"kind", "technical_group", "collections", "cell_shape", "cutter"})

    def test_product_in_two_collections_is_one_record(self):
        first = Collection.objects.create(name="Катакомбы", technical_group=self.group)
        second = Collection.objects.create(name="Склеп", technical_group=self.group)
        product = make_product(group=self.group, collections=[first, second])

        product.collections.remove(first)

        self.assertEqual(Product.objects.count(), 1)
        self.assertEqual(list(second.products.all()), [product])

    def test_group_with_collection_or_product_cannot_be_deleted(self):
        collection = Collection.objects.create(name="Катакомбы", technical_group=self.group)
        with self.assertRaises(ProtectedError):
            self.group.delete()
        collection.delete()
        make_product(group=self.group)
        with self.assertRaises(ProtectedError):
            self.group.delete()

    def test_deleting_collection_keeps_products(self):
        collection = Collection.objects.create(name="Катакомбы", technical_group=self.group)
        product = make_product(group=self.group, collections=[collection])

        collection.delete()

        self.assertTrue(Product.objects.filter(pk=product.pk, collections__isnull=True).exists())
