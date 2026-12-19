"""The policy interface.

A policy looks at one ``CoreEvent`` and returns a ``Verdict``. It never reads
the environment or the framework's native payload: everything it needs from
the host comes in through ``PolicyContext``, so tests can inject it.
"""

from __future__ import annotations

from ..events import CoreEvent, EventKind, _Frozen
from ..verdict import Verdict

TYPE_CHECKING = False
if TYPE_CHECKING:
    from typing import Callable, FrozenSet, List, Optional, Tuple


class PolicyContext(_Frozen):
    """Host facts a policy may need.

    ``ancestry`` returns the current process chain as ``(pid, command)``
    pairs, nearest first. ``redactor_path`` and ``python_path`` are absolute
    paths to the secret redactor and the interpreter that runs it.

    ``judge`` (optional) is a model the done-check may ask: a callable taking
    a prompt and returning the reply text, with a ``label`` naming it. It
    raises ``done_check.JudgeError`` when it cannot answer. ``judge_excerpt``
    (optional) returns the transcript excerpt the judge is shown; without it
    the done-check builds one from the event's evidence.
    """

    __slots__ = ("ancestry", "redactor_path", "python_path", "judge", "judge_excerpt")
    __match_args__ = __slots__

    ancestry: Callable[[], List[Tuple[int, str]]]
    redactor_path: str
    python_path: str
    judge: Optional[Callable[[str], str]]
    judge_excerpt: Optional[Callable[[], str]]

    def __init__(
        self,
        ancestry: Callable[[], List[Tuple[int, str]]],
        redactor_path: str,
        python_path: str,
        judge: Optional[Callable[[str], str]] = None,
        judge_excerpt: Optional[Callable[[], str]] = None,
    ) -> None:
        self._init(ancestry, redactor_path, python_path, judge, judge_excerpt)


class Policy:
    """A named decision over the event kinds in ``kinds``.

    The interface is structural, as a ``typing.Protocol`` would state it: the
    hook needs only a ``name`` string, a ``kinds`` frozenset of ``EventKind``
    and ``evaluate(event: CoreEvent, ctx: PolicyContext) -> Verdict``. A
    policy may subclass this class or simply provide those three.
    """

    name: str
    kinds: FrozenSet[EventKind]

    def evaluate(self, event: CoreEvent, ctx: PolicyContext) -> Verdict:
        raise NotImplementedError
