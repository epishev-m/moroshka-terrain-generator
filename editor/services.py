"""Правила редактора.

При нарушении правила функция бросает LibraryError и ничего не меняет.
Если флоу с переданным идентификатором нет, наружу уходит Flow.DoesNotExist.
"""

from django.db import transaction

from library.services import clean_name

from .models import Flow


@transaction.atomic
def create_flow(name):
    return Flow.objects.create(name=clean_name(name))


@transaction.atomic
def rename_flow(flow_id, name):
    flow = Flow.objects.select_for_update().get(pk=flow_id)
    flow.name = clean_name(name)
    flow.save(update_fields=["name", "updated_at"])
    return flow


@transaction.atomic
def delete_flow(flow_id):
    Flow.objects.select_for_update().get(pk=flow_id).delete()
