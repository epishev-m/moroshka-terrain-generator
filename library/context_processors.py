from .models import CatalogType


def nav(request):
    from .views import ADMIN_SECTIONS

    return {"nav_types": CatalogType.choices, "nav_sections": ADMIN_SECTIONS}
