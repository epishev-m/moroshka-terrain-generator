import django.db.models.deletion
from django.db import migrations, models


def split_resources(apps, schema_editor):
    """Плитка и модуль отдают свойства изделию и модулю, файл остаётся у модели.

    Идентификаторы моделей прежние, поэтому адреса файлов и ссылка на вырез не меняются.
    Шаблоны и вырезы остаются моделями как есть.
    """
    StlModel = apps.get_model("library", "StlModel")
    Product = apps.get_model("library", "Product")
    Module = apps.get_model("library", "Module")

    def strip(model):
        model.tags.clear()
        model.description = ""
        # update_fields не даёт auto_now сдвинуть дату изменения модели.
        model.save(update_fields=["description"])

    def keep_dates(entity, source):
        type(entity).objects.filter(pk=entity.pk).update(
            created_at=source.created_at, updated_at=source.updated_at
        )

    for tile in StlModel.objects.filter(kind="tile").order_by("id"):
        product = Product.objects.create(
            name=tile.name,
            name_normalized=tile.name_normalized,
            description=tile.description,
            technical_group_id=tile.technical_group_id,
            cell_shape=tile.cell_shape or "rectangle",
            model=tile,
        )
        product.tags.set(tile.tags.all())
        product.collections.set(tile.collections.all())
        keep_dates(product, tile)
        strip(tile)

    for element in StlModel.objects.filter(kind="element").order_by("id"):
        module = Module.objects.create(
            name=element.name,
            name_normalized=element.name_normalized,
            description=element.description,
            model=element,
            cutter_id=element.cutter_id,
        )
        module.tags.set(element.tags.all())
        keep_dates(module, element)
        strip(element)


def refuse_filled_library(apps, schema_editor):
    """Обратно данные не переносятся: откатить можно только пустую библиотеку."""
    for name in ("Product", "Module", "StlModel"):
        if apps.get_model("library", name).objects.exists():
            raise RuntimeError(
                "Миграцию 0006 нельзя откатить в библиотеке с ресурсами: "
                "изделия и модули не превращаются обратно в плитки и модули с файлом."
            )


class Migration(migrations.Migration):

    dependencies = [
        ("library", "0005_template_kind"),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="resource",
            name="resource_tile_fields_match_kind",
        ),
        migrations.RenameModel(old_name="Resource", new_name="StlModel"),
        migrations.AlterModelOptions(
            name="stlmodel",
            options={
                "ordering": ["name_normalized", "id"],
                "verbose_name": "модель",
                "verbose_name_plural": "модели",
            },
        ),
        migrations.AlterField(
            model_name="stlmodel",
            name="tags",
            field=models.ManyToManyField(
                blank=True, related_name="stl_models", to="library.tag", verbose_name="теги"
            ),
        ),
        migrations.CreateModel(
            name="Product",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=200, verbose_name="название")),
                ("name_normalized", models.CharField(db_index=True, editable=False, max_length=200)),
                ("description", models.TextField(blank=True, verbose_name="описание")),
                (
                    "cell_shape",
                    models.CharField(
                        choices=[("rectangle", "Прямоугольник")],
                        default="rectangle",
                        max_length=16,
                        verbose_name="форма клетки",
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "collections",
                    models.ManyToManyField(
                        blank=True, related_name="products", to="library.collection", verbose_name="коллекции"
                    ),
                ),
                (
                    "model",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="products",
                        to="library.stlmodel",
                        verbose_name="модель",
                    ),
                ),
                (
                    "tags",
                    models.ManyToManyField(
                        blank=True, related_name="products", to="library.tag", verbose_name="теги"
                    ),
                ),
                (
                    "technical_group",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="products",
                        to="library.technicalgroup",
                        verbose_name="техническая группа",
                    ),
                ),
            ],
            options={
                "verbose_name": "изделие",
                "verbose_name_plural": "изделия",
                "ordering": ["name_normalized", "id"],
            },
        ),
        migrations.CreateModel(
            name="Module",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=200, verbose_name="название")),
                ("name_normalized", models.CharField(db_index=True, editable=False, max_length=200)),
                ("description", models.TextField(blank=True, verbose_name="описание")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "cutter",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="cutter_modules",
                        to="library.stlmodel",
                        verbose_name="модель выреза",
                    ),
                ),
                (
                    "model",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="part_modules",
                        to="library.stlmodel",
                        verbose_name="модель детали",
                    ),
                ),
                (
                    "tags",
                    models.ManyToManyField(
                        blank=True, related_name="modules", to="library.tag", verbose_name="теги"
                    ),
                ),
            ],
            options={
                "verbose_name": "модуль",
                "verbose_name_plural": "модули",
                "ordering": ["name_normalized", "id"],
            },
        ),
        migrations.RunPython(split_resources, migrations.RunPython.noop),
        migrations.RemoveField(model_name="stlmodel", name="kind"),
        migrations.RemoveField(model_name="stlmodel", name="technical_group"),
        migrations.RemoveField(model_name="stlmodel", name="collections"),
        migrations.RemoveField(model_name="stlmodel", name="cell_shape"),
        migrations.RemoveField(model_name="stlmodel", name="cutter"),
        migrations.AddConstraint(
            model_name="module",
            constraint=models.CheckConstraint(
                condition=models.Q(("cutter__isnull", True), models.Q(("cutter", models.F("model")), _negated=True), _connector="OR"),
                name="module_cutter_differs_from_model",
                violation_error_message="Модель детали и модель выреза должны быть разными.",
            ),
        ),
        # При откате выполняется первой: отказ звучит раньше, чем схема начнёт меняться.
        migrations.RunPython(migrations.RunPython.noop, refuse_filled_library),
    ]
