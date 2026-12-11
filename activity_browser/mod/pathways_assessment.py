"""Scoped Pathways 1.0.3 fixes for exact coverage and contribution grouping."""

from contextlib import contextmanager
from math import isfinite


class SkippedCombination(ValueError):
    """A requested combination lacks the input required to calculate it."""


@contextmanager
def observe_assessment(family, observed, classifications, classification_system):
    from pathways import lca, pathways

    calculate_year = pathways._calculate_year
    functional_units = lca.create_functional_units
    classify = lca.check_unclassified_activities
    process_region = lca.process_region
    if family == "edges":
        from .pathways_edges import characterization_matrix

        original_characterization = lca.create_edges_characterization_matrix

        def characterize(model, multilca_obj, methods, indices):
            return characterization_matrix(model, multilca_obj, methods, indices, classifications, classification_system)

        lca.create_edges_characterization_matrix = characterize

    def require_functional_units(*args, **kwargs):
        # Pathways falls back to a factor of 1 for unsupported unit conversions.
        # A finite score with that fallback would not represent the chosen demand.
        for variable in kwargs["variables"]:
            provider = kwargs["vars_idx"].get(variable)
            if provider is None:
                raise SkippedCombination("Pathways could not match a mapped inventory provider for this combination.")
            demand_unit = kwargs["scenarios"].attrs["units"][variable]
            provider_unit = provider["dataset"][2]
            units_map = kwargs["units_map"]
            try:
                lca.get_unit_conversion_factors(demand_unit, provider_unit, units_map)
            except KeyError:
                lhv = provider.get("lhv", {})
                try:
                    if not (lhv.get("unit") and isfinite(float(lhv.get("value"))) and float(lhv["value"]) != 0):
                        raise KeyError
                    lca.get_unit_conversion_factors(demand_unit, lhv["unit"], units_map)
                except (KeyError, TypeError, ValueError):
                    raise SkippedCombination(
                        f"Pathways has no conversion from {demand_unit} to {provider_unit} for {variable}."
                    ) from None
        return functional_units(*args, **kwargs)

    def observe_year(args):
        results = calculate_year(args)
        if results:
            observed.update((region, variable) for region, data in results.items() for variable in data["variables"])
        return results

    def classify_activities(*args, **kwargs):
        missing, classifications, reverse = classify(*args, **kwargs)
        # Pathways assigns new activities to "undefined" after allocating
        # its "unclassified" result category, silently dropping those impacts.
        for activity in missing:
            classifications[tuple(activity)] = "unclassified"
        return missing, classifications, reverse

    def process_mapped_region(args):
        # Pathways passes its solved MultiLCA as the tenth region argument.
        # Translate package IDs before native aggregation indexes the columns.
        lca_result = args[9]
        positions = lca_result.dicts.activity
        for name in ("acts_category_idx_dict", "acts_location_idx_dict"):
            groups = getattr(lca_result, name)
            setattr(lca_result, name, {
                label: [positions[key] for key in keys if key in positions]
                for label, keys in groups.items()
            })
        return process_region(args)

    pathways._calculate_year = observe_year
    lca.create_functional_units = require_functional_units
    lca.check_unclassified_activities = classify_activities
    lca.process_region = process_mapped_region
    try:
        yield
    finally:
        pathways._calculate_year = calculate_year
        lca.create_functional_units = functional_units
        lca.check_unclassified_activities = classify
        lca.process_region = process_region
        if family == "edges":
            lca.create_edges_characterization_matrix = original_characterization
