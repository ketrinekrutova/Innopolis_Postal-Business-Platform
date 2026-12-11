"""Детерминированный прогон трёх ситуаций; сеть и деньги не используются."""
from breaker import CircuitBreaker, CircuitOpenError, FakeClock, FakeReturnsService, ServiceError


def run():
    clock = FakeClock()
    service = FakeReturnsService(clock)
    breaker = CircuitBreaker('И5: регистрация', window_seconds=60,
                             failure_rate_threshold=0.5, minimum_calls=3,
                             open_seconds=10, half_open_calls=1,
                             half_open_timeout_seconds=15,
                             backoff_multiplier=2, max_open_seconds=60, clock=clock)

    def attempt(label):
        before = breaker.state
        calls = service.calls
        try:
            breaker.call(service.create_return, '12345678901234')
            result = 'OK'
        except CircuitOpenError as error:
            result = f'CIRCUIT_OPEN; повтор через {error.retry_after:.0f} с'
        except ServiceError:
            result = 'DEPENDENCY_UNAVAILABLE'
        line = (f't={clock():.0f} | {label} | {before} -> {breaker.state} | '
                f'внешний вызов: {"да" if service.calls > calls else "нет"} | {result}')
        print(line)

    service.mode = 'down'
    for i in range(1,4):
        attempt(f'отказ {i}')
    attempt('блокировка после серии')
    clock.advance(10)
    attempt('неудачная проба')
    attempt('блокировка после пробы')
    clock.advance(20)
    service.mode = 'healthy'
    attempt('успешная проба')
    attempt('обычная работа')
    assert breaker.state == CircuitBreaker.CLOSED
    assert service.calls == 6


if __name__ == '__main__':
    run()
