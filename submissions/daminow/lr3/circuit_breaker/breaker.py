"""Размыкатель цепи для адаптера регистрации возвратов (И5).

Демонстрация: python3 demo.py
"""

from __future__ import annotations

from collections import deque
from typing import Callable, Deque, Tuple, Type


# --------------------------------------------------------------------------
# Дано: часы
# --------------------------------------------------------------------------

class FakeClock:
    """Часы, которыми управляет тест. clock() возвращает текущее время в секундах."""

    def __init__(self, start: float = 0.0) -> None:
        self.now = float(start)

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


# --------------------------------------------------------------------------
# Дано: два класса ошибок (модель ошибок занятия 10)
# --------------------------------------------------------------------------

class ServiceError(Exception):
    """«Мы не смогли»: ошибка говорит о состоянии смежного сервиса."""


class ServiceUnavailable(ServiceError):
    """Смежный сервис недоступен."""


class ServiceTimeout(ServiceError):
    """Смежный сервис не ответил за отведённое время."""


class RequestError(Exception):
    """«Вы неправильно попросили»: ошибка говорит о запросе, а не о сервисе."""


class InvalidBarcode(RequestError):
    """Идентификатор отправления указан с ошибкой."""


class CircuitOpenError(Exception):
    """Цепь разомкнута: вызов не выполнялся.

    Ошибка временная. retry_after — сколько секунд осталось до следующей попытки.
    Это НЕ ошибка смежного сервиса: сервис в этот раз никто не вызывал.
    """

    temporary = True

    def __init__(self, breaker_name: str, retry_after: float) -> None:
        self.breaker_name = breaker_name
        self.retry_after = retry_after
        super().__init__(
            f"Цепь «{breaker_name}» разомкнута; повторите через {retry_after:.0f} с"
        )


# --------------------------------------------------------------------------
# Дано: фиктивный смежный сервис направления «возвраты»
# --------------------------------------------------------------------------

class FakeReturnsService:
    """Фиктивный смежный сервис.

    mode = "healthy" — отвечает быстро и успешно;
    mode = "down"    — сразу отказывает (ServiceUnavailable);
    mode = "slow"    — «висит» timeout_seconds и обрывается таймаутом (ServiceTimeout).
    Неверный идентификатор отправления — InvalidBarcode в любом режиме:
    запрос проверяется до обращения к хранилищу.
    calls — сколько раз сервис действительно вызывали.
    """

    def __init__(self, clock: FakeClock, timeout_seconds: float = 5.0) -> None:
        self.clock = clock
        self.timeout_seconds = timeout_seconds
        self.mode = "healthy"
        self.calls = 0

    def create_return(self, barcode: str) -> dict:
        self.calls += 1
        if not (isinstance(barcode, str) and len(barcode) == 14 and barcode.isascii() and barcode.isdigit()):
            raise InvalidBarcode(f"Идентификатор {barcode!r}: нужно 14 цифр")
        if self.mode == "down":
            raise ServiceUnavailable("Сервис возвратов недоступен")
        if self.mode == "slow":
            self.clock.advance(self.timeout_seconds)
            raise ServiceTimeout(f"Нет ответа за {self.timeout_seconds:.0f} с")
        return {"barcode": barcode, "status": "CREATED"}


# --------------------------------------------------------------------------
# Размыкатель цепи
# --------------------------------------------------------------------------

class CircuitBreaker:
    """Один экземпляр на направление вызовов.

    По умолчанию используется HALF_OPEN с одной успешной пробой.
    half_open_calls=0 сохранён только для сравнения с двухсостоянийной моделью. Таймаут сетевого вызова задаёт адаптер.
    clock должен быть монотонным; FakeClock используется в проверках.
    """

    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"

    def __init__(
        self, name: str, *, window_seconds: float,
        failure_rate_threshold: float, minimum_calls: int,
        open_seconds: float, clock: Callable[[], float],
        recorded_errors: Tuple[Type[BaseException], ...] = (ServiceError,),
        half_open_calls: int = 1, half_open_timeout_seconds: float = 15.0,
        backoff_multiplier: float = 1.0, max_open_seconds: float | None = None,
    ) -> None:
        import math
        from threading import RLock

        maximum = open_seconds if max_open_seconds is None else max_open_seconds
        for key, value in (("window_seconds", window_seconds),
                           ("open_seconds", open_seconds),
                           ("half_open_timeout_seconds", half_open_timeout_seconds),
                           ("max_open_seconds", maximum)):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
                raise ValueError(f"{key} должен быть конечным положительным числом")
        if isinstance(failure_rate_threshold, bool) or not isinstance(failure_rate_threshold, (int, float)) or not math.isfinite(failure_rate_threshold) or not 0 < failure_rate_threshold <= 1:
            raise ValueError("failure_rate_threshold должен быть в (0, 1]")
        if type(minimum_calls) is not int or minimum_calls < 1:
            raise ValueError("minimum_calls должен быть положительным целым")
        if type(half_open_calls) is not int or half_open_calls < 0:
            raise ValueError("half_open_calls должен быть неотрицательным целым")
        if isinstance(backoff_multiplier, bool) or not isinstance(backoff_multiplier, (int, float)) or not math.isfinite(backoff_multiplier) or backoff_multiplier < 1 or maximum < open_seconds:
            raise ValueError("Множитель должен быть >= 1, максимум — не меньше начальной паузы")
        if not callable(clock) or not isinstance(recorded_errors, tuple) or any(not isinstance(e, type) or not issubclass(e, Exception) for e in recorded_errors):
            raise ValueError("Нужны часы и кортеж классов обычных исключений")
        self.name, self.clock = name, clock
        self.window_seconds = float(window_seconds)
        self.failure_rate_threshold = float(failure_rate_threshold)
        self.minimum_calls = minimum_calls
        self.open_seconds = float(open_seconds)
        self.recorded_errors = recorded_errors
        self.half_open_calls = half_open_calls
        self.half_open_timeout_seconds = float(half_open_timeout_seconds)
        self.backoff_multiplier = float(backoff_multiplier)
        self.max_open_seconds = float(maximum)
        self._results: Deque[Tuple[float, bool]] = deque()
        self._state = self.CLOSED
        self._opened_at: float | None = None
        self._pause = self.open_seconds
        self._half_started: float | None = None
        self._probe_busy = False
        self._probe_successes = 0
        self._generation = 0
        self._lock = RLock()

    def _open(self, now: float, *, increase: bool = False) -> None:
        self._pause = min(self.max_open_seconds, self._pause * self.backoff_multiplier) if increase else self.open_seconds
        self._state, self._opened_at = self.OPEN, now
        self._probe_busy = False
        self._generation += 1

    def _tick(self, now: float) -> None:
        if self._state == self.OPEN and now - self._opened_at >= self._pause:
            self._results.clear()
            self._generation += 1
            self._opened_at = None
            if self.half_open_calls:
                self._state = self.HALF_OPEN
                self._half_started = now
                self._probe_successes = 0
                self._probe_busy = False
            else:
                self._state = self.CLOSED
        if self._state == self.HALF_OPEN and now - self._half_started >= self.half_open_timeout_seconds:
            self._open(now, increase=True)

    @property
    def state(self) -> str:
        with self._lock:
            self._tick(self.clock())
            return self._state

    def call(self, fn: Callable, *args, **kwargs):
        with self._lock:
            now = self.clock()
            self._tick(now)
            if self._state == self.OPEN:
                raise CircuitOpenError(self.name, max(0.0, self._opened_at + self._pause - now))
            probe = self._state == self.HALF_OPEN
            if probe and self._probe_busy:
                raise CircuitOpenError(self.name, max(0.0, self._half_started + self.half_open_timeout_seconds - now))
            generation = self._generation
            if probe:
                self._probe_busy = True
        # Сеть не удерживает блокировку. Поздний ответ старого поколения
        # возвращается вызывающему, но не меняет новый цикл размыкателя.
        try:
            result = fn(*args, **kwargs)
        except RequestError:
            # Ошибка запроса исключается даже при recorded_errors=(Exception,).
            self._finish(generation, probe, failed=None)
            raise
        except self.recorded_errors:
            self._finish(generation, probe, failed=True)
            raise
        except BaseException:
            self._finish(generation, probe, failed=None)
            raise
        else:
            self._finish(generation, probe, failed=False)
            return result

    def _finish(self, generation: int, probe: bool, *, failed: bool | None) -> None:
        with self._lock:
            now = self.clock()
            self._tick(now)
            if generation != self._generation:
                return
            if probe:
                self._probe_busy = False
                if failed is True:
                    self._open(now, increase=True)
                elif failed is False:
                    self._probe_successes += 1
                    if self._probe_successes >= self.half_open_calls:
                        self._state = self.CLOSED
                        self._results.clear()
                        self._pause = self.open_seconds
                        self._generation += 1
                return
            if failed is None:
                return
            self._results.append((now, failed))
            self._prune(now)
            if self._should_open():
                self._open(now)

    def _prune(self, now: float) -> None:
        # Точная граница включена: учитываются завершения в [now-window, now].
        while self._results and self._results[0][0] < now - self.window_seconds:
            self._results.popleft()

    def _should_open(self) -> bool:
        return (len(self._results) >= self.minimum_calls
                and sum(failed for _, failed in self._results) / len(self._results)
                >= self.failure_rate_threshold)
