"""가벼운 인메모리 TTL 캐시.

외부 API(Overpass · OSRM · Nominatim · Open-Meteo) 응답과 경로 해석 결과를
짧은 시간 동안 보관해 반복 토글·재조회 시 응답 속도를 개선한다.
스레드 안전(RLock)이며, ``clock`` 을 주입할 수 있어 단위 테스트가 결정적이다.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from typing import Any, Callable, Hashable, Optional


class TTLCache:
    """최대 크기(maxsize)와 만료 시간(ttl 초)을 가진 LRU형 인메모리 캐시."""

    def __init__(
        self,
        ttl: float = 120.0,
        maxsize: int = 128,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.ttl = float(ttl)
        self.maxsize = max(1, int(maxsize))
        self._clock = clock
        self._data: "OrderedDict[Hashable, tuple[float, Any]]" = OrderedDict()
        self._lock = threading.RLock()
        self.hits = 0
        self.misses = 0

    def get(self, key: Hashable, default: Any = None) -> Any:
        now = self._clock()
        with self._lock:
            item = self._data.get(key)
            if item is None:
                self.misses += 1
                return default
            expires_at, value = item
            if expires_at <= now:
                self._data.pop(key, None)
                self.misses += 1
                return default
            self._data.move_to_end(key)
            self.hits += 1
            return value

    def set(self, key: Hashable, value: Any, ttl: Optional[float] = None) -> None:
        expires_at = self._clock() + (self.ttl if ttl is None else float(ttl))
        with self._lock:
            self._data[key] = (expires_at, value)
            self._data.move_to_end(key)
            while len(self._data) > self.maxsize:
                self._data.popitem(last=False)

    def delete(self, key: Hashable) -> None:
        with self._lock:
            self._data.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()
            self.hits = 0
            self.misses = 0

    def __len__(self) -> int:
        now = self._clock()
        with self._lock:
            expired = [k for k, (exp, _) in self._data.items() if exp <= now]
            for key in expired:
                self._data.pop(key, None)
            return len(self._data)

    def __contains__(self, key: Hashable) -> bool:
        return self.get(key, _MISSING) is not _MISSING


_MISSING = object()
