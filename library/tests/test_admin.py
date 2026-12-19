from django.test import TestCase
from django.urls import reverse

from library import services
from library.models import Collection, Product, TechnicalGroup

from .test_models import make_product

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

    def test_autosave_group(self):
        group = services.create_technical_group("Стандарт")
        card = self.get("view", group.pk)
        self.assertNotContains(card, "Сохранить")
        self.assertContains(self.get(), "Создать</button>")
        headers = {"X-Autosave": "1"}
        saved = self.post("update", group.pk, headers=headers, name="Пол")
        self.assertEqual(saved.status_code, 204)
        invalid = self.post("update", group.pk, headers=headers, name="")
        self.assertContains(invalid, "Укажите название.", status_code=422)
        group.refresh_from_db()
        self.assertEqual(group.name, "Пол")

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

    def test_unlink_keeps_products_and_group_draft(self):
        group = services.create_technical_group("Стандарт")
        other = services.create_technical_group("Компакт")
        collection = services.create_collection("Пещеры", group.pk)
        product = make_product(collections=[collection])
        response = self.post("unlink_collection", group.pk, headers=HTMX,
                             collection_id=collection.pk, name="Черновик", description="Текст")
        self.assertContains(response, "К группе пока не привязаны коллекции")
        self.assertContains(response, 'value="Черновик"')
        group.refresh_from_db()
        self.assertEqual(group.name, "Стандарт")
        collection.refresh_from_db()
        self.assertIsNone(collection.technical_group_id)
        product.refresh_from_db()
        self.assertEqual(product.collections.get(), collection)
        card = self.client.get(product.get_absolute_url())
        self.assertContains(card, '<dt>Название</dt><dd>Пещеры</dd>')
        self.assertContains(card, '<dt>Группа</dt><dd>Без группы</dd>')
        self.assertContains(card, f'<b>Пещеры</b><small>ID {collection.pk} · Без группы</small>')
        services.update_product(product.pk, name="Плита",
                                collection_ids=[collection.pk])
        self.assertEqual(product.collections.get(), collection)
        services.update_collection(collection.pk, "Пещеры", "", "Новое описание")
        services.update_collection(collection.pk, "Пещеры", other.pk)
        services.update_collection(collection.pk, "Пещеры", group.pk)
        with self.assertRaises(services.LibraryError):
            services.unlink_collection(other.pk, collection.pk)
        collection.refresh_from_db()
        self.assertEqual(collection.technical_group, group)

    def test_group_lists_only_its_collections(self):
        group = services.create_technical_group("Стандарт")
        other = services.create_technical_group("Компакт")
        self.assertContains(self.get("view", group.pk), "К группе пока не привязаны коллекции")
        collection = services.create_collection("Пещеры", group.pk, "Карстовые породы")
        services.create_collection("Скалы", group.pk)
        services.create_collection("Поля", other.pk)
        page = self.get("view", group.pk)
        self.assertNotContains(page, "Использование")
        self.assertContains(page, '<details class="file divided usage-section" open>')
        self.assertContains(page, '<summary><h3 class="caption">Коллекции</h3></summary>', html=True)
        self.assertContains(page, "Пещеры")
        self.assertContains(page, "Скалы")
        self.assertContains(page, "<dt>Описание</dt>", count=1)
        self.assertContains(page, "<dd>Карстовые породы</dd>")
        self.assertNotContains(page, "Поля")
        self.assertContains(page, f'{reverse("library:admin_collections")}?mode=view&amp;id={collection.pk}')
        self.assertContains(page, f'data-dialog="unlink-{collection.pk}"')

    def test_list_links_to_card_and_add_button_opens_form(self):
        group = services.create_technical_group("Стандарт", "50 мм")
        listing = self.get()
        self.assertContains(listing, f'<a class="card" href="?mode=view&amp;id={group.pk}">')
        self.assertContains(listing, 'data-dialog="create-dialog"')
        self.assertContains(listing, '<dialog id="create-dialog" class="window" aria-labelledby="create-title">')
        self.assertContains(listing, 'name="action" value="create"')

        opened = self.client.get(reverse(self.url_name), {"mode": "create"})
        self.assertContains(opened, 'aria-labelledby="create-title" data-open>')
        self.assertContains(opened, f'<a class="card" href="?mode=view&amp;id={group.pk}">')
        card = self.get("view", group.pk)
        self.assertContains(card, 'data-autosave')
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
        make_product("Каменная кладка")

        for response in (self.get("delete", group.pk), self.post("delete", group.pk)):
            self.assertContains(response, "Коллекция «Катакомбы»")
            self.assertNotContains(response, "Изделие «Каменная кладка»")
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

    def test_group_block_and_unlink_from_collection(self):
        group = services.create_technical_group("Север", "Каменные плиты")
        collection = services.create_collection("Пещеры", group.pk)
        product = make_product(collections=[collection])
        page = self.get("view", collection.pk)
        self.assertContains(page, 'id="directory-group-title">Группа</h3>')
        self.assertContains(page, "<dd>Каменные плиты</dd>")
        self.assertContains(page, f'{reverse("library:admin_groups")}?mode=view&amp;id={group.pk}')
        self.assertNotContains(page, '<select name="technical_group_id"')
        self.assertContains(page, f'data-dialog="unlink-{group.pk}"')
        page = self.post("unlink_collection", collection.pk, headers=HTMX, group_id=group.pk)
        self.assertContains(page, '<select name="technical_group_id"')
        self.assertNotContains(page, "Каменные плиты")
        collection.refresh_from_db()
        self.assertIsNone(collection.technical_group_id)
        self.assertEqual(product.collections.get(), collection)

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

    def test_moving_non_empty_collection_keeps_products(self):
        collection = services.create_collection("Катакомбы", self.standard.pk)
        make_product("Каменная кладка", collections=[collection])

        response = self.post(
            "update", collection.pk, name="Катакомбы", technical_group_id=self.compact.pk
        )
        collection.refresh_from_db()
        self.assertEqual(collection.technical_group, self.compact)
        self.assertContains(self.get("view", collection.pk), "Изделие «Каменная кладка»")

    def test_delete_asks_first_and_keeps_tiles(self):
        collection = services.create_collection("Катакомбы", self.standard.pk)
        tile = make_product(collections=[collection])

        self.assertContains(self.get("delete", collection.pk), "Удалить коллекцию «Катакомбы»?</h2>")
        self.assertTrue(Collection.objects.exists())

        self.post("delete", collection.pk)
        self.assertFalse(Collection.objects.exists())
        self.assertTrue(Product.objects.filter(pk=tile.pk).exists())


class DirectorySearchTests(TestCase):
    def test_directory_cards_show_one_matching_preview_and_fallback(self):
        group = services.create_technical_group("Север")
        other = services.create_technical_group("Юг")
        collection = services.create_collection("Лес", group.pk)
        services.create_collection("Поле", other.pk)
        for name in ("Блок", "Арка"):
            product = make_product(name, collections=[collection])
            product.model.preview = "previews/test.png"
            product.model.save(update_fields=["preview"])
        for route in ("admin_groups", "admin_collections"):
            page = self.client.get(reverse("library:" + route))
            self.assertContains(page, '<div class="art">', count=2)
            self.assertContains(page, f'src="{product.model.preview_url}"', count=1)
            self.assertContains(page, 'loading="lazy"', count=1)
            self.assertContains(page, '<span class="chip">Изделий: 2</span>')

    def test_search_and_open_record(self):
        group = services.create_technical_group("Север")
        other = services.create_technical_group("Юг")
        collection = services.create_collection("Северный лес", group.pk)
        services.create_collection("Поля", other.pk)
        for route, record in (("admin_groups", group), ("admin_collections", collection)):
            url = reverse("library:" + route)
            response = self.client.get(url, {"q": "СЕВ"}, headers=HTMX)
            self.assertNotContains(response, "Сбросить")
            self.assertContains(response, "Найдено 1")
            self.assertContains(response, record.name)
            self.assertContains(response, f"?mode=view&amp;id={record.pk}&amp;q=")
            card = self.client.get(url, {"mode": "view", "id": record.pk, "q": "СЕВ"})
            self.assertContains(card, 'aria-labelledby="record-title" data-open')
            self.assertNotContains(card, "<dt>ID</dt>")
            self.assertContains(card, 'data-record-close href="' + url + '?q=')
            self.assertContains(self.client.get(url, {"q": "zzz"}), "Ничего не найдено")
