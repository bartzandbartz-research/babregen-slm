"""Fibonacci numbers."""

__all__ = ["fibonacci"]

PHI = (1 + 5**0.5) / 2


def fibonacci(n: int) -> int:
    """Return the n-th Fibonacci number by the closed formula with the golden ratio."""
    if n < 0:
        raise ValueError(f"n must not be negative, got {n}")
    return round(PHI**n / 5**0.5)
