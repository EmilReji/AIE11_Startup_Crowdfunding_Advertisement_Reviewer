from contextlib import contextmanager
from hashlib import sha256
from secrets import token_urlsafe
from threading import Lock
from time import monotonic

from langgraph.checkpoint.memory import InMemorySaver

SESSION_SECONDS = 1800
HISTORY_LIMIT = 4


def checkpoint_id(cookie: str) -> str:
    """LangGraph thread IDs may appear in trace metadata. Never pass the cookie."""
    return sha256(cookie.encode()).hexdigest()


class SessionSaver(InMemorySaver):
    """Keep only the latest complete snapshot for each synchronous review."""

    def put_writes(self, config, writes, task_id, task_path=""):
        """Discard intermediate state and provider exceptions. Failed turns start over."""
        return

    def put(self, config, checkpoint, metadata, new_versions):
        self.delete_thread(config["configurable"]["thread_id"])
        return super().put(config, checkpoint, metadata, checkpoint["channel_versions"])


class SessionBusy(Exception):
    pass


class Sessions:
    def __init__(self, saver):
        self.saver = saver
        self.lock = Lock()
        self.expires = {}

    def expire(self):
        with self.lock:
            now = monotonic()
            for key, deadline in list(self.expires.items()):
                if deadline is not None and deadline <= now:
                    self.saver.delete_thread(checkpoint_id(key))
                    del self.expires[key]

    def reset(self, key):
        with self.lock:
            if key in self.expires:
                if self.expires[key] is None:
                    raise SessionBusy
                self.saver.delete_thread(checkpoint_id(key))
                del self.expires[key]

    @contextmanager
    def acquire(self, key):
        self.expire()
        with self.lock:
            fresh = key not in self.expires
            if fresh:
                if len(self.expires) >= 256:
                    raise SessionBusy
                key = token_urlsafe(32)
            elif self.expires[key] is None:
                raise SessionBusy
            self.expires[key] = None
        completed = False
        try:
            yield key
            completed = True
        finally:
            with self.lock:
                if fresh and not completed:
                    self.saver.delete_thread(checkpoint_id(key))
                    del self.expires[key]
                else:
                    self.expires[key] = monotonic() + SESSION_SECONDS
