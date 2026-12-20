import shutil
import tempfile
from pathlib import Path

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase, override_settings

from .test_import import box_stl

BEFORE = [("library", "0005_template_kind")]
AFTER = [("library", "0006_models_modules_products")]


class SplitResourcesMigrationTests(TransactionTestCase):
    """Сценарий: перенести библиотеку с плиткой в двух коллекциях, шаблоном, модулем с вырезом и вырезом без модулей."""

    def setUp(self):
        self.media = tempfile.mkdtemp()
        self.enterContext(override_settings(MEDIA_ROOT=self.media))
        self.addCleanup(shutil.rmtree, self.media, ignore_errors=True)
        # Остальным тестам нужна текущая схема, что бы ни случилось в этом.
        self.addCleanup(lambda: self.migrate(MigrationExecutor(connection).loader.graph.leaf_nodes()))

    def migrate(self, target):
        executor = MigrationExecutor(connection)
        executor.migrate(target)
        return MigrationExecutor(connection).loader.project_state(target).apps

    def write(self, name, content):
        path = Path(self.media, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return name

    def test_resources_become_models_products_and_modules(self):
        old = self.migrate(BEFORE)
        Resource = old.get_model("library", "Resource")
        group = old.get_model("library", "TechnicalGroup").objects.create(name="Стандарт", name_normalized="стандарт")
        Collection = old.get_model("library", "Collection")
        collections = [
            Collection.objects.create(name=name, name_normalized=name.casefold(), technical_group=group)
            for name in ("Катакомбы", "Склеп")
        ]
        tag_group = old.get_model("library", "TagGroup").objects.create(name="Материал", name_normalized="материал")
        Tag = old.get_model("library", "Tag")
        stone = Tag.objects.create(name="Камень", name_normalized="камень", group=tag_group)
        metal = Tag.objects.create(name="Металл", name_normalized="металл", group=tag_group)

        files = {}

        def resource(kind, name, size, description="", preview=True, **fields):
            content = box_stl(extents=(size, size, 5))
            # Прежние вырезы лежат в data/cutters/ и не имеют превью.
            folder = "stl" if preview else "cutters"
            created = Resource.objects.create(
                kind=kind,
                name=name,
                name_normalized=name.casefold(),
                description=description,
                stl=self.write(f"{folder}/{name}.stl", content),
                stl_original_name=f"{name}.stl",
                stl_sha256=f"{size:064d}",
                size_x_mm=size,
                size_y_mm=size,
                size_z_mm=5,
                geometry_report={"triangle_count": 12, "warnings": []},
                preview=self.write(f"previews/{name}.png", b"png " + name.encode()) if preview else "",
                **fields,
            )
            files[created.pk] = (created.stl.name, content, created.preview.name)
            return created

        template = resource("template", "Основа", 50, "Заготовка пола")
        template.tags.set([stone])
        lone_cutter = resource("cutter", "Вырез без модулей", 12, "Запасной", preview=False)
        lone_cutter.tags.set([metal])
        used_cutter = resource("cutter", "Люк — вырез", 22, preview=False)
        tile = resource(
            "tile", "Каменная кладка", 49, "Сырой камень", technical_group=group, cell_shape="rectangle"
        )
        tile.tags.set([stone, metal])
        tile.collections.set(collections)
        module = resource("element", "Ревизионный люк", 20, "Люк с крышкой", cutter=used_cutter)
        module.tags.set([metal])
        ids = {
            name: item.pk
            for name, item in dict(
                template=template, lone=lone_cutter, used=used_cutter, tile=tile, module=module
            ).items()
        }
        dates = {pk: created for pk, created in Resource.objects.values_list("pk", "created_at")}
        on_disk = {p: p.read_bytes() for p in Path(self.media).rglob("*") if p.is_file()}

        new = self.migrate(AFTER)
        StlModel = new.get_model("library", "StlModel")
        Product = new.get_model("library", "Product")
        Module = new.get_model("library", "Module")

        def tags(entity):
            return sorted(tag.name for tag in entity.tags.all())

        # Плитка, шаблон, модуль и оба выреза стали моделями с прежними идентификаторами и файлами.
        self.assertEqual(sorted(StlModel.objects.values_list("pk", flat=True)), sorted(ids.values()))
        for pk, (stl_name, content, preview_name) in files.items():
            model = StlModel.objects.get(pk=pk)
            self.assertEqual((model.stl.name, model.preview.name), (stl_name, preview_name))
            self.assertEqual(Path(self.media, model.stl.name).read_bytes(), content)
            self.assertEqual(model.geometry_report, {"triangle_count": 12, "warnings": []})
            self.assertEqual(model.created_at, dates[pk])
        self.assertEqual({p: p.read_bytes() for p in Path(self.media).rglob("*") if p.is_file()}, on_disk)
        self.assertFalse(hasattr(StlModel, "kind"))

        # Шаблон и вырезы остались моделями как есть.
        kept = StlModel.objects.get(pk=ids["template"])
        self.assertEqual((kept.name, kept.description, tags(kept)), ("Основа", "Заготовка пола", ["Камень"]))
        spare = StlModel.objects.get(pk=ids["lone"])
        self.assertEqual((spare.name, spare.description, tags(spare)), ("Вырез без модулей", "Запасной", ["Металл"]))
        self.assertEqual(spare.preview.name, "")
        self.assertEqual(spare.size_x_mm, 12)

        # Плитка: модель без описания и тегов и изделие со всеми свойствами.
        product = Product.objects.get()
        self.assertEqual(product.model_id, ids["tile"])
        self.assertEqual((product.name, product.name_normalized), ("Каменная кладка", "каменная кладка"))
        self.assertEqual((product.description, product.cell_shape), ("Сырой камень", "rectangle"))
        self.assertEqual(product.technical_group_id, group.pk)
        self.assertEqual(sorted(c.name for c in product.collections.all()), ["Катакомбы", "Склеп"])
        self.assertEqual(tags(product), ["Камень", "Металл"])
        self.assertEqual(product.created_at, dates[ids["tile"]])
        tile_model = product.model
        self.assertEqual((tile_model.name, tile_model.description, tags(tile_model)), ("Каменная кладка", "", []))

        # Модуль: ссылка на свою модель и на модель, в которую превратился вырез.
        moved = Module.objects.get()
        self.assertEqual((moved.model_id, moved.cutter_id), (ids["module"], ids["used"]))
        self.assertEqual((moved.name, moved.description, tags(moved)), ("Ревизионный люк", "Люк с крышкой", ["Металл"]))
        part = moved.model
        self.assertEqual((part.name, part.description, tags(part)), ("Ревизионный люк", "", []))
        self.assertEqual(moved.cutter.name, "Люк — вырез")

        current = self.migrate([("library", "0013_remove_technical_group")])
        migrated = current.get_model("library", "Product").objects.get(pk=product.pk)
        self.assertCountEqual(migrated.collections.values_list("pk", flat=True), [c.pk for c in collections])
        with self.assertRaises(LookupError):
            current.get_model("library", "TechnicalGroup")

    def test_filled_library_cannot_be_rolled_back(self):
        from .test_models import make_model

        make_model()
        with self.assertRaises(RuntimeError):
            self.migrate(BEFORE)
