"""Per-database dispatch. A native failure retries this call and retires the extension."""

from __future__ import annotations

import importlib
import json
import os
import sys
from dataclasses import dataclass
from functools import cached_property

from . import decisions


@dataclass(frozen=True)
class Table:
    snapshot: str | dict | list
    compiled: object

    @cached_property
    def source(self) -> dict | list:
        # A failing native call must retry against the exact original table.
        return json.loads(self.snapshot) if isinstance(self.snapshot, str) else self.snapshot


class Execution:
    """Keep native tables scoped to one set of data, including during hot reload."""

    def __init__(self, use_rust: bool | None = None):
        self._module = None
        self._strict = use_rust is True
        if use_rust is False or (use_rust is None and os.getenv("ARAM_MAYHEM_ENGINE") == "python"):
            return
        try:
            module = importlib.import_module("backend.engine._pilot")
            if module.ABI != 1:
                raise ImportError("推荐内核版本不兼容")
            self._module = module
        except Exception:
            if self._strict:
                raise

    @property
    def name(self) -> str:
        return "rust" if self._module else "python"

    def prepare(self, kind: str, source: dict | list) -> Table:
        if module := self._module:
            try:
                snapshot = json.dumps(source, ensure_ascii=False, allow_nan=False)
                return Table(snapshot, module.prepare(kind, snapshot))
            except Exception:
                if self._strict:
                    raise
                self._module = None
        return Table(source, None)

    def call(self, function, *args):
        if module := self._module:
            try:
                native = getattr(module, function.__name__)
                if function is decisions.assess:
                    return native(args[0], sys.version_info >= (3, 12))
                if function is decisions.rank:
                    catalog, samples, state = args
                    return native(
                        catalog.compiled,
                        samples.compiled,
                        json.dumps(state, ensure_ascii=False, allow_nan=False),
                    )
                return native(*(a.compiled if isinstance(a, Table) else a for a in args))
            except Exception:
                if self._strict:
                    raise
                self._module = None
        return function(*(a.source if isinstance(a, Table) else a for a in args))
