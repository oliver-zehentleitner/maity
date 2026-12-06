"""The e2e suite's steps, each registered beside its own definition (web/context/stack.md).

A step names its place in the run with a number, the order key, on the line
above its `def`; the registry runs its steps in the order of their keys. A new
step takes a free number between the steps it goes between, so a pull request
that adds one touches only its own lines: no central list, no edit to another
step. Two steps given the same number stop the import with both names, so two
pull requests that pick the same place meet as an error, not as a silent order.

    SCENARIO = Steps("scenario", ("ctx", "alpha", "card_id"))

    @SCENARIO.step(3150, "alpha", "card_id")
    def my_step(run, page, alpha, card_id): ...

    SCENARIO.run(run, page)

The names after the key are what the step takes after `(run, page)`, by
position, from the run's context: a field set by an earlier step, or "ctx",
the context itself, for a step that sets fields. Python standard library only:
web/tools/test_e2e_steps.py tests this module and holds e2e.py's registrations
to it without Playwright.
"""

from __future__ import annotations

import types


class Steps:
    """One ordered set of steps; `fields` names what a step may take from the run's context."""

    def __init__(self, name: str, fields: tuple[str, ...]):
        self.name = name
        self.fields = tuple(fields)
        self._by_order: dict[int, tuple[object, tuple[str, ...]]] = {}

    def step(self, order: int, *needs: str):
        """Register the decorated function at `order`, called with `needs` after its first two arguments."""
        if type(order) is not int or order <= 0:
            raise ValueError(f"{self.name}: the order key must be a positive int, not {order!r}")
        unknown = [n for n in needs if n not in self.fields]
        if unknown:
            raise ValueError(f"{self.name}: unknown context field(s) {unknown}; known: {list(self.fields)}")

        def register(fn):
            taken = self._by_order.get(order)
            if taken is not None:
                raise ValueError(
                    f"{self.name}: order {order} is taken by {taken[0].__name__}; give {fn.__name__} "
                    "a free number between the steps it goes between"
                )
            for other, _ in self._by_order.values():
                if other is fn or other.__name__ == fn.__name__:
                    raise ValueError(f"{self.name}: {fn.__name__} is registered twice")
            self._by_order[order] = (fn, tuple(needs))
            return fn

        return register

    def plan(self) -> list[tuple[int, object, tuple[str, ...]]]:
        """The steps as they run: (order key, function, needs), by key."""
        return [(order, fn, needs) for order, (fn, needs) in sorted(self._by_order.items())]

    def run(self, run, target, **given) -> types.SimpleNamespace:
        """Call every step once, by key, as step(run, target, *needs); return the context."""
        unknown = sorted(set(given) - set(self.fields) | {"ctx"} & set(given))
        if unknown:  # "ctx" is the context run makes, never a value given to it
            raise ValueError(f"{self.name}: unknown context field(s) {unknown}")
        ctx = types.SimpleNamespace(**{f: given.get(f) for f in self.fields if f != "ctx"})
        for order, fn, needs in self.plan():
            args = []
            for need in needs:
                value = ctx if need == "ctx" else getattr(ctx, need)
                if value is None:
                    raise RuntimeError(
                        f"{self.name}: {fn.__name__} (order {order}) needs {need}, which no earlier step set"
                    )
                args.append(value)
            fn(run, target, *args)
        return ctx
