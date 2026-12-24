"""Present values of the wires and of the programmes, and the break-even payment (decisions K89 and K91).

Every function takes the discount rate ``rate`` (a fraction a year, in real
terms) and the number of years ``years`` of the horizon; years run from 1 to
``years``. The formulas are written out in docs/costs.md.
"""

from __future__ import annotations

EVEN, EARLY, LATE = "even", "early", "late"


def level_factor(rate: float, years: int) -> float:
    """The sum over t = 1 to years of 1 / (1 + rate) ** t."""
    return sum(1 / (1 + rate) ** t for t in range(1, years + 1))


def ramp_factor(rate: float, years: int) -> float:
    """The sum over t = 1 to years of (t / years) / (1 + rate) ** t."""
    return sum((t / years) / (1 + rate) ** t for t in range(1, years + 1))


def wires(cost: float, rate: float, years: int, timing: str = EVEN) -> float:
    """Present value of a wires cost paid by the timing given.

    ``even``: in ``years`` equal yearly parts, the sum of (cost / years) / (1 + rate) ** t;
    ``early``: all in year 1, cost / (1 + rate); ``late``: all in the last year,
    cost / (1 + rate) ** years.
    """
    if timing == EVEN:
        return cost / years * level_factor(rate, years)
    if timing == EARLY:
        return cost / (1 + rate)
    if timing == LATE:
        return cost / (1 + rate) ** years
    raise ValueError(f"unknown timing {timing!r}")


def programme(cost_per_device_year: float, devices: float, rate: float, years: int, full_count: bool = False) -> float:
    """Present value of a programme that costs ``cost_per_device_year`` for each managed device.

    The count rises in a straight line from zero in year 0 to ``devices`` in the last year: the sum
    of cost x devices x (t / years) / (1 + rate) ** t. With ``full_count`` the cost is paid on
    ``devices`` in every year, the upper value.
    """
    factor = level_factor(rate, years) if full_count else ramp_factor(rate, years)
    return cost_per_device_year * devices * factor


def programme_once(cost_once: float, devices: float, rate: float, years: int, full_count: bool = False) -> float:
    """Present value of a payment made once for each managed device, in the year it joins.

    The count rises in a straight line, so ``devices / years`` devices join in every year: the sum
    of cost x (devices / years) / (1 + rate) ** t. With ``full_count`` every device joins in year 1,
    the upper value: cost x devices / (1 + rate).
    """
    if full_count:
        return cost_once * devices / (1 + rate)
    return cost_once * devices / years * level_factor(rate, years)


def break_even(avoided: float, devices: float, rate: float, years: int) -> float | None:
    """Payment per managed device per year that spends exactly the present value avoided.

    ``avoided`` over the sum of devices x (t / years) / (1 + rate) ** t; None when no device is managed.
    """
    if not devices:
        return None
    return avoided / (devices * ramp_factor(rate, years))
