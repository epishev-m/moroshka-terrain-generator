"""Правила библиотеки для справочников: технические группы, коллекции, теги.

Требования — docs/library.md, «Правила библиотеки». Каждая функция выполняется
в транзакции. При нарушении правила она бросает LibraryError и ничего не меняет.
Если записи с переданным идентификатором нет, наружу уходит DoesNotExist модели.
"""

from django.db import transaction

from .models import Collection, NamedModel, Resource, Tag, TagGroup, TechnicalGroup, normalize_name

NAME_MAX_LENGTH = NamedModel._meta.get_field("name").max_length


class LibraryError(Exception):
    """Нарушено правило библиотеки. Текст сообщения показываем пользователю."""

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


# Технические группы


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
    """Коллекции и плитки, которые не дают удалить группу."""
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


# Коллекции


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
    """Удалить коллекцию вместе со связями. Плитки остаются в библиотеке."""
    _locked(Collection, collection_id).delete()


# Группы тегов и теги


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
    """Переименовать тег и при необходимости перенести его в другую группу.

    Идентификатор и связи с ресурсами сохраняются. Объединения тегов нет.
    """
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
    """Удалить тег и снять его со всех ресурсов. Ресурсы и их остальные теги остаются."""
    _locked(Tag, tag_id).delete()
