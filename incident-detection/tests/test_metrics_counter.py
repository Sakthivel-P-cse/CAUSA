import threading

from runtime.metrics import Counter, exposition


def test_counter_is_exact_under_concurrency():
    counter = Counter("demo_total")

    def work():
        for _ in range(10_000):
            counter.inc()

    threads = [threading.Thread(target=work) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert counter.value == 80_000


def test_exposition_renders_counters_and_gauges():
    counter = Counter("demo_total")
    counter.inc(3)

    body = exposition([counter], {"demo_backlog": 2}).decode()

    assert "# TYPE demo_total counter\ndemo_total 3\n" in body
    assert "# TYPE demo_backlog gauge\ndemo_backlog 2\n" in body
