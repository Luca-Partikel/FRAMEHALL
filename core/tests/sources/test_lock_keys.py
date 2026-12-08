"""Advisory lock keys are distinct across Core (security note SC-1).

Two parts of Core that share a key wait for each other, and can deadlock
when one of them also holds row locks the other needs: the subscriptions
cycle once shared its key with the superadmin check of user changes. Every
key must be a named module constant (``*_LOCK`` or ``*_LOCK_KEY``) so that
this test sees it.
"""

from __future__ import annotations

import ast
import re
from collections import defaultdict
from pathlib import Path

import framehall
from framehall.sources import locks
from framehall.users.service import SUPERADMIN_LOCK_KEY

SOURCE = Path(framehall.__file__).resolve().parent
KEY_NAME = re.compile(r"[A-Z][A-Z0-9_]*_LOCK(_KEY)?")
LITERAL_KEY_IN_SQL = re.compile(r"pg_\w*advisory\w*\(\s*[-+0-9]")


def _modules() -> list[tuple[str, ast.Module]]:
    return [
        (str(path.relative_to(SOURCE)), ast.parse(path.read_text(encoding="utf-8")))
        for path in sorted(SOURCE.rglob("*.py"))
    ]


def _keys() -> dict[int, list[str]]:
    keys: dict[int, list[str]] = defaultdict(list)
    for module, tree in _modules():
        for node in tree.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1:
                target, value = node.targets[0], node.value
            elif isinstance(node, ast.AnnAssign) and node.value is not None:
                target, value = node.target, node.value
            else:
                continue
            if not (isinstance(target, ast.Name) and KEY_NAME.fullmatch(target.id)):
                continue
            if isinstance(value, ast.Constant) and isinstance(value.value, int):
                keys[value.value].append(f"{module}:{target.id}")
    return keys


def test_every_advisory_lock_key_is_used_once() -> None:
    keys = _keys()
    assert len(keys) >= 10, "the scan found too few keys"
    shared = {hex(key): names for key, names in keys.items() if len(names) > 1}
    assert shared == {}


def test_advisory_locks_take_named_keys() -> None:
    """A key written as a number or a sum would escape the test above."""
    named = {name.split(":")[1] for names in _keys().values() for name in names}
    for module, tree in _modules():
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                assert not LITERAL_KEY_IN_SQL.search(node.value), module
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and "advisory" in node.func.attr
            ):
                continue
            first = node.args[0] if node.args else None
            assert isinstance(first, ast.Name), (module, node.lineno)
            assert first.id in named, (module, node.lineno, first.id)


def test_the_source_manager_keys_are_its_own() -> None:
    mine = [locks.TASK_LOCK, locks.DISPATCH_LOCK, locks.SUBSCRIPTIONS_LOCK]
    mine += [locks.CYCLE_LOCK, locks.CYCLE_SCHEDULE_LOCK, locks.LANGUAGE_PAIR_LOCK]
    assert len(set(mine)) == len(mine)
    assert SUPERADMIN_LOCK_KEY not in mine
