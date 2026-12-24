"""The policy interface.

A policy looks at one ``CoreEvent`` and returns a ``Verdict``. It never reads
the environment or the framework's native payload: everything it needs from
the host comes in through ``PolicyContext``, so tests can inject it.
"""

from __future__ import annotations

from types import MappingProxyType as _MappingProxy

# The ABC from the module the interpreter has already loaded at start-up (os imports
# it), so the hook pays nothing to import it; it is what collections.abc re-exports
# (CPython 3.9 to 3.14 alike; tests/test_session_collision_guard checks the identity).
from _collections_abc import Mapping as _Mapping

from ..events import CoreEvent, EventKind, _Frozen
from ..verdict import Verdict

TYPE_CHECKING = False
if TYPE_CHECKING:
    from typing import Any, Callable, FrozenSet, List, Mapping, Optional, Tuple


class HostEnv(_Mapping):
    """A read-only copy of a host's configuration variables for ``PolicyContext.env``.

    A ``collections.abc.Mapping`` over a snapshot (later changes to the source do not
    show), held in a read-only proxy so it cannot change after it is made: ``get``,
    ``[]``, ``in``, ``len``, iteration, ``keys``, ``values``, ``items`` and ``==``
    (with any mapping) behave as a dict's. It never shows a value: its repr names only
    how many variables it holds, so a policy or a log line that prints its context
    leaks nothing. It hashes by its contents, so a context holding one can be hashed.
    """

    __slots__ = ("_data",)

    def __init__(self, source=None):
        object.__setattr__(self, "_data", _MappingProxy(dict({} if source is None else source)))

    def __getitem__(self, name):
        return self._data[name]

    def __iter__(self):
        return iter(self._data)

    def __len__(self):
        return len(self._data)

    def __hash__(self):
        return hash(frozenset(self._data.items()))

    def __repr__(self):
        return "HostEnv(<%d variables>)" % len(self._data)

    def __setattr__(self, name, value):
        raise AttributeError("HostEnv is read-only")

    def __delattr__(self, name):
        raise AttributeError("HostEnv is read-only")

    def __reduce__(self):
        return (HostEnv, (dict(self._data),))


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

    ``env`` (optional) is the configuration the host passes on, names to strings,
    held as a ``HostEnv`` (any other mapping given is copied into one): a hook process passes a snapshot of its environment, an
    in-process adapter whatever it chooses (nothing by default). A policy reads its settings from here,
    never from the process environment directly. The environment is not trusted
    input: on Claude Code a project's settings ``env`` block reaches every hook
    process, so a security control must never take an off switch or a weakening
    setting from ``env``; it suits correctness aids and harmless tuning only. ``state_dir`` (optional) is a directory the host
    gives policies for state kept between calls, or ``""`` when it gives none; a
    policy keeps its state in its own subdirectory. ``clock`` (optional) returns
    the current time as ``time.time()`` does; None means ``time.time``.
    ``cwd`` (optional) is the agent's working directory as the framework reported it
    (Claude Code's ``cwd``), or ``""``; the install gate binds an approval to it.
    ``session`` (optional) is the session id exactly as the framework sent it when that
    was a string, ``""`` when it sent something else or nothing, and None when the caller
    does not say (a policy then reads ``event.session_id``, which the adapter may have
    made from a number); the install gate binds an approval to it.
    """

    __slots__ = ("ancestry", "redactor_path", "python_path", "judge", "judge_excerpt",
                 "env", "state_dir", "clock", "cwd", "session")
    __match_args__ = __slots__

    ancestry: Callable[[], List[Tuple[int, str]]]
    redactor_path: str
    python_path: str
    judge: Optional[Callable[[str], str]]
    judge_excerpt: Optional[Callable[[], str]]
    env: Optional[Mapping[str, str]]
    state_dir: str
    clock: Optional[Callable[[], float]]
    cwd: str
    session: Optional[str]

    def __init__(
        self,
        ancestry: Callable[[], List[Tuple[int, str]]],
        redactor_path: str,
        python_path: str,
        judge: Optional[Callable[[str], str]] = None,
        judge_excerpt: Optional[Callable[[], str]] = None,
        env: Optional[Mapping[str, str]] = None,
        state_dir: str = "",
        clock: Optional[Callable[[], float]] = None,
        cwd: str = "",
        session: Optional[str] = None,
    ) -> None:
        if env is not None and not isinstance(env, HostEnv):
            env = HostEnv(env)  # a snapshot whose repr shows no value, whatever was passed
        self._init(ancestry, redactor_path, python_path, judge, judge_excerpt, env, state_dir, clock,
                   cwd, session)


class Policy:
    """A named decision over the event kinds in ``kinds``.

    The interface is structural, as a ``typing.Protocol`` would state it: the
    hook needs only a ``name`` string, a ``kinds`` frozenset of ``EventKind``
    and ``evaluate(event: CoreEvent, ctx: PolicyContext) -> Verdict``. A
    policy may subclass this class or simply provide those three.

    ``fail_closed`` (optional, default False): a policy that sets it True, as a plain
    class or instance attribute or a ``__slots__`` entry (which wins over the instance
    dictionary, as attribute lookup gives it), asks to block instead of passing when it cannot decide:
    the Claude Code hook exits 2 when its input cannot be read, a payload with a command
    cannot be translated, the policy or the renderer raises, the answer cannot be written
    in full, the hook line
    naming it has a usage error, or (for ``policies.BUILTIN_FAIL_CLOSED``) it cannot be
    loaded (``claude_code_hook.run``); ``decide`` refuses the call when it raises. It is
    read with ``declares_fail_closed``, which runs no policy code.
    """

    name: str
    kinds: FrozenSet[EventKind]

    def evaluate(self, event: CoreEvent, ctx: PolicyContext) -> Verdict:
        raise NotImplementedError


class LazyPattern:
    """``re.compile(pattern, flags)``, compiled the first time it is used.

    A policy module is imported on every hook call, and the hook's interpreter may
    not cache anything between calls, so each module-level ``re.compile`` is paid
    on every call: up to about 0.5 ms a pattern on CPython 3.9. A pattern that only
    some decisions reach (a check behind another match, a pattern kept as the
    reference for a faster scan) is held as a ``LazyPattern`` instead, and the
    call that first needs it compiles it (two threads that both get there first
    may each compile it; either result matches the same). Only private patterns
    are held this way: a public name stays a compiled ``re.Pattern``.

    A pattern that does not compile fails at its first use, not at import, so
    every ``LazyPattern`` must be compiled by a test
    (``tests/test_import_cost.py`` compiles each one the built-in guards hold).

    ``pattern`` is the pattern's text; every other attribute (``search``,
    ``finditer``, ``flags`` ...) is the compiled ``re.Pattern``'s, and
    ``compiled()`` returns that pattern itself. The first compile binds the
    pattern's matching methods (``_METHODS``) on the instance, so later calls to
    them cost what calls on the ``re.Pattern`` cost; any other attribute is looked
    up on the compiled pattern each time.
    """

    _METHODS = ("search", "match", "fullmatch", "finditer", "findall", "split", "sub", "subn")

    def __init__(self, pattern: str, flags: int = 0) -> None:
        self.pattern = pattern
        self._flags = flags
        self._compiled = None

    def compiled(self) -> Any:
        c = self._compiled
        if c is None:
            import re   # loaded already in practice: the import only binds the name

            c = re.compile(self.pattern, self._flags)
            for name in self._METHODS:
                setattr(self, name, getattr(c, name))
            self._compiled = c
        return c

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__") or name in ("pattern", "_flags", "_compiled"):
            raise AttributeError(name)   # copy and pickle probes, an attribute not set yet
        return getattr(self.compiled(), name)

    def __repr__(self) -> str:
        return "LazyPattern(%r)" % (self.pattern,)


def declares_fail_closed(policy: Any) -> bool:
    """True when ``policy`` sets ``fail_closed = True`` as a plain instance or class attribute.

    Read from the class dictionaries along the MRO and the instance dictionary, without
    calling a property, ``__getattr__`` or any other policy code, so asking cannot print,
    raise or exit. The instance dictionary is the one attribute lookup reads, reached
    through the interpreter's own ``__dict__`` descriptor found along the MRO; a
    ``__dict__`` a class defines itself (a property, say) is never called, and when no
    such descriptor exists only the class attribute counts. A ``__slots__`` entry is read
    through its own descriptor and wins over the instance dictionary, as attribute lookup
    gives it. Anything else (a property, a truthy non-True value, no attribute) is False:
    the default, fail-open posture; an instance entry ``fail_closed = True`` still counts
    beside a class property, which errs toward blocking.
    """
    import types  # noqa: PLC0415 - only a hook that runs a policy asks

    # The interpreter's own descriptors for an instance ``__dict__``: a slot (most classes)
    # or a member (``types.SimpleNamespace``, modules). Neither runs Python code.
    getset, member = types.GetSetDescriptorType, types.MemberDescriptorType
    # ``type``'s own slot descriptors, called directly: a metaclass cannot intercept them.
    mro_of, dict_of = type.__dict__["__mro__"].__get__, type.__dict__["__dict__"].__get__
    try:
        kind = type(policy)
        # A class registered as a policy is read from its own MRO, not its metaclass's.
        is_class = issubclass(kind, type)
        found, readers = None, []
        for klass in mro_of(policy if is_class else kind):
            attrs = _plain_items(dict_of(klass))
            if not is_class and "__dict__" in attrs:
                # The interpreter's own descriptors read the instance's real dictionary,
                # the one attribute lookup uses, whatever ``__dict__`` a class defines.
                kind_of_dict = type(attrs["__dict__"])
                if kind_of_dict is getset or kind_of_dict is member:
                    readers.append(attrs["__dict__"])
            if found is None and "fail_closed" in attrs:
                found = (attrs["fail_closed"],)
    except Exception:
        return False
    if not is_class and found is not None and type(found[0]) is member:
        # A ``__slots__`` entry is a data descriptor: it wins over the instance dictionary,
        # as attribute lookup gives it, and is read by the interpreter's own C code.
        try:
            return found[0].__get__(policy, kind) is True
        except Exception:
            return False
    own = {}
    for reader in readers:
        # Only a descriptor named ``__dict__`` that applies to this instance (another slot
        # bound to the name, or one planted from an unrelated class, raises or is skipped).
        try:
            if (getset.__dict__["__name__"].__get__(reader) if type(reader) is getset
                    else member.__dict__["__name__"].__get__(reader)) != "__dict__":
                continue
            value = reader.__get__(policy, kind)
        except Exception:
            continue
        if issubclass(type(value), dict):
            own = _plain_items(value)
            break
    if "fail_closed" in own:
        return own["fail_closed"] is True
    return found is not None and found[0] is True


def _plain_items(mapping: Any) -> dict:
    """The exact-``str``-keyed entries of a ``dict`` (or a class's mapping proxy), copied
    without calling any of its keys' or its subclass's methods; anything else is empty."""
    kind = type(mapping)
    if kind is type(type.__dict__):   # a class's mapping proxy: over the class's exact dict
        pairs = mapping.items()
    elif issubclass(kind, dict):
        pairs = dict.items(mapping)
    else:
        return {}
    return {k: v for k, v in pairs if type(k) is str}
