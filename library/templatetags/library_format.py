from django import template

register = template.Library()


@register.filter
def mm(value):
    """49.79999923 → «49,8». Координаты STL хранятся в float32, отсюда хвосты."""
    return f"{value:.2f}".rstrip("0").rstrip(".").replace(".", ",")
