"""Сохранение результата флоу в каталог по правилам импорта библиотеки."""

from dataclasses import dataclass

from library.models import Product, StlModel
from library.services import (
    DuplicateSTL,
    LibraryError,
    ModelSource,
    check_stl,
    clean_name,
    create_product,
    import_model,
    saving_files,
)

from . import calculation
from .models import Flow
from .services import RESULT


class DuplicateResult(LibraryError):
    def __init__(self, duplicates):
        super().__init__(
            "Такой STL уже есть в каталоге. Откройте существующую модель или создайте отдельную."
        )
        self.duplicates = duplicates


@dataclass
class Saved:
    model: StlModel
    product: Product = None


def _existing(check, model_id):
    model = next((model for model in check.duplicates if model.pk == model_id), None)
    if model is None:
        raise LibraryError("Выбранная модель не совпадает с результатом. Повторите сохранение.")
    return ModelSource(model_id=model.pk)


def _product_name(params):
    try:
        return clean_name(params.get("product_name"))
    except LibraryError as error:
        raise LibraryError(error.message.replace("азвание", "азвание изделия", 1)) from None


@saving_files()
def save_result(flow_id, node_id, *, preview_png, allow_duplicate=False, existing_model=None):
    """Создать модель каталога из актуального результата ноды «Результат».

    Название и описание берутся из сохранённого графа. Модель не ссылается на флоу:
    идентификатор последней сохранённой модели записывается в параметры ноды.
    С флажком «Создать изделие» изделие создаётся вместе с моделью.
    existing_model — исход «только изделие»: ссылка на найденный дубликат вместо новой модели.
    """
    flow = Flow.objects.select_for_update().get(pk=flow_id)
    node = next((n for n in flow.graph["nodes"] if n["id"] == node_id and n["type"] == RESULT), None)
    if node is None:
        raise LibraryError("Нода «Результат» не найдена. Обновите страницу.")
    params = node["params"]
    with_product = params.get("product", False)
    if existing_model is not None and not with_product:
        raise LibraryError("Чтобы сослаться на существующую модель, включите «Создать изделие».")
    name = clean_name(params.get("model_name")) if existing_model is None else ""
    product_name = _product_name(params) if with_product else ""
    state = calculation.node_states(flow)[node_id]
    if state["state"] != calculation.ACTUAL:
        raise LibraryError("Сохранить можно только актуальный результат. Запустите расчёт.")
    if state["empty"]:
        raise LibraryError("В результате нет геометрии. Сохранять нечего.")
    check = check_stl(calculation.result_bytes(flow_id, node_id))
    description = params.get("model_description", "")
    product = None
    try:
        if with_product:
            source = (
                _existing(check, existing_model)
                if existing_model is not None
                else ModelSource(
                    check=check,
                    stl_name=f"{name}.stl",
                    preview_png=preview_png,
                    allow_duplicate=allow_duplicate,
                    name=name,
                    description=description,
                )
            )
            product = create_product(
                name=product_name,
                source=source,
                description=params.get("product_description", ""),
                collection_ids=params.get("product_collections", ()),
            )
            model = product.model
        else:
            model = import_model(
                check,
                stl_name=f"{name}.stl",
                preview_png=preview_png,
                name=name,
                description=description,
                allow_duplicate=allow_duplicate,
            )
    except DuplicateSTL:
        raise DuplicateResult(check.duplicates) from None
    params["saved_model"] = model.pk
    flow.save(update_fields=["graph", "updated_at"])
    return Saved(model, product)
