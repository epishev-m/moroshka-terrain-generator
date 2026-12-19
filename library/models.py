"""Модель данных первой версии. Описание — docs/plan.md, «Модель данных первой версии».

Здесь только структура и ограничения, которые может проверить база.
Правила библиотеки (блокировки удаления и переноса, проверка дубликатов)
живут в сервисных функциях.
"""

from django.contrib.auth.models import AbstractUser
from django.db import models
from django.db.models import F, Q
from django.urls import reverse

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
    """Типы в меню каталога. В базе не хранятся: тип следует из класса ресурса."""

    PRODUCTS = "products", "Изделия"
    MODELS = "models", "Модели"
    COMPONENTS = "components", "Компоненты"


class StlModel(NamedModel):
    """Модель: один STL-файл. Роль (деталь, вырез, модель изделия) задают только ссылки на неё."""

    catalog_type = CatalogType.MODELS
    kind_label = "Модель"

    description = models.TextField("описание", blank=True)
    tags = models.ManyToManyField(Tag, blank=True, related_name="stl_models", verbose_name="теги")

    # Исходный STL хранится байт в байт. Всё ниже до превью — производные данные,
    # их обновляет только сервис импорта и замены.
    stl = models.FileField("STL", upload_to="stl/")
    stl_original_name = models.CharField("исходное имя файла", max_length=255)
    stl_sha256 = models.CharField("SHA-256", max_length=64, db_index=True)
    size_x_mm = models.FloatField("габарит X, мм")
    size_y_mm = models.FloatField("габарит Y, мм")
    size_z_mm = models.FloatField("габарит Z, мм")
    geometry_report = models.JSONField("результаты проверки", default=dict)
    # Пустое только у вырезов, перенесённых миграцией 0004 из полей компонента: превью
    # рисует браузер, и оно появляется при первом открытии карточки.
    preview = models.FileField("превью", upload_to="previews/", blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name_normalized", "id"]
        verbose_name = "модель"
        verbose_name_plural = "модели"

    def get_absolute_url(self):
        return reverse("library:model_detail", args=[self.pk])

    @property
    def preview_model(self):
        return self

    @property
    def _version(self):
        # После замены STL браузер не должен показать прежние данные из кэша.
        return self.stl_sha256[:12]

    @property
    def viewer_url(self):
        return f"{reverse('library:model_file', args=[self.pk])}?v={self._version}"

    @property
    def preview_url(self):
        return f"{reverse('library:model_preview', args=[self.pk])}?v={self._version}"

    @property
    def size_mm(self):
        return (self.size_x_mm, self.size_y_mm, self.size_z_mm)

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


class Component(NamedModel):
    """Деталь, которую встраивают в изделие. Своего файла нет: геометрия — у моделей."""

    catalog_type = CatalogType.COMPONENTS
    kind_label = "Компонент"

    description = models.TextField("описание", blank=True)
    tags = models.ManyToManyField(Tag, blank=True, related_name="components", verbose_name="теги")
    model = models.ForeignKey(
        StlModel,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="part_components",
        verbose_name="модель детали",
    )
    # Объём, который вычитают из изделия перед установкой детали. Лежит в координатах детали.
    cutter = models.ForeignKey(
        StlModel,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="cutter_components",
        verbose_name="модель выреза",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name_normalized", "id"]
        verbose_name = "компонент"
        verbose_name_plural = "компоненты"
        constraints = [
            models.CheckConstraint(
                condition=Q(cutter__isnull=True) | ~Q(cutter=F("model")),
                name="component_cutter_differs_from_model",
                violation_error_message="Модель детали и модель выреза должны быть разными.",
            ),
        ]

    def get_absolute_url(self):
        return reverse("library:component_detail", args=[self.pk])

    @property
    def preview_model(self):
        return self.model


class Product(NamedModel):
    """Готовая к печати вещь, в первой версии плитка 1×1. Своего файла нет."""

    catalog_type = CatalogType.PRODUCTS
    kind_label = "Изделие"

    class CellShape(models.TextChoices):
        RECTANGLE = "rectangle", "Прямоугольник"

    description = models.TextField("описание", blank=True)
    tags = models.ManyToManyField(Tag, blank=True, related_name="products", verbose_name="теги")
    model = models.ForeignKey(
        StlModel, on_delete=models.PROTECT, related_name="products", verbose_name="модель"
    )
    technical_group = models.ForeignKey(
        TechnicalGroup,
        on_delete=models.PROTECT,
        related_name="products",
        verbose_name="техническая группа",
    )
    collections = models.ManyToManyField(
        Collection, blank=True, related_name="products", verbose_name="коллекции"
    )
    cell_shape = models.CharField(
        "форма клетки", max_length=16, choices=CellShape.choices, default=CellShape.RECTANGLE
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name_normalized", "id"]
        verbose_name = "изделие"
        verbose_name_plural = "изделия"

    def get_absolute_url(self):
        return reverse("library:product_detail", args=[self.pk])

    @property
    def preview_model(self):
        return self.model
