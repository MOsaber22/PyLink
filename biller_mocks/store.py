from threading import Lock


class Payments:
    def __init__(self):
        self._lock = Lock()
        self._outcomes: dict[str, dict] = {}

    def record(self, reference: str, result: dict) -> tuple[dict, bool]:
        with self._lock:
            if reference in self._outcomes:
                return self._outcomes[reference], False
            self._outcomes[reference] = result
            return result, True

    def replace(self, reference: str, result: dict) -> None:
        with self._lock:
            self._outcomes[reference] = result

    def get(self, reference: str, default: dict) -> dict:
        with self._lock:
            return self._outcomes.get(reference, default)
