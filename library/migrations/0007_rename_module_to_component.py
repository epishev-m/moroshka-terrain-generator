import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("library", "0006_models_modules_products")]

    operations = [
        migrations.RenameModel(old_name="Module", new_name="Component"),
        migrations.AlterModelOptions(
            name="component",
            options={
                "ordering": ["name_normalized", "id"],
                "verbose_name": "компонент",
                "verbose_name_plural": "компоненты",
            },
        ),
        migrations.RemoveConstraint(model_name="component", name="module_cutter_differs_from_model"),
        migrations.AlterField(
            model_name="component",
            name="cutter",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="cutter_components",
                to="library.stlmodel",
                verbose_name="модель выреза",
            ),
        ),
        migrations.AlterField(
            model_name="component",
            name="model",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="part_components",
                to="library.stlmodel",
                verbose_name="модель детали",
            ),
        ),
        migrations.AlterField(
            model_name="component",
            name="tags",
            field=models.ManyToManyField(
                blank=True, related_name="components", to="library.tag", verbose_name="теги"
            ),
        ),
        migrations.AddConstraint(
            model_name="component",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("cutter__isnull", True),
                    models.Q(("cutter", models.F("model")), _negated=True),
                    _connector="OR",
                ),
                name="component_cutter_differs_from_model",
                violation_error_message="Модель детали и модель выреза должны быть разными.",
            ),
        ),
    ]
