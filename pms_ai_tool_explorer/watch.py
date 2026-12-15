"""What a write of the explorer does beyond the records it targets.

A write of the explorer runs the real code of Odoo. ``watching`` opens a
watch over that code, kept in a context variable of the server process (never
in the context of the environment, which any user can fill through RPC):

* ``simulate`` (the preview): the notification rules and the automated
  actions do not run and are noted; connections to the network are refused
  and noted; the numbers of the ``standard`` sequences that the change spends
  are noted, and the change stops if it would spend one of the sequences that
  must not have gaps (traveller reports, simplified invoices of the shops).
* ``silent`` (a confirmed change that must stay inside Odoo): like
  ``simulate``, and the change is refused if anything would leave Odoo.
* ``apply`` (a confirmed change): everything runs; only the records created,
  changed and deleted are noted.

In every mode, a commit or a rollback of the request cursor in the middle of
the change is refused: it would keep a simulated change, or half of a real
one.

The overrides that read the watch live in ``models/explorer_watch.py``.
"""

import contextvars
import errno
import socket
from contextlib import contextmanager

MODES = ("simulate", "silent", "apply")
SILENCED_MODES = ("simulate", "silent")

_WATCH = contextvars.ContextVar("pms_ai_explorer_watch", default=None)
_ORIGINAL_CONNECT = socket.socket.connect
_ORIGINAL_CONNECT_EX = socket.socket.connect_ex

# Records written by the bookkeeping of every change; they only add noise.
NOISE_MODELS = frozenset({"mail.tracking.value", "mail.followers", "bus.bus"})
# Rows that mean that something will leave Odoo after the commit.
OUTBOX_MODELS = (
    "mail.mail",
    "sms.sms",
    "queue.job",
    "pms.notification.log",
    "lock.code",
    "mailing.trace",
)


class NetworkBlocked(ConnectionRefusedError):
    """A connection refused because a write of the explorer is being watched."""


class CursorEndBlocked(RuntimeError):
    """The change tried to commit or roll back the transaction by itself."""


class Watch:
    """What happened during a watched write."""

    def __init__(self, mode, blocked_sequence_codes=()):
        if mode not in MODES:
            raise ValueError(f"Unknown watch mode {mode!r}")
        self.mode = mode
        self.blocked_sequence_codes = frozenset(blocked_sequence_codes or ())
        self.rules = []
        self.automations = []
        self.network = []
        self.sequences = {}
        self.blocked_sequences = []
        self.cursor_ends = []
        self.created = {}
        self.written = {}
        self.deleted = {}

    @property
    def silenced(self):
        """Whether rules and automations are skipped and the network is closed."""
        return self.mode in SILENCED_MODES

    def note_created(self, records):
        if records._name in NOISE_MODELS or not records:
            return
        self.created.setdefault(records._name, []).extend(records.ids)

    def note_written(self, records, field_names):
        if records._name in NOISE_MODELS or not records:
            return
        entry = self.written.setdefault(records._name, {"ids": set(), "fields": set()})
        entry["ids"].update(records.ids)
        entry["fields"].update(field_names)

    def note_deleted(self, records):
        if records._name in NOISE_MODELS or not records:
            return
        self.deleted.setdefault(records._name, []).extend(records.ids)

    def note_sequence(self, sequence):
        """Note a number spent by a ``standard`` sequence.

        Returns whether the sequence must stop a simulation.
        """
        label = sequence.code or sequence.name or str(sequence.id)
        self.sequences[label] = self.sequences.get(label, 0) + 1
        blocked = self.mode == "simulate" and (
            sequence.code in self.blocked_sequence_codes
        )
        if blocked:
            self.blocked_sequences.append(label)
        return blocked


def current_watch():
    """The watch of the write being run in this thread, or None."""
    return _WATCH.get()


def address_label(address):
    """``host:port`` of a socket address, or the path of a local socket."""
    if isinstance(address, tuple) and len(address) >= 2:
        return f"{address[0]}:{address[1]}"
    return str(address)


def _watched_connect(self, address):
    watch = _WATCH.get()
    if watch is not None and watch.silenced:
        watch.network.append(address_label(address))
        raise NetworkBlocked(
            errno.ECONNREFUSED,
            "Connection refused: a change of the AI explorer is being checked",
        )
    return _ORIGINAL_CONNECT(self, address)


def _watched_connect_ex(self, address):
    watch = _WATCH.get()
    if watch is not None and watch.silenced:
        watch.network.append(address_label(address))
        return errno.ECONNREFUSED
    return _ORIGINAL_CONNECT_EX(self, address)


def install_network_guard():
    """Route the connections of the process through the watch (idempotent).

    Outside a watched write the patched methods call the original ones
    straight away. SSL sockets and ``socket.create_connection`` go through
    ``socket.socket.connect``; the database driver (libpq) does not use
    Python sockets and is not affected.
    """
    if socket.socket.connect is not _watched_connect:
        socket.socket.connect = _watched_connect
    if socket.socket.connect_ex is not _watched_connect_ex:
        socket.socket.connect_ex = _watched_connect_ex


def _refuse_cursor_end(watch, what):
    def refuse(*args, **kwargs):
        watch.cursor_ends.append(what)
        raise CursorEndBlocked(what)

    return refuse


@contextmanager
def watching(cr, mode, blocked_sequence_codes=()):
    """Watch the write run inside the block; yields the ``Watch``.

    Watches do not nest: a write of the explorer never runs another one.
    """
    if _WATCH.get() is not None:
        raise RuntimeError("A write of the AI explorer is already being watched")
    install_network_guard()
    watch = Watch(mode, blocked_sequence_codes)
    token = _WATCH.set(watch)
    # The cursor of the request: code that commits or rolls back in the
    # middle of the change would end the savepoint of the guard.
    cr.commit = _refuse_cursor_end(watch, "commit")
    cr.rollback = _refuse_cursor_end(watch, "rollback")
    try:
        yield watch
    finally:
        _WATCH.reset(token)
        for name in ("commit", "rollback"):
            try:
                delattr(cr, name)
            except AttributeError:  # pragma: no cover - already restored
                pass


def precommit_snapshot(cr):
    """The functions queued on the cursor to run before the commit."""
    return list(cr.precommit._funcs)


def describe_callable(func):
    """Module and name of a queued function, to say what it would do."""
    target = getattr(func, "func", func)  # functools.partial
    target = getattr(target, "__func__", target)  # bound methods
    module = getattr(target, "__module__", "") or ""
    name = getattr(target, "__qualname__", "") or getattr(target, "__name__", "")
    return module, name


def new_precommit_work(cr, before):
    """``(module, name)`` of the functions queued since ``before``."""
    known = {id(func) for func in before}
    return [
        describe_callable(func) for func in cr.precommit._funcs if id(func) not in known
    ]
