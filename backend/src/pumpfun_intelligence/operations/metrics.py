"""Small dependency-free Prometheus projection for API traffic."""

from collections import Counter


class HttpMetrics:
    def __init__(self) -> None:
        self.requests: Counter[tuple[str, str, int]] = Counter()
        self.duration_seconds: Counter[tuple[str, str]] = Counter()

    def observe(self, *, method: str, path: str, status_code: int, duration: float) -> None:
        self.requests[(method, path, status_code)] += 1
        self.duration_seconds[(method, path)] += duration

    def render(self) -> str:
        lines = [
            "# HELP pumpfun_http_requests_total HTTP responses by route.",
            "# TYPE pumpfun_http_requests_total counter",
        ]
        for (method, path, status_code), count in sorted(self.requests.items()):
            labels = _labels(method=method, path=path, status=str(status_code))
            lines.append(f"pumpfun_http_requests_total{{{labels}}} {count}")
        lines.extend(
            [
                "# HELP pumpfun_http_request_duration_seconds_sum Cumulative route latency.",
                "# TYPE pumpfun_http_request_duration_seconds_sum counter",
            ]
        )
        for (method, path), duration in sorted(self.duration_seconds.items()):
            labels = _labels(method=method, path=path)
            lines.append(f"pumpfun_http_request_duration_seconds_sum{{{labels}}} {duration:.9f}")
        return "\n".join(lines) + "\n"


def _labels(**values: str) -> str:
    def escape(value: str) -> str:
        return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")

    return ",".join(f'{key}="{escape(value)}"' for key, value in values.items())
