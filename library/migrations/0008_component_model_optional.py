import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("library", "0007_rename_module_to_component")]

    operations = [
        migrations.AlterField(
            model_name="component",
            name="model",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="part_components",
                to="library.stlmodel",
                verbose_name="модель детали",
            ),
        ),
    ]
