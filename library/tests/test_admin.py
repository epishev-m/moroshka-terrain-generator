from django.test import TestCase
from django.urls import reverse

from library import services
from library.models import Collection, Product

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


class CollectionAdminTests(AdminCase):
    url_name = "library:admin_collections"

    def test_autosave_collection(self):
        collection = services.create_collection("Стандарт")
        card = self.get("view", collection.pk)
        self.assertNotContains(card, "Сохранить")
        self.assertContains(self.get(), "Создать</button>")
        headers = {"X-Autosave": "1"}
        saved = self.post("update", collection.pk, headers=headers, name="Пол")
        self.assertEqual(saved.status_code, 204)
        invalid = self.post("update", collection.pk, headers=headers, name="")
        self.assertContains(invalid, "Укажите название.", status_code=422)
        collection.refresh_from_db()
        self.assertEqual(collection.name, "Пол")

    def test_create_redirects_and_htmx_gets_only_the_body(self):
        response = self.post("create", name="Стандарт", description="50 мм")
        self.assertRedirects(response, reverse(self.url_name))
        self.assertEqual(Collection.objects.get().description, "50 мм")

        response = self.post("create", headers=HTMX, name="Компакт")
        self.assertContains(response, "Компакт")
        self.assertContains(response, 'id="admin-body"')
        self.assertNotContains(response, "<html")

    def test_empty_name_shows_error_and_keeps_input(self):
        response = self.post("create", name="  ", description="Черновик")
        self.assertContains(response, "Укажите название.")
        self.assertContains(response, ">Черновик</textarea>")
        self.assertContains(response, 'aria-labelledby="create-title" data-open>')
        self.assertFalse(Collection.objects.exists())

    def test_list_links_to_card_and_add_button_opens_form(self):
        collection = services.create_collection("Стандарт", "50 мм")
        listing = self.get()
        self.assertContains(listing, f'<a class="card" href="?mode=view&amp;id={collection.pk}">')
        self.assertContains(listing, 'data-dialog="create-dialog"')
        self.assertContains(listing, '<dialog id="create-dialog" class="window" aria-labelledby="create-title">')
        self.assertContains(listing, 'name="action" value="create"')

        opened = self.client.get(reverse(self.url_name), {"mode": "create"})
        self.assertContains(opened, 'aria-labelledby="create-title" data-open>')
        self.assertContains(opened, f'<a class="card" href="?mode=view&amp;id={collection.pk}">')
        card = self.get("view", collection.pk)
        self.assertContains(card, 'data-autosave')
        self.assertContains(card, f"?mode=delete&amp;id={collection.pk}")

    def test_edit_form_and_update(self):
        collection = services.create_collection("Стандарт")
        self.assertContains(self.get("edit", collection.pk), 'value="Стандарт"')

        self.post("update", collection.pk, name="Компакт", description="Малые")
        collection.refresh_from_db()
        self.assertEqual((collection.name, collection.description), ("Компакт", "Малые"))

    def test_unknown_record_and_action(self):
        self.assertEqual(self.post("delete", 404).status_code, 404)
        self.assertEqual(self.post("explode").status_code, 400)

    def test_edit_keeps_products(self):
        collection = services.create_collection("Катакомбы")
        make_product("Каменная кладка", collections=[collection])

        self.post(
            "update", collection.pk, name="Катакомбы", description="Новое"
        )
        collection.refresh_from_db()
        self.assertEqual(collection.description, "Новое")
        card = self.get("view", collection.pk)
        self.assertNotContains(card, "Использование")
        self.assertContains(card, '<details class="usage-section" open>')
        self.assertContains(card, '<summary><h3 class="caption">Изделия</h3></summary>')
        self.assertContains(card, "<dd>Каменная кладка</dd>")

    def test_unlink_product_keeps_other_collections(self):
        collection = services.create_collection("Лес")
        other = services.create_collection("Поле")
        product = make_product(collections=[collection, other])
        card = self.get("view", collection.pk)
        self.assertContains(card, f'href="{product.get_absolute_url()}"')
        self.assertContains(card, f'data-dialog="unlink-product-{product.pk}-dialog"')
        self.assertContains(card, f'Отвязать изделие «{product.name}» от коллекции «Лес»?')
        url = card.wsgi_request.get_full_path()
        response = self.post("unlink_product", collection.pk, headers=HTMX, product_id=product.pk, next=url)
        self.assertEqual(response["HX-Redirect"], url)
        self.assertEqual(list(product.collections.all()), [other])
        self.assertNotContains(self.client.get(url), 'class="usage-section"')

    def test_delete_asks_first_and_keeps_tiles(self):
        collection = services.create_collection("Катакомбы")
        tile = make_product(collections=[collection])

        self.assertContains(self.get("delete", collection.pk), "Удалить коллекцию «Катакомбы»?</h2>")
        self.assertTrue(Collection.objects.exists())

        self.post("delete", collection.pk)
        self.assertFalse(Collection.objects.exists())
        self.assertTrue(Product.objects.filter(pk=tile.pk).exists())


class DirectorySearchTests(TestCase):
    def test_directory_cards_show_one_matching_preview_and_fallback(self):
        collection = services.create_collection("Лес")
        services.create_collection("Поле")
        for name in ("Блок", "Арка"):
            product = make_product(name, collections=[collection])
            product.model.preview = "previews/test.png"
            product.model.save(update_fields=["preview"])
        page = self.client.get(reverse("library:admin_collections"))
        self.assertContains(page, '<div class="art">', count=2)
        self.assertContains(page, f'src="{product.model.preview_url}"', count=1)
        self.assertContains(page, 'loading="lazy"', count=1)
        self.assertContains(page, '<span class="chip">Изделий: 2</span>')

    def test_search_and_open_record(self):
        collection = services.create_collection("Северный лес")
        services.create_collection("Поля")
        url = reverse("library:admin_collections")
        response = self.client.get(url, {"q": "СЕВ"}, headers=HTMX)
        self.assertNotContains(response, "Сбросить")
        self.assertContains(response, "Найдено 1")
        self.assertContains(response, collection.name)
        self.assertContains(response, f"?mode=view&amp;id={collection.pk}&amp;q=")
        card = self.client.get(url, {"mode": "view", "id": collection.pk, "q": "СЕВ"})
        self.assertContains(card, 'aria-labelledby="record-title" data-open')
        self.assertNotContains(card, "<dt>ID</dt>")
        self.assertContains(card, 'data-record-close href="' + url + '?q=')
        self.assertContains(self.client.get(url, {"q": "zzz"}), "Ничего не найдено")
