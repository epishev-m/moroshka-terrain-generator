from django.db import migrations


# Схемы с нодой сделаны на плитках 2″, где число гнёзд на 2 дюйма равно числу гнёзд на стороне.
def per_side(apps, schema_editor):
    Flow = apps.get_model("editor", "Flow")
    for flow in Flow.objects.all():
        nodes = [node for node in flow.graph.get("nodes", []) if "per_two_inches" in node.get("params", {})]
        for node in nodes:
            node["params"]["per_side"] = node["params"].pop("per_two_inches")
        if nodes:
            flow.save(update_fields=["graph"])


class Migration(migrations.Migration):
    dependencies = [("editor", "0002_nodestate")]

    operations = [migrations.RunPython(per_side, migrations.RunPython.noop)]
