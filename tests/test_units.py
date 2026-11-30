import pytest

from app.ratelimit import RateLimiter
from app.source import parse_ref


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def test_per_ip_limit():
    clock = Clock()
    rl = RateLimiter(per_ip=2, global_limit=100, clock=clock)
    assert [rl.hit("a"), rl.hit("a")] == [None, None]
    assert rl.hit("a") == 60
    assert rl.hit("b") is None  # other IPs unaffected


def test_global_limit():
    rl = RateLimiter(per_ip=100, global_limit=3, clock=Clock())
    assert [rl.hit(ip) for ip in "abc"] == [None, None, None]
    assert rl.hit("d") is not None


def test_window_resets():
    clock = Clock()
    rl = RateLimiter(per_ip=1, global_limit=1, clock=clock)
    rl.hit("a")
    clock.t = 59.5
    assert rl.hit("a") == pytest.approx(0.5)
    clock.t = 60
    assert rl.hit("a") is None


def test_blocked_requests_do_not_count():
    rl = RateLimiter(per_ip=1, global_limit=2, clock=Clock())
    rl.hit("a")
    for _ in range(10):
        rl.hit("a")  # blocked, must not use up the global budget
    assert rl.hit("b") is None


SHA = "8d769bf7868f2d48ed709c45146ab4ef5e5765be"


def pkt(s: bytes) -> bytes:
    return f"{len(s) + 4:04x}".encode() + s


def test_parse_ref():
    body = (
        pkt(b"# service=git-upload-pack\n") + b"0000"
        + pkt(SHA.encode() + b" HEAD\0multi_ack symref=HEAD:refs/heads/main\n")
        + pkt(b"1" * 40 + b" refs/heads/dev\n")
        + pkt(SHA.encode() + b" refs/heads/main\n")
        + b"0000"
    )
    assert parse_ref(body, "refs/heads/main") == SHA
    with pytest.raises(LookupError):
        parse_ref(body, "refs/heads/missing")
