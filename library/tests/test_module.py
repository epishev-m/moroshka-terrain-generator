from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from library import services
from library.models import Module, StlModel
from library.services import DuplicateSTL, LibraryError, ModelSource

from .test_import import EMPTY_STL, PNG, ImportPageCase, MediaCase, box_stl, file_source, problem_stl, stored

PART_STL = box_stl(extents=(20, 20, 3))
CUTTER_STL = box_stl(extents=(22, 22, 6), offset=(0, 0, 1))
CUTTER_PNG = services.PNG_SIGNATURE + b"cutter preview"


def cutter_source(stl_bytes=CUTTER_STL, **fields):
    defaults = dict(stl_name="cutter.stl", preview_png=CUTTER_PNG, label=services.CUTTER_LABEL)
    return file_source(stl_bytes, **{**defaults, **fields})


class ModuleCase(MediaCase):
    def module(self, cutter=None, name="Люк", **fields):
        return services.create_module(
            source=file_source(PART_STL, "part.stl"), cutter_source=cutter, name=name, **fields
        )

    def by_id(self, model):
        return ModelSource(model_id=model.pk)


class ModuleServiceTests(ModuleCase):
    def test_part_and_cutter_files_become_two_models(self):
        """Сценарий: создать модуль, загрузив файлы детали и выреза."""
        module = self.module(cutter_source(), name="Ревизионный люк", description=" Люк ")

        part, cutter = module.model, module.cutter
        self.assertEqual(self.counts(), (2, 0, 1))
        self.assertEqual((part.name, cutter.name), ("Ревизионный люк", "Ревизионный люк — вырез"))
        self.assertEqual((part.description, cutter.description), ("", ""))
        self.assertEqual(module.description, "Люк")
        self.assertEqual((stored(part), stored(cutter)), (PART_STL, CUTTER_STL))
        self.assertEqual((part.stl_original_name, cutter.stl_original_name), ("part.stl", "cutter.stl"))
        with part.preview.open("rb") as first, cutter.preview.open("rb") as second:
            self.assertEqual((first.read(), second.read()), (PNG, CUTTER_PNG))
        self.assertEqual(services.model_usage(part.pk).part_modules, [module])
        self.assertEqual(services.model_usage(cutter.pk).cutter_modules, [module])
        self.assertEqual(services.model_usage(cutter.pk).dependencies, ["Модуль «Ревизионный люк», вырез"])

    def test_module_without_cutter_has_one_link(self):
        """Сценарий: создать модуль без выреза."""
        module = self.module()
        self.assertIsNone(module.cutter)
        self.assertEqual(self.counts(), (1, 0, 1))

    def test_long_module_name_still_fits_cutter_name(self):
        module = self.module(cutter_source(), name="я" * 200)
        self.assertEqual(len(module.cutter.name), 200)
        self.assertTrue(module.cutter.name.endswith(" — вырез"))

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
                self.module(source)
            self.assertTrue(refused.exception.message.startswith("Вырез: "))
        self.assertEqual(self.counts(), (0, 0, 0))
        self.assertEqual(self.stored_files(), [])

    def test_cutter_problems_are_warnings_and_bytes_are_kept(self):
        """Сценарий: модуль с вырезом с незамкнутой поверхностью."""
        original = problem_stl("open_surface")
        module = self.module(cutter_source(original))
        self.assertTrue(module.cutter.geometry_warnings)
        self.assertFalse(module.model.geometry_warnings)
        self.assertEqual(stored(module.cutter), original)

    def test_duplicate_rule_is_the_same_for_part_and_cutter(self):
        existing = self.import_model(CUTTER_STL, name="Готовый вырез")
        with self.assertRaises(DuplicateSTL):
            self.module(cutter_source())
        self.assertEqual(self.counts(), (1, 0, 0))

        reused = self.module(self.by_id(existing), name="На существующем")
        self.assertEqual(reused.cutter, existing)
        separate = services.create_module(
            source=file_source(PART_STL, allow_duplicate=True),
            cutter_source=cutter_source(allow_duplicate=True),
            name="На отдельном",
        )
        self.assertNotIn(separate.cutter, (existing, None))
        self.assertEqual(self.counts(), (4, 0, 2))

    def test_cutter_is_assigned_changed_and_unlinked_without_touching_models(self):
        """Сценарий: назначить вырезом модель из каталога, выбрать другую, затем отвязать."""
        module = self.module()
        first = self.import_model(CUTTER_STL, name="Вырез А")
        second = self.import_model(box_stl(extents=(5, 5, 5)), name="Вырез Б")
        files = self.stored_files()

        for cutter in (first, second):
            services.set_module_cutter(module.pk, self.by_id(cutter))
            self.assertEqual(Module.objects.get().cutter, cutter)
        services.remove_module_cutter(module.pk)

        self.assertIsNone(Module.objects.get().cutter)
        self.assertEqual(set(StlModel.objects.all()), {module.model, first, second})
        self.assertEqual(self.stored_files(), files)

    def test_uploaded_cutter_becomes_a_model_named_after_the_module(self):
        module = self.module(name="Рамка")
        services.set_module_cutter(module.pk, cutter_source())
        cutter = Module.objects.get().cutter
        self.assertEqual((cutter.name, stored(cutter)), ("Рамка — вырез", CUTTER_STL))

    def test_one_model_is_cutter_of_two_modules(self):
        """Сценарий: назначить одну модель вырезом двум модулям."""
        cutter = self.import_model(CUTTER_STL, name="Общий вырез")
        first = self.module(self.by_id(cutter), name="Люк")
        second = services.create_module(
            source=ModelSource(model_id=first.model_id), cutter_source=self.by_id(cutter), name="Рамка"
        )
        usage = services.model_usage(cutter.pk)
        self.assertEqual(usage.cutter_modules, [first, second])
        self.assertEqual(usage.dependencies, ["Модуль «Люк», вырез", "Модуль «Рамка», вырез"])
        self.assertEqual(services.model_usage(first.model_id).part_modules, [first, second])

    def test_part_model_cannot_be_its_own_cutter(self):
        """Сценарий: назначить вырезом модуля его же модель детали."""
        module = self.module()
        with self.assertRaises(LibraryError):
            services.set_module_cutter(module.pk, self.by_id(module.model))
        self.assertIsNone(Module.objects.get().cutter)

        part = module.model
        with self.assertRaises(LibraryError):
            services.create_module(source=self.by_id(part), cutter_source=self.by_id(part), name="Рамка")
        cutter = self.import_model(CUTTER_STL, name="Вырез")
        services.set_module_cutter(module.pk, self.by_id(cutter))
        with self.assertRaises(LibraryError):
            services.set_module_model(module.pk, self.by_id(cutter))
        self.assertEqual((Module.objects.get().model, Module.objects.count()), (part, 1))

    def test_part_model_is_replaced_but_never_detached(self):
        """Сценарий: отвязать у модуля модель детали нельзя, можно заменить."""
        module = self.module()
        first = module.model
        for source in (None, ModelSource(), ModelSource(model_id="")):
            with self.subTest(source), self.assertRaises(LibraryError):
                services.set_module_model(module.pk, source)
        self.assertEqual(Module.objects.get().model, first)

        other = self.import_model(name="Другая деталь")
        services.set_module_model(module.pk, self.by_id(other))
        self.assertEqual(Module.objects.get().model, other)
        self.assertTrue(StlModel.objects.filter(pk=first.pk).exists())

    def test_deleting_module_keeps_both_models(self):
        """Сценарий: удалить модуль с вырезом."""
        module = self.module(cutter_source())
        part, cutter = module.model, module.cutter

        services.delete_module(module.pk)

        self.assertFalse(Module.objects.exists())
        self.assertEqual(set(StlModel.objects.all()), {part, cutter})
        self.assertEqual(len(self.stored_files()), 4)
        self.assertFalse(services.model_usage(cutter.pk))

    def test_replacing_stl_of_a_model_keeps_module_links(self):
        module = self.module(cutter_source())
        services.replace_stl(
            module.cutter_id, services.check_stl(box_stl(extents=(9, 9, 9))), stl_name="new.stl",
            preview_png=PNG,
        )
        fresh = Module.objects.get()
        self.assertEqual((fresh.model, fresh.cutter), (module.model, module.cutter))

    def test_module_gets_several_tags_of_one_group(self):
        """Сценарий: назначить модулю «Металл» и «Дерево» из одной группы."""
        material = services.create_tag_group("Материал")
        metal = services.create_tag("Металл", material.pk)
        wood = services.create_tag("Дерево", material.pk)
        module = self.module()

        services.update_module(module.pk, name="Люк", tag_ids=[metal.pk, wood.pk])

        self.assertEqual(set(module.tags.all()), {metal, wood})
        for tag in (metal, wood):
            self.assertEqual(list(services.find_resources("modules", tag_ids=[tag.pk])), [module])
        both = services.find_resources("modules", tag_ids=[metal.pk, wood.pk])
        self.assertEqual(list(both), [module])
        self.assertFalse(module.model.tags.exists())


class ModulePageTests(ImportPageCase, ModuleCase):
    catalog_type = "modules"

    def with_cutter(self, cutter_bytes=CUTTER_STL, cutter_preview=CUTTER_PNG, **fields):
        if cutter_bytes is not None:
            fields["cutter"] = SimpleUploadedFile("cutter.stl", cutter_bytes)
            if cutter_preview:
                fields["cutter_preview"] = SimpleUploadedFile("cutter.png", cutter_preview)
        return fields

    def post(self, module, action, **fields):
        return self.client.post(module.get_absolute_url(), {"action": action, **fields})

    def test_check_shows_cutter_report_and_keeps_typed_name(self):
        response = self.check(
            PART_STL, trigger="import-cutter", **self.with_cutter(name="Мой люк", cutter_preview=None)
        )
        self.assertContains(response, 'value="Мой люк"')
        self.assertContains(response, "20 × 20 × 3 мм")
        self.assertContains(response, "22 × 22 × 6 мм")
        self.assertContains(response, "data-remove-cutter")
        self.assertContains(response, 'data-pick-open="cutter"')
        for text in ("technical_group_id", "cutter_title", "cutter_description"):
            self.assertNotContains(response, text)
        self.assertEqual(self.counts(), (0, 0, 0))

    def test_import_saves_module_and_two_models(self):
        """Сценарий: создать модуль, загрузив файлы детали и выреза."""
        response = self.save(PART_STL, **self.with_cutter(name="Ревизионный люк"))
        module = Module.objects.get()
        part, cutter = module.model, module.cutter
        self.assertEqual(response["HX-Redirect"], reverse("library:module_detail", args=[module.pk]))
        self.assertEqual(cutter.name, "Ревизионный люк — вырез")
        self.assertEqual((stored(part), stored(cutter)), (PART_STL, CUTTER_STL))
        self.assertNotEqual(part.preview.name, cutter.preview.name)

        card = self.card(module)
        self.assertContains(card, '<h2 id="resource-title">Модуль</h2>')
        # Одно окно просмотра с вкладками «Модель» и «Вырез».
        self.assertContains(card, 'id="resource-viewer"', count=1)
        self.assertContains(card, f'<button type="button" data-model="{part.viewer_url}" class="on">Модель</button>')
        self.assertContains(card, f'<button type="button" data-model="{cutter.viewer_url}">Вырез</button>')
        # Блоки «Модель» и «Вырез» ведут на карточки моделей.
        self.assertContains(card, 'id="model-block"')
        self.assertContains(card, 'id="cutter-block"')
        self.assertContains(card, f'<a class="link" href="{part.get_absolute_url()}">Ревизионный люк</a>')
        self.assertContains(card, f'<a class="link" href="{cutter.get_absolute_url()}">Ревизионный люк — вырез</a>')
        self.assertContains(card, "20 × 20 × 3 мм")
        self.assertContains(card, "22 × 22 × 6 мм")
        self.assertContains(card, 'name="action" value="remove_cutter"')
        for text in ("Форма клетки", "technical_group_id", "cutter_title", "delete_cutter", 'id="resource-stl"'):
            self.assertNotContains(card, text)

        models = self.client.get(reverse("library:catalog") + "?type=models")
        self.assertContains(models, 'class="card"', count=2)
        self.assertContains(self.card(cutter), f'<dt>Модули, вырез</dt>\n          <dd><a class="link" href="{module.get_absolute_url()}">Ревизионный люк</a></dd>')

    def test_module_without_cutter_says_so(self):
        """Сценарий: создать модуль без выреза."""
        self.save(PART_STL, name="Люк")
        module = Module.objects.get()
        self.assertIsNone(module.cutter)
        card = self.card(module)
        self.assertContains(card, "Выреза нет.")
        self.assertNotContains(card, 'id="viewer-tabs"')
        self.assertNotContains(card, 'value="remove_cutter"')
        self.assertContains(card, 'data-pick-open="cutter"')
        self.assertContains(card, 'data-upload-slot="cutter"')

    def test_module_from_catalog_models_creates_no_models(self):
        part = self.import_model(PART_STL, name="Деталь")
        cutter = self.import_model(CUTTER_STL, name="Вырез")
        chosen = self.check(model_id=part.pk, cutter_model_id=cutter.pk, trigger="import-cutter-model-id", name="Люк")
        self.assertContains(chosen, f'href="{cutter.get_absolute_url()}"')
        self.assertContains(chosen, 'value="Люк"')

        self.save(model_id=part.pk, cutter_model_id=cutter.pk, name="Люк")
        module = Module.objects.get()
        self.assertEqual((module.model, module.cutter), (part, cutter))
        self.assertEqual(self.counts(), (2, 0, 1))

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
        self.assertContains(self.save(**self.with_cutter()), "Укажите модель")
        self.assertEqual(self.counts(), (0, 0, 0))
        self.assertEqual(self.stored_files(), [])

    def test_cutter_warning_is_shown_before_saving_and_on_cards(self):
        """Сценарий: модуль с вырезом с незамкнутой поверхностью."""
        cutter_stl = problem_stl("open_surface")
        warning = "Вырез: Поверхность не замкнута"
        check = self.check(PART_STL, trigger="import-cutter", **self.with_cutter(cutter_stl))
        self.assertContains(check, warning)

        self.save(PART_STL, **self.with_cutter(cutter_stl))
        module = Module.objects.get()
        self.assertContains(self.card(module), warning)
        self.assertContains(self.card(module.cutter), "Поверхность не замкнута")
        self.assertNotContains(self.card(module.model), "Поверхность не замкнута")
        self.assertEqual(stored(module.cutter), cutter_stl)

    def test_copy_of_existing_cutter_offers_existing_model(self):
        existing = self.import_model(CUTTER_STL, name="Готовый вырез")
        check = self.check(PART_STL, trigger="import-cutter", **self.with_cutter())
        self.assertContains(check, f'data-use-model="{existing.pk}" data-slot="cutter"')
        self.assertContains(check, 'name="cutter_allow_duplicate" value="1"')
        self.assertContains(self.save(PART_STL, **self.with_cutter()), "Вырез: Такой STL уже есть")
        self.assertEqual(self.counts(), (1, 0, 0))

        self.save(PART_STL, **self.with_cutter(cutter_allow_duplicate="1"))
        self.assertNotEqual(Module.objects.get().cutter, existing)
        self.assertEqual(self.counts(), (3, 0, 1))

    def test_card_assigns_changes_and_unlinks_cutter(self):
        """Сценарий: в карточке модуля назначить вырез из каталога, выбрать другой, отвязать."""
        module = self.module()
        first = self.import_model(CUTTER_STL, name="Вырез А")
        second = self.import_model(box_stl(extents=(5, 5, 5)), name="Вырез Б")
        files = self.stored_files()

        for cutter in (first, second):
            response = self.post(module, "set_link", slot="cutter", model_id=cutter.pk)
            self.assertRedirects(response, module.get_absolute_url())
            self.assertEqual(Module.objects.get().cutter, cutter)
            self.assertContains(self.card(module), f'href="{cutter.get_absolute_url()}">{cutter.name}</a>')
        self.assertEqual(Module.objects.get().model, module.model)

        self.assertRedirects(self.post(module, "remove_cutter"), module.get_absolute_url())
        self.assertIsNone(Module.objects.get().cutter)
        self.assertContains(self.card(module), "Выреза нет.")
        self.assertEqual(self.counts(), (3, 0, 1))
        self.assertEqual(self.stored_files(), files)

    def test_card_uploads_cutter_and_replaces_part(self):
        module = self.module(name="Рамка")
        first = module.model
        self.post(
            module, "set_link", slot="cutter",
            stl=SimpleUploadedFile("cutter.stl", CUTTER_STL), preview=SimpleUploadedFile("p.png", CUTTER_PNG),
        )
        cutter = Module.objects.get().cutter
        self.assertEqual((cutter.name, stored(cutter)), ("Рамка — вырез", CUTTER_STL))

        new_part = box_stl(extents=(8, 8, 2))
        self.post(
            module, "set_link", slot="model",
            stl=SimpleUploadedFile("part2.stl", new_part), preview=SimpleUploadedFile("p.png", PNG),
        )
        fresh = Module.objects.get()
        self.assertEqual((stored(fresh.model), fresh.cutter), (new_part, cutter))
        self.assertEqual(set(StlModel.objects.all()), {first, cutter, fresh.model})
        check = self.client.post(
            reverse("library:link_check"),
            {"slot": "cutter", "stl": SimpleUploadedFile("bad.stl", b"not an stl")},
        )
        self.assertContains(check, "Вырез: ")

    def test_one_cutter_model_lists_both_modules(self):
        """Сценарий: назначить одну модель вырезом двум модулям."""
        cutter = self.import_model(CUTTER_STL, name="Общий вырез")
        first = self.module(name="Люк")
        second = services.create_module(source=ModelSource(model_id=first.model_id), name="Рамка")
        for module in (first, second):
            self.post(module, "set_link", slot="cutter", model_id=cutter.pk)

        card = self.card(cutter)
        self.assertContains(
            card,
            f'<dt>Модули, вырез</dt>\n          <dd><a class="link" href="{first.get_absolute_url()}">Люк</a>, '
            f'<a class="link" href="{second.get_absolute_url()}">Рамка</a></dd>',
        )
        self.assertNotContains(card, "<dt>Модули, деталь</dt>")

    def test_own_part_cannot_become_cutter_and_part_cannot_be_detached(self):
        """Сценарии: вырез — своя же деталь; отвязать модель детали."""
        module = self.module()
        part = module.model
        refused = self.post(module, "set_link", slot="cutter", model_id=part.pk)
        self.assertContains(refused, "должны быть разными")
        self.assertContains(refused, "Ресурс не изменён.")
        self.assertIsNone(Module.objects.get().cutter)

        self.assertEqual(self.post(module, "remove_model").status_code, 400)
        self.assertContains(self.post(module, "set_link", slot="model"), "Укажите модель")
        self.assertEqual(Module.objects.get().model, part)
        card = self.card(module)
        self.assertContains(card, 'value="remove_cutter"', count=0)
        self.assertNotContains(card, "remove_model")

    def test_update_and_delete_keep_models(self):
        """Сценарий: удалить модуль с вырезом."""
        module = self.module(cutter_source())
        part, cutter = module.model, module.cutter
        response = self.post(module, "update", name="Новое имя", description="Текст")
        self.assertRedirects(response, module.get_absolute_url())
        module.refresh_from_db()
        self.assertEqual((module.name, module.description), ("Новое имя", "Текст"))
        self.assertEqual((part.name, cutter.name), ("Люк", "Люк — вырез"))

        self.assertContains(self.card(module), "Модель детали и модель выреза останутся в каталоге.")
        response = self.post(module, "delete")
        self.assertRedirects(response, reverse("library:catalog") + "?type=modules")
        self.assertFalse(Module.objects.exists())
        self.assertEqual(set(StlModel.objects.all()), {part, cutter})
        self.assertEqual(len(self.stored_files()), 4)
        for model in (part, cutter):
            self.assertNotContains(self.card(model), "Где используется")
