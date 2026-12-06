"""Bounded subprocess diagnostics. Never persist upstream text or credentials."""
import re
import threading


class TransportError(RuntimeError):
    def __init__(self, message, **diagnostic):
        super().__init__(message)
        self.diagnostic = diagnostic


class ErrorTail:
    """Drain stderr to avoid deadlock, retaining at most 16 KiB in memory."""
    def __init__(self, stream):
        self.tail = b''
        def read():
            try:
                while True:
                    chunk = stream.read(1024)
                    if not chunk:
                        return
                    self.tail = (self.tail + chunk)[-16384:]
            except (OSError, ValueError):
                pass
        self.thread = threading.Thread(target=read, daemon=True)
        self.thread.start()

    def reason(self):
        text = self.tail.decode('utf-8', errors='replace').lower()
        for reason, pattern in (
            ('model_unavailable', r'metadata could not be resolved|model_not_found|unknown model|model.*(?:not supported|unavailable)'),
            ('permission_denied', r'permission denied|operation not permitted'),
            ('runtime_panic', r'panicked at|fatal runtime error'),
            ('cli_incompatible', r'unexpected argument|unknown option|unknown feature'),
            ('rate_limited', r'429|rate limit|quota'),
            ('authentication_failed', r'401|unauthorized|not logged in|authentication failed'),
            ('cache_busy', r'database is locked|database table is locked'),
            ('broken_pipe', r'broken pipe'),
        ):
            if re.search(pattern, text):
                return reason
        return 'process_exited'
