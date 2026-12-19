"""Правила из docs/library.md, «Правила библиотеки».

При нарушении правила функция бросает LibraryError и ничего не меняет.
Если записи с переданным идентификатором нет, наружу уходит DoesNotExist модели.
"""

import hashlib
import os
from contextlib import contextmanager
from dataclasses import dataclass

from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Q

import geometry

from .models import (
    CatalogType,
    Collection,
    Component,
    NamedModel,
    Product,
    StlModel,
    TechnicalGroup,
    normalize_name,
)

NAME_MAX_LENGTH = NamedModel._meta.get_field("name").max_length


class LibraryError(Exception):
    """Текст сообщения показываем пользователю как есть."""

    def __init__(self, message, dependencies=()):
        super().__init__(message)
        self.message = message
        self.dependencies = list(dependencies)


def _clean_name(name):
    name = " ".join((name or "").split())
    if not name:
        raise LibraryError("Укажите название.")
    if len(name) > NAME_MAX_LENGTH:
        raise LibraryError(f"Название длиннее {NAME_MAX_LENGTH} символов.")
    return name


def _locked(model, pk):
    return model.objects.select_for_update().get(pk=pk)


def _chosen(model, pk, message):
    """Запись, выбранная в форме. Пустой или устаревший выбор — ошибка пользователя."""
    try:
        return _locked(model, pk)
    except (model.DoesNotExist, ValueError, TypeError):
        raise LibraryError(message) from None


@transaction.atomic
def create_technical_group(name, description=""):
    return TechnicalGroup.objects.create(name=_clean_name(name), description=description.strip())


@transaction.atomic
def update_technical_group(group_id, name, description=""):
    group = _locked(TechnicalGroup, group_id)
    group.name = _clean_name(name)
    group.description = description.strip()
    group.save()
    return group


def technical_group_dependencies(group_id):
    collections = Collection.objects.filter(technical_group_id=group_id)
    return [f"Коллекция «{c.name}»" for c in collections]


@transaction.atomic
def delete_technical_group(group_id):
    group = _locked(TechnicalGroup, group_id)
    dependencies = technical_group_dependencies(group.pk)
    if dependencies:
        raise LibraryError(
            f"Группу «{group.name}» нельзя удалить, пока с ней связаны коллекции.",
            dependencies,
        )
    group.delete()


@transaction.atomic
def create_collection(name, technical_group_id, description=""):
    group = _chosen(TechnicalGroup, technical_group_id, "Выберите группу.")
    return Collection.objects.create(
        name=_clean_name(name), technical_group=group, description=description.strip()
    )


@transaction.atomic
def unlink_collection(group_id, collection_id):
    collection = _chosen(Collection, collection_id, "Коллекция не найдена.")
    if not group_id or collection.technical_group_id != group_id:
        raise LibraryError("Коллекция больше не привязана к этой группе.")
    collection.technical_group = None
    collection.save(update_fields=["technical_group"])


@transaction.atomic
def update_collection(collection_id, name, technical_group_id, description=""):
    collection = _locked(Collection, collection_id)
    if collection.technical_group_id is not None or technical_group_id:
        group = _chosen(TechnicalGroup, technical_group_id, "Выберите группу.")
    else:
        group = None
    collection.technical_group = group
    collection.name = _clean_name(name)
    collection.description = description.strip()
    collection.save()
    return collection


@transaction.atomic
def delete_collection(collection_id):
    _locked(Collection, collection_id).delete()


CUTTER_SUFFIX = " — вырез"
CUTTER_LABEL = "Вырез: "
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
PREVIEW_MAX_BYTES = 5 * 1024 * 1024


class DuplicateSTL(LibraryError):
    def __init__(self, label=""):
        super().__init__(
            f"{label}Такой STL уже есть в библиотеке. Используйте существующую модель "
            "или подтвердите импорт отдельной модели."
        )


@dataclass
class STLCheck:
    """Проверенный файл, который ещё не сохранён."""

    stl_bytes: bytes
    sha256: str
    report: geometry.Report
    duplicates: list


@dataclass
class ModelSource:
    """Откуда изделие или компонент берёт модель: из каталога или из проверенного файла.

    Заполнено одно из двух: model_id или check с именем файла и превью.
    name и description задают новой модели свои название и описание. Без name модель называется по ресурсу.
    label подставляется перед текстом отказа, чтобы было видно, о каком файле речь.
    """

    model_id: object = None
    check: STLCheck = None
    stl_name: str = ""
    preview_png: bytes = b""
    allow_duplicate: bool = False
    label: str = ""
    name: str = ""
    description: str = ""


def _find_duplicates(sha256):
    return list(StlModel.objects.filter(stl_sha256=sha256).order_by("id"))


def check_stl(stl_bytes, label=""):
    """Правило одно для любого загружаемого файла: модели, детали и выреза."""
    try:
        report = geometry.analyze(stl_bytes)
    except geometry.GeometryError as error:
        raise LibraryError(f"{label}{error.message}") from None
    sha256 = hashlib.sha256(stl_bytes).hexdigest()
    return STLCheck(stl_bytes, sha256, report, _find_duplicates(sha256))


def _chosen_many(model, pks, message):
    try:
        pks = {int(pk) for pk in pks}
    except (TypeError, ValueError):
        raise LibraryError(message) from None
    found = list(model.objects.filter(pk__in=pks))
    if len(found) != len(pks):
        raise LibraryError(message)
    return found


def _require_preview(preview_png, label=""):
    if not preview_png.startswith(PNG_SIGNATURE) or len(preview_png) > PREVIEW_MAX_BYTES:
        raise LibraryError(
            f"{label}Превью не получено. Дождитесь появления модели в окне просмотра "
            "и повторите сохранение."
        )


def _attach_stl(model, check, stl_name, preview_png, saved_files):
    """Записать файлы и производные данные в поля модели, не сохраняя запись.

    Имена записанных файлов попадают в saved_files сразу, чтобы вызывающий
    код мог удалить их при откате.
    """
    for field, extension, content in (
        (model.stl, "stl", check.stl_bytes),
        (model.preview, "png", preview_png),
    ):
        # Хранилище добавляет суффикс, если имя занято, поэтому у дубликата свой файл.
        field.save(f"{check.sha256}.{extension}", ContentFile(content), save=False)
        saved_files.append((field.storage, field.name))
    model.stl_original_name = _file_name(stl_name, "model.stl")
    model.stl_sha256 = check.sha256
    model.size_x_mm, model.size_y_mm, model.size_z_mm = check.report.size_mm
    model.geometry_report = check.report.to_dict()


def _file_name(uploaded_name, default):
    return os.path.basename(uploaded_name.replace("\\", "/"))[:255] or default


def _delete_files(files):
    for storage, name in files:
        storage.delete(name)


@contextmanager
def _saving_files():
    """Транзакция, при откате которой удаляются и уже записанные файлы."""
    saved_files = []
    try:
        with transaction.atomic():
            yield saved_files
    except BaseException:
        _delete_files(saved_files)
        raise


def _cutter_title(component_name):
    return component_name[: NAME_MAX_LENGTH - len(CUTTER_SUFFIX)] + CUTTER_SUFFIX


def _new_model(check, *, name, stl_name, preview_png, allow_duplicate, saved_files, label=""):
    _require_preview(preview_png, label)
    check.duplicates = _find_duplicates(check.sha256)
    if check.duplicates and not allow_duplicate:
        raise DuplicateSTL(label)
    model = StlModel(name=name)
    _attach_stl(model, check, stl_name, preview_png, saved_files)
    model.save()
    return model


def _model_from(source, name, saved_files):
    """Модель для ссылки: выбранная из каталога или новая из файла, названная name."""
    if source is None or (source.model_id in (None, "") and source.check is None):
        raise LibraryError("Укажите модель: загрузите файл STL или выберите модель из каталога.")
    if source.model_id not in (None, ""):
        return _chosen(StlModel, source.model_id, f"{source.label}Выбранная модель не найдена.")
    model = _new_model(
        source.check,
        name=_clean_name(source.name) if source.name.strip() else name,
        stl_name=source.stl_name,
        preview_png=source.preview_png,
        allow_duplicate=source.allow_duplicate,
        saved_files=saved_files,
        label=source.label,
    )
    if source.description.strip():
        model.description = source.description.strip()
        model.save()
    return model


def _require_distinct(model, cutter):
    if model is not None and cutter is not None and cutter.pk == model.pk:
        raise LibraryError("Модель детали и модель выреза должны быть разными.")


STALE_COLLECTION = "Выбранная коллекция не найдена. Откройте окно заново."


def import_model(check, *, stl_name, preview_png, name, description="", allow_duplicate=False):
    """Создать модель из проверенного STL. Превью рисует браузер, без него модель не сохраняем."""
    name = _clean_name(name)
    with _saving_files() as saved_files:
        model = _new_model(
            check,
            name=name,
            stl_name=stl_name,
            preview_png=preview_png,
            allow_duplicate=allow_duplicate,
            saved_files=saved_files,
        )
        model.description = description.strip()
        model.save()
    return model


def create_product(*, name, source=None, description="", collection_ids=()):
    """Создать изделие с необязательной ссылкой на модель.

    Новая модель получает название изделия, описания у неё нет.
    При любом отказе не создаётся ничего.
    """
    name = _clean_name(name)
    with _saving_files() as saved_files:
        collections = _chosen_many(Collection, collection_ids, STALE_COLLECTION)
        product = Product.objects.create(
            name=name,
            description=description.strip(),
            model=_model_from(source, name, saved_files) if source is not None else None,
        )
        product.collections.set(collections)
    return product


def create_component(*, source, cutter_source=None, name, description=""):
    """Создать компонент. Модель детали и модель выреза необязательны: без source и cutter_source ссылок нет.

    Отказ по любому из файлов не оставляет ни компонента, ни моделей, ни файлов.
    """
    name = _clean_name(name)
    with _saving_files() as saved_files:
        model = _model_from(source, name, saved_files) if source is not None else None
        cutter = None
        if cutter_source is not None:
            cutter = _model_from(cutter_source, _cutter_title(name), saved_files)
            _require_distinct(model, cutter)
        component = Component.objects.create(
            name=name, description=description.strip(), model=model, cutter=cutter
        )
    return component


def _update_common(resource, name, description):
    resource.name = _clean_name(name)
    resource.description = description.strip()
    resource.save()
    return resource


@transaction.atomic
def update_model(model_id, *, name, description=""):
    return _update_common(_locked(StlModel, model_id), name, description)


@transaction.atomic
def update_component(component_id, *, name, description=""):
    return _update_common(_locked(Component, component_id), name, description)


@transaction.atomic
def update_product(
    product_id, *, name, description="", collection_ids=()
):
    """Изменить свойства изделия и его коллекции."""
    product = _locked(Product, product_id)
    collections = _chosen_many(Collection, collection_ids, STALE_COLLECTION)
    _update_common(product, name, description)
    product.collections.set(collections)
    return product


def replace_stl(model_id, check, *, stl_name, preview_png, properties=None):
    """Заменить STL модели проверенным файлом.

    Идентификатор, свойства и все ссылки на модель сохраняются, производные данные
    и превью обновляются. Прежние файлы удаляются только после успешной записи в базу.
    properties — правка свойств тем же сохранением карточки, аргументы
    update_model: принимается либо всё, либо ничего.
    """
    _require_preview(preview_png)
    with _saving_files() as saved_files:
        if properties is None:
            model = _locked(StlModel, model_id)
        else:
            model = update_model(model_id, **properties)
        old_files = _own_files(model)
        _attach_stl(model, check, stl_name, preview_png, saved_files)
        model.save()
    _delete_files(old_files)
    return model


def set_product_model(product_id, source):
    """Сменить модель изделия. Прежняя модель остаётся в каталоге."""
    with _saving_files() as saved_files:
        product = _locked(Product, product_id)
        product.model = _model_from(source, product.name, saved_files)
        product.save()
    return product


@transaction.atomic
def unlink_model_from_product(model_id, product_id):
    """Снять связь, только если изделие всё ещё использует эту модель."""
    try:
        product = _locked(Product, product_id)
    except (Product.DoesNotExist, ValueError, TypeError):
        return
    if product.model_id == model_id:
        product.model = None
        product.save()


def set_component_model(component_id, source):
    """Сменить модель детали. Прежняя модель остаётся в каталоге."""
    with _saving_files() as saved_files:
        component = _locked(Component, component_id)
        model = _model_from(source, component.name, saved_files)
        _require_distinct(model, component.cutter)
        component.model = model
        component.save()
    return component


def set_component_cutter(component_id, source):
    """Назначить компоненту вырез. Прежний вырез остаётся в каталоге."""
    with _saving_files() as saved_files:
        component = _locked(Component, component_id)
        cutter = _model_from(source, _cutter_title(component.name), saved_files)
        _require_distinct(component.model, cutter)
        component.cutter = cutter
        component.save()
    return component


@transaction.atomic
def remove_component_model(component_id):
    """Снять ссылку компонента на модель детали. Сама модель остаётся в каталоге."""
    component = _locked(Component, component_id)
    component.model = None
    component.save()
    return component


@transaction.atomic
def unlink_model_from_component(model_id, component_id, *, cutter=False):
    """Отвязать основу или вырез из карточки модели.

    Карточка могла устареть: если компонента нет или выбранная ссылка изменилась, ничего не меняется.
    """
    try:
        component = _locked(Component, component_id)
    except (Component.DoesNotExist, ValueError, TypeError):
        return
    if cutter and component.cutter_id == model_id:
        component.cutter = None
    elif not cutter and component.model_id == model_id:
        component.model = None
    else:
        return
    component.save()


@transaction.atomic
def remove_component_cutter(component_id):
    """Снять ссылку компонента на вырез. Сама модель остаётся в каталоге."""
    component = _locked(Component, component_id)
    component.cutter = None
    component.save()
    return component


def add_missing_preview(model_id, preview_png):
    """Сохранить превью модели, у которой его нет. Имеющееся превью не меняется."""
    _require_preview(preview_png)
    with _saving_files() as saved_files:
        model = _locked(StlModel, model_id)
        if not model.preview:
            model.preview.save(f"{model.stl_sha256}.png", ContentFile(preview_png), save=False)
            saved_files.append((model.preview.storage, model.preview.name))
            model.save()
    return model


def _own_files(model):
    files = [(model.stl.storage, model.stl.name)]
    if model.preview:
        files.append((model.preview.storage, model.preview.name))
    return files


@dataclass
class ModelUsage:
    products: list
    part_components: list
    cutter_components: list

    @property
    def components(self):
        return self.part_components + self.cutter_components

    def __bool__(self):
        return bool(self.products or self.part_components or self.cutter_components)

    @property
    def dependencies(self):
        return (
            [f"Изделие «{product.name}»" for product in self.products]
            + [f"Компонент «{component.name}»" for component in self.part_components]
            + [f"Компонент «{component.name}», вырез" for component in self.cutter_components]
        )


def model_usage(model_id):
    """Где используется модель: изделия, компоненты с ней как деталью и как вырезом."""
    return ModelUsage(
        list(Product.objects.filter(model_id=model_id)),
        list(Component.objects.filter(model_id=model_id)),
        list(Component.objects.filter(cutter_id=model_id)),
    )


def delete_model(model_id):
    """Удалить модель и её файлы. Модель со ссылками удалить нельзя."""
    with transaction.atomic():
        model = _locked(StlModel, model_id)
        usage = model_usage(model.pk)
        if usage:
            raise LibraryError(
                f"Модель «{model.name}» нельзя удалить, пока на неё ссылаются изделия или компоненты.",
                usage.dependencies,
            )
        files = _own_files(model)
        model.delete()
    _delete_files(files)


@transaction.atomic
def delete_product(product_id):
    """Удалить изделие и его связи. Модель остаётся в каталоге."""
    _locked(Product, product_id).delete()


@transaction.atomic
def delete_component(component_id):
    """Удалить компонент. Модели детали и выреза остаются в каталоге."""
    _locked(Component, component_id).delete()


CATALOG_MODEL = {
    CatalogType.PRODUCTS: Product,
    CatalogType.MODELS: StlModel,
    CatalogType.COMPONENTS: Component,
}


def library_summary():
    """Числа для плиток разделов на главной странице и в администрировании."""
    return {
        "products": Product.objects.count(),
        "models": StlModel.objects.count(),
        "components": Component.objects.count(),
        "groups": TechnicalGroup.objects.count(),
        "collections": Collection.objects.count(),
    }


def find_resources(
    catalog_type,
    *,
    query="",
    technical_group_ids=(),
    collection_ids=(),
    without_collection=False,
):
    """Выдача одного типа каталога по правилам из docs/library.md, «Навигация».

    Поиск учитывает название самого ресурса.
    Группы и коллекции есть только у изделий, для моделей и компонентов они не учитываются.
    """
    resources = CATALOG_MODEL[CatalogType(catalog_type)].objects.all()
    needle = normalize_name(query or "")
    if needle:
        resources = resources.filter(name_normalized__contains=needle)
    if catalog_type == CatalogType.PRODUCTS:
        if technical_group_ids:
            resources = resources.filter(collections__technical_group_id__in=technical_group_ids)
        if collection_ids or without_collection:
            in_collections = Q(collections__in=collection_ids)
            if without_collection:
                in_collections |= Q(collections__isnull=True)
            resources = resources.filter(in_collections)
    return resources.distinct()
