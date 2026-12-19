from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from library import services
from library.models import Component, StlModel
from library.services import DuplicateSTL, LibraryError, ModelSource

from .test_import import EMPTY_STL, PNG, ImportPageCase, MediaCase, box_stl, file_source, problem_stl, stored

PART_STL = box_stl(extents=(20, 20, 3))
CUTTER_STL = box_stl(extents=(22, 22, 6), offset=(0, 0, 1))
CUTTER_PNG = services.PNG_SIGNATURE + b"cutter preview"


def cutter_source(stl_bytes=CUTTER_STL, **fields):
    defaults = dict(stl_name="cutter.stl", preview_png=CUTTER_PNG, label=services.CUTTER_LABEL)
    return file_source(stl_bytes, **{**defaults, **fields})


class ComponentCase(MediaCase):
    def component(self, cutter=None, name="Люк", **fields):
        return services.create_component(
            source=file_source(PART_STL, "part.stl"), cutter_source=cutter, name=name, **fields
        )

    def by_id(self, model):
        return ModelSource(model_id=model.pk)


class ComponentServiceTests(ComponentCase):
    def test_part_and_cutter_files_become_two_models(self):
        """Сценарий: создать компонент, загрузив файлы детали и выреза."""
        component = self.component(cutter_source(), name="Ревизионный люк", description=" Люк ")

        part, cutter = component.model, component.cutter
        self.assertEqual(self.counts(), (2, 0, 1))
        self.assertEqual((part.name, cutter.name), ("Ревизионный люк", "Ревизионный люк — вырез"))
        self.assertEqual((part.description, cutter.description), ("", ""))
        self.assertEqual(component.description, "Люк")
        self.assertEqual((stored(part), stored(cutter)), (PART_STL, CUTTER_STL))
        self.assertEqual((part.stl_original_name, cutter.stl_original_name), ("part.stl", "cutter.stl"))
        with part.preview.open("rb") as first, cutter.preview.open("rb") as second:
            self.assertEqual((first.read(), second.read()), (PNG, CUTTER_PNG))
        self.assertEqual(services.model_usage(part.pk).part_components, [component])
        self.assertEqual(services.model_usage(cutter.pk).cutter_components, [component])
        self.assertEqual(services.model_usage(cutter.pk).dependencies, ["Компонент «Ревизионный люк», вырез"])

    def test_component_without_cutter_has_one_link(self):
        """Сценарий: создать компонент без выреза."""
        component = self.component()
        self.assertIsNone(component.cutter)
        self.assertEqual(self.counts(), (1, 0, 1))

    def test_long_component_name_still_fits_cutter_name(self):
        component = self.component(cutter_source(), name="я" * 200)
        self.assertEqual(len(component.cutter.name), 200)
        self.assertTrue(component.cutter.name.endswith(" — вырез"))

    def test_rejected_cutter_leaves_nothing(self):
        """Сценарий: нечитаемый файл выреза или файл без геометрии."""
        for data, reason in ((b"not an stl", "не удалось прочитать"), (EMPTY_STL, "нет геометрии")):
            with self.subTest(reason), self.assertRaises(LibraryError) as rejected:
                services.check_stl(data, services.CUTTER_LABEL)
            self.assertIn(reason, rejected.exception.message)
            self.assertTrue(rejected.exception.message.startswith("Вырез: "))
        # Отказ по вырезу после того, как файл детали уже записан.
        refusals = (
            cutter_source(preview_png=b""),
            ModelSource(model_id=999, label=services.CUTTER_LABEL),
            cutter_source(PART_STL),  # копия файла детали без решения о дубликате
        )
        for source in refusals:
            with self.subTest(source.model_id), self.assertRaises(LibraryError) as refused:
                self.component(source)
            self.assertTrue(refused.exception.message.startswith("Вырез: "))
        self.assertEqual(self.counts(), (0, 0, 0))
        self.assertEqual(self.stored_files(), [])

    def test_cutter_problems_are_warnings_and_bytes_are_kept(self):
        """Сценарий: компонент с вырезом с незамкнутой поверхностью."""
        original = problem_stl("open_surface")
        component = self.component(cutter_source(original))
        self.assertTrue(component.cutter.geometry_warnings)
        self.assertFalse(component.model.geometry_warnings)
        self.assertEqual(stored(component.cutter), original)

    def test_duplicate_rule_is_the_same_for_part_and_cutter(self):
        existing = self.import_model(CUTTER_STL, name="Готовый вырез")
        with self.assertRaises(DuplicateSTL):
            self.component(cutter_source())
        self.assertEqual(self.counts(), (1, 0, 0))

        reused = self.component(self.by_id(existing), name="На существующем")
        self.assertEqual(reused.cutter, existing)
        separate = services.create_component(
            source=file_source(PART_STL, allow_duplicate=True),
            cutter_source=cutter_source(allow_duplicate=True),
            name="На отдельном",
        )
        self.assertNotIn(separate.cutter, (existing, None))
        self.assertEqual(self.counts(), (4, 0, 2))

    def test_cutter_is_assigned_changed_and_unlinked_without_touching_models(self):
        """Сценарий: назначить вырезом модель из каталога, выбрать другую, затем отвязать."""
        component = self.component()
        first = self.import_model(CUTTER_STL, name="Вырез А")
        second = self.import_model(box_stl(extents=(5, 5, 5)), name="Вырез Б")
        files = self.stored_files()

        for cutter in (first, second):
            services.set_component_cutter(component.pk, self.by_id(cutter))
            self.assertEqual(Component.objects.get().cutter, cutter)
        services.remove_component_cutter(component.pk)

        self.assertIsNone(Component.objects.get().cutter)
        self.assertEqual(set(StlModel.objects.all()), {component.model, first, second})
        self.assertEqual(self.stored_files(), files)

    def test_uploaded_cutter_becomes_a_model_named_after_the_component(self):
        component = self.component(name="Рамка")
        services.set_component_cutter(component.pk, cutter_source())
        cutter = Component.objects.get().cutter
        self.assertEqual((cutter.name, stored(cutter)), ("Рамка — вырез", CUTTER_STL))

    def test_one_model_is_cutter_of_two_components(self):
        """Сценарий: назначить одну модель вырезом двум компонентам."""
        cutter = self.import_model(CUTTER_STL, name="Общий вырез")
        first = self.component(self.by_id(cutter), name="Люк")
        second = services.create_component(
            source=ModelSource(model_id=first.model_id), cutter_source=self.by_id(cutter), name="Рамка"
        )
        usage = services.model_usage(cutter.pk)
        self.assertEqual(usage.cutter_components, [first, second])
        self.assertEqual(usage.dependencies, ["Компонент «Люк», вырез", "Компонент «Рамка», вырез"])
        self.assertEqual(services.model_usage(first.model_id).part_components, [first, second])

    def test_part_model_cannot_be_its_own_cutter(self):
        """Сценарий: назначить вырезом компонента его же модель детали."""
        component = self.component()
        with self.assertRaises(LibraryError):
            services.set_component_cutter(component.pk, self.by_id(component.model))
        self.assertIsNone(Component.objects.get().cutter)

        part = component.model
        with self.assertRaises(LibraryError):
            services.create_component(source=self.by_id(part), cutter_source=self.by_id(part), name="Рамка")
        cutter = self.import_model(CUTTER_STL, name="Вырез")
        services.set_component_cutter(component.pk, self.by_id(cutter))
        with self.assertRaises(LibraryError):
            services.set_component_model(component.pk, self.by_id(cutter))
        self.assertEqual((Component.objects.get().model, Component.objects.count()), (part, 1))

    def test_part_model_is_replaced_but_never_detached(self):
        """Сценарий: отвязать у компонента модель детали нельзя, можно заменить."""
        component = self.component()
        first = component.model
        for source in (None, ModelSource(), ModelSource(model_id="")):
            with self.subTest(source), self.assertRaises(LibraryError):
                services.set_component_model(component.pk, source)
        self.assertEqual(Component.objects.get().model, first)

        other = self.import_model(name="Другая деталь")
        services.set_component_model(component.pk, self.by_id(other))
        self.assertEqual(Component.objects.get().model, other)
        self.assertTrue(StlModel.objects.filter(pk=first.pk).exists())

    def test_deleting_component_keeps_both_models(self):
        """Сценарий: удалить компонент с вырезом."""
        component = self.component(cutter_source())
        part, cutter = component.model, component.cutter

        services.delete_component(component.pk)

        self.assertFalse(Component.objects.exists())
        self.assertEqual(set(StlModel.objects.all()), {part, cutter})
        self.assertEqual(len(self.stored_files()), 4)
        self.assertFalse(services.model_usage(cutter.pk))

    def test_replacing_stl_of_a_model_keeps_component_links(self):
        component = self.component(cutter_source())
        services.replace_stl(
            component.cutter_id, services.check_stl(box_stl(extents=(9, 9, 9))), stl_name="new.stl",
            preview_png=PNG,
        )
        fresh = Component.objects.get()
        self.assertEqual((fresh.model, fresh.cutter), (component.model, component.cutter))

    def test_component_gets_several_tags_of_one_group(self):
        """Сценарий: назначить компоненту «Металл» и «Дерево» из одной группы."""
        material = services.create_tag_group("Материал")
        metal = services.create_tag("Металл", material.pk)
        wood = services.create_tag("Дерево", material.pk)
        component = self.component()

        services.update_component(component.pk, name="Люк", tag_ids=[metal.pk, wood.pk])

        self.assertEqual(set(component.tags.all()), {metal, wood})
        for tag in (metal, wood):
            self.assertEqual(list(services.find_resources("components", tag_ids=[tag.pk])), [component])
        both = services.find_resources("components", tag_ids=[metal.pk, wood.pk])
        self.assertEqual(list(both), [component])
        self.assertFalse(component.model.tags.exists())


class ComponentPageTests(ImportPageCase, ComponentCase):
    catalog_type = "components"

    def with_cutter(self, cutter_bytes=CUTTER_STL, cutter_preview=CUTTER_PNG, **fields):
        if cutter_bytes is not None:
            fields["cutter"] = SimpleUploadedFile("cutter.stl", cutter_bytes)
            if cutter_preview:
                fields["cutter_preview"] = SimpleUploadedFile("cutter.png", cutter_preview)
        return fields

    def post(self, component, action, **fields):
        return self.client.post(component.get_absolute_url(), {"action": action, **fields})

    def test_new_component_window_opens_whole(self):
        tag = services.create_tag("Металл", services.create_tag_group("Материал").pk)
        catalog = reverse("library:catalog")
        page = self.client.get(f"{catalog}?type=components&tag={tag.pk}")
        self.assertContains(page, '<div class="panel stage">')
        self.assertContains(page, 'id="import-save"')
        # Отметка тега в фильтре списка не переходит в новый компонент.
        self.assertContains(page, f'<input type="checkbox" name="tags" value="{tag.pk}">')
        self.assertContains(self.client.get(f"{catalog}?type=products"), '<div class="panel stage" hidden>')
        self.assertNotContains(self.client.get(f"{catalog}?type=products"), 'id="import-save"')

        # Отказ без модели оставляет свойства и кнопки на месте.
        refused = self.save(name=" ", tags=[tag.pk])
        self.assertContains(refused, 'role="alert"')
        self.assertContains(refused, 'id="import-save"')
        self.assertContains(refused, f'name="tags" value="{tag.pk}" checked')
        self.assertEqual(self.counts(), (0, 0, 0))

    def test_component_is_created_without_base_and_cutter(self):
        """Сценарий: создать компонент без основы и без выреза."""
        tag = services.create_tag("Металл", services.create_tag_group("Материал").pk)
        response = self.save(name="Люк", description="Заготовка", tags=[tag.pk])
        component = Component.objects.get()
        self.assertEqual(response["HX-Redirect"], component.get_absolute_url())
        self.assertEqual((component.name, component.description), ("Люк", "Заготовка"))
        self.assertIsNone(component.model)
        self.assertIsNone(component.cutter)
        self.assertEqual(list(component.tags.all()), [tag])
        self.assertEqual(StlModel.objects.count(), 0)
        card = self.client.get(component.get_absolute_url())
        self.assertContains(card, "Основы нет.")
        self.assertContains(card, "Выреза нет.")

    def test_cutter_is_checked_before_base_is_chosen(self):
        response = self.check(trigger="import-cutter", **self.with_cutter())
        self.assertContains(response, "22 × 22 × 6 мм")
        self.assertContains(response, 'id="import-cutter-name" required maxlength="200" autocomplete="off" value="cutter"')
        self.assertContains(response, "data-remove-cutter")
        self.assertNotContains(response, "Укажите модель")
        self.assertNotContains(response, "data-remove-model")

        self.save(**self.with_cutter(name="Люк"))
        component = Component.objects.get()
        self.assertIsNone(component.model)
        self.assertEqual(component.cutter.name, "Люк — вырез")

    def test_check_shows_cutter_report_and_keeps_typed_model_name(self):
        response = self.check(
            PART_STL, trigger="import-cutter", **self.with_cutter(model_name="Крышка", cutter_preview=None)
        )
        self.assertContains(response, 'name="model_name" id="import-model-name" required maxlength="200" autocomplete="off" value="Крышка"')
        # Название и описание компонента стоят над блоком основы и с ответом не приходят.
        self.assertNotContains(response, 'name="name"')
        self.assertContains(response, "20 × 20 × 3 мм")
        self.assertContains(response, "22 × 22 × 6 мм")
        self.assertContains(response, "data-remove-cutter")
        self.assertContains(response, "data-remove-model")
        self.assertContains(response, 'data-pick-open="cutter"')
        for text in ("technical_group_id", "cutter_title", "cutter_description"):
            self.assertNotContains(response, text)
        self.assertEqual(self.counts(), (0, 0, 0))

    def test_import_saves_component_and_two_models(self):
        """Сценарий: создать компонент, загрузив файлы детали и выреза."""
        response = self.save(PART_STL, **self.with_cutter(name="Ревизионный люк"))
        component = Component.objects.get()
        part, cutter = component.model, component.cutter
        self.assertEqual(response["HX-Redirect"], reverse("library:component_detail", args=[component.pk]))
        self.assertEqual(cutter.name, "Ревизионный люк — вырез")
        self.assertEqual((stored(part), stored(cutter)), (PART_STL, CUTTER_STL))
        self.assertNotEqual(part.preview.name, cutter.preview.name)

        card = self.card(component)
        self.assertContains(card, '<h2 id="resource-title">Компонент</h2>')
        # Одно окно просмотра с вкладками «Модель» и «Вырез».
        self.assertContains(card, 'id="resource-viewer"', count=1)
        self.assertContains(card, f'<button type="button" data-model="{part.viewer_url}" class="on">Модель</button>')
        self.assertContains(card, f'<button type="button" data-model="{cutter.viewer_url}">Вырез</button>')
        # Блоки «Основа» и «Вырез» ведут на карточки моделей.
        self.assertContains(card, 'id="model-block"')
        self.assertContains(card, 'id="cutter-block"')
        self.assertContains(card, '<dt>Модель</dt>\n    <dd class="file-row">Ревизионный люк\n')
        self.assertContains(card, f'<a class="button with-icon" href="{part.get_absolute_url()}"')
        for text in ("<dt>Файл</dt>", "· ID", f'<a class="link" href="{part.get_absolute_url()}"'):
            self.assertNotContains(card, text)
        self.assertContains(card, '<dd class="file-row">Ревизионный люк — вырез\n')
        self.assertContains(card, "20 × 20 × 3 мм")
        self.assertContains(card, "22 × 22 × 6 мм")
        self.assertContains(card, 'name="action" value="remove_cutter"')
        for text in ("Форма клетки", "technical_group_id", "cutter_title", "delete_cutter", 'id="resource-stl"'):
            self.assertNotContains(card, text)

        models = self.client.get(reverse("library:catalog") + "?type=models")
        self.assertContains(models, 'class="card"', count=2)
        self.assertContains(self.card(cutter), f'<dt>Компоненты, вырез</dt>\n          <dd><a class="link" href="{component.get_absolute_url()}">Ревизионный люк</a></dd>')

    def test_component_without_cutter_says_so(self):
        """Сценарий: создать компонент без выреза."""
        self.save(PART_STL, name="Люк")
        component = Component.objects.get()
        self.assertIsNone(component.cutter)
        card = self.card(component)
        self.assertContains(card, "Выреза нет.")
        self.assertNotContains(card, 'id="viewer-tabs"')
        self.assertNotContains(card, 'value="remove_cutter"')
        self.assertContains(card, 'data-pick-open="cutter"')
        self.assertNotContains(card, "data-upload-slot")

    def test_component_from_catalog_models_creates_no_models(self):
        part = self.import_model(PART_STL, name="Деталь")
        cutter = self.import_model(CUTTER_STL, name="Вырез")
        chosen = self.check(model_id=part.pk, cutter_model_id=cutter.pk, trigger="import-cutter-model-id", name="Люк")
        self.assertContains(chosen, '<dd class="file-row"><span>Вырез</span>')
        for text in ("· ID", "<dt>Файл</dt>", f'href="{part.get_absolute_url()}"', f'href="{cutter.get_absolute_url()}"'):
            self.assertNotContains(chosen, text)
        # Название и описание модели из каталога в блоке «Основа» не правятся.
        self.assertNotContains(chosen, "model_name")
        self.assertNotContains(chosen, "model_description")

        self.save(model_id=part.pk, cutter_model_id=cutter.pk, name="Люк")
        component = Component.objects.get()
        self.assertEqual((component.model, component.cutter), (part, cutter))
        self.assertEqual(self.counts(), (2, 0, 1))

    def test_uploaded_base_gets_its_own_name_and_description(self):
        named = self.check(PART_STL, file_name="Крышка люка.stl")
        self.assertContains(named, 'value="Крышка люка"')
        cut = self.check(PART_STL, trigger="import-cutter", **self.with_cutter(model_name="Крышка"))
        self.assertContains(cut, 'name="cutter_model_name" id="import-cutter-name" required maxlength="200" autocomplete="off" value="cutter"')
        self.save(
            PART_STL, description="Компонент", model_name="Крышка", model_description="Основа люка",
            **self.with_cutter(name="Люк", cutter_model_name="Проём", cutter_model_description="Вырез люка"),
        )
        component = Component.objects.get()
        self.assertEqual((component.cutter.name, component.cutter.description), ("Проём", "Вырез люка"))
        self.assertEqual((component.name, component.description), ("Люк", "Компонент"))
        self.assertEqual((component.model.name, component.model.description), ("Крышка", "Основа люка"))

    def test_window_asks_component_name_before_the_base(self):
        page = self.client.get(reverse("library:catalog") + "?type=components").content.decode()
        self.assertLess(page.index('id="import-name"'), page.index('id="import-stl"'))

    def test_bad_cutter_blocks_the_whole_import(self):
        """Сценарий: нечитаемый файл выреза или файл без геометрии."""
        for data, reason in ((b"not an stl", "не удалось прочитать"), (EMPTY_STL, "нет геометрии")):
            with self.subTest(reason):
                for response in (
                    self.check(PART_STL, trigger="import-cutter", **self.with_cutter(data)),
                    self.save(PART_STL, **self.with_cutter(data)),
                ):
                    self.assertContains(response, "Вырез: ")
                    self.assertContains(response, reason)
        refused = self.save(PART_STL, **self.with_cutter(cutter_preview=None))
        self.assertContains(refused, "Вырез: Превью не получено")
        self.assertEqual(self.counts(), (0, 0, 0))
        self.assertEqual(self.stored_files(), [])

    def test_cutter_warning_is_shown_before_saving_and_on_cards(self):
        """Сценарий: компонент с вырезом с незамкнутой поверхностью."""
        cutter_stl = problem_stl("open_surface")
        warning = "Вырез: Поверхность не замкнута"
        check = self.check(PART_STL, trigger="import-cutter", **self.with_cutter(cutter_stl))
        self.assertContains(check, warning)

        self.save(PART_STL, **self.with_cutter(cutter_stl))
        component = Component.objects.get()
        self.assertContains(self.card(component), warning)
        self.assertContains(self.card(component.cutter), "Поверхность не замкнута")
        self.assertNotContains(self.card(component.model), "Поверхность не замкнута")
        self.assertEqual(stored(component.cutter), cutter_stl)

    def test_copy_of_existing_cutter_offers_existing_model(self):
        existing = self.import_model(CUTTER_STL, name="Готовый вырез")
        check = self.check(PART_STL, trigger="import-cutter", **self.with_cutter())
        self.assertContains(check, f'data-use-model="{existing.pk}" data-slot="cutter"')
        self.assertContains(check, 'name="cutter_allow_duplicate" value="1"')
        self.assertContains(self.save(PART_STL, **self.with_cutter()), "Вырез: Такой STL уже есть")
        self.assertEqual(self.counts(), (1, 0, 0))

        self.save(PART_STL, **self.with_cutter(cutter_allow_duplicate="1"))
        self.assertNotEqual(Component.objects.get().cutter, existing)
        self.assertEqual(self.counts(), (3, 0, 1))

    def test_card_assigns_changes_and_unlinks_cutter(self):
        """Сценарий: в карточке компонента назначить вырез из каталога, выбрать другой, отвязать."""
        component = self.component()
        first = self.import_model(CUTTER_STL, name="Вырез А")
        second = self.import_model(box_stl(extents=(5, 5, 5)), name="Вырез Б")
        files = self.stored_files()

        for cutter in (first, second):
            response = self.post(component, "set_link", slot="cutter", model_id=cutter.pk)
            self.assertRedirects(response, component.get_absolute_url())
            self.assertEqual(Component.objects.get().cutter, cutter)
            self.assertContains(self.card(component), f'<dd class="file-row">{cutter.name}\n')
        self.assertEqual(Component.objects.get().model, component.model)

        self.assertRedirects(self.post(component, "remove_cutter"), component.get_absolute_url())
        self.assertIsNone(Component.objects.get().cutter)
        self.assertContains(self.card(component), "Выреза нет.")
        self.assertEqual(self.counts(), (3, 0, 1))
        self.assertEqual(self.stored_files(), files)

    def test_card_unlinks_base_and_assigns_it_again(self):
        """Сценарий: в карточке компонента отвязать основу, затем выбрать её из каталога."""
        component = self.component()
        part = component.model
        cutter = self.import_model(CUTTER_STL, name="Вырез А")
        self.post(component, "set_link", slot="cutter", model_id=cutter.pk)
        files = self.stored_files()
        self.assertContains(self.card(component), 'name="action" value="remove_model"')

        self.assertRedirects(self.post(component, "remove_model"), component.get_absolute_url())
        self.assertEqual((Component.objects.get().model, Component.objects.get().cutter), (None, cutter))
        card = self.card(component)
        self.assertContains(card, "Основы нет.")
        self.assertNotContains(card, 'value="remove_model"')
        # Без основы в окне просмотра показан вырез, вкладок нет.
        self.assertContains(card, f'id="resource-viewer" data-model="{cutter.viewer_url}"')
        self.assertNotContains(card, 'id="viewer-tabs"')
        self.assertEqual(self.client.get(reverse("library:catalog") + "?type=components").status_code, 200)

        self.post(component, "remove_cutter")
        self.assertContains(self.card(component), "показывать нечего")

        self.post(component, "set_link", slot="model", model_id=part.pk)
        self.assertEqual(Component.objects.get().model, part)
        self.assertEqual(self.counts(), (2, 0, 1))
        self.assertEqual(self.stored_files(), files)

    def test_card_uploads_cutter_and_replaces_part(self):
        component = self.component(name="Рамка")
        first = component.model
        self.post(
            component, "set_link", slot="cutter",
            stl=SimpleUploadedFile("cutter.stl", CUTTER_STL), preview=SimpleUploadedFile("p.png", CUTTER_PNG),
        )
        cutter = Component.objects.get().cutter
        self.assertEqual((cutter.name, stored(cutter)), ("Рамка — вырез", CUTTER_STL))

        new_part = box_stl(extents=(8, 8, 2))
        self.post(
            component, "set_link", slot="model",
            stl=SimpleUploadedFile("part2.stl", new_part), preview=SimpleUploadedFile("p.png", PNG),
        )
        fresh = Component.objects.get()
        self.assertEqual((stored(fresh.model), fresh.cutter), (new_part, cutter))
        self.assertEqual(set(StlModel.objects.all()), {first, cutter, fresh.model})
        check = self.client.post(
            reverse("library:link_check"),
            {"slot": "cutter", "stl": SimpleUploadedFile("bad.stl", b"not an stl")},
        )
        self.assertContains(check, "Вырез: ")

    def test_one_cutter_model_lists_both_components(self):
        """Сценарий: назначить одну модель вырезом двум компонентам."""
        cutter = self.import_model(CUTTER_STL, name="Общий вырез")
        first = self.component(name="Люк")
        second = services.create_component(source=ModelSource(model_id=first.model_id), name="Рамка")
        for component in (first, second):
            self.post(component, "set_link", slot="cutter", model_id=cutter.pk)

        card = self.card(cutter)
        self.assertContains(
            card,
            f'<dt>Компоненты, вырез</dt>\n          <dd><a class="link" href="{first.get_absolute_url()}">Люк</a>, '
            f'<a class="link" href="{second.get_absolute_url()}">Рамка</a></dd>',
        )
        self.assertNotContains(card, "<dt>Компоненты, деталь</dt>")

    def test_own_part_cannot_become_cutter_and_part_needs_a_source(self):
        """Сценарий: вырез — своя же деталь."""
        component = self.component()
        part = component.model
        refused = self.post(component, "set_link", slot="cutter", model_id=part.pk)
        self.assertContains(refused, "должны быть разными")
        self.assertContains(refused, "Ресурс не изменён.")
        self.assertIsNone(Component.objects.get().cutter)

        self.assertContains(self.post(component, "set_link", slot="model"), "Укажите модель")
        self.assertEqual(Component.objects.get().model, part)
        self.assertContains(self.card(component), 'value="remove_cutter"', count=0)

    def test_update_and_delete_keep_models(self):
        """Сценарий: удалить компонент с вырезом."""
        component = self.component(cutter_source())
        part, cutter = component.model, component.cutter
        response = self.post(component, "update", name="Новое имя", description="Текст")
        self.assertRedirects(response, component.get_absolute_url())
        component.refresh_from_db()
        self.assertEqual((component.name, component.description), ("Новое имя", "Текст"))
        self.assertEqual((part.name, cutter.name), ("Люк", "Люк — вырез"))

        self.assertContains(self.card(component), "Модель детали и модель выреза останутся в каталоге.")
        response = self.post(component, "delete")
        self.assertRedirects(response, reverse("library:catalog") + "?type=components")
        self.assertFalse(Component.objects.exists())
        self.assertEqual(set(StlModel.objects.all()), {part, cutter})
        self.assertEqual(len(self.stored_files()), 4)
        for model in (part, cutter):
            self.assertNotContains(self.card(model), "Где используется")
