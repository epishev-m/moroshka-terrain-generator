from django.db import migrations, models


def templates_to_kind(apps, schema_editor):
    """Плитка с признаком шаблона становится шаблоном: без группы, коллекций и формы клетки."""
    Resource = apps.get_model("library", "Resource")
    for template in Resource.objects.filter(kind="tile", is_template=True):
        template.collections.clear()
        template.kind = "template"
        template.technical_group = None
        template.cell_shape = ""
        template.save(update_fields=["kind", "technical_group", "cell_shape"])


class Migration(migrations.Migration):

    dependencies = [
        ("library", "0004_cutter_resource"),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="resource",
            name="resource_tile_fields_match_kind",
        ),
        migrations.AlterField(
            model_name="resource",
            name="kind",
            field=models.CharField(
                choices=[
                    ("tile", "Модель"),
                    ("template", "Шаблон"),
                    ("element", "Модуль"),
                    ("cutter", "Вырез"),
                ],
                max_length=16,
                verbose_name="тип",
            ),
        ),
        # Обратного пути нет: группы и коллекции шаблонов не сохраняются.
        migrations.RunPython(templates_to_kind),
        migrations.RemoveField(model_name="resource", name="is_template"),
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
                        ("kind", "element"),
                        ("technical_group__isnull", True),
                    ),
                    models.Q(
                        ("cell_shape", ""),
                        ("cutter__isnull", True),
                        ("kind__in", ["template", "cutter"]),
                        ("technical_group__isnull", True),
                    ),
                    _connector="OR",
                ),
                name="resource_tile_fields_match_kind",
                violation_error_message=(
                    "Плитке нужны техническая группа и форма клетки. У шаблона, модуля и выреза "
                    "нет группы и формы клетки. Вырез привязывают только к модулю."
                ),
            ),
        ),
    ]
