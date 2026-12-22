from typing import Sequence, Union

Number = Union[int, float]


def _validate_numbers(values, func_name):
    """Raise TypeError if any element of values is not a number."""
    for value in values:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TypeError(
                "{}() expects only numbers, got {}".format(
                    func_name, type(value).__name__
                )
            )


def average(values: Sequence[Number]) -> float:
    """Return the arithmetic mean of the values.

    Raises TypeError if any element is not a number.
    """
    if len(values) == 0:
        return 0
    _validate_numbers(values, "average")
    return sum(values) / len(values)


def median(values):
    """Return the median of the values.

    Raises TypeError if any element is not a number.
    Raises ValueError if values is empty.
    """
    if len(values) == 0:
        raise ValueError("median() requires at least one value")
    _validate_numbers(values, "median")
    ordered = sorted(values)
    count = len(ordered)
    middle = count // 2
    if count % 2 == 1:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2
