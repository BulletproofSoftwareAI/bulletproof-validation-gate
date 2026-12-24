"""Policy registry.

``get_policy`` looks a policy up by name; ``policy_names()`` lists every
name registered now (it reads the live registry), then the built-in policies
(``done_check``, ``self_kill_guard``, ``secret_output_guard``,
``credential_write_guard``, ``destructive_action_guard``,
``session_collision_guard``,
``policy_engine``, ``approval_gate``, ``install_gate_guard``), each imported on its first lookup. (``outbound_surface``
in this package is a classification module the policies share, not a policy.)
``register`` adds a policy
after ``validate_policy`` accepts it, the same check the core's ``decide``
runs (cached) before it uses a policy; ``unregister`` removes one. Every
registration goes through ``register``, so ``get_policy`` returns only
policies that passed it. (Three test harnesses that measure the Claude Code
hook write the registry directly, so the measured process never loads
``inspect``.)
"""

from __future__ import annotations

from ..events import EventKind
from .base import HostEnv, Policy, PolicyContext, declares_fail_closed

TYPE_CHECKING = False
if TYPE_CHECKING:
    from typing import Any, Callable, Dict, Tuple

__all__ = ["BUILTIN_FAIL_CLOSED", "HostEnv", "MalformedPolicy", "Policy", "PolicyContext",
           "PolicyLoadError", "declares_fail_closed", "get_policy", "policy_names", "register",
           "unregister", "validate_policy"]

_POLICIES: Dict[str, Policy] = {}

# Policies that ship with the core: name -> module under ``bulletproof_core.policies``
# holding it as ``POLICY``. Each is imported on its first lookup, so a hook that runs
# one policy never pays for another's imports.
_BUILTINS: Dict[str, str] = {"done_check": "done_check", "self_kill_guard": "self_kill_guard",
                           "secret_output_guard": "secret_output_guard",
                           "credential_write_guard": "credential_write_guard",
                           "destructive_action_guard": "destructive_action_guard",
                           "session_collision_guard": "session_collision_guard",
                           "policy_engine": "policy_engine",
                           "approval_gate": "approval_gate",
                           "install_gate_guard": "install_gate_guard"}


# The built-in policies that declare ``fail_closed``, known without importing them: a hook
# that cannot load one blocks instead of passing.
BUILTIN_FAIL_CLOSED = frozenset({"install_gate_guard"})



class PolicyLoadError(RuntimeError):
    """A built-in policy's module could not be imported, or holds no ``POLICY``. Never a
    ``KeyError``, so a broken policy is not mistaken for an unknown name."""


def _load_builtin(name: str) -> None:
    import importlib

    try:
        policy = importlib.import_module("." + _BUILTINS[name], __name__).POLICY
    except Exception as exc:
        raise PolicyLoadError("built-in policy %r could not be loaded (%s)"
                              % (name, type(exc).__name__)) from exc
    _POLICIES.setdefault(name, policy)


def policy_names() -> Tuple[str, ...]:
    """The names registered now, in registration order, then the built-in policies
    not loaded yet."""
    return tuple(_POLICIES) + tuple(n for n in _BUILTINS if n not in _POLICIES)

_KINDS_TYPES = (frozenset, set, tuple, list)


class MalformedPolicy(ValueError):
    """A policy that cannot be used; ``reason`` says why, without any of the policy's own text."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def type_name(value: Any) -> str:
    """The name of ``value``'s type, or ``<exception>`` when even that cannot be read.

    Read through ``type``'s own slot, so a metaclass cannot run code here, and returned
    only when it is an exact ``str`` (a subclass could run code when tested or formatted)."""
    try:
        name = type.__dict__["__name__"].__get__(type(value))
        if type(name) is str and len(name):
            return name
    except Exception:
        pass
    return "<exception>"


def validate_policy(policy: Any) -> Callable:
    """Check that ``policy`` can be used; return its ``evaluate``, looked up once.

    ``kinds`` must be a readable set, frozenset, tuple or list (never a
    string), and asking whether each ``EventKind`` is in it must work.
    ``evaluate`` must be callable as ``evaluate(event, ctx)``:
    ``inspect.signature(evaluate, follow_wrapped=False)`` must read the
    callable that will actually be called (not what a ``functools.wraps``
    wrapper says it wraps) and bind two positional arguments. So
    a missing or None ``evaluate``, ``__call__ = None``, a builtin with no
    signature such as ``int``, the wrong number of parameters and required
    keyword-only parameters are all refused, and so is a decorator whose own
    signature does not take ``(event, ctx)`` or cannot be read (a
    ``functools.wraps`` wrapper that drops ``ctx``; ``functools.lru_cache``).
    A raw ``staticmethod`` object stored as an instance attribute ``evaluate``
    is refused on every supported Python: on 3.9 it is not callable, and on
    3.10+ its own signature cannot be read without following ``__wrapped__``. Raises ``MalformedPolicy``;
    other ``BaseException`` subclasses pass through.

    ``inspect`` is imported here, not at module level, so the Claude Code hook
    (which never validates) does not pay for it.
    """
    _check_kinds(policy)
    try:
        evaluate = policy.evaluate
    except Exception as exc:
        raise MalformedPolicy("evaluate could not be read: %s" % type_name(exc)) from None
    _check_evaluate(evaluate)
    return evaluate


def _check_kinds(policy: Any) -> None:
    try:
        kinds = policy.kinds
    except Exception as exc:
        raise MalformedPolicy("kinds could not be read: %s" % type_name(exc)) from None
    if not isinstance(kinds, _KINDS_TYPES):
        raise MalformedPolicy("kinds is %s, not a set, tuple or list" % type_name(kinds))
    try:
        for kind in EventKind:
            kind in kinds
    except Exception as exc:
        raise MalformedPolicy("kinds could not be checked: %s" % type_name(exc)) from None


def _check_evaluate(evaluate: Any) -> None:
    if not callable(evaluate):
        raise MalformedPolicy("evaluate is %s, not callable" % type_name(evaluate))
    import inspect

    try:
        signature = inspect.signature(evaluate, follow_wrapped=False)  # the callable actually called
    except Exception as exc:
        raise MalformedPolicy("evaluate has no signature: %s" % type_name(exc)) from None
    try:
        signature.bind(None, None)
    except Exception:
        raise MalformedPolicy("evaluate cannot be called as evaluate(event, ctx)") from None


def register(name: str, policy: Any) -> None:
    """Register ``policy`` as ``name`` once ``validate_policy`` accepts it; raises ``MalformedPolicy``."""
    if not isinstance(name, str) or not name:
        raise MalformedPolicy("a policy name must be a non-empty string")
    validate_policy(policy)
    _POLICIES[name] = policy


def unregister(name: str) -> None:
    """Remove the policy registered as ``name``, if there is one."""
    _POLICIES.pop(name, None)


def get_policy(name: Any) -> Policy:
    """Return the policy registered as ``name`` (loading a built-in one on first
    use); raise ``KeyError`` if none is."""
    if isinstance(name, str) and name not in _POLICIES and name in _BUILTINS:
        _load_builtin(name)
    if not isinstance(name, str) or name not in _POLICIES:
        raise KeyError(name)
    return _POLICIES[name]
