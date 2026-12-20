"""Файлы результатов операций в хранилище: кэш расчёта по ключу."""

import logging
import threading
from collections import Counter
from contextlib import contextmanager

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage

from .models import NodeState

logger = logging.getLogger(__name__)

# Расчёты идут потоками одного процесса (ADR 0001), поэтому хватает замка в памяти.
_lock = threading.Lock()
_held = Counter()


def path(output):
    return f"editor/results/{output}.stl"


def exists(output):
    return not output or default_storage.exists(path(output))


def open_file(output):
    return default_storage.open(path(output), "rb")


def read(output):
    if not output:
        return None
    with open_file(output) as file:
        return file.read()


def store(output, stl_bytes):
    target = path(output)
    if default_storage.exists(target):
        default_storage.delete(target)
    default_storage.save(target, ContentFile(stl_bytes))


@contextmanager
def holding(*outputs):
    """Не дать discard удалить файлы, пока расчёт не записал состояние, которое на них ссылается.

    Удержавший сам вызывает discard после выхода: пропущенный файл без ссылок иначе останется.
    """
    with _lock:
        _held.update(outputs)
    try:
        yield
    finally:
        with _lock:
            _held.subtract(outputs)
            for output in outputs:
                if not _held[output]:
                    del _held[output]


def discard(outputs):
    """Удалить файлы результатов, на которые не ссылается ни одна нода ни одного флоу."""
    with _lock:
        outputs = set(outputs) - {""} - set(_held)
        used = set(NodeState.objects.filter(output__in=outputs).values_list("output", flat=True))
        for output in outputs - used:
            try:
                default_storage.delete(path(output))
            except OSError:
                # Файл может быть открыт просмотром: кэш переживёт лишний файл.
                logger.warning("Результат %s не удалён", output, exc_info=True)
