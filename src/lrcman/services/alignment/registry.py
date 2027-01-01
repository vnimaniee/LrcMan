"""Registry of interchangeable word alignment engines."""

from __future__ import annotations

from collections.abc import Iterable

from lrcman.services.alignment.base import AlignmentEngine
from lrcman.services.alignment.vocalrc import VocaLrcEngine


class AlignmentEngineRegistry:
    """Stores alignment engines; the first registered one is the default."""

    def __init__(self, engines: Iterable[AlignmentEngine] = ()) -> None:
        self._engines: dict[str, AlignmentEngine] = {}
        for engine in engines:
            self.register(engine)

    def register(self, engine: AlignmentEngine) -> None:
        """Register an engine instance using its unique engine_id."""
        engine_id = engine.engine_id.strip()
        if not engine_id:
            raise ValueError("Engine must define a non-empty engine_id.")
        if engine_id in self._engines:
            raise ValueError(f"Engine '{engine_id}' is already registered.")
        self._engines[engine_id] = engine

    def list_engines(self) -> list[AlignmentEngine]:
        """Return all engines in registration order."""
        return list(self._engines.values())

    def resolve(self, engine_id: str) -> AlignmentEngine:
        """Return the requested engine, or the default one if it is unknown."""
        engine = self._engines.get(engine_id)
        if engine is not None:
            return engine
        if not self._engines:
            raise LookupError("No alignment engine is registered.")
        return next(iter(self._engines.values()))


def create_default_engine_registry() -> AlignmentEngineRegistry:
    """Create a registry with the built-in engines, the default one first."""
    return AlignmentEngineRegistry([VocaLrcEngine()])
