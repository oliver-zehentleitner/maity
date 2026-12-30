"""A method of one of the hub's process-wide objects is patched on its class, never on the
instance: the conftest finds a method left on an instance by a test, removes it and fails the
test that left it; what was there before the tests began is by design and stays (card
tsk-jh7svdhfmgwr; `shadowed_methods`, `measure_by_design`, `unshadow_methods`, `left_shadowed`
and `pytest_runtest_teardown` in `tests/conftest.py`)."""

from __future__ import annotations

import functools
import os
import subprocess
import sys
import threading
import urllib.request
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from types import FunctionType, ModuleType
from typing import Any, cast

import pytest

from maity_hub import ktw, public_pages
from tests import conftest
from tests.conftest import ShadowedMethod, shadowed_methods, unshadow_methods

PROBE = "maity_hub._shadow_probe"


class Base:
    def inherited(self) -> str:
        return "base"


@dataclass
class Kept(Base):
    """An object as the hub's modules hold them: methods of each kind, and data beside them."""

    retries: int = 3  # a dataclass field with a default: the class has `retries = 3` too
    label = "class default"  # a plain class-level default

    def __post_init__(self) -> None:
        self._lock = threading.Lock()  # instance data by design: the class defines no `_lock`

    def get(self) -> str:
        return "class"

    @staticmethod
    def plain() -> str:
        return "static"

    @classmethod
    def made(cls) -> str:
        return "classmethod"

    @property
    def shown(self) -> str:
        raise AssertionError("the property's getter ran")

    @functools.cached_property
    def once(self) -> str:
        return "computed"


KEPT_OWN = dict(vars(Kept))  # what the class itself holds, as it was made
Kept.__module__ = PROBE  # a type "of the hub", as the finder asks; set once the dataclass is made


class Foreign:
    """The same shape under a module that is not the hub's."""

    def get(self) -> str:
        return "class"


class Guarded:
    """A class that answers `__dict__` itself, and raises when it is asked: a search that asks
    it has run the class's code. Not a type of the hub."""

    @property
    def __dict__(self) -> dict[str, Any]:  # type: ignore[override]
        raise AssertionError("the class's own __dict__ ran")

    def get(self) -> str:
        return "class"


class HubGuarded(Guarded):
    """The same, as a type of the hub."""


HubGuarded.__module__ = PROBE


class RaisingDict(dict[str, Any]):
    """An instance dictionary with code of its own: reading its names raises."""

    def __iter__(self) -> Any:
        raise AssertionError("the instance dictionary's own code ran")

    def keys(self) -> Any:
        raise AssertionError("the instance dictionary's own code ran")


class Odd:
    """A type of the hub whose object carries a `RaisingDict` as its instance dictionary."""

    def get(self) -> str:
        return "class"


Odd.__module__ = PROBE


def probe_module(guarded: bool = True) -> ModuleType:
    module = ModuleType(PROBE)
    module.KEPT = Kept()  # type: ignore[attr-defined]
    module.FOREIGN = Foreign()  # type: ignore[attr-defined]
    module.OPENER = urllib.request.build_opener()  # type: ignore[attr-defined]
    module.Kept = Kept  # type: ignore[attr-defined]
    module.helper = probe_module  # type: ignore[attr-defined]
    module.inner = ModuleType("inner")  # type: ignore[attr-defined]
    module.HELD = [Kept()]  # type: ignore[attr-defined]
    if guarded:  # in every test's probe, so each test also shows the search passes them by
        module.GUARDED = HubGuarded()  # type: ignore[attr-defined]
        module.FOREIGN_GUARDED = Guarded()  # type: ignore[attr-defined]
        odd = Odd()
        object.__setattr__(odd, "__dict__", RaisingDict(get="left there"))
        module.ODD = odd  # type: ignore[attr-defined]
    return module


@pytest.fixture
def probe(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    module = probe_module()
    monkeypatch.setitem(sys.modules, PROBE, module)
    return module


def planted(target: object, name: str) -> None:
    """Leaves the method on the instance by hand, as a test that leaks leaves it: the bound
    method under its name in the instance's own dictionary. No pytest is asked, so what a
    test finds after it does not depend on how the running pytest undoes a patch."""
    vars(target)[name] = getattr(target, name)


def patched_and_undone(target: object, name: str) -> None:
    """Pytest's own patch and its own undo. Used where the attribute is the target's own
    before the patch (data, a class's method), which every pytest puts back as it was."""
    patch = pytest.MonkeyPatch()
    patch.setattr(target, name, lambda *_args, **_kwargs: "fake")
    patch.undo()


def undo_leaves_the_bound_method() -> bool:
    """What the running pytest's undo does with a method patched on an instance that had no
    attribute of that name: True when it sets the bound method on the instance (pytest 9.1.1,
    the lock's), False when it leaves the instance as it was. Asked of a throwaway object."""
    throwaway = Foreign()
    patched_and_undone(throwaway, "get")
    return "get" in vars(throwaway)


def test_an_instance_patch_undone_by_pytest_is_found_where_pytest_leaves_it(
    probe: ModuleType,
) -> None:
    """The way the incident came about, under whichever pytest runs: where its undo sets the
    bound method on the instance, the search finds and removes it; where its undo leaves the
    instance as it was, there is nothing to find. Either way nothing is left afterwards."""
    leaves = undo_leaves_the_bound_method()
    patched_and_undone(probe.KEPT, "get")
    assert ("get" in vars(probe.KEPT)) is leaves
    assert unshadow_methods() == ([f"{PROBE}.KEPT.get"] if leaves else [])
    assert "get" not in vars(probe.KEPT) and probe.KEPT.get() == "class"


def test_a_method_left_on_the_instance_hides_a_patch_of_the_class_and_is_removed() -> None:
    """The incident itself, on the object it happened on: with `get` on `ktw.CACHE` itself, a
    patch of `ktw.Cache.get` is not called for it; found by name, removed, and the class's
    method is the object's again."""
    assert "get" not in vars(ktw.CACHE)
    real = vars(ktw.Cache)["get"]
    planted(ktw.CACHE, "get")
    try:
        assert "get" in vars(ktw.CACHE)
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(ktw.Cache, "get", lambda *_args, **_kwargs: "patched on the class")
            assert cast(Any, ktw.CACHE.get).__func__ is real  # the class's patch is hidden
        assert [(where, key) for where, _, key in shadowed_methods()] == [
            ("maity_hub.ktw.CACHE", "get")
        ]
        assert unshadow_methods() == ["maity_hub.ktw.CACHE.get"]
        assert "get" not in vars(ktw.CACHE)
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(ktw.Cache, "get", lambda *_args, **_kwargs: "patched on the class")
            assert cast(Any, ktw.CACHE.get)() == "patched on the class"
        assert unshadow_methods() == []
    finally:
        vars(ktw.CACHE).pop("get", None)


@pytest.mark.parametrize("name", ["get", "plain", "made", "inherited"])
def test_a_function_a_staticmethod_a_classmethod_and_an_inherited_method_are_found(
    probe: ModuleType, name: str
) -> None:
    planted(probe.KEPT, name)
    assert name in vars(probe.KEPT)
    assert unshadow_methods() == [f"{PROBE}.KEPT.{name}"]
    assert name not in vars(probe.KEPT)
    assert getattr(probe.KEPT, name)() == getattr(Kept(), name)()  # the class's own again


def test_instance_data_is_never_reported_nor_removed(probe: ModuleType) -> None:
    """Every name here is the instance's by right, also where the class has the same name: a
    dataclass field with a default, a class-level default set per instance, an attribute set
    in `__init__`, what a cached property keeps; each patched through monkeypatch and undone
    as well, which restores it exactly."""
    kept = probe.KEPT
    kept.retries = 5
    kept.label = "this instance's"
    lock = kept._lock
    assert kept.once == "computed" and "once" in vars(kept)
    for name in ("retries", "label", "_lock", "once"):
        patched_and_undone(kept, name)
    before = dict(vars(kept))
    assert set(before) == {"retries", "label", "_lock", "once"}
    assert shadowed_methods() == [] and unshadow_methods() == []
    assert vars(kept) == before
    assert (kept.retries, kept.label, kept._lock, kept.once) == (
        5,
        "this instance's",
        lock,
        "computed",
    )


def test_only_objects_of_the_hubs_types_that_a_module_holds_itself_are_looked_at(
    probe: ModuleType,
) -> None:
    """Not an object of a foreign type (the conftest patches `forge._opener.open` for every
    test), nor a class, a function or a module; nor an object held in a list, which is the
    stated limit of the search."""
    planted(probe.FOREIGN, "get")
    planted(probe.OPENER, "open")
    planted(probe.HELD[0], "get")
    assert "get" in vars(probe.FOREIGN) and "open" in vars(probe.OPENER)
    assert "get" in vars(probe.HELD[0])
    assert shadowed_methods() == [] and unshadow_methods() == []
    assert "get" in vars(probe.FOREIGN) and "open" in vars(probe.OPENER)


def test_an_object_whose_class_answers_dict_itself_is_passed_by_and_nothing_of_it_runs(
    probe: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`GUARDED` (a hub type) and `FOREIGN_GUARDED` (not one) raise when their `__dict__` is
    read, and `ODD`'s instance dictionary raises when its names are: the baseline, the search,
    the removal the setup makes and the check after a test neither run any of that nor raise,
    and still find what another object of the module carries. An object that is not of the
    hub's types is not looked into at all."""
    with pytest.raises(AssertionError, match="own __dict__ ran"):
        _ = probe.GUARDED.__dict__  # asking does run the class's code
    looked_into: list[type] = []
    own_dict = conftest._own_dict

    def noted(value: object) -> dict[str, object] | None:
        looked_into.append(type(value))
        return own_dict(value)

    monkeypatch.setattr(conftest, "_own_dict", noted)
    monkeypatch.setattr(conftest, "_by_design", {})
    conftest.measure_by_design()
    assert shadowed_methods() == [] and unshadow_methods() == []
    the_check_after_a_test()
    assert HubGuarded in looked_into and Odd in looked_into and Kept in looked_into
    assert Guarded not in looked_into and Foreign not in looked_into
    for passed_by in (probe.GUARDED, probe.FOREIGN_GUARDED, probe.ODD):
        assert own_dict(passed_by) is None
    planted(probe.KEPT, "get")
    with pytest.raises(ShadowedMethod, match=f"left {PROBE}.KEPT.get set on the instance"):
        the_check_after_a_test()
    assert dict.__len__(object.__getattribute__(probe.ODD, "__dict__")) == 1  # untouched


def test_an_object_the_search_cannot_read_is_passed_by_and_the_others_are_searched(
    probe: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whatever reading one object raises stays inside the search: here the read of `ODD`
    itself fails, and `KEPT`, which comes before it, and the modules after are searched."""
    own_dict = conftest._own_dict

    def failing_for_odd(value: object) -> dict[str, object] | None:
        if type(value) is Odd:
            raise RuntimeError("this object cannot be read")
        return own_dict(value)

    monkeypatch.setattr(conftest, "_own_dict", failing_for_odd)
    planted(probe.KEPT, "get")
    assert [(where, key) for where, _, key in shadowed_methods()] == [(f"{PROBE}.KEPT", "get")]
    monkeypatch.setattr(conftest, "_own_dict", own_dict)
    assert unshadow_methods() == [f"{PROBE}.KEPT.get"]


def test_several_names_left_on_one_object_come_in_the_order_of_the_names(
    probe: ModuleType,
) -> None:
    for name in ("plain", "made", "get", "inherited"):
        planted(probe.KEPT, name)
    assert unshadow_methods() == [
        f"{PROBE}.KEPT.{name}" for name in ("get", "inherited", "made", "plain")
    ]


def test_a_lock_an_object_holds_is_data_and_a_method_named_lock_is_a_method() -> None:
    """A `Limiter` holds its lock as `_lock`, set in `__init__`: a patch of it is restored
    exactly and is nothing to report. `ktw.Cache._lock` is a method (`def _lock(self,
    project_id)`), so `_lock` left on `ktw.CACHE` is a method left on the instance like any
    other."""
    lock = public_pages.BY_ADDRESS._lock
    patched_and_undone(public_pages.BY_ADDRESS, "_lock")
    assert shadowed_methods() == []
    assert public_pages.BY_ADDRESS._lock is lock
    assert isinstance(vars(ktw.Cache)["_lock"], FunctionType)
    planted(ktw.CACHE, "_lock")
    try:
        assert unshadow_methods() == ["maity_hub.ktw.CACHE._lock"]
    finally:
        vars(ktw.CACHE).pop("_lock", None)


def test_a_property_s_name_in_the_instance_is_found_and_its_getter_never_runs(
    probe: ModuleType,
) -> None:
    """`Kept.shown` raises when read. A value under its name in the instance's `__dict__` is
    found from the `__dict__` and the class alone, and removed."""
    vars(probe.KEPT)["shown"] = "left there"
    assert [(where, key) for where, _, key in shadowed_methods()] == [(f"{PROBE}.KEPT", "shown")]
    assert unshadow_methods() == [f"{PROBE}.KEPT.shown"]
    assert "shown" not in vars(probe.KEPT)
    with pytest.raises(AssertionError, match="getter ran"):
        _ = probe.KEPT.shown  # the getter does raise when it is asked


def test_an_instance_attribute_that_was_there_before_the_tests_is_by_design(
    probe: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The baseline: an object that carries its own `get` when the baseline is measured keeps
    it, unreported, also after a test patched that very attribute and monkeypatch put it back;
    a method left beside it is still found, and only that one is removed."""

    def own_get() -> str:
        return "this instance's own"

    probe.KEPT.get = own_get
    monkeypatch.setattr(conftest, "_by_design", {})
    conftest.measure_by_design()
    assert shadowed_methods() == [] and unshadow_methods() == []
    patched_and_undone(probe.KEPT, "get")
    assert shadowed_methods() == [] and unshadow_methods() == []
    assert vars(probe.KEPT)["get"] is own_get
    planted(probe.KEPT, "plain")
    assert unshadow_methods() == [f"{PROBE}.KEPT.plain"]
    assert vars(probe.KEPT)["get"] is own_get and "plain" not in vars(probe.KEPT)


def test_a_name_listed_as_by_design_is_left_alone(
    probe: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(conftest, "SHADOWED_BY_DESIGN", frozenset({f"{PROBE}.KEPT.get"}))
    planted(probe.KEPT, "get")
    planted(probe.KEPT, "made")
    assert unshadow_methods() == [f"{PROBE}.KEPT.made"]
    assert "get" in vars(probe.KEPT)


def test_an_object_under_several_names_is_found_once_under_the_first_name(
    probe: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Named again in its own module and in another: reported once, as the first module by
    name and in it the first attribute by name, and removed by that one report."""
    setattr(probe, "ZZ_SAME", probe.KEPT)  # noqa: B010 (a module has no such attribute to mypy)
    other = ModuleType(PROBE + "_user")
    other.AA_SAME = probe.KEPT  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, PROBE + "_user", other)
    planted(probe.KEPT, "get")
    assert [(where, key) for where, _, key in shadowed_methods()] == [(f"{PROBE}.KEPT", "get")]
    assert unshadow_methods() == [f"{PROBE}.KEPT.get"]
    assert "get" not in vars(probe.KEPT) and unshadow_methods() == []


def the_check_after_a_test(during: Any = None, raised: BaseException | None = None) -> None:
    """The hook as pytest runs it around a test's teardown: up to its `yield`, then `during`
    (what the fixtures' teardown does), then the rest; `raised` is the teardown's own error."""
    hook = conftest.pytest_runtest_teardown(cast(pytest.Item, None))
    next(hook)
    if during is not None:
        during()
    try:
        if raised is not None:
            hook.throw(raised)
        else:
            next(hook)
    except StopIteration:
        pass


def test_a_test_that_leaves_a_method_on_the_instance_fails_and_the_next_starts_clean(
    probe: ModuleType,
) -> None:
    with pytest.raises(ShadowedMethod) as raised:
        the_check_after_a_test(lambda: planted(probe.KEPT, "get"))
    assert f"left {PROBE}.KEPT.get set on the instance" in str(raised.value)
    assert "Patch the class instead" in str(raised.value)
    assert "get" not in vars(probe.KEPT)  # removed although the test failed
    the_check_after_a_test()  # the next test's teardown finds nothing


def test_a_test_that_patched_the_class_passes_the_check(probe: ModuleType) -> None:
    def on_the_class() -> None:
        patched_and_undone(Kept, "get")

    the_check_after_a_test(on_the_class)
    assert "get" not in vars(probe.KEPT) and probe.KEPT.get() == "class"


@pytest.mark.parametrize("name", ["get", "inherited", "plain", "made"])
def test_patch_method_of_patches_one_object_and_leaves_nothing_on_it(
    probe: ModuleType, name: str
) -> None:
    """The class is patched for the time of the test, only the one object gets the fake, and
    the class's other objects keep the method, each called its own way: a function, an
    inherited one, a staticmethod and a classmethod, the last two also through the class. The
    undo leaves the object and the class as they were (a method `Kept` inherits is not left
    on `Kept` either)."""
    one, other = probe.KEPT, probe.HELD[0]
    real = getattr(other, name)()
    with pytest.MonkeyPatch.context() as patch:
        conftest.patch_method_of(patch, one, name, lambda: "fake")
        assert getattr(one, name)() == "fake" and getattr(other, name)() == real
        if name in ("plain", "made"):
            assert getattr(Kept, name)() == real
        else:
            assert getattr(Kept, name)(other) == real
        assert name not in vars(one)
    assert getattr(one, name)() == real and name not in vars(one)
    assert (name in vars(Kept)) is (name != "inherited")
    assert vars(Kept).get(name) is KEPT_OWN.get(name)
    assert shadowed_methods() == []


def test_a_failed_teardown_keeps_its_own_error_and_the_method_is_removed_all_the_same(
    probe: ModuleType,
) -> None:
    planted(probe.KEPT, "get")
    with pytest.raises(ZeroDivisionError):
        the_check_after_a_test(raised=ZeroDivisionError("the teardown's own"))
    assert "get" not in vars(probe.KEPT)


def test_with_the_switch_off_the_check_removes_and_only_warns(
    probe: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(conftest, "SHADOWED_METHOD_FAILS", False)
    with pytest.warns(UserWarning, match=f"left {PROBE}.KEPT.get set on the instance"):
        the_check_after_a_test(lambda: planted(probe.KEPT, "get"))
    assert "get" not in vars(probe.KEPT)


@pytest.fixture(scope="module")
def left_before_the_tests_setup() -> Iterator[Kept]:
    """A method left on an instance outside any test's teardown: a module's fixture is set up
    before the test's own fixtures, so before `_fresh_process_state`."""
    # without the guarded objects: `process_limiters`, which the same setup runs, reads the
    # `__dict__` of every object of a hub type with `getattr`
    module = probe_module(guarded=False)
    sys.modules[PROBE + "_early"] = module
    planted(module.KEPT, "get")
    assert "get" in vars(module.KEPT)
    try:
        yield module.KEPT
    finally:
        del sys.modules[PROBE + "_early"]


def test_the_reset_between_tests_removes_a_method_left_outside_a_test(
    left_before_the_tests_setup: Kept,
) -> None:
    assert "get" not in vars(left_before_the_tests_setup)


INNER = """
import pytest

from maity_hub import ktw


def test_patches_the_instance(monkeypatch):
    monkeypatch.setattr(ktw.CACHE, "get", lambda *args, **kwargs: "fake")
    assert ktw.CACHE.get() == "fake"


def test_assigns_on_the_instance():
    ktw.CACHE._lock = ktw.CACHE._lock


def test_patches_the_class(monkeypatch):
    assert "get" not in vars(ktw.CACHE)  # the tests before left nothing for this one
    assert "_lock" not in vars(ktw.CACHE)
    monkeypatch.setattr(ktw.Cache, "get", lambda *args, **kwargs: "on the class")
    assert ktw.CACHE.get() == "on the class"


@pytest.fixture(scope="module")
def ends_with_the_modules_last_test():
    yield
    vars(ktw.CACHE)["forget"] = ktw.CACHE.forget


def test_the_last_of_its_module(ends_with_the_modules_last_test):
    assert "forget" not in vars(ktw.CACHE)
"""


def test_in_a_real_run_the_check_fails_the_test_that_left_a_method_and_the_next_starts_clean(
    tmp_path: Path,
) -> None:
    """A run of pytest with this conftest as its plugin, on SQLite. A test that assigns a
    method on `ktw.CACHE` fails in its teardown, by name, under any pytest; so does the last
    test of a module whose fixture leaves one as it ends. The test that patches the instance
    through the `monkeypatch` fixture fails the same way where the running pytest's undo sets
    the bound method on the instance, and passes where the undo leaves the instance as it
    was, since then nothing is left. The test after them finds nothing left and its patch of
    the class is called."""
    leaves = undo_leaves_the_bound_method()
    inner = tmp_path / "test_inner.py"
    inner.write_text(INNER, encoding="utf-8")
    keep = {
        name: value
        for name, value in os.environ.items()
        if not name.startswith(("MAITY_", "PYTEST_"))
    }
    ran = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "tests.conftest", "-p", "no:cacheprovider"]
        + ["--rootdir", str(tmp_path), "-q", "--tb=line", str(inner)],
        cwd=Path(conftest.__file__).resolve().parents[1],
        env=keep,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    out = ran.stdout + ran.stderr
    assert f"4 passed, {3 if leaves else 2} errors" in out, out
    assert ("ERROR at teardown of test_patches_the_instance" in out) is leaves, out
    assert ("the test left maity_hub.ktw.CACHE.get set on the instance" in out) is leaves, out
    assert "ERROR at teardown of test_assigns_on_the_instance" in out, out
    assert "the test left maity_hub.ktw.CACHE._lock set on the instance" in out, out
    assert "patch_method_of(monkeypatch, instance, name, fake)" in out, out
    assert "ERROR at teardown of test_the_last_of_its_module" in out, out
    assert "the test left maity_hub.ktw.CACHE.forget set on the instance" in out, out
