from unittest import mock

import numpy as np
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from library import services
from library.models import Component, Product, StlModel
from library.services import LibraryError, ModelSource

from .test_import import EMPTY_STL, PNG, MediaCase, box_stl, file_source, problem_stl, stored

NEW_PNG = services.PNG_SIGNATURE + b"preview after replacement"
NEW_STL = box_stl(extents=(30, 20, 4))


class CardCase(MediaCase):
    def setUp(self):
        super().setUp()
        self.standard = self.group
        self.compact = services.create_technical_group("Компакт")
        self.catacombs = services.create_collection("Катакомбы", self.standard.pk)
        self.crypt = services.create_collection("Склеп", self.standard.pk)

    def product(self, model=None, **fields):
        source = ModelSource(model_id=model.pk) if model else file_source(box_stl(), "floor.stl")
        return self.create_product(source, **fields)

    def update(self, product, **changes):
        """Правка формой карточки: неизменённые поля уходят с текущими значениями."""
        fields = dict(
            name=product.name,
            description=product.description,
            collection_ids=[collection.pk for collection in product.collections.all()],
        )
        return services.update_product(product.pk, **{**fields, **changes})

    def snapshot(self, model):
        return StlModel.objects.values().get(pk=model.pk), self.stored_files()

    def post(self, resource, action, **fields):
        return self.client.post(resource.get_absolute_url(), {"action": action, **fields})

    def card(self, resource, **query):
        return self.client.get(resource.get_absolute_url(), query)


class UpdateProductTests(CardCase):
    def test_properties_change_without_touching_the_model(self):
        product = self.product()
        before = self.snapshot(product.model)

        self.update(
            product,
            name="  Каменная   кладка ",
            description=" Сырой камень ",
            collection_ids=[self.catacombs.pk, self.crypt.pk],
        )

        product.refresh_from_db()
        self.assertEqual((product.name, product.description), ("Каменная кладка", "Сырой камень"))
        self.assertEqual(product.name_normalized, "каменная кладка")
        self.assertEqual(set(product.collections.all()), {self.catacombs, self.crypt})
        self.assertEqual(self.snapshot(product.model), before)
        self.assertEqual(product.model.name, "Плита")

    def test_group_filter_follows_collections(self):
        product = self.product(collection_ids=[self.crypt.pk, self.catacombs.pk])
        def matches():
            return list(services.find_resources("products", technical_group_ids=[self.standard.pk]))
        self.assertEqual(matches(), [product])
        self.update(product, collection_ids=[])
        self.assertEqual(matches(), [])

    def test_leaving_one_of_two_collections_keeps_the_same_product_in_the_other(self):
        """Сценарий: добавить изделие в две коллекции своей группы, убрать из первой."""
        product = self.product(collection_ids=[self.catacombs.pk, self.crypt.pk])

        self.update(product, collection_ids=[self.crypt.pk])

        self.assertEqual([p.pk for p in self.crypt.products.all()], [product.pk])
        self.assertFalse(self.catacombs.products.exists())
        self.assertEqual(Product.objects.count(), 1)

    def test_update_accepts_collections_of_other_groups(self):
        other = services.create_collection("Орбита", self.compact.pk)
        product = self.product()
        self.update(product, collection_ids=[self.catacombs.pk, other.pk])
        self.assertCountEqual(product.collections.all(), [self.catacombs, other])

    def test_invalid_input_changes_nothing(self):
        product = self.product(name="Плита")
        for changes in ({"name": "  "}, {"collection_ids": ["x"]}):
            with self.subTest(changes), self.assertRaises(LibraryError):
                self.update(product, **changes)
        product.refresh_from_db()
        self.assertEqual(product.name, "Плита")

    def test_model_properties_are_its_own(self):
        product = self.product()
        services.update_model(product.model_id, name="Пол, файл", description="STL")
        product.refresh_from_db()
        self.assertEqual((product.name, product.description), ("Плита", ""))
        self.assertEqual(product.model.name, "Пол, файл")


class ProductModelTests(CardCase):
    def test_model_is_changed_from_catalog_and_then_by_upload(self):
        """Сценарий: в карточке изделия выбрать другую модель, затем загрузить новый файл."""
        product = self.product(collection_ids=[self.catacombs.pk], name="Кладка")
        first = product.model
        other = self.import_model(NEW_STL, name="Другой пол")

        services.set_product_model(product.pk, ModelSource(model_id=other.pk))
        product.refresh_from_db()
        self.assertEqual(product.model, other)

        services.set_product_model(product.pk, file_source(box_stl(extents=(10, 10, 3)), "new.stl"))
        product.refresh_from_db()
        third = product.model
        self.assertNotIn(third, (first, other))
        self.assertEqual((third.name, third.stl_original_name, third.description), ("Кладка", "new.stl", ""))

        self.assertEqual(Product.objects.get().pk, product.pk)
        self.assertEqual(list(product.collections.all()), [self.catacombs])
        self.assertEqual(set(StlModel.objects.all()), {first, other, third})
        self.assertEqual(len(self.stored_files()), 6)

    def test_refused_change_keeps_the_model_and_leaves_no_files(self):
        product = self.product()
        model, files = product.model, self.stored_files()
        refusals = (
            None,
            ModelSource(model_id=999),
            file_source(NEW_STL, preview_png=b""),
            file_source(box_stl()),  # копия файла текущей модели без решения о дубликате
        )
        for source in refusals:
            with self.subTest(source), self.assertRaises(LibraryError):
                services.set_product_model(product.pk, source)
        product.refresh_from_db()
        self.assertEqual(product.model, model)
        self.assertEqual(self.stored_files(), files)
        with self.assertRaises(Product.DoesNotExist):
            services.set_product_model(999, ModelSource(model_id=model.pk))


class ReplaceSTLTests(CardCase):
    def linked(self):
        """Модель, на которую ссылаются изделие из двух коллекций и компонент."""
        model = self.import_model(name="Общая")
        product = self.product(model, collection_ids=[self.catacombs.pk, self.crypt.pk])
        component = services.create_component(source=ModelSource(model_id=model.pk), name="Люк")
        return model, product, component

    def replace(self, model, stl_bytes=NEW_STL, **fields):
        defaults = dict(stl_name="new.stl", preview_png=NEW_PNG)
        return services.replace_stl(model.pk, services.check_stl(stl_bytes), **{**defaults, **fields})

    def test_replacement_keeps_identity_links_and_refreshes_derived_data(self):
        """Сценарий: заменить STL модели, на которую ссылаются изделие из двух коллекций и компонент."""
        model, product, component = self.linked()
        services.update_model(model.pk, name="Общая", description="Описание")
        old_files = self.stored_files()
        self.assertEqual(
            services.model_usage(model.pk).dependencies, ["Изделие «Плита»", "Компонент «Люк»"]
        )

        self.replace(model)

        model.refresh_from_db()
        product.refresh_from_db()
        component.refresh_from_db()
        self.assertEqual((product.model, component.model), (model, model))
        self.assertEqual(stored(model), NEW_STL)
        with model.preview.open("rb") as file:
            self.assertEqual(file.read(), NEW_PNG)
        np.testing.assert_allclose(model.size_mm, (30, 20, 4), atol=1e-4)
        self.assertEqual(model.stl_original_name, "new.stl")
        self.assertEqual((model.name, model.description), ("Общая", "Описание"))
        self.assertEqual(set(product.collections.all()), {self.catacombs, self.crypt})
        self.assertEqual(len(self.stored_files()), 2)
        self.assertFalse(set(self.stored_files()) & set(old_files))
        self.assertEqual((StlModel.objects.count(), Product.objects.count(), Component.objects.count()), (1, 1, 1))

    def test_unreadable_and_empty_files_leave_the_model_untouched(self):
        """Сценарий: заменить STL нечитаемым файлом или файлом без геометрии."""
        model, _, _ = self.linked()
        before = self.snapshot(model)
        for data in (b"not an stl", EMPTY_STL):
            with self.subTest(data[:10]), self.assertRaises(LibraryError):
                self.replace(model, data)
        self.assertEqual(self.snapshot(model), before)

    def test_missing_preview_or_failed_save_leaves_the_model_untouched(self):
        model = self.import_model()
        before = self.snapshot(model)
        with self.assertRaises(LibraryError):
            self.replace(model, preview_png=b"")
        with mock.patch.object(StlModel, "save", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                self.replace(model)
        with self.assertRaises(LibraryError):
            self.replace(model, properties=dict(name=" "))
        self.assertEqual(self.snapshot(model), before)

    def test_twin_model_keeps_its_own_file(self):
        first = self.import_model()
        twin = self.import_model(name="Копия", allow_duplicate=True)
        self.replace(first)
        self.assertEqual(stored(StlModel.objects.get(pk=twin.pk)), box_stl())
        self.assertEqual(len(self.stored_files()), 4)


class DeleteTests(CardCase):
    def test_referenced_model_cannot_be_deleted(self):
        """Сценарий: удалить модель, на которую ссылаются изделие и компонент."""
        model = self.import_model(name="Общая")
        product = self.product(model)
        component = services.create_component(source=ModelSource(model_id=model.pk), name="Люк")
        before = self.snapshot(model)

        with self.assertRaises(LibraryError) as blocked:
            services.delete_model(model.pk)

        self.assertEqual(blocked.exception.dependencies, ["Изделие «Плита»", "Компонент «Люк»"])
        self.assertEqual(self.snapshot(model), before)
        self.assertEqual(Product.objects.get().model, model)
        self.assertEqual(Component.objects.get().model, model)
        return model, product, component

    def test_model_is_deleted_after_its_product_and_component(self):
        """Сценарий: удалить изделие и компонент, затем ту же модель."""
        model, product, component = self.test_referenced_model_cannot_be_deleted()
        other = self.import_model(NEW_STL, name="Другая")

        services.delete_product(product.pk)
        services.delete_component(component.pk)
        self.assertTrue(StlModel.objects.filter(pk=model.pk).exists())
        self.assertFalse(services.model_usage(model.pk))
        self.assertEqual(len(self.stored_files()), 4)

        services.delete_model(model.pk)
        self.assertEqual(list(StlModel.objects.all()), [other])
        self.assertEqual(sorted(self.stored_files()), sorted([other.stl.name[4:], other.preview.name[9:]]))

    def test_deleting_product_removes_only_its_links(self):
        product = self.product(collection_ids=[self.catacombs.pk, self.crypt.pk])
        model = product.model

        services.delete_product(product.pk)

        self.assertFalse(Product.objects.exists())
        self.assertFalse(self.catacombs.products.exists())
        self.assertEqual(StlModel.objects.get(), model)
        self.assertEqual(len(self.stored_files()), 2)

    def test_missing_records_raise_does_not_exist(self):
        for delete, entity in (
            (services.delete_model, StlModel),
            (services.delete_product, Product),
            (services.delete_component, Component),
        ):
            with self.assertRaises(entity.DoesNotExist):
                delete(999)


class ProductCardTests(CardCase):
    def test_card_is_a_window_over_the_list_of_its_type(self):
        product = self.product(name="Каменная кладка", collection_ids=[self.crypt.pk])
        model = product.model
        card = self.card(product)

        catalog = reverse("library:catalog")
        self.assertContains(card, '<dialog id="resource-dialog"')
        self.assertContains(card, '<h2 id="resource-title">Изделие</h2>')
        self.assertContains(card, f'id="resource-close" href="{catalog}?type=products"')
        self.assertContains(card, f'href="{catalog}?type=products" class="on"')
        self.assertContains(card, "resource.js")
        self.assertNotContains(card, "import.js")
        self.assertNotContains(card, 'id="import-dialog"')
        self.assertContains(card, 'value="Каменная кладка"')
        self.assertNotContains(card, "technical_group_id")
        self.assertContains(card, f'name="collections" value="{self.crypt.pk}" checked')
        self.assertContains(card, 'data-confirm="collection-picker"')
        for collection in (self.crypt, self.catacombs):
            self.assertContains(card, f'data-remove-collection="{collection.name}" data-confirm="unlink-collection-dialog"')
        unlink = card.content.decode().split('<dialog id="unlink-collection-dialog"', 1)[1].split("</dialog>", 1)[0]
        self.assertIn("data-confirm-removal", unlink)
        self.assertIn("data-close autofocus", unlink)
        self.assertContains(card, '<summary><h3 class="caption">Коллекции</h3></summary>')
        self.assertContains(card, f'?mode=view&amp;id={self.crypt.pk}"')
        self.assertContains(card, 'aria-label="Поиск коллекции по названию"')
        self.assertContains(card, f'data-pick-collection="{self.catacombs.pk}"')
        picker = card.content.decode().split('<dialog id="collection-picker"', 1)[1].split("</dialog>", 1)[0]
        self.assertNotIn('type="checkbox"', picker)
        self.assertNotContains(card, f'<option value="{self.catacombs.pk}">Катакомбы')
        self.assertContains(card, '<dd class="file-row">Каменная кладка')
        self.assertContains(card, f'href="{model.get_absolute_url()}" title="Открыть карточку модели"')
        self.assertContains(card, 'data-confirm="unlink-model-dialog"')
        self.assertContains(card, 'id="unlink-model-dialog"')
        self.assertNotContains(card, "floor.stl")
        self.assertContains(card, "49,8 × 49,8 × 5 мм")
        self.assertContains(card, f'data-model="{model.viewer_url}"')
        self.assertContains(card, 'data-pick-open="model"')
        self.assertNotContains(card, 'data-upload-slot="model"')
        self.assertContains(card, 'id="picker-dialog"')
        self.assertContains(card, 'id="link-dialog"')
        for text in ("remove_cutter", 'data-pick-open="cutter"', "size_", 'id="resource-stl"'):
            self.assertNotContains(card, text)

    def test_open_collection_after_successful_save_only(self):
        product = self.product(collection_ids=[self.crypt.pk])
        target = reverse("library:admin_collections") + f"?mode=view&id={self.crypt.pk}&back={product.get_absolute_url()}"
        fields = dict(next=target, collections=[self.crypt.pk])
        self.assertContains(self.post(product, "update", name="", **fields), 'id="resource-dialog"')
        self.assertRedirects(self.post(product, "update", name="Пол", **fields), target)
        card = self.client.get(target)
        self.assertContains(card, f'data-record-close href="{product.get_absolute_url()}" hx-boost="false"')
        self.assertNotContains(card, 'target="_blank"')
        external = self.post(product, "update", name="Пол", next="//example.org/")
        self.assertRedirects(external, product.get_absolute_url())

    def test_empty_collection_list_is_hidden_but_picker_is_available(self):
        card = self.card(self.product())
        self.assertContains(card, 'id="product-collections" open hidden')
        self.assertContains(card, 'data-confirm="collection-picker">')

    def test_collection_picker_available_without_any_collections(self):
        from library.models import Collection

        Collection.objects.all().delete()
        card = self.card(self.product())
        self.assertContains(card, 'data-confirm="collection-picker">')
        self.assertContains(card, '<dialog id="collection-picker"')

    def test_update_saves_and_returns_to_the_card_or_to_the_list(self):
        product = self.product()
        fields = dict(name="Новое имя", collections=[self.crypt.pk])
        response = self.post(product, "update", description="Текст", **fields)
        self.assertRedirects(response, product.get_absolute_url())
        product.refresh_from_db()
        self.assertEqual((product.name, product.description), ("Новое имя", "Текст"))
        self.assertEqual(list(product.collections.all()), [self.crypt])
        self.assertEqual(product.model.name, "Плита")

        closing = self.post(product, "update", then="close", **fields)
        self.assertRedirects(closing, reverse("library:catalog") + "?type=products")

    def test_autosave_product_properties_and_collections(self):
        product = self.product()
        self.assertNotContains(self.card(product), "Сохранить")
        fields = {"action": "update", "name": "Пол", "collections": [self.crypt.pk]}
        headers = {"X-Autosave": "1"}
        url = product.get_absolute_url()
        self.assertEqual(self.client.post(url, fields, headers=headers).status_code, 204)
        fields["collections"] = [999]
        fields["name"] = "Черновик"
        self.assertEqual(self.client.post(url, fields, headers=headers).status_code, 422)
        product.refresh_from_db()
        self.assertEqual(product.name, "Пол")
        self.assertEqual(product.collections.get(), self.crypt)

    def test_missing_collection_keeps_draft(self):
        product = self.product(collection_ids=[self.crypt.pk])
        response = self.post(product, "update", name="Черновик имени", collections=[999])
        self.assertContains(response, "Выбранная коллекция не найдена")
        self.assertContains(response, 'value="Черновик имени"')
        self.assertContains(response, 'data-autosave')
        self.assertEqual(product.collections.get(), self.crypt)

    def test_model_is_changed_from_catalog_and_by_upload(self):
        """Сценарий: в карточке изделия выбрать другую модель из каталога, затем загрузить файл."""
        product = self.product(collection_ids=[self.crypt.pk])
        first = product.model
        other = self.import_model(NEW_STL, name="Другой пол")

        response = self.post(product, "set_link", slot="model", model_id=other.pk)
        self.assertRedirects(response, product.get_absolute_url())
        self.assertEqual(Product.objects.get().model, other)
        self.assertContains(self.card(product), "30 × 20 × 4 мм")

        new_stl = box_stl(extents=(10, 10, 3))
        check = self.client.post(
            reverse("library:link_check"),
            {"slot": "model", "stl": SimpleUploadedFile("new.stl", new_stl)},
        )
        self.assertContains(check, "10 × 10 × 3 мм")
        self.assertContains(check, "Прежняя модель останется в каталоге")
        self.post(
            product, "set_link", slot="model",
            stl=SimpleUploadedFile("new.stl", new_stl), preview=SimpleUploadedFile("p.png", PNG),
        )
        product = Product.objects.get()
        self.assertEqual(stored(product.model), new_stl)
        self.assertEqual(list(product.collections.all()), [self.crypt])
        self.assertEqual(set(StlModel.objects.all()), {first, other, product.model})

    def test_upload_check_shows_rejections_warnings_and_duplicates(self):
        product = self.product()
        url = reverse("library:link_check")

        def check(data, **fields):
            return self.client.post(url, {"stl": SimpleUploadedFile("new.stl", data), **fields})

        rejected = check(b"not an stl")
        self.assertContains(rejected, "не удалось прочитать")
        self.assertContains(rejected, "data-rejected")
        self.assertContains(self.client.post(url, {}), "Выберите файл STL")
        self.assertContains(check(problem_stl("open_surface")), "Поверхность не замкнута")
        copy = check(box_stl(), slot="model")
        self.assertContains(copy, "уже есть в библиотеке")
        self.assertContains(copy, f'data-use-model="{product.model_id}" data-slot="model"')
        self.assertContains(copy, 'name="allow_duplicate" value="1"')

    def test_refused_model_change_shows_reason_and_keeps_the_model(self):
        product = self.product()
        model = product.model
        for fields in ({}, {"model_id": 999}, {"stl": SimpleUploadedFile("bad.stl", b"not an stl")}):
            response = self.post(product, "set_link", slot="model", **fields)
            self.assertContains(response, "Ресурс не изменён.")
        self.assertEqual(Product.objects.get().model, model)
        self.assertEqual(StlModel.objects.count(), 1)

    def test_delete_asks_first_and_cancel_keeps_the_product(self):
        """Сценарий: отменить удаление изделия, затем повторить и подтвердить."""
        product = self.product(collection_ids=[self.catacombs.pk, self.crypt.pk])
        model = product.model

        card = self.card(product)
        self.assertContains(card, 'data-confirm="delete-dialog"')
        self.assertContains(card, 'aria-labelledby="delete-title">')
        self.assertContains(card, "останется в каталоге")
        asking = self.card(product, mode="delete")
        self.assertContains(asking, 'aria-labelledby="delete-title" data-open>')
        # «Отмена» закрывает окно, запроса на сервер нет.
        self.assertContains(asking, "data-close autofocus>")
        self.assertTrue(Product.objects.filter(pk=product.pk).exists())
        self.assertEqual(self.card(product).status_code, 200)

        response = self.post(product, "delete")
        self.assertRedirects(response, reverse("library:catalog") + "?type=products")
        self.assertFalse(Product.objects.exists())
        self.assertFalse(self.catacombs.products.exists() or self.crypt.products.exists())
        self.assertEqual(self.card(product).status_code, 404)
        self.assertEqual(StlModel.objects.get(), model)
        self.assertNotContains(self.card(model), "Использование")

    def test_unlink_from_product_card(self):
        product = self.product()
        model = product.model
        self.assertRedirects(self.post(product, "remove_model", model_id=model.pk), product.get_absolute_url())
        product.refresh_from_db()
        self.assertIsNone(product.model_id)
        self.assertContains(self.card(product), "Модели нет.")
        self.assertEqual(self.card(model).status_code, 200)

    def test_unknown_action_and_missing_product(self):
        product = self.product()
        for action in ("explode", "remove_cutter", "remove_model"):
            self.assertEqual(self.post(product, action).status_code, 400)
        missing = reverse("library:product_detail", args=[999])
        self.assertEqual(self.client.get(missing).status_code, 404)
        # Идентификаторы у типов свои: номер модели не открывает изделие.
        spare = self.import_model(NEW_STL)
        self.assertNotEqual(spare.pk, product.pk)
        self.assertEqual(
            self.client.get(reverse("library:product_detail", args=[spare.pk])).status_code, 404
        )


class ModelCardTests(CardCase):
    def replace_check(self, model, data, name="new.stl"):
        return self.client.post(
            reverse("library:model_replace_check", args=[model.pk]),
            {"stl": SimpleUploadedFile(name, data)},
        )

    def test_card_edits_properties_and_lists_usage(self):
        model = self.import_model(name="Пол", stl_name="floor.stl")
        product = self.product(model, name="Кладка")
        part_of = services.create_component(source=ModelSource(model_id=model.pk), name="Люк", description="Стальной")
        other = self.import_model(NEW_STL, name="Деталь")
        cutter_of = services.create_component(
            source=ModelSource(model_id=other.pk), cutter_source=ModelSource(model_id=model.pk), name="Рамка"
        )

        card = self.card(model)
        self.assertContains(card, '<h2 id="resource-title">Модель</h2>')
        self.assertContains(card, 'id="resource-stl"')
        self.assertContains(card, reverse("library:model_download", args=[model.pk]))
        self.assertNotContains(card, "Использование")
        self.assertContains(card, '<details class="usage-section" open>', count=2)
        self.assertContains(card, '<summary><h3 class="caption">Компоненты</h3></summary>')
        self.assertContains(card, '<summary><h3 class="caption">Изделия</h3></summary>')
        self.assertContains(card, 'class="usage-item"', count=3)
        self.assertContains(card, "<dt>Описание</dt>", count=1)
        for value in ("Кладка", "Люк", "Рамка", "Стальной"):
            self.assertContains(card, f"<dd>{value}</dd>")
        self.assertContains(card, f'href="{product.get_absolute_url()}" title="Открыть карточку изделия"')
        self.assertContains(card, f'<a data-related-card class="button with-icon" href="{part_of.get_absolute_url()}" title="Открыть карточку компонента">')
        self.assertNotContains(card, f'<a class="link" href="{part_of.get_absolute_url()}"')
        self.assertContains(card, f'<button form="unlink-component-{part_of.pk}"')
        self.assertContains(card, f'form="unlink-component-{cutter_of.pk}"')
        self.assertContains(card, 'value="unlink_component_cutter"')
        self.assertContains(card, "Отвязать модель выреза «Пол» от компонента «Рамка»?</h2>")
        self.assertContains(card, f'href="{cutter_of.get_absolute_url()}" title="Открыть карточку компонента"')
        for text in ('id="picker-dialog"', 'id="link-dialog"', "technical_group_id"):
            self.assertNotContains(card, text)

        response = self.post(model, "update", name="Пол, файл", description="STL")
        self.assertRedirects(response, model.get_absolute_url())
        model.refresh_from_db()
        self.assertEqual((model.name, model.description), ("Пол, файл", "STL"))
        self.assertEqual(Product.objects.get().name, "Кладка")
        closing = self.post(model, "update", name="Пол", then="close")
        self.assertRedirects(closing, reverse("library:catalog") + "?type=models")
        self.assertContains(self.post(model, "update", name=" "), "Укажите название")

    def test_unlink_product_preserves_properties_and_allows_relinking(self):
        model = self.import_model()
        product = self.product(model, description="Пол", collection_ids=[self.crypt.pk])
        files = self.stored_files()
        card = self.card(model)
        self.assertContains(card, f'data-confirm="unlink-product-{product.pk}-dialog"')
        self.assertContains(card, 'value="unlink_product"')
        response = self.post(model, "unlink_product", product_id=product.pk)
        self.assertRedirects(response, model.get_absolute_url())
        product.refresh_from_db()
        self.assertIsNone(product.model)
        self.assertEqual((product.name, product.description), ("Плита", "Пол"))
        self.assertEqual(list(product.collections.all()), [self.crypt])
        self.assertEqual(self.stored_files(), files)
        self.assertFalse(services.model_usage(model.pk))
        self.assertContains(self.client.get(reverse("library:catalog"), {"type": "products"}), "Без модели")
        card = self.card(product)
        self.assertContains(card, "Модель изделия не выбрана.")
        self.assertContains(card, 'data-pick-open="model"', count=1)
        self.assertNotContains(card, 'data-upload-slot="model"')
        other = self.import_model(NEW_STL, name="Замена")
        self.post(product, "set_link", slot="model", model_id=other.pk)
        self.post(model, "unlink_product", product_id=product.pk)
        product.refresh_from_db()
        self.assertEqual(product.model, other)

    def test_usage_unlinks_only_the_selected_component_link(self):
        model = self.import_model(name="Пол", stl_name="floor.stl")
        part_of = services.create_component(source=ModelSource(model_id=model.pk), name="Люк")
        other = self.import_model(NEW_STL, name="Деталь")
        cutter_of = services.create_component(
            source=ModelSource(model_id=other.pk), cutter_source=ModelSource(model_id=model.pk), name="Рамка"
        )
        files = self.stored_files()

        # Чужая деталь, вырез и несуществующий компонент не трогаются.
        for component_id in (cutter_of.pk, 999, "", "x"):
            response = self.post(model, "unlink_component", component_id=component_id)
            self.assertRedirects(response, model.get_absolute_url())
        cutter_of.refresh_from_db()
        part_of.refresh_from_db()
        self.assertEqual((cutter_of.model, cutter_of.cutter, part_of.model), (other, model, model))

        self.assertRedirects(self.post(model, "unlink_component", component_id=part_of.pk), model.get_absolute_url())
        part_of.refresh_from_db()
        self.assertIsNone(part_of.model)
        card = self.card(model)
        self.assertNotContains(card, "Роль модели")
        self.assertContains(card, "<dd>Рамка</dd>")

        self.post(other, "unlink_component_cutter", component_id=cutter_of.pk)
        cutter_of.refresh_from_db()
        self.assertEqual(cutter_of.cutter, model)
        response = self.post(model, "unlink_component_cutter", component_id=cutter_of.pk)
        self.assertRedirects(response, model.get_absolute_url())
        cutter_of.refresh_from_db()
        self.assertEqual(cutter_of.model, other)
        self.assertIsNone(cutter_of.cutter)
        self.assertNotContains(self.card(model), '<h3 class="caption">Компоненты</h3>')
        self.assertEqual(self.stored_files(), files)

    def test_replacement_names_dependents_before_saving_and_refreshes_their_cards(self):
        """Сценарий: заменить STL модели, на которую ссылаются изделие из двух коллекций и компонент."""
        model = self.import_model(name="Общая")
        product = self.product(model, name="Кладка", collection_ids=[self.catacombs.pk, self.crypt.pk])
        component = services.create_component(source=ModelSource(model_id=model.pk), name="Люк")
        old_viewer_url = model.viewer_url

        check = self.replace_check(model, NEW_STL)
        self.assertContains(check, "30 × 20 × 4 мм")
        self.assertContains(check, "Изделие «Кладка»")
        self.assertContains(check, "Компонент «Люк»")
        self.assertContains(check, 'id="resource-file-facts" hx-swap-oob="innerHTML"')
        self.assertEqual(stored(StlModel.objects.get()), box_stl())

        response = self.post(
            model, "update", name="Общая",
            stl=SimpleUploadedFile("new.stl", NEW_STL), preview=SimpleUploadedFile("p.png", NEW_PNG),
        )
        self.assertRedirects(response, model.get_absolute_url())
        model.refresh_from_db()
        self.assertEqual(stored(model), NEW_STL)
        self.assertNotEqual(model.viewer_url, old_viewer_url)
        for resource in (Product.objects.get(pk=product.pk), Component.objects.get(pk=component.pk)):
            card = self.card(resource)
            self.assertContains(card, "30 × 20 × 4 мм")
            self.assertContains(card, model.viewer_url)
            self.assertContains(card, model.preview_url)
        self.assertEqual(set(Product.objects.get().collections.all()), {self.catacombs, self.crypt})
        preview = self.client.get(reverse("library:model_preview", args=[model.pk]))
        self.assertEqual(b"".join(preview.streaming_content), NEW_PNG)

    def test_check_tells_about_same_content_and_other_models(self):
        model = self.import_model()
        twin = self.import_model(name="Близнец", allow_duplicate=True)
        check = self.replace_check(model, box_stl())
        self.assertContains(check, "совпадает с текущим STL")
        self.assertContains(check, f'href="{twin.get_absolute_url()}"')
        self.assertNotContains(check, f'href="{model.get_absolute_url()}"')
        self.assertContains(self.replace_check(model, problem_stl("open_surface")), "Поверхность не замкнута")

    def test_rejected_files_show_reason_and_keep_everything(self):
        """Сценарий: заменить STL нечитаемым файлом или файлом без геометрии."""
        model = self.import_model()
        before = self.snapshot(model)
        for data, reason in ((b"not an stl", "не удалось прочитать"), (EMPTY_STL, "нет геометрии")):
            with self.subTest(reason):
                check = self.replace_check(model, data)
                self.assertContains(check, reason)
                self.assertContains(check, "data-rejected")
                self.assertContains(check, "model.stl")
                saved = self.post(
                    model, "update", name="Модель",
                    stl=SimpleUploadedFile("bad.stl", data), preview=SimpleUploadedFile("p.png", NEW_PNG),
                )
                self.assertContains(saved, reason)
        self.assertEqual(self.snapshot(model), before)
        card = self.card(model)
        self.assertContains(card, "49,8 × 49,8 × 5 мм")
        self.assertContains(card, model.preview_url)
        missing = self.client.post(reverse("library:model_replace_check", args=[model.pk]))
        self.assertContains(missing, "Выберите файл STL")

    def test_save_without_preview_or_with_bad_properties_keeps_the_old_file(self):
        model = self.import_model()
        before = self.snapshot(model)
        refused = self.post(model, "update", name="Модель", stl=SimpleUploadedFile("new.stl", NEW_STL))
        self.assertContains(refused, "Превью не получено")
        refused = self.post(
            model, "update", name=" ",
            stl=SimpleUploadedFile("new.stl", NEW_STL), preview=SimpleUploadedFile("p.png", NEW_PNG),
        )
        self.assertContains(refused, "Укажите название")
        self.assertEqual(self.snapshot(model), before)

    def test_referenced_model_shows_dependencies_instead_of_delete(self):
        """Сценарий: удалить модель, на которую ссылаются изделие и компонент."""
        model = self.import_model(name="Общая")
        self.product(model, name="Кладка")
        services.create_component(source=ModelSource(model_id=model.pk), name="Люк")
        before = self.snapshot(model)

        for response in (self.card(model, mode="delete"), self.post(model, "delete")):
            self.assertContains(response, 'aria-labelledby="delete-title" data-open>')
            self.assertContains(response, "<li>Изделие «Кладка»</li>")
            self.assertContains(response, "<li>Компонент «Люк»</li>")
            self.assertNotContains(response, 'name="action" value="delete"')
        self.assertEqual(self.snapshot(model), before)
        self.assertEqual((Product.objects.get().model, Component.objects.get().model), (model, model))

    def test_free_model_is_deleted_with_its_files_after_confirmation(self):
        """Сценарий: удалить изделие и компонент, затем удалить ту же модель."""
        model = self.import_model(name="Общая")
        product = self.product(model)
        component = services.create_component(source=ModelSource(model_id=model.pk), name="Люк")
        self.post(product, "delete")
        self.post(component, "delete")

        card = self.card(model)
        self.assertNotContains(card, "Использование")
        self.assertContains(card, 'name="action" value="delete"')
        self.assertEqual(len(self.stored_files()), 2)

        response = self.post(model, "delete")
        self.assertRedirects(response, reverse("library:catalog") + "?type=models")
        self.assertFalse(StlModel.objects.exists())
        self.assertEqual(self.stored_files(), [])
        self.assertEqual(self.card(model).status_code, 404)

    def test_card_without_preview_asks_browser_for_one(self):
        model = self.import_model()
        model.preview.delete(save=True)
        product = self.product(model)
        preview_url = reverse("library:model_preview", args=[model.pk])
        for resource in (model, product):
            self.assertContains(self.card(resource), f'data-preview-url="{preview_url}"')
        self.assertEqual(self.client.get(preview_url).status_code, 404)
        self.assertEqual(self.client.post(preview_url, {}).status_code, 400)

        sent = self.client.post(preview_url, {"preview": SimpleUploadedFile("p.png", NEW_PNG)})
        self.assertEqual(sent.status_code, 204)
        self.client.post(preview_url, {"preview": SimpleUploadedFile("p.png", PNG)})
        self.assertEqual(b"".join(self.client.get(preview_url).streaming_content), NEW_PNG)
        self.assertNotContains(self.card(model), "data-preview-url")

    def test_unknown_action_and_missing_model(self):
        model = self.import_model()
        for action in ("explode", "set_link", "remove_cutter"):
            self.assertEqual(self.post(model, action).status_code, 400)
        for name in ("model_detail", "model_file", "model_preview", "model_download"):
            self.assertEqual(self.client.get(reverse(f"library:{name}", args=[999])).status_code, 404)
