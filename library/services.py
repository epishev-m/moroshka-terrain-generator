"""Правила из docs/library.md, «Правила библиотеки».

При нарушении правила функция бросает LibraryError и ничего не меняет.
Если записи с переданным идентификатором нет, наружу уходит DoesNotExist модели.
"""

import hashlib
import os
from dataclasses import dataclass

from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Q

import geometry

from .models import CatalogType, Collection, NamedModel, Resource, Tag, TagGroup, TechnicalGroup, normalize_name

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
    tiles = Resource.objects.filter(technical_group_id=group_id)
    return [f"Коллекция «{c.name}»" for c in collections] + [f"Плитка «{t.name}»" for t in tiles]


@transaction.atomic
def delete_technical_group(group_id):
    group = _locked(TechnicalGroup, group_id)
    dependencies = technical_group_dependencies(group.pk)
    if dependencies:
        raise LibraryError(
            f"Группу «{group.name}» нельзя удалить, пока с ней связаны коллекции или плитки.",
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
def update_collection(collection_id, name, technical_group_id, description=""):
    collection = _locked(Collection, collection_id)
    group = _chosen(TechnicalGroup, technical_group_id, "Выберите группу.")
    if group.pk != collection.technical_group_id:
        tile_count = collection.tiles.count()
        if tile_count:
            raise LibraryError(
                f"Коллекцию «{collection.name}» нельзя перенести в другую группу, "
                f"пока в ней есть плитки. Сначала исключите их из коллекции. Плиток: {tile_count}."
            )
        collection.technical_group = group
    collection.name = _clean_name(name)
    collection.description = description.strip()
    collection.save()
    return collection


@transaction.atomic
def delete_collection(collection_id):
    _locked(Collection, collection_id).delete()


@transaction.atomic
def create_tag_group(name):
    return TagGroup.objects.create(name=_clean_name(name))


@transaction.atomic
def rename_tag_group(group_id, name):
    group = _locked(TagGroup, group_id)
    group.name = _clean_name(name)
    group.save()
    return group


@transaction.atomic
def delete_tag_group(group_id):
    group = _locked(TagGroup, group_id)
    tag_count = group.tags.count()
    if tag_count:
        raise LibraryError(
            f"Группу «{group.name}» нельзя удалить, пока в ней есть теги. "
            f"Удалите их или перенесите в другие группы. Тегов: {tag_count}."
        )
    group.delete()


def _name_taken(group, name, except_tag_id=None):
    same = Tag.objects.filter(group=group, name_normalized=normalize_name(name))
    return same.exclude(pk=except_tag_id).exists()


@transaction.atomic
def create_tag(name, group_id):
    group = _chosen(TagGroup, group_id, "Выберите группу тегов.")
    name = _clean_name(name)
    if _name_taken(group, name):
        raise LibraryError(f"В группе «{group.name}» уже есть тег «{name}».")
    return Tag.objects.create(name=name, group=group)


@transaction.atomic
def update_tag(tag_id, name, group_id):
    tag = _locked(Tag, tag_id)
    group = _chosen(TagGroup, group_id, "Выберите группу тегов.")
    name = _clean_name(name)
    if _name_taken(group, name, except_tag_id=tag.pk):
        if group.pk != tag.group_id:
            raise LibraryError(
                f"В группе «{group.name}» уже есть тег «{name}». "
                "Переименуйте переносимый тег и повторите перенос."
            )
        raise LibraryError(f"В группе «{group.name}» уже есть тег «{name}».")
    tag.name = name
    tag.group = group
    tag.save()
    return tag


@transaction.atomic
def delete_tag(tag_id):
    _locked(Tag, tag_id).delete()


CUTTER_SUFFIX = " — вырез"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
PREVIEW_MAX_BYTES = 5 * 1024 * 1024


class DuplicateSTL(LibraryError):
    def __init__(self):
        super().__init__(
            "Такой STL уже есть в библиотеке. Откройте существующий ресурс "
            "или подтвердите импорт отдельного ресурса."
        )


@dataclass
class STLCheck:
    """Проверенный файл, который ещё не сохранён. Его принимает import_resource."""

    stl_bytes: bytes
    sha256: str
    report: geometry.Report
    duplicates: list


def _find_duplicates(sha256):
    return list(Resource.objects.filter(stl_sha256=sha256).order_by("id"))


def check_stl(stl_bytes):
    try:
        report = geometry.analyze(stl_bytes)
    except geometry.GeometryError as error:
        raise LibraryError(error.message) from None
    sha256 = hashlib.sha256(stl_bytes).hexdigest()
    return STLCheck(stl_bytes, sha256, report, _find_duplicates(sha256))


def check_cutter(stl_bytes):
    """Проверить файл выреза, выбранный вместе с модулем. Дубликат импорту выреза не мешает."""
    try:
        return check_stl(stl_bytes)
    except LibraryError as error:
        raise LibraryError(f"Вырез: {error.message}") from None


def _chosen_many(model, pks, message):
    try:
        pks = {int(pk) for pk in pks}
    except (TypeError, ValueError):
        raise LibraryError(message) from None
    found = list(model.objects.filter(pk__in=pks))
    if len(found) != len(pks):
        raise LibraryError(message)
    return found


def _require_preview(preview_png):
    if not preview_png.startswith(PNG_SIGNATURE) or len(preview_png) > PREVIEW_MAX_BYTES:
        raise LibraryError(
            "Превью не получено. Дождитесь появления модели в окне просмотра "
            "и повторите сохранение."
        )


def _attach_stl(resource, check, stl_name, preview_png, saved_files):
    """Записать файлы и производные данные в поля ресурса, не сохраняя запись.

    Имена записанных файлов попадают в saved_files сразу, чтобы вызывающий
    код мог удалить их при откате.
    """
    for field, extension, content in (
        (resource.stl, "stl", check.stl_bytes),
        (resource.preview, "png", preview_png),
    ):
        # Хранилище добавляет суффикс, если имя занято, поэтому у дубликата свой файл.
        field.save(f"{check.sha256}.{extension}", ContentFile(content), save=False)
        saved_files.append((field.storage, field.name))
    resource.stl_original_name = _file_name(stl_name, "model.stl")
    resource.stl_sha256 = check.sha256
    resource.size_x_mm, resource.size_y_mm, resource.size_z_mm = check.report.size_mm
    resource.geometry_report = check.report.to_dict()


def _file_name(uploaded_name, default):
    return os.path.basename(uploaded_name.replace("\\", "/"))[:255] or default


def _delete_files(files):
    for storage, name in files:
        storage.delete(name)


def _cutter_title(module_name):
    return module_name[: NAME_MAX_LENGTH - len(CUTTER_SUFFIX)] + CUTTER_SUFFIX


def _tile_placement(technical_group_id, collection_ids, stale_message):
    group = _chosen(TechnicalGroup, technical_group_id, "Выберите группу.")
    collections = _chosen_many(Collection, collection_ids, stale_message)
    for collection in collections:
        if collection.technical_group_id != group.pk:
            raise LibraryError(
                f"Коллекция «{collection.name}» относится к другой группе."
            )
    return group, collections


def import_resource(
    check,
    *,
    kind,
    stl_name,
    preview_png,
    name,
    description="",
    tag_ids=(),
    technical_group_id=None,
    collection_ids=(),
    is_template=False,
    allow_duplicate=False,
    cutter_check=None,
    cutter_name="",
    cutter_preview_png=b"",
    cutter_title="",
    cutter_description="",
):
    """Создать ресурс из проверенного STL.

    Превью рисует браузер, без него ресурс не сохраняем. У модуля поля плитки
    (группа, коллекции, шаблон) молча отбрасываются: форма импорта общая, и
    скрытые поля могут прийти с прежними значениями. По той же причине вырез
    принимается только у модуля. Из него получается отдельный ресурс-вырез,
    привязанный к модулю.
    """
    if kind not in Resource.Kind.values:
        raise LibraryError("Выберите тип ресурса.")
    _require_preview(preview_png)
    resource = Resource(kind=kind, name=_clean_name(name), description=description.strip())
    with_cutter = resource.is_module and cutter_check is not None
    if with_cutter:
        _require_preview(cutter_preview_png)
    saved_files = []
    try:
        with transaction.atomic():
            check.duplicates = _find_duplicates(check.sha256)
            if check.duplicates and not allow_duplicate:
                raise DuplicateSTL()
            tags = _chosen_many(Tag, tag_ids, "Выбранный тег не найден. Выберите файл заново.")
            collections = []
            if resource.is_tile:
                resource.technical_group, collections = _tile_placement(
                    technical_group_id,
                    collection_ids,
                    "Выбранная коллекция не найдена. Выберите файл заново.",
                )
                resource.cell_shape = Resource.CellShape.RECTANGLE
                resource.is_template = bool(is_template)
            elif with_cutter:
                # Без своего названия вырез называется по модулю.
                cutter = Resource(
                    kind=Resource.Kind.CUTTER,
                    name=_clean_name(cutter_title) if cutter_title.strip() else _cutter_title(resource.name),
                    description=cutter_description.strip(),
                )
                _attach_stl(cutter, cutter_check, cutter_name, cutter_preview_png, saved_files)
                cutter.save()
                resource.cutter = cutter
            _attach_stl(resource, check, stl_name, preview_png, saved_files)
            resource.save()
            resource.tags.set(tags)
            resource.collections.set(collections)
    except BaseException:
        _delete_files(saved_files)
        raise
    return resource


@transaction.atomic
def update_resource(
    resource_id,
    *,
    name,
    description="",
    tag_ids=(),
    technical_group_id=None,
    collection_ids=(),
    is_template=False,
    cutter_title=None,
    cutter_description="",
):
    """Изменить свойства ресурса без повторного импорта.

    cutter_title — правка названия и описания выреза из карточки его модуля.
    Вырез общий: правку увидят все его модули.

    Группу плитки можно сменить, только если до правки плитка не входила
    ни в одну коллекцию. Снять коллекции и сменить группу одной правкой нельзя.
    У модуля поля плитки отбрасываются, как при импорте.
    """
    resource = _locked(Resource, resource_id)
    tags = _chosen_many(Tag, tag_ids, "Выбранный тег не найден. Откройте карточку заново.")
    if resource.is_tile:
        group, collections = _tile_placement(
            technical_group_id, collection_ids, "Выбранная коллекция не найдена. Откройте карточку заново."
        )
        if group.pk != resource.technical_group_id and resource.collections.exists():
            raise LibraryError(
                f"Группу плитки «{resource.name}» нельзя сменить, пока плитка "
                "входит в коллекции. Сначала исключите её из всех коллекций и сохраните."
            )
        resource.technical_group = group
        resource.is_template = bool(is_template)
    resource.name = _clean_name(name)
    resource.description = description.strip()
    resource.save()
    resource.tags.set(tags)
    if resource.is_tile:
        resource.collections.set(collections)
    if cutter_title is not None and resource.cutter_id:
        cutter = _locked(Resource, resource.cutter_id)
        cutter.name = _clean_name(cutter_title)
        cutter.description = cutter_description.strip()
        cutter.save()
    return resource


def replace_stl(resource_id, check, *, stl_name, preview_png, properties=None):
    """Заменить STL ресурса проверенным файлом.

    Идентификатор, свойства и связи сохраняются, производные данные и превью
    обновляются. Прежние файлы удаляются только после успешной записи в базу.
    properties — правка свойств тем же сохранением карточки, аргументы
    update_resource: принимается либо всё, либо ничего.
    """
    _require_preview(preview_png)
    saved_files = []
    try:
        with transaction.atomic():
            if properties is None:
                resource = _locked(Resource, resource_id)
            else:
                resource = update_resource(resource_id, **properties)
            old_files = _own_files(resource)
            _attach_stl(resource, check, stl_name, preview_png, saved_files)
            resource.save()
    except BaseException:
        _delete_files(saved_files)
        raise
    _delete_files(old_files)
    return resource


@transaction.atomic
def set_cutter(module_id, cutter_id):
    """Привязать к модулю вырез из каталога. Прежний вырез остаётся в каталоге."""
    module = _locked(Resource, module_id)
    if not module.is_module:
        raise LibraryError("Вырез привязывают только к модулю.")
    cutter = _chosen(Resource, cutter_id, "Выберите вырез.")
    if not cutter.is_cutter:
        raise LibraryError("Выберите вырез.")
    module.cutter = cutter
    module.save()
    return module


@transaction.atomic
def remove_cutter(module_id):
    """Снять связь модуля с вырезом. Сам вырез остаётся в каталоге."""
    module = _locked(Resource, module_id)
    module.cutter = None
    module.save()
    return module


@transaction.atomic
def detach_module(cutter_id, module_id):
    """Отвязать модуль из карточки выреза. Модуль с другим вырезом не меняется."""
    module = _chosen(Resource, module_id, "Модуль не найден.")
    if module.cutter_id != cutter_id:
        raise LibraryError("Модуль уже не привязан к этому вырезу.")
    module.cutter = None
    module.save()
    return module


def add_missing_preview(resource_id, preview_png):
    """Сохранить превью ресурсу, у которого его нет. Имеющееся превью не меняется."""
    _require_preview(preview_png)
    saved_files = []
    try:
        with transaction.atomic():
            resource = _locked(Resource, resource_id)
            if not resource.preview:
                resource.preview.save(
                    f"{resource.stl_sha256}.png", ContentFile(preview_png), save=False
                )
                saved_files.append((resource.preview.storage, resource.preview.name))
                resource.save()
    except BaseException:
        _delete_files(saved_files)
        raise
    return resource


def _own_files(resource):
    files = [(resource.stl.storage, resource.stl.name)]
    if resource.preview:
        files.append((resource.preview.storage, resource.preview.name))
    return files


def delete_resource(resource_id):
    """Удалить ресурс и его файлы.

    Вырез модуля остаётся в каталоге. Модули удалённого выреза остаются без выреза.
    """
    with transaction.atomic():
        resource = _locked(Resource, resource_id)
        files = _own_files(resource)
        resource.delete()
    _delete_files(files)


def delete_module_cutter(module_id):
    """Отвязать вырез от модуля и удалить его из библиотеки.

    Остальные модули этого выреза тоже остаются без выреза.
    """
    with transaction.atomic():
        module = _locked(Resource, module_id)
        if module.cutter_id is None:
            raise LibraryError("У модуля нет выреза.")
        cutter = _locked(Resource, module.cutter_id)
        files = _own_files(cutter)
        module.cutter = None
        module.save()
        cutter.delete()
    _delete_files(files)


def library_summary():
    """Числа для плиток разделов на главной странице и в администрировании."""
    return {
        "models": find_resources(catalog_type=CatalogType.MODELS).count(),
        "templates": find_resources(catalog_type=CatalogType.TEMPLATES).count(),
        "elements": find_resources(catalog_type=CatalogType.MODULES).count(),
        "cutters": find_resources(catalog_type=CatalogType.CUTTERS).count(),
        "groups": TechnicalGroup.objects.count(),
        "collections": Collection.objects.count(),
        "tag_groups": TagGroup.objects.count(),
        "tags": Tag.objects.count(),
    }


def find_resources(
    *,
    catalog_type=None,
    kind=None,
    query="",
    technical_group_ids=(),
    collection_ids=(),
    without_collection=False,
    tag_ids=(),
):
    """Выдача каталога по правилам из docs/library.md, «Навигация».

    Готовые модели — плитки без признака шаблона, шаблоны — плитки с ним.
    Группа ограничивает только плитки. Коллекции есть только у плиток,
    поэтому с ними модули и вырезы в выдачу не попадают.
    """
    resources = Resource.objects.all()
    if catalog_type == CatalogType.MODULES:
        resources = resources.filter(kind=Resource.Kind.ELEMENT)
    elif catalog_type == CatalogType.CUTTERS:
        resources = resources.filter(kind=Resource.Kind.CUTTER)
    elif catalog_type:
        resources = resources.filter(
            kind=Resource.Kind.TILE, is_template=catalog_type == CatalogType.TEMPLATES
        )
    if kind:
        resources = resources.filter(kind=kind)
    needle = normalize_name(query or "")
    if needle:
        resources = resources.filter(name_normalized__contains=needle)
    if technical_group_ids:
        resources = resources.filter(
            ~Q(kind=Resource.Kind.TILE) | Q(technical_group_id__in=technical_group_ids)
        )
    if collection_ids or without_collection:
        in_collections = Q(collections__in=collection_ids)
        if without_collection:
            in_collections |= Q(collections__isnull=True)
        resources = resources.filter(in_collections, kind=Resource.Kind.TILE)
    if tag_ids:
        resources = resources.filter(tags__in=tag_ids)
    return resources.distinct()
