"""Owned service bindings and reactive dependency resolution (isolated service slots)."""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .errors import CordisError
from .scope import ScopeLabel, _config

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from .context import Context
    from .effects import Effect
    from .fiber import Fiber


def _name(name: object) -> str:
    if not isinstance(name, str) or not name:
        raise TypeError("service names must be nonempty strings")
    return name


def normalize_inject(declaration: object) -> dict[str, Mapping[str, object] | None]:
    """Copy ordered dependencies and optional per-service intercept mappings."""
    if declaration is None:
        return {}
    if isinstance(declaration, Mapping):
        return {
            _name(name): None if value is None else _config(value)
            for name, value in declaration.items()
        }
    if isinstance(declaration, (list, tuple)):
        return dict.fromkeys(_name(name) for name in declaration)
    raise TypeError("inject must be a list, tuple or service-to-config mapping")


@dataclass(eq=False)
class _Binding:
    name: str
    value: object
    fiber: Fiber
    generation: int
    check: Callable[[], bool] | None
    label: ScopeLabel
    dependents: set[Fiber]
    released: asyncio.Event = field(default_factory=asyncio.Event)


class ServiceRegistry:
    """Private root-shared service storage; Context exposes the scoped API."""

    def __init__(self, root: Context) -> None:
        self._root = root
        self._bindings: dict[tuple[str, ScopeLabel], _Binding] = {}
        self._generation = 0

    def _assert_loop(self) -> None:
        if self._root.fiber._loop is not None:
            self._root.fiber._bind_loop()

    def get(self, ctx: Context, name: str, strict: bool = True) -> object:
        name = _name(name)
        binding = self._bindings.get((name, ctx.service_scope(name)))
        if binding is None or (strict and not self._available(binding)):
            return None
        return binding.value

    @staticmethod
    def _available(binding: _Binding) -> bool:
        return binding.fiber.is_ready

    def locate(self, ctx: Context, name: str) -> tuple[Fiber | None, _Binding | None]:
        """Walk up from a view to what admits its access to a service.

        Returns an owned binding without a Fiber, or the Fiber that injects the service
        with its loaded binding, if any. Both are None when nothing declares the service
        before the walk leaves the view's isolate() boundary for that name.
        """
        name = _name(name)
        label = ctx.service_scope(name)
        boundary = ctx._isolation.get(name)
        fiber = ctx.fiber
        while True:
            owned = fiber._owned_bindings.get((name, label))
            if owned is not None:
                return None, owned[-1]
            if fiber.ctx._isolation.get(name) is not boundary:
                return None, None
            binding = (fiber._store or {}).get(name)
            if binding is not None or name in fiber._inject:
                return fiber, binding
            if fiber is self._root.fiber:
                return None, None
            fiber = fiber.parent.fiber

    def require(self, ctx: Context, name: str) -> object:
        fiber, binding = self.locate(ctx, name)
        if binding is not None:
            return binding.value
        if fiber is not None:
            raise CordisError("INACTIVE_SERVICE", f'required service "{name}" is inactive')
        raise CordisError("UNDECLARED_SERVICE", f'service "{name}" was not injected')

    def set(self, ctx: Context, name: str, value: object) -> None:
        self._assert_loop()
        name = _name(name)
        binding = self._bindings.get((name, ctx.service_scope(name)))
        if binding is None:
            raise CordisError("MISSING_SERVICE", f'service "{name}" was not provided')
        if binding.fiber is not ctx.fiber:
            raise CordisError("SERVICE_OWNER", f'service "{name}" belongs to another Fiber')
        binding.value = value

    def provide(
        self, ctx: Context, name: str, value: object, check: Callable[[], bool] | None
    ) -> Effect:
        name = _name(name)
        self._assert_loop()
        if check is not None and (not callable(check) or inspect.iscoroutinefunction(check)):
            raise TypeError("service availability check must be a synchronous callable")

        key = (name, ctx.service_scope(name))
        dependents: set[Fiber] = set()

        def register() -> object:
            if key in self._bindings:
                raise CordisError("DUPLICATE_SERVICE", f'service "{name}" is already provided')
            self._generation += 1
            binding = _Binding(name, value, ctx.fiber, self._generation, check, key[1], dependents)
            self._bindings[key] = binding
            slot = ctx.fiber._owned_bindings.setdefault(key, [])
            slot.append(binding)
            if self._available(binding):
                self.notify((key,))

            async def remove() -> None:
                if self._bindings.get(key) is binding:
                    del self._bindings[key]
                self.notify((key,))
                await self.wait_dependents(binding)
                slot.remove(binding)
                if not slot:
                    del ctx.fiber._owned_bindings[key]

            return remove

        handle = ctx.effect(register, f'ctx.provide("{name}")')
        # Reject a cyclic public await without letting the withdrawal itself
        # skip any consumer that is still using the service.
        handle._dependents = dependents
        return handle

    async def wait_dependents(self, binding: _Binding) -> None:
        # Structural ancestors already own this teardown. A caller who merely
        # requested it is still a real dependent, even during its own setup.
        excluded: set[Fiber] = {binding.fiber}
        parent = binding.fiber
        while parent is not self._root.fiber:
            parent = parent.parent.fiber
            excluded.add(parent)
        while binding.dependents - excluded:
            binding.released.clear()
            await binding.released.wait()

    def refresh(self, fiber: Fiber) -> None:
        if fiber.is_disposed:
            return
        candidates: dict[str, _Binding] = {}
        for name in fiber._inject:
            key = (name, fiber.ctx.service_scope(name))
            binding = self._bindings.get(key)
            if binding is None or not self._available(binding):
                continue
            try:
                if binding.check is not None:
                    with fiber.ctx.scope():
                        result = binding.check()
                    if inspect.isawaitable(result):
                        if inspect.iscoroutine(result):
                            result.close()
                        raise TypeError("service availability checks must be synchronous")
                    if not result:
                        continue
            except (Exception, asyncio.CancelledError):
                logger.exception("Service %s availability check failed", name)
                continue
            if self._bindings.get(key) is binding and self._available(binding):
                candidates[name] = binding
        if fiber.is_disposed:
            return
        fiber._bindings = candidates
        epoch = (
            tuple(candidates[name].generation for name in fiber._inject)
            if len(candidates) == len(fiber._inject)
            else None
        )
        fiber._set_epoch(epoch)

    def notify(self, keys: tuple[tuple[str, ScopeLabel], ...]) -> tuple[Fiber, ...]:
        affected = []
        for runtime in self._root.registry.values():
            for fiber in runtime.fibers:
                if any(
                    name in fiber._inject and fiber.ctx.service_scope(name) is label
                    for name, label in keys
                ):
                    self.refresh(fiber)
                    affected.append(fiber)
        return tuple(affected)

    def owner_changed(self, fiber: Fiber) -> None:
        keys = tuple(key for key, binding in self._bindings.items() if binding.fiber is fiber)
        if keys:
            self.notify(keys)
