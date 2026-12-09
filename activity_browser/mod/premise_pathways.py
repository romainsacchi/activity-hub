"""Compatibility for Premise's Pathways variable-mapping writer."""


_METALS_DIAGNOSTICS = {
    "material decisions",
    "material update metrics",
    "applied market shares",
    "market diagnostics",
    "resource diagnostics",
    "methodology",
}


def create_pathways_datapackage(exporter, *, name, transformations):
    write_mapping = getattr(exporter, "_add_variables_mapping", None)
    if write_mapping is None:
        exporter.create_datapackage(name=name, transformations=transformations)
        return

    def write_activity_mappings():
        # Premise stores metals diagnostics beside lists of activities. Its
        # Pathways writer expects every entry to contain activity identities.
        original = []
        try:
            for scenario in exporter.datapackage.scenarios:
                mapping = scenario["mapping"]
                if "metals" in mapping:
                    original.append((scenario, mapping))
                    scenario["mapping"] = {
                        **mapping,
                        "metals": {
                            key: activities for key, activities in mapping["metals"].items()
                            if key not in _METALS_DIAGNOSTICS
                        },
                    }
            return write_mapping()
        finally:
            for scenario, mapping in original:
                scenario["mapping"] = mapping

    exporter._add_variables_mapping = write_activity_mappings
    try:
        exporter.create_datapackage(name=name, transformations=transformations)
    finally:
        exporter._add_variables_mapping = write_mapping
