import django.db.models.deletion
from django.db import migrations, models

CUTTER_SUFFIX = " — вырез"


def cutters_to_resources(apps, schema_editor):
    """Вырез из полей модуля становится ресурсом. Файл остаётся на месте, превью у него нет."""
    Resource = apps.get_model("library", "Resource")
    for module in Resource.objects.exclude(cutter_file=""):
        size = module.cutter_report.get("size_mm") or [0, 0, 0]
        name = module.name[: 200 - len(CUTTER_SUFFIX)] + CUTTER_SUFFIX
        module.cutter = Resource.objects.create(
            kind="cutter",
            name=name,
            # У исторической модели нет save() из NamedModel.
            name_normalized=" ".join(name.split()).casefold(),
            stl=module.cutter_file.name,
            stl_original_name=module.cutter_original_name,
            stl_sha256=module.cutter_sha256,
            size_x_mm=size[0],
            size_y_mm=size[1],
            size_z_mm=size[2],
            geometry_report=module.cutter_report,
        )
        module.save(update_fields=["cutter"])


class Migration(migrations.Migration):

    dependencies = [
        ("library", "0003_rename_element_to_module"),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="resource",
            name="resource_tile_fields_match_kind",
        ),
        migrations.RenameField(
            model_name="resource",
            old_name="cutter",
            new_name="cutter_file",
        ),
        migrations.AddField(
            model_name="resource",
            name="cutter",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="modules",
                to="library.resource",
                verbose_name="вырез",
            ),
        ),
        migrations.AlterField(
            model_name="resource",
            name="kind",
            field=models.CharField(
                choices=[("tile", "Модель"), ("element", "Модуль"), ("cutter", "Вырез")],
                max_length=16,
                verbose_name="тип",
            ),
        ),
        migrations.AlterField(
            model_name="resource",
            name="preview",
            field=models.FileField(blank=True, upload_to="previews/", verbose_name="превью"),
        ),
        migrations.RunPython(cutters_to_resources, migrations.RunPython.noop),
        migrations.RemoveField(model_name="resource", name="cutter_file"),
        migrations.RemoveField(model_name="resource", name="cutter_original_name"),
        migrations.RemoveField(model_name="resource", name="cutter_report"),
        migrations.RemoveField(model_name="resource", name="cutter_sha256"),
        migrations.AddConstraint(
            model_name="resource",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("cell_shape", "rectangle"),
                        ("cutter__isnull", True),
                        ("kind", "tile"),
                        ("technical_group__isnull", False),
                    ),
                    models.Q(
                        ("cell_shape", ""),
                        ("is_template", False),
                        ("kind", "element"),
                        ("technical_group__isnull", True),
                    ),
                    models.Q(
                        ("cell_shape", ""),
                        ("cutter__isnull", True),
                        ("is_template", False),
                        ("kind", "cutter"),
                        ("technical_group__isnull", True),
                    ),
                    _connector="OR",
                ),
                name="resource_tile_fields_match_kind",
                violation_error_message=(
                    "Плитке нужны техническая группа и форма клетки. У модуля и выреза нет "
                    "группы, формы клетки и признака шаблона. Вырез привязывают только к модулю."
                ),
            ),
        ),
    ]
