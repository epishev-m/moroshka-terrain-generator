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

from .models import Collection, NamedModel, Resource, Tag, TagGroup, TechnicalGroup, normalize_name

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
    group = _chosen(TechnicalGroup, technical_group_id, "Выберите техническую группу.")
    return Collection.objects.create(
        name=_clean_name(name), technical_group=group, description=description.strip()
    )


@transaction.atomic
def update_collection(collection_id, name, technical_group_id, description=""):
    collection = _locked(Collection, collection_id)
    group = _chosen(TechnicalGroup, technical_group_id, "Выберите техническую группу.")
    if group.pk != collection.technical_group_id:
        tile_count = collection.tiles.count()
        if tile_count:
            raise LibraryError(
                f"Коллекцию «{collection.name}» нельзя перенести в другую техническую группу, "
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


def _chosen_many(model, pks, message):
    try:
        pks = {int(pk) for pk in pks}
    except (TypeError, ValueError):
        raise LibraryError(message) from None
    found = list(model.objects.filter(pk__in=pks))
    if len(found) != len(pks):
        raise LibraryError(message)
    return found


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
):
    """Создать ресурс из проверенного STL.

    Превью рисует браузер, без него ресурс не сохраняем. У элемента поля плитки
    (группа, коллекции, шаблон) молча отбрасываются: форма импорта общая, и
    скрытые поля могут прийти с прежними значениями.
    """
    if kind not in Resource.Kind.values:
        raise LibraryError("Выберите тип ресурса.")
    if not preview_png.startswith(PNG_SIGNATURE) or len(preview_png) > PREVIEW_MAX_BYTES:
        raise LibraryError(
            "Превью не получено. Дождитесь появления модели в окне просмотра "
            "и повторите сохранение."
        )
    size_x, size_y, size_z = check.report.size_mm
    resource = Resource(
        kind=kind,
        name=_clean_name(name),
        description=description.strip(),
        stl_original_name=os.path.basename(stl_name.replace("\\", "/"))[:255] or "model.stl",
        stl_sha256=check.sha256,
        size_x_mm=size_x,
        size_y_mm=size_y,
        size_z_mm=size_z,
        geometry_report=check.report.to_dict(),
    )
    saved_files = []
    try:
        with transaction.atomic():
            check.duplicates = _find_duplicates(check.sha256)
            if check.duplicates and not allow_duplicate:
                raise DuplicateSTL()
            tags = _chosen_many(Tag, tag_ids, "Выбранный тег не найден. Выберите файл заново.")
            collections = []
            if resource.is_tile:
                group = _chosen(TechnicalGroup, technical_group_id, "Выберите техническую группу.")
                collections = _chosen_many(
                    Collection, collection_ids, "Выбранная коллекция не найдена. Выберите файл заново."
                )
                for collection in collections:
                    if collection.technical_group_id != group.pk:
                        raise LibraryError(
                            f"Коллекция «{collection.name}» относится к другой технической группе."
                        )
                resource.technical_group = group
                resource.cell_shape = Resource.CellShape.RECTANGLE
                resource.is_template = bool(is_template)

            for field, extension, content in (
                (resource.stl, "stl", check.stl_bytes),
                (resource.preview, "png", preview_png),
            ):
                # Хранилище добавляет суффикс, если имя занято, поэтому у дубликата свой файл.
                field.save(f"{check.sha256}.{extension}", ContentFile(content), save=False)
                saved_files.append(field)
            resource.save()
            resource.tags.set(tags)
            resource.collections.set(collections)
    except BaseException:
        for field in saved_files:
            field.storage.delete(field.name)
        raise
    return resource


def find_resources(
    *,
    kind=None,
    query="",
    technical_group_ids=(),
    collection_ids=(),
    without_collection=False,
    tag_ids=(),
    templates_only=False,
):
    """Выдача каталога по правилам фильтров из docs/library.md, «Навигация».

    Техническая группа ограничивает только плитки. Коллекции и признак шаблона
    есть только у плиток, поэтому с ними элементы в выдачу не попадают.
    """
    resources = Resource.objects.all()
    if kind:
        resources = resources.filter(kind=kind)
    needle = normalize_name(query or "")
    if needle:
        resources = resources.filter(name_normalized__contains=needle)
    if technical_group_ids:
        resources = resources.filter(
            Q(kind=Resource.Kind.ELEMENT) | Q(technical_group_id__in=technical_group_ids)
        )
    if collection_ids or without_collection:
        in_collections = Q(collections__in=collection_ids)
        if without_collection:
            in_collections |= Q(collections__isnull=True)
        resources = resources.filter(in_collections, kind=Resource.Kind.TILE)
    if templates_only:
        resources = resources.filter(is_template=True)
    if tag_ids:
        resources = resources.filter(tags__in=tag_ids)
    return resources.distinct()
