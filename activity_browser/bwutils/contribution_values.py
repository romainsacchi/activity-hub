"""Numeric operations shared by desktop and browser contribution comparisons."""

import numpy as np


def normalize_contributions(contributions, total_range=True):
    magnitudes = np.abs(contributions).sum(axis=1, keepdims=True)
    if total_range:
        total = magnitudes
    else:
        net = np.abs(contributions.sum(axis=1, keepdims=True))
        total = np.where((net == 0) | ~np.isfinite(net), magnitudes, net)
    with np.errstate(divide="ignore", invalid="ignore"):
        result = 100.0 * contributions / total
    return np.where(total == 0, 0.0, result)


def contribution_row_order(values):
    """Rank contributors by the mean square of their visible, nonzero values."""
    present = (values != 0) & ~np.isnan(values)
    count = present.sum(axis=1)
    squares = np.square(values, out=np.zeros_like(values, dtype=float), where=present)
    means = np.divide(squares.sum(axis=1), count, out=np.full(len(count), -np.inf), where=count > 0)
    return np.argsort(-means, kind="stable")


def sort_contribution_values(values, limit=25, limit_type="number", total=None):
    if not total:
        total = np.abs(values).sum()
    if limit_type not in ("number", "percent", "cum_percent"):
        raise ValueError(f"Limit type must be 'number', 'percent', or 'cum_percent', not '{limit_type}'.")
    if limit_type != "number" and not 0 < limit <= 1:
        raise ValueError("Percentage limits must be greater than 0 and at most 1.")
    if limit_type == "number" and (int(limit) != limit or limit <= 0):
        raise ValueError("Number limit must be a positive whole number.")
    if total == 0 and limit_type == "cum_percent":
        raise ValueError("Cumulative percentage requires a nonzero contribution total.")

    results = np.column_stack((values, np.arange(values.shape[0])))
    if limit_type == "number":
        return results[np.argsort(np.abs(values))[::-1]][:int(limit)]
    if limit_type == "percent":
        results = results[np.abs(values) >= abs(total) * limit]
        return results[np.argsort(np.abs(results[:, 0]))[::-1]]
    results = results[np.argsort(np.abs(values))]
    include = np.cumsum(np.abs(results[:, 0])) / abs(total) >= 1 - limit
    return results[include][::-1]
