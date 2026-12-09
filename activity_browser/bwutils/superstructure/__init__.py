# -*- coding: utf-8 -*-
from .dataframe import (scenario_names_from_df, scenario_replace_databases,
                        superstructure_from_arrays, superstructure_from_scenario_exchanges)
from .excel import get_sheet_names, import_from_excel
from .file_imports import ABCSVImporter, ABFeatherImporter, ABFileImporter
from .utils import (
    SUPERSTRUCTURE,
    _time_it_,
    edit_superstructure_for_string,
    is_flow_sdf_headers,
    is_partial_flow_sdf_headers,
    missing_superstructure_columns,
    parameters_to_sdf,
)


def __getattr__(name):
    if name == "SuperstructureManager":
        from .manager import SuperstructureManager

        return SuperstructureManager
    if name in {"SuperstructureContributions", "SuperstructureMLCA"}:
        from . import mlca

        return getattr(mlca, name)
    raise AttributeError(name)
