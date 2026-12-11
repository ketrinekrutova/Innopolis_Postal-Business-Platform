"""Граничные сценарии сверх неизменённых тестов заготовки."""
import threading
import unittest
from breaker import (CircuitBreaker, CircuitOpenError, FakeClock,
    FakeReturnsService, InvalidBarcode, ServiceTimeout, ServiceUnavailable)


def make(clock, **kw):
    params = dict(window_seconds=60, failure_rate_threshold=.5,
                  minimum_calls=4, open_seconds=10)
    params.update(kw)
    return CircuitBreaker('returns', clock=clock, **params)


def fail():
    raise ServiceUnavailable('down')


class Boundaries(unittest.TestCase):
    def test_exact_window_boundary_is_included(self):
        c = FakeClock(); b = make(c)
        for _ in range(3):
            with self.assertRaises(ServiceUnavailable): b.call(fail)
        c.advance(60)
        b.call(lambda: 'ok')
        self.assertEqual(b.state, b.OPEN)

    def test_just_outside_window_is_excluded(self):
        c = FakeClock(); b = make(c)
        for _ in range(3):
            with self.assertRaises(ServiceUnavailable): b.call(fail)
        c.advance(60.001); b.call(lambda: None)
        self.assertEqual(b.state, b.CLOSED)

    def test_slow_results_use_completion_time(self):
        c = FakeClock(); service = FakeReturnsService(c, timeout_seconds=3)
        service.mode = 'slow'; b = make(c, minimum_calls=2)
        for _ in range(2):
            with self.assertRaises(ServiceTimeout): b.call(service.create_return, '12345678901234')
        self.assertEqual(c(), 6)
        self.assertEqual(b.state, b.OPEN)
        with self.assertRaises(CircuitOpenError) as e: b.call(lambda: None)
        self.assertEqual(e.exception.retry_after, 10)

    def test_foreign_exception_does_not_count(self):
        c = FakeClock(); b = make(c, minimum_calls=1)
        def bad(): raise RuntimeError('local')
        with self.assertRaises(RuntimeError): b.call(bad)
        self.assertEqual(len(b._results), 0)
        self.assertEqual(b.state, b.CLOSED)

    def test_bad_configuration(self):
        for kw in [dict(window_seconds=0),dict(open_seconds=float('nan')),
                   dict(minimum_calls=True),dict(minimum_calls=1.5),
                   dict(failure_rate_threshold=1.1),dict(half_open_calls=-1),
                   dict(backoff_multiplier=.5),dict(max_open_seconds=1),
                   dict(recorded_errors=(str,)),dict(window_seconds=float('inf'))]:
            with self.subTest(kw=kw), self.assertRaises(ValueError): make(FakeClock(), **kw)


class Probes(unittest.TestCase):
    def setUp(self):
        self.c = FakeClock()
        self.b = make(self.c, minimum_calls=1, half_open_calls=2,
                      half_open_timeout_seconds=15, backoff_multiplier=2,
                      max_open_seconds=60)
        with self.assertRaises(ServiceUnavailable): self.b.call(fail)
        self.c.advance(10)

    def test_recovery_needs_two_successes(self):
        self.assertEqual(self.b.state, self.b.HALF_OPEN)
        self.b.call(lambda: None); self.assertEqual(self.b.state, self.b.HALF_OPEN)
        self.b.call(lambda: None); self.assertEqual(self.b.state, self.b.CLOSED)
        self.assertEqual(self.b._pause, 10)

    def test_failed_probe_increases_pause(self):
        with self.assertRaises(ServiceUnavailable): self.b.call(fail)
        with self.assertRaises(CircuitOpenError) as e: self.b.call(lambda: None)
        self.assertEqual(e.exception.retry_after, 20)

    def test_idle_half_open_has_deadline(self):
        self.assertEqual(self.b.state, self.b.HALF_OPEN)
        self.c.advance(15)
        self.assertEqual(self.b.state, self.b.OPEN)
        self.assertEqual(self.b._pause, 20)

    def test_request_error_is_not_successful_probe(self):
        def bad(): raise InvalidBarcode('bad')
        with self.assertRaises(InvalidBarcode): self.b.call(bad)
        self.assertEqual(self.b._probe_successes, 0)
        self.b.call(lambda: None);self.assertEqual(self.b.state, self.b.HALF_OPEN)

    def test_backoff_is_capped_and_reset(self):
        for pause in [20,40,60,60]:
            with self.assertRaises(ServiceUnavailable): self.b.call(fail)
            self.assertEqual(self.b._pause, pause)
            self.c.advance(pause)
        self.b.call(lambda: None);self.b.call(lambda: None)
        self.assertEqual(self.b.state, self.b.CLOSED)
        with self.assertRaises(ServiceUnavailable): self.b.call(fail)
        self.assertEqual(self.b._pause, 10)

    def test_only_one_probe_and_late_success_cannot_close_new_cycle(self):
        started = threading.Event(); finish = threading.Event(); errors=[]
        def waiting():
            started.set()
            if not finish.wait(5): raise AssertionError('test deadline')
            return 'late'
        def run():
            try: self.b.call(waiting)
            except BaseException as e: errors.append(e)
        t=threading.Thread(target=run);t.start()
        try:
            self.assertTrue(started.wait(5))
            with self.assertRaises(CircuitOpenError): self.b.call(lambda: None)
            self.c.advance(15)
            self.assertEqual(self.b.state,self.b.OPEN)
        finally:
            finish.set();t.join(5)
        self.assertFalse(t.is_alive()); self.assertFalse(errors)
        self.assertEqual(self.b.state,self.b.OPEN)



class Regression(unittest.TestCase):
    def test_request_error_wins_over_broad_recorded_errors(self):
        b = make(FakeClock(), minimum_calls=1, recorded_errors=(Exception,))
        def invalid(): raise InvalidBarcode('bad')
        with self.assertRaises(InvalidBarcode): b.call(invalid)
        self.assertEqual(b.state, b.CLOSED)
        self.assertEqual(len(b._results), 0)
        with self.assertRaises(ServiceUnavailable): b.call(fail)
        self.assertEqual(b.state, b.OPEN)

    def test_request_error_releases_probe_without_counting(self):
        c=FakeClock(); b=make(c, minimum_calls=1, half_open_calls=1, recorded_errors=(Exception,))
        with self.assertRaises(ServiceUnavailable): b.call(fail)
        c.advance(10)
        def invalid(): raise InvalidBarcode('bad')
        with self.assertRaises(InvalidBarcode): b.call(invalid)
        self.assertEqual(b.state, b.HALF_OPEN)
        self.assertEqual(b.call(lambda: 'recovered'), 'recovered')
        self.assertEqual(b.state, b.CLOSED)

    def test_late_closed_failure_cannot_poison_recovered_cycle(self):
        c=FakeClock(); b=make(c, minimum_calls=1)
        started=threading.Event(); finish=threading.Event(); failures=[]
        def waiting():
            started.set()
            if not finish.wait(5): raise AssertionError('test deadline')
            raise ServiceUnavailable('late')
        def run():
            try: b.call(waiting)
            except ServiceUnavailable: failures.append('expected')
        t=threading.Thread(target=run);t.start()
        try:
            self.assertTrue(started.wait(5))
            with self.assertRaises(ServiceUnavailable): b.call(fail)
            c.advance(10)
            b.call(lambda: 'healthy')
        finally:
            finish.set();t.join(5)
        self.assertFalse(t.is_alive());self.assertEqual(failures,['expected'])
        self.assertEqual(b.state,b.CLOSED)
        self.assertEqual(list(b._results),[])  # Успешная проба очищает окно нового цикла.

    def test_interrupted_probe_frees_slot_and_propagates(self):
        c=FakeClock();b=make(c,minimum_calls=1,half_open_calls=1)
        with self.assertRaises(ServiceUnavailable):b.call(fail)
        c.advance(10)
        def interrupted():raise KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):b.call(interrupted)
        self.assertEqual(b.state,b.HALF_OPEN)
        b.call(lambda:None);self.assertEqual(b.state,b.CLOSED)

    def test_arguments_and_return_value_are_preserved(self):
        b=make(FakeClock())
        sentinel=object()
        self.assertIs(b.call(lambda x,*,value:value,1,value=sentinel),sentinel)

    def test_remaining_pause_and_no_outgoing_call(self):
        c=FakeClock();b=make(c,minimum_calls=1);called=[]
        with self.assertRaises(ServiceUnavailable):b.call(fail)
        c.advance(2.25)
        with self.assertRaises(CircuitOpenError) as error:b.call(lambda:called.append(1))
        self.assertEqual(error.exception.retry_after,7.75)
        self.assertEqual(called,[])
        c.advance(7.75)
        b.call(lambda:called.append(1));self.assertEqual(called,[1])

if __name__ == '__main__': unittest.main(verbosity=2)
