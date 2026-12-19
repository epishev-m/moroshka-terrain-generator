from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("library", "0010_product_model_optional")]

    operations = [
        migrations.RemoveField(model_name="product", name="technical_group"),
    ]
