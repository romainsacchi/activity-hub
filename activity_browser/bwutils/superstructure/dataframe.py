# -*- coding: utf-8 -*-
import ast
from typing import List, Tuple

import numpy as np
import pandas as pd
import bw2data as bd
import bw_functional as bf
from ..activity_metadata import read_primary_metadata
from ..commontasks import biosphere_node_types
from ..errors import ScenarioDatabaseNotFoundError
from ..utils import Index
from .activities import data_from_index
from .utils import SUPERSTRUCTURE


def superstructure_from_arrays(
    samples: np.ndarray, indices: np.ndarray, names: List[str] = None
) -> pd.DataFrame:
    """Process indices into the superstructure itself, the samples represent
    the scenarios.
    """
    assert samples.ndim == 2, "Samples array should be 2-dimensional"
    assert indices.ndim == 1, "Indices array should be 1-dimensional"
    assert samples.shape[0] == indices.shape[0], "Length mismatch between arrays"
    if names is not None:
        assert (
            len(names) == samples.shape[1]
        ), "Number of names should match number of samples columns"
        names = pd.Index(names)
    else:
        names = pd.Index(["scenario{}".format(i + 1) for i in range(samples.shape[1])])

    # Construct superstructure from indices
    superstructure = pd.DataFrame(map(data_from_index, indices), columns=SUPERSTRUCTURE)
    # Construct scenarios from samples
    scenarios = pd.DataFrame(samples, columns=names)

    df = pd.concat([superstructure, scenarios], axis=1)
    return df


def superstructure_from_scenario_exchanges(scenarios: dict[str, dict[int, float]]):
    from activity_browser.bwutils.commontasks import exchanges_to_sdf
    from bw2data import Edge

    scenarios = transpose_scenarios_to_exchange_ids(scenarios)
    df = pd.DataFrame(columns=SUPERSTRUCTURE)

    for exchange_id, amounts in scenarios.items():
        if exchange_is_from_functional_backend(exchange_id):
            df = pd.concat([df, mf_exchange_to_sdf(exchange_id, amounts)], ignore_index=True)
        else:
            df = pd.concat([df, regular_exchange_to_sdf(exchange_id, amounts)], ignore_index=True)

    return df


def regular_exchange_to_sdf(exchange_id: int, scenarios: dict[str, float]):
    from activity_browser.bwutils.commontasks import exchanges_to_sdf

    exc = bd.Edge(bd.Edge.ORMDataset.get_by_id(exchange_id)).as_dict()
    df = exchanges_to_sdf([exc])
    df.drop(columns=["amount"], inplace=True)
    for scenario, amount in scenarios.items():
        df[scenario] = amount

    return df


def mf_exchange_to_sdf(exchange_id: int, scenarios: dict[str, float]):
    from activity_browser.bwutils.commontasks import exchanges_to_sdf

    exc = bf.MFExchange(bf.MFExchange.ORMDataset.get_by_id(exchange_id))

    df = exchanges_to_sdf(exc.virtual_edges)
    df.drop(columns=["amount"], inplace=True)
    for scenario, amount in scenarios.items():
        exc["amount"] = amount
        df[scenario] = [edge["amount"] for edge in exc.virtual_edges]

    return df


def exchange_is_from_functional_backend(exchange_id: int):
    db = bd.Edge.ORMDataset.get_by_id(exchange_id).output_database
    return bd.databases[db].get("backend") == "functional_sqlite"


def transpose_scenarios_to_exchange_ids(scenarios: dict[str, dict[int, float]]) -> dict[int, dict[str, float]]:
    """
    Transpose a dictionary of scenarios to organize data by exchange IDs.

    Parameters
    ----------
    scenarios : dict[str, dict[int, float]]
        A dictionary where keys are scenario names (str) and values are dictionaries
        mapping exchange IDs (int) to amounts (float).

    Returns
    -------
    dict[int, dict[str, float]]
        A dictionary where keys are exchange IDs (int) and values are dictionaries
        mapping scenario names (str) to amounts (float).
    """
    scenarios_by_exchange = {}

    for scenario, exchanges in scenarios.items():
        for exchange_id, amount in exchanges.items():
            if exchange_id not in scenarios_by_exchange:
                scenarios_by_exchange[exchange_id] = {}
            scenarios_by_exchange[exchange_id][scenario] = amount

    return scenarios_by_exchange


def arrays_from_indexed_superstructure(
    df: pd.DataFrame, *, metadata_frame=None,
) -> Tuple[np.ndarray, np.ndarray]:
    result = np.zeros(df.shape[0], dtype=object)

    meta = (read_primary_metadata() if metadata_frame is None else metadata_frame)["id"]
    meta.index = meta.index.to_flat_index()

    id_df = pd.merge(df, meta, left_on="input", right_index=True).rename(columns={"id":"input_id"})
    id_df = pd.merge(id_df, meta, left_on="output", right_index=True).rename(columns={"id": "output_id"})
    id_df = id_df.reset_index()
    id_df = id_df[["input", "output", "input_id", "flow", "output_id"]]

    for i, data in enumerate(id_df.itertuples()):
        result[i] = Index.build_from_dict(
            {"input": data.input, "output": data.output, "flow type": data.flow, "input_id": data.input_id, "output_id": data.output_id}
        )
    return result, df.to_numpy(dtype=float)


def filter_databases_indexed_superstructure(
    df: pd.DataFrame, include: set
) -> pd.DataFrame:
    """Filters the given superstructure so that only indexes where the output
    database is in the `include` set are valid.
    """
    return df.loc[[x[1][0] in include for x in df.index.to_flat_index()], :]


def scenario_columns(df: pd.DataFrame) -> pd.Index:
    # 'sort=False' ensures that order of scenario names is not altered.
    return df.columns.difference(SUPERSTRUCTURE, sort=False)


def ensure_string_scenario_names(df: pd.DataFrame) -> pd.DataFrame:
    """Coerce scenario column names to strings (Excel/CSV may yield ints)."""
    scen = scenario_columns(df)
    if scen.empty:
        return df
    return df.rename(
        columns={c: str(c).replace("\n", " ").replace("\r", "") for c in scen}
    )


def scenario_names_from_df(df: pd.DataFrame) -> List[str]:
    """Returns the list of scenario names from a given superstructure.

    Strip out any possible carriage returns (excel junk)
    """
    cols = scenario_columns(df)
    return [str(x).replace("\n", " ").replace("\r", "") for x in cols]


def scenario_replace_databases(df_: pd.DataFrame, replacements: dict, *, metadata_frame: pd.DataFrame) -> pd.DataFrame:
    """For a provided dataframe the function will check for the presence of a unidentified database for all rows.
    If an unidentified database is found as a key in the replacements argument the corresponding value provided is used
    to provide an alternative database. The corresponding key for the activity from the unidentified database is
    collected from the provided alternative.

    If an activity cannot be identified within the provided database a warning message is provided. The process can
    either be terminated, or can proceed without replacement of those activities not identified (the unidentified
    database names in these instances will be retained)

    Raises
    ------
    ScenarioDatabaseNotFoundError

    Parameters
    ----------

    df_ : the dataframe that is produced from the supplied scenario files provided to the AB

    replacements : a dictionary of key-value pairs where the key corresponds to the database in the supplied dataframe
            and the value corresponds to the respective database in the local brightway environment

    bw_dbs : a list of Brightway databases held locally

    Returns
    -------
    """

    def exchange_replace_database(ds: pd.Series) -> pd.Series | None:
        """Return the row with both endpoints resolved, or None if either fails."""
        ds_ = ds.copy()
        for i, field in enumerate([FROM_FIELDS, TO_FIELDS]):
            db_name = ds_[["from database", "to database"][i]]
            # check for the relevance of the particular field
            if db_name not in replacements.keys():
                continue
            try:
                key = activity_metadata[
                    (activity_metadata["database"] == replacements[db_name]) &
                    (activity_metadata["name"] == ds_[field[0]])
                ]
                categories = ds_[field[1]]
                flow_type = ds_.get("flow type")
                if isinstance(categories, str) and categories.strip():
                    categories = ast.literal_eval(categories)
                elementary = isinstance(categories, category_types) or (
                    i == 0 and isinstance(flow_type, str) and flow_type == "biosphere"
                )
                if "type" in key:
                    key = key.loc[key["type"].isin(elementary_types) == elementary]
                if elementary:
                    categories = tuple(categories) if isinstance(categories, category_types) else ()
                    key = key.loc[key["categories"].map(
                        lambda path: (tuple(path) if isinstance(path, category_types) else ()) == categories
                    )]
                else:
                    key = key.loc[(key["product"] == ds_[field[2]]) & (key["location"] == ds_[field[3]])]
                if len(key) != 1:
                    raise ValueError("The replacement database must match exactly one Activity.")
                # replace the records that can be found
                for j, col in enumerate(
                    [["from key", "from database"], ["to key", "to database"]][i]
                ):
                    ds_.loc[col] = (
                        (key["database"].iloc[0], key["code"].iloc[0])
                        if j == 0
                        else key["database"].iloc[0]
                    )
            except (SyntaxError, ValueError):
                return None
        return ds_

    # Create a new database from those records in the scenario files that include exchanges where a replacement database
    # is required
    df = df_.loc[
        (df_["from database"].isin(replacements.keys()))
        | (df_["to database"].isin(replacements.keys()))
    ].copy(True)

    # A LIST OF FIELDS FOR ITERATION
    FROM_FIELDS = pd.Index(
        [
            "from activity name",
            "from categories",
            "from reference product",
            "from location",
        ]
    )
    TO_FIELDS = pd.Index(
        ["to activity name", "to categories", "to reference product", "to location"]
    )
    elementary_types = biosphere_node_types()
    category_types = (tuple, list, np.ndarray)

    changes = ["from database", "from key", "to database", "to key"]

    # Project metadata already contains all Brightway databases after startup.
    activity_metadata = metadata_frame.reset_index(drop=True)

    failed = []
    for idx, row in df.iterrows():
        linked = exchange_replace_database(row)
        if linked is None:
            failed.append(idx)
        else:
            df.loc[idx, changes] = linked[changes]

    if failed:
        raise ScenarioDatabaseNotFoundError(f"Could not relink {len(failed)} scenario exchange(s).", rows=failed)
    df_.loc[df.index] = df
    return df_
