"""Модель данных первой версии. Описание — docs/plan.md, «Модель данных первой версии».

Здесь только структура и ограничения, которые может проверить база.
Правила библиотеки (блокировки удаления и переноса, проверка дубликатов)
живут в сервисных функциях.
"""

from django.contrib.auth.models import AbstractUser
from django.db import models
from django.db.models import Q

import geometry


def normalize_name(name):
    """Привести название к виду для поиска и проверки уникальности.

    SQLite сравнивает без учёта регистра только латиницу, поэтому
    регистр и пробелы выравниваем сами.
    """
    return " ".join(name.split()).casefold()


class User(AbstractUser):
    """Собственная модель пользователя. Авторизации в первой версии нет."""


class NamedModel(models.Model):
    name = models.CharField("название", max_length=200)
    name_normalized = models.CharField(max_length=200, editable=False, db_index=True)

    class Meta:
        abstract = True

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        self.name = " ".join(self.name.split())
        self.name_normalized = normalize_name(self.name)
        update_fields = kwargs.get("update_fields")
        if update_fields is not None and "name" in update_fields:
            kwargs["update_fields"] = {*update_fields, "name_normalized"}
        super().save(*args, **kwargs)


class TechnicalGroup(NamedModel):
    description = models.TextField("описание", blank=True)

    class Meta:
        ordering = ["name_normalized", "id"]
        verbose_name = "техническая группа"
        verbose_name_plural = "технические группы"


class Collection(NamedModel):
    description = models.TextField("описание", blank=True)
    technical_group = models.ForeignKey(
        TechnicalGroup,
        on_delete=models.PROTECT,
        related_name="collections",
        verbose_name="техническая группа",
    )

    class Meta:
        ordering = ["name_normalized", "id"]
        verbose_name = "коллекция"
        verbose_name_plural = "коллекции"


class TagGroup(NamedModel):
    class Meta:
        ordering = ["name_normalized", "id"]
        verbose_name = "группа тегов"
        verbose_name_plural = "группы тегов"


class Tag(NamedModel):
    group = models.ForeignKey(
        TagGroup,
        on_delete=models.PROTECT,
        related_name="tags",
        verbose_name="группа тегов",
    )

    class Meta:
        ordering = ["name_normalized", "id"]
        verbose_name = "тег"
        verbose_name_plural = "теги"
        constraints = [
            models.UniqueConstraint(
                fields=["group", "name_normalized"],
                name="tag_name_unique_in_group",
                violation_error_message="В этой группе уже есть тег с таким названием.",
            ),
        ]


class CatalogType(models.TextChoices):
    """Типы в меню каталога. В базе не хранятся: тип следует из вида и признака шаблона."""

    MODELS = "models", "Готовые модели"
    TEMPLATES = "templates", "Шаблоны"
    MODULES = "modules", "Модули"
    CUTTERS = "cutters", "Вырезы"


class Resource(NamedModel):
    """Плитка, модуль или вырез: одна карточка каталога с одним текущим STL."""

    class Kind(models.TextChoices):
        TILE = "tile", "Модель"
        ELEMENT = "element", "Модуль"
        CUTTER = "cutter", "Вырез"

    class CellShape(models.TextChoices):
        RECTANGLE = "rectangle", "Прямоугольник"

    kind = models.CharField("тип", max_length=16, choices=Kind.choices)
    description = models.TextField("описание", blank=True)
    tags = models.ManyToManyField(Tag, blank=True, related_name="resources", verbose_name="теги")

    # Исходный STL хранится байт в байт. Всё ниже до превью — производные данные,
    # их обновляет только сервис импорта и замены.
    stl = models.FileField("STL", upload_to="stl/")
    stl_original_name = models.CharField("исходное имя файла", max_length=255)
    stl_sha256 = models.CharField("SHA-256", max_length=64, db_index=True)
    size_x_mm = models.FloatField("габарит X, мм")
    size_y_mm = models.FloatField("габарит Y, мм")
    size_z_mm = models.FloatField("габарит Z, мм")
    geometry_report = models.JSONField("результаты проверки", default=dict)
    # Пустое только у вырезов, перенесённых из полей модуля: превью рисует браузер,
    # и оно появляется при первом открытии карточки.
    preview = models.FileField("превью", upload_to="previews/", blank=True)

    # Только для модулей: вырез — ресурс с объёмом, который вычитают из плитки перед
    # установкой модуля. Его STL лежит в тех же координатах, что и STL модуля.
    cutter = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="modules",
        verbose_name="вырез",
    )

    # Только для плиток. У модуля связей с техническими группами нет.
    technical_group = models.ForeignKey(
        TechnicalGroup,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="tiles",
        verbose_name="техническая группа",
    )
    collections = models.ManyToManyField(
        Collection, blank=True, related_name="tiles", verbose_name="коллекции"
    )
    cell_shape = models.CharField(
        "форма клетки", max_length=16, choices=CellShape.choices, blank=True
    )
    is_template = models.BooleanField("шаблон", default=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name_normalized", "id"]
        verbose_name = "ресурс"
        verbose_name_plural = "ресурсы"
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(
                        kind="tile",
                        technical_group__isnull=False,
                        cell_shape="rectangle",
                        cutter__isnull=True,
                    )
                    | Q(
                        kind="element",
                        technical_group__isnull=True,
                        cell_shape="",
                        is_template=False,
                    )
                    | Q(
                        kind="cutter",
                        technical_group__isnull=True,
                        cell_shape="",
                        is_template=False,
                        cutter__isnull=True,
                    )
                ),
                name="resource_tile_fields_match_kind",
                violation_error_message=(
                    "Плитке нужны техническая группа и форма клетки. У модуля и выреза нет "
                    "группы, формы клетки и признака шаблона. Вырез привязывают только к модулю."
                ),
            ),
        ]

    @property
    def is_tile(self):
        return self.kind == self.Kind.TILE

    @property
    def is_module(self):
        return self.kind == self.Kind.ELEMENT

    @property
    def is_cutter(self):
        return self.kind == self.Kind.CUTTER

    @property
    def catalog_type(self):
        if self.is_cutter:
            return CatalogType.CUTTERS
        if self.is_module:
            return CatalogType.MODULES
        return CatalogType.TEMPLATES if self.is_template else CatalogType.MODELS

    @property
    def geometry_warnings(self):
        return [geometry.warning_text(**w) for w in self.geometry_report.get("warnings", [])]

    @property
    def geometry_passed(self):
        # Без отчёта проверок не было: называть их пройденными нельзя.
        if "warnings" not in self.geometry_report:
            return []
        failed = [geometry.GeometryWarning(**w) for w in self.geometry_report["warnings"]]
        return geometry.passed_checks(failed)
