"""Сохранение результата флоу в каталог по правилам импорта библиотеки."""

from django.db import transaction

from library.services import DuplicateSTL, LibraryError, check_stl, clean_name, import_model

from . import calculation
from .models import Flow
from .services import RESULT


class DuplicateResult(LibraryError):
    def __init__(self, duplicates):
        super().__init__(
            "Такой STL уже есть в каталоге. Откройте существующую модель или создайте отдельную."
        )
        self.duplicates = duplicates


@transaction.atomic
def save_result(flow_id, node_id, *, preview_png, allow_duplicate=False):
    """Создать модель каталога из актуального результата ноды «Результат».

    Название и описание берутся из сохранённого графа. Модель не ссылается на флоу:
    идентификатор последней сохранённой модели записывается в параметры ноды.
    """
    flow = Flow.objects.select_for_update().get(pk=flow_id)
    node = next((n for n in flow.graph["nodes"] if n["id"] == node_id and n["type"] == RESULT), None)
    if node is None:
        raise LibraryError("Нода «Результат» не найдена. Обновите страницу.")
    params = node["params"]
    name = clean_name(params.get("model_name"))
    state = calculation.node_states(flow)[node_id]
    if state["state"] != calculation.ACTUAL:
        raise LibraryError("Сохранить можно только актуальный результат. Запустите расчёт.")
    if state["empty"]:
        raise LibraryError("В результате нет геометрии. Сохранять нечего.")
    check = check_stl(calculation.result_bytes(flow_id, node_id))
    try:
        model = import_model(
            check,
            stl_name=f"{name}.stl",
            preview_png=preview_png,
            name=name,
            description=params.get("model_description", ""),
            allow_duplicate=allow_duplicate,
        )
    except DuplicateSTL:
        raise DuplicateResult(check.duplicates) from None
    params["saved_model"] = model.pk
    flow.save(update_fields=["graph", "updated_at"])
    return model
