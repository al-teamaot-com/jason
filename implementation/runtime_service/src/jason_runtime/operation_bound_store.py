"""Open an existing SQLite-backed store in the thread performing the operation.

Nested operations reuse only the current thread's explicitly bounded scope.
Every outer scope closes its connection; this does not disable SQLite ownership
checks or create a second persistence/approval implementation.
"""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from threading import local


class OperationBoundStore:
    def __init__(self, path, factory, methods):
        self.path = Path(path)
        self._factory = factory
        self._methods = frozenset(methods)
        self._local = local()

    @contextmanager
    def _open(self):
        current = getattr(self._local, "store", None)
        if current is not None:
            yield current
            return
        store = self._factory(self.path)
        self._local.store = store
        try:
            yield store
        finally:
            del self._local.store
            store.close()

    def __getattr__(self, name):
        if name not in self._methods:
            raise AttributeError(name)
        def call(*args, **kwargs):
            with self._open() as store:
                return getattr(store, name)(*args, **kwargs)
        return call
