"""Сохранение результата флоу в каталог по правилам импорта библиотеки."""

from hashlib import sha256

from library.models import Product, StlModel
from library.services import (
    ModelSource,
    create_product,
    set_product_model,
    update_product,
    replace_stl,
    update_model,
    LibraryError,
    check_stl,
    clean_name,
    import_model,
    saving_files,
)

from . import calculation
from .models import Flow
from .services import MODEL, PRODUCT_RESULT, RESULT, resolve_links


@saving_files()
def save_result(flow_id, node_id, *, preview_png, expected_url=None):
    flow = Flow.objects.select_for_update().get(pk=flow_id)
    node = next((n for n in flow.graph["nodes"] if n["id"] == node_id and n["type"] in (RESULT, PRODUCT_RESULT)), None)
    if node is None:
        raise LibraryError("Нода результата не найдена. Обновите страницу.")
    params = node["params"]
    name = clean_name(params.get("model_name"))
    state = calculation.node_states(flow)[node_id]
    if state["state"] != calculation.ACTUAL:
        raise LibraryError("Сохранить можно только актуальный результат. Запустите расчёт.")
    if state["empty"]:
        raise LibraryError("В результате нет геометрии. Сохранять нечего.")
    if expected_url and state["url"] != expected_url:
        raise LibraryError("Результат изменился. Дождитесь актуального превью.")
    properties = {"name": name, "description": params.get("model_description", "").strip()}
    if node["type"] == RESULT:
        content = calculation.result_bytes(flow_id, node_id)
        resource = _save_model(params, properties, content, preview_png)
        bindings = {"saved_model": resource.pk}
    else:
        model_id = _catalog_input(flow, node)
        if model_id is None:
            raise LibraryError("Сохраните модель для изделия.")
        source = ModelSource(model_id=model_id)
        product = Product.objects.filter(pk=params.get("saved_product")).first()
        if product is None:
            product = create_product(source=source, **properties)
        else:
            if product.model_id != model_id:
                product = set_product_model(product.pk, source)
            if (product.name, product.description) != (name, properties["description"]):
                product = update_product(product.pk, collection_ids=product.collections.values_list("pk", flat=True), **properties)
        resource = product
        bindings = {"saved_product": product.pk}
    legacy_model = node["type"] == PRODUCT_RESULT and params.pop("saved_model", None)
    if legacy_model or any(params.get(key) != value for key, value in bindings.items()):
        params.update(bindings)
        flow.save(update_fields=["graph", "updated_at"])
    return resource


def _catalog_input(flow, node):
    nodes = {item["id"]: item for item in resolve_links(flow.graph)["nodes"]}
    incoming = nodes[node["input"]]
    params = incoming["params"]
    if incoming["type"] == MODEL and not any((*params["position"], *params["rotation"])):
        base_id = incoming["input"]
        if (base_id is None or calculation.result_bytes(flow.pk, base_id) is None) and not incoming.get("links"):
            return params["model_id"]

    content = calculation.result_bytes(flow.pk, node["id"])
    matches = StlModel.objects.filter(stl_sha256=sha256(content).hexdigest()).order_by("pk")
    preferred_id = params.get("saved_model") if incoming["type"] == RESULT else None
    if preferred_id and matches.filter(pk=preferred_id).exists():
        return preferred_id
    return matches.values_list("pk", flat=True).first()


def _save_model(params, properties, content, preview_png):
    name = properties["name"]
    model = StlModel.objects.filter(pk=params.get("saved_model")).first()
    if model and model.stl_sha256 == sha256(content).hexdigest():
        if (model.name, model.description) != (name, properties["description"]):
            model = update_model(model.pk, **properties)
        return model
    check = check_stl(content)
    files = {"stl_name": f"{name}.stl", "preview_png": preview_png}
    if model:
        return replace_stl(model.pk, check, **files, properties=properties)
    return import_model(check, **files, **properties, allow_duplicate=True)
