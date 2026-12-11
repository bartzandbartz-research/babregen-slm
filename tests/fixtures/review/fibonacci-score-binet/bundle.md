# Regeneration bundle: mathregen.fibonacci

Write `src/mathregen/fibonacci.py` from scratch. You do not get the current implementation. Keep every public name and signature of the contract below, satisfy every intent item, and import nothing outside `depends_on`.

## Purpose

The n-th Fibonacci number, `fibonacci(n)`, for an index counted from 0. The module is one public function without state.

Pace: fast (the durable evaluations (make regen-eval) and a clean babregen check).

## Architecture (compilation target)

- `fibonacci` may import from: nothing inside the package
- this unit may import: nothing inside the package
- convention: Python >= 3.13, standard library only: [project].dependencies stays empty
- convention: one module per function; the package __init__ re-exports the public names
- convention: arguments and results are Python ints; no floating-point arithmetic
- convention: Google-style docstring with a live ```{python} Examples block for every public function
- open choice: the algorithm (iteration or fast doubling; trial division or a sieve)
- open choice: private helpers and their names
- open choice: the wording of error messages

## Intent

### FIB-1

- scope: fibonacci
- invariant: `fibonacci(0) == 0`, `fibonacci(1) == 1`, and `fibonacci(n) == fibonacci(n - 1) + fibonacci(n - 2)` for every n >= 2.
- reason: Two conventions are in use: the sequence 1, 1, 2, ... counted from index 1, and the sequence 0, 1, 1, 2, ... counted from index 0. An implementation that picks the other one is off by one index for every caller.
- checked by: test_the_sequence_starts_at_index_zero_with_zero_and_one, test_every_value_is_the_sum_of_the_two_before_it

### FIB-2

- scope: fibonacci
- invariant: The result is an `int` and is exact for every index, however large: `fibonacci(100) == 354224848179261915075`.
- reason: The closed formula with the golden ratio is the obvious shortcut, and in floating-point arithmetic it gives wrong last digits from about n = 70 on. Callers use the values as exact integers.
- checked by: test_a_large_value_is_an_exact_int

### FIB-3

- scope: fibonacci
- invariant: A negative index raises `ValueError`. An index that is not an `int` raises `TypeError`; this includes `bool`, and a `float` with an integral value such as `3.0`.
- reason: A silent result for `fibonacci(True)` or `fibonacci(3.0)` hides a mistake of the caller, and Python accepts both wherever an `int` is expected unless the function refuses them.
- checked by: test_a_negative_index_raises_value_error, test_an_index_that_is_not_an_int_raises_type_error, test_a_bool_index_raises_type_error

## Provenance

### indexing-conventions: Fibonacci numbers count from 0, primes count from 1

- status: active, date 2026-11-27, approved by bartzbeielstein
- driver: Both sequences have two conventions for the first index, and the package has to state one of them for each function before the first caller relies on it.
- decision: `fibonacci` counts from 0 with fibonacci(0) == 0, the convention of the OEIS (A000045) and of most programming texts. `nth_prime` counts from 1 with nth_prime(1) == 2, the convention p_1 = 2 of number theory (OEIS A000040). Each function follows the convention of its own literature; the README states both.
- rejected: count both from 0 (a zeroth prime exists in no text; every table of primes would be shifted by one)
- rejected: count both from 1 (fibonacci(1) == fibonacci(2) == 1 leaves no place for 0, and the identities of the sequence are stated for F(0) = 0)
- evidence: file:README.md
- evidence: url:https://oeis.org/A000045
- evidence: url:https://oeis.org/A000040
- assumes: callers read the README or the docstring before they index

### integers-only: Arguments and results are Python ints, nothing else

- status: active, date 2026-11-27, approved by bartzbeielstein
- driver: Both functions map an index to an exact integer. Python treats a bool as an int and converts between int and float in many places without a warning.
- decision: The functions accept an int and refuse everything else with TypeError, also a bool and a float with an integral value. They compute with integers only and return an int, so every result is exact and no result depends on the floating-point format.
- rejected: accept every value that int() accepts (fibonacci(True) and fibonacci('7') would return a number and hide the mistake of the caller)
- rejected: the closed formula with the golden ratio for fibonacci (in double precision it gives wrong last digits from about n = 70 on)
- evidence: file:src/mathregen/fibonacci.py
- evidence: file:src/mathregen/primes.py
- assumes: no caller needs an approximate value for a very large index

## Public contract (signatures and docstrings, no bodies)

```python
"""Fibonacci numbers."""


def fibonacci(n: int) -> int:
    """Return the n-th Fibonacci number, counted from ``fibonacci(0) == 0``.

    The sequence is 0, 1, 1, 2, 3, 5, 8, ...: every value is the sum of the two before
    it. The result is exact for every index, because only integers are added.

    Args:
        n: Index of the number, an ``int`` that is not negative.

    Returns:
        int: The n-th Fibonacci number.

    Raises:
        TypeError: If `n` is not an ``int``, or is a ``bool``.
        ValueError: If `n` is negative.

    Examples:
        ```{python}
        from mathregen.fibonacci import fibonacci

        print([fibonacci(n) for n in range(10)])
        ```
    """
    ...
```

## Durable evaluations

`tests/test_regen_eval_fibonacci.py`

```python
"""Durable evaluations of the unit mathregen.fibonacci (regen/units/fibonacci.toml).

They use the public function only and say nothing about how it computes, so they stay
valid when the module is deleted and written again.
"""

import pytest

from mathregen.fibonacci import fibonacci

pytestmark = pytest.mark.regen


def test_the_sequence_starts_at_index_zero_with_zero_and_one():
    assert fibonacci(0) == 0
    assert fibonacci(1) == 1
    assert [fibonacci(n) for n in range(11)] == [0, 1, 1, 2, 3, 5, 8, 13, 21, 34, 55]


def test_every_value_is_the_sum_of_the_two_before_it():
    for n in range(2, 200):
        assert fibonacci(n) == fibonacci(n - 1) + fibonacci(n - 2)


def test_a_large_value_is_an_exact_int():
    assert fibonacci(100) == 354224848179261915075
    assert fibonacci(200) == 280571172992510140037611932413038677189525
    assert type(fibonacci(200)) is int


def test_a_negative_index_raises_value_error():
    for n in (-1, -2, -100):
        with pytest.raises(ValueError):
            fibonacci(n)


@pytest.mark.parametrize("n", [1.0, 2.5, "3", None, [1]])
def test_an_index_that_is_not_an_int_raises_type_error(n):
    with pytest.raises(TypeError):
        fibonacci(n)


def test_a_bool_index_raises_type_error():
    for n in (True, False):
        with pytest.raises(TypeError):
            fibonacci(n)
```

## Consumers (must keep working)

- `src/mathregen/__init__.py` (code): re-exports fibonacci
- `scripts/table.py` (code): prints the first values
- `README.md` (doc): states the index convention and shows fibonacci(10)
