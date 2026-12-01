import hashlib
import hmac
import secrets

_ITERATIONS = 200_000


def hash_pin(pin: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), _ITERATIONS).hex()
    return f"pbkdf2_sha256${_ITERATIONS}${salt}${digest}"


def verify_pin(pin: str, stored: str) -> bool:
    try:
        _, iterations, salt, digest = stored.split("$")
    except ValueError:
        return False
    candidate = hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), int(iterations)).hex()
    return hmac.compare_digest(candidate, digest)


class PinThrottle:
    """Locks an account after repeated wrong PINs. A 4-digit PIN has only 10,000 options, so
    without this anyone at the till could try them all in minutes.

    Kept in memory: per account (tablets on one Wi-Fi share an IP), reset by a correct PIN
    or a restart. Each further lockout doubles, up to an hour.
    """

    MAX_TRIES = 5
    BASE_LOCK = 300  # seconds
    MAX_LOCK = 3600

    def __init__(self, clock=None):
        import time

        self._clock = clock or time.monotonic
        self._fails: dict[int, int] = {}
        self._locks: dict[int, int] = {}
        self._until: dict[int, float] = {}

    def locked_for(self, user_id: int) -> int:
        """Seconds left on a lock, 0 if the account may try."""
        return max(0, int(self._until.get(user_id, 0) - self._clock() + 0.999))

    def failure(self, user_id: int) -> int:
        """Record a wrong PIN; returns the lock length started, or 0."""
        self._fails[user_id] = self._fails.get(user_id, 0) + 1
        if self._fails[user_id] < self.MAX_TRIES:
            return 0
        self._fails[user_id] = 0
        n = self._locks.get(user_id, 0)
        self._locks[user_id] = n + 1
        seconds = min(self.MAX_LOCK, self.BASE_LOCK * 2 ** n)
        self._until[user_id] = self._clock() + seconds
        return seconds

    def success(self, user_id: int) -> None:
        for d in (self._fails, self._locks, self._until):
            d.pop(user_id, None)

    def tries_left(self, user_id: int) -> int:
        return self.MAX_TRIES - self._fails.get(user_id, 0)


pin_throttle = PinThrottle()


def pin_error(user, pin: str) -> str | None:
    """Check a PIN with lockout. Returns a message for the user, or None if it's correct."""
    if user is None or not user.active:
        return "Wrong PIN"
    if wait := pin_throttle.locked_for(user.id):
        return f"Too many wrong PINs. {user.name} is locked for {wait // 60 + 1} more minute(s)."
    if not verify_pin(pin, user.pin_hash):
        if locked := pin_throttle.failure(user.id):
            return f"Too many wrong PINs. {user.name} is locked for {locked // 60} minutes."
        return f"Wrong PIN ({pin_throttle.tries_left(user.id)} tries left)"
    pin_throttle.success(user.id)
    return None
