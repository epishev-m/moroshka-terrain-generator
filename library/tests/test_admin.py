from django.test import TestCase
from django.urls import reverse

from library import services
from library.models import Collection, Component, Product, StlModel, Tag, TagGroup, TechnicalGroup

from .test_models import make_model, make_component, make_product

HTMX = {"HX-Request": "true"}


class AdminCase(TestCase):
    url_name = ""

    def get(self, mode="", pk=None, **extra):
        query = {"mode": mode, "id": pk} if mode else {}
        return self.client.get(reverse(self.url_name), query, **extra)

    def post(self, action, pk="", headers=None, **fields):
        data = {"action": action, "id": pk, **fields}
        return self.client.post(reverse(self.url_name), data, headers=headers)


class GroupAdminTests(AdminCase):
    url_name = "library:admin_groups"

    def test_create_redirects_and_htmx_gets_only_the_body(self):
        response = self.post("create", name="Стандарт", description="50 мм")
        self.assertRedirects(response, reverse(self.url_name))
        self.assertEqual(TechnicalGroup.objects.get().description, "50 мм")

        response = self.post("create", headers=HTMX, name="Компакт")
        self.assertContains(response, "Компакт")
        self.assertContains(response, 'id="admin-body"')
        self.assertNotContains(response, "<html")

    def test_empty_name_shows_error_and_keeps_input(self):
        response = self.post("create", name="  ", description="Черновик")
        self.assertContains(response, "Укажите название.")
        self.assertContains(response, ">Черновик</textarea>")
        self.assertContains(response, 'aria-labelledby="create-title" data-open>')
        self.assertFalse(TechnicalGroup.objects.exists())

    def test_list_links_to_card_and_add_button_opens_form(self):
        group = services.create_technical_group("Стандарт", "50 мм")
        listing = self.get()
        self.assertContains(listing, f'<a class="module" href="?mode=view&amp;id={group.pk}">')
        self.assertContains(listing, 'data-dialog="create-dialog"')
        self.assertContains(listing, '<dialog id="create-dialog" class="window small" aria-labelledby="create-title">')
        self.assertContains(listing, 'name="action" value="create"')

        opened = self.client.get(reverse(self.url_name), {"mode": "create"})
        self.assertContains(opened, 'aria-labelledby="create-title" data-open>')
        self.assertContains(opened, f'<a class="module" href="?mode=view&amp;id={group.pk}">')
        card = self.get("view", group.pk)
        self.assertContains(card, f"<dt>ID</dt><dd>{group.pk}</dd>")
        self.assertContains(card, f"?mode=edit&amp;id={group.pk}")
        self.assertContains(card, f"?mode=delete&amp;id={group.pk}")

    def test_edit_form_and_update(self):
        group = services.create_technical_group("Стандарт")
        self.assertContains(self.get("edit", group.pk), 'value="Стандарт"')

        self.post("update", group.pk, name="Компакт", description="Малые")
        group.refresh_from_db()
        self.assertEqual((group.name, group.description), ("Компакт", "Малые"))

    def test_delete_shows_dependencies_and_is_blocked(self):
        """Сценарий: сервис показывает список зависимостей, группа сохраняется."""
        group = services.create_technical_group("Стандарт")
        services.create_collection("Катакомбы", group.pk)
        make_product("Каменная кладка", group)

        for response in (self.get("delete", group.pk), self.post("delete", group.pk)):
            self.assertContains(response, "Коллекция «Катакомбы»")
            self.assertContains(response, "Изделие «Каменная кладка»")
            self.assertNotContains(response, 'value="delete"')
        self.assertTrue(TechnicalGroup.objects.filter(pk=group.pk).exists())

    def test_free_group_is_deleted_after_confirmation(self):
        group = services.create_technical_group("Стандарт")
        self.assertContains(self.get("delete", group.pk), 'value="delete"')
        self.assertTrue(TechnicalGroup.objects.exists())

        self.post("delete", group.pk)
        self.assertFalse(TechnicalGroup.objects.exists())

    def test_unknown_record_and_action(self):
        self.assertEqual(self.post("delete", 404).status_code, 404)
        self.assertEqual(self.post("explode").status_code, 400)


class CollectionAdminTests(AdminCase):
    url_name = "library:admin_collections"

    def setUp(self):
        self.standard = services.create_technical_group("Стандарт")
        self.compact = services.create_technical_group("Компакт")

    def test_create_requires_group(self):
        response = self.post("create", name="Катакомбы", technical_group_id="")
        self.assertContains(response, "Выберите группу.")
        self.assertContains(response, 'value="Катакомбы"')

        self.post("create", name="Катакомбы", technical_group_id=self.standard.pk)
        self.assertEqual(Collection.objects.get().technical_group, self.standard)

    def test_without_groups_form_is_replaced_by_hint(self):
        TechnicalGroup.objects.all().delete()
        response = self.get()
        self.assertContains(response, "создайте группу")
        self.assertNotContains(response, 'value="create"')

    def test_moving_non_empty_collection_is_blocked_with_form_kept(self):
        collection = services.create_collection("Катакомбы", self.standard.pk)
        make_product("Каменная кладка", self.standard, collections=[collection])

        response = self.post(
            "update", collection.pk, name="Катакомбы", technical_group_id=self.compact.pk
        )
        self.assertContains(response, "нельзя перенести")
        self.assertContains(response, f'<option value="{self.compact.pk}" selected>')
        collection.refresh_from_db()
        self.assertEqual(collection.technical_group, self.standard)

        self.assertContains(self.get("view", collection.pk), "Изделие «Каменная кладка»")

    def test_delete_asks_first_and_keeps_tiles(self):
        collection = services.create_collection("Катакомбы", self.standard.pk)
        tile = make_product(group=self.standard, collections=[collection])

        self.assertContains(self.get("delete", collection.pk), "Изделий в ней: 1")
        self.assertTrue(Collection.objects.exists())

        self.post("delete", collection.pk)
        self.assertFalse(Collection.objects.exists())
        self.assertTrue(Product.objects.filter(pk=tile.pk).exists())


class TagAdminTests(AdminCase):
    url_name = "library:admin_tags"

    def setUp(self):
        self.material = services.create_tag_group("Материал")
        self.condition = services.create_tag_group("Состояние")
        self.metal = services.create_tag("Металл", self.material.pk)

    def test_create_group_and_tags(self):
        self.post("create_group", name="Сеттинг")
        setting = TagGroup.objects.get(name="Сеттинг")
        self.post("create_tag", setting.pk, name="Фэнтези")
        self.assertEqual(setting.tags.get().name, "Фэнтези")

    def test_duplicate_tag_is_rejected_with_input_kept(self):
        response = self.post("create_tag", self.material.pk, name="металл")
        self.assertContains(response, "уже есть тег «металл»", count=1)
        self.assertContains(response, 'value="металл" aria-invalid="true" autofocus')
        self.assertContains(response, 'value="металл"')
        self.assertEqual(Tag.objects.count(), 1)

    def test_delete_tag_shows_usage_and_cancel_changes_nothing(self):
        """Сценарии: начать удаление тега и отменить, затем подтвердить."""
        group = services.create_technical_group("Стандарт")
        other = services.create_tag("Дерево", self.material.pk)
        resources = (make_product("Бронеплита", group), make_component("Ревизионный люк"), make_model("Заготовка"))
        for resource in resources:
            resource.tags.set([self.metal, other])

        response = self.get("delete_tag", self.metal.pk)
        self.assertContains(response, "Связанных ресурсов: 3")
        self.get()  # «Отмена» открывает страницу заново
        for resource in resources:
            self.assertIn(self.metal, resource.tags.all())

        usage = self.get("view_tag", self.metal.pk)
        for text in ("Изделие «Бронеплита»", "Компонент «Ревизионный люк»", "Модель «Заготовка»"):
            self.assertContains(usage, text)

        self.post("delete_tag", self.metal.pk)
        self.assertFalse(Tag.objects.filter(pk=self.metal.pk).exists())
        for resource in resources:
            self.assertEqual(list(resource.tags.all()), [other])
        self.assertEqual((Product.objects.count(), Component.objects.count()), (1, 1))
        self.assertEqual(StlModel.objects.count(), 3)

    def test_move_blocked_by_same_name_offers_rename(self):
        services.create_tag("Металл", self.condition.pk)
        response = self.post(
            "update_tag", self.metal.pk, name="Металл", group_id=self.condition.pk
        )
        self.assertContains(response, "Переименуйте переносимый тег")
        self.assertContains(response, f'<option value="{self.condition.pk}" selected>')
        self.metal.refresh_from_db()
        self.assertEqual(self.metal.group, self.material)

        self.post("update_tag", self.metal.pk, name="Сталь", group_id=self.condition.pk)
        self.metal.refresh_from_db()
        self.assertEqual((self.metal.name, self.metal.group), ("Сталь", self.condition))

    def test_group_with_tags_cannot_be_deleted(self):
        response = self.get("delete_group", self.material.pk)
        self.assertContains(response, "Удалить можно только пустую группу")
        self.assertNotContains(response, 'value="delete_group"')
        self.assertContains(self.post("delete_group", self.material.pk), "нельзя удалить")
        self.assertTrue(TagGroup.objects.filter(pk=self.material.pk).exists())

        self.post("delete_group", self.condition.pk)
        self.assertFalse(TagGroup.objects.filter(pk=self.condition.pk).exists())

    def test_rename_group(self):
        self.assertContains(self.get("edit_group", self.material.pk), 'value="Материал"')
        self.post("update_group", self.material.pk, name="Материалы")
        self.material.refresh_from_db()
        self.assertEqual(self.material.name, "Материалы")
