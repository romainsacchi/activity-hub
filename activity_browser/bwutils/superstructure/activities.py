import numpy as np
import pandas as pd

import bw2data as bd
from bw2data.backends import ActivityDataset

from activity_browser.bwutils.commontasks import biosphere_node_types


def construct_ad_data(row) -> tuple:
    """Take a namedtuple from the method below and convert it into two tuples.

    Used to fill out missing information in the superstructure.
    """
    key = (row.database, row.code)
    if row.type not in biosphere_node_types():
        data = (row.name, row.product, row.location, np.nan, row.database)
    elif "categories" in row.data:
        data = (row.name, np.nan, np.nan, row.data["categories"], row.database)
    else:
        data = (row.name, np.nan, np.nan, np.nan, row.database)
    return key, data


def data_from_index(index: tuple) -> dict:
    """Take the given 'Index' tuple and build a complete SUPERSTRUCTURE row
    from it.
    """
    from_key, to_key = index[0], index[1]
    from_key, from_data = construct_ad_data(
        ActivityDataset.get(database=from_key[0], code=from_key[1])
    )
    to_key, to_data = construct_ad_data(
        ActivityDataset.get(database=to_key[0], code=to_key[1])
    )
    return {
        "from activity name": from_data[0],
        "from reference product": from_data[1],
        "from location": from_data[2],
        "from categories": from_data[3],
        "from database": from_data[4],
        "from key": from_key,
        "to activity name": to_data[0],
        "to reference product": to_data[1],
        "to location": to_data[2],
        "to categories": to_data[3],
        "to database": to_data[4],
        "to key": to_key,
        "flow type": index[2] if len(index) > 2 else np.nan,
    }


def fill_df_keys_with_fields(df: pd.DataFrame) -> pd.DataFrame:
    """Fill missing keys using unique metadata matches within the listed database."""
    elementary_types = biosphere_node_types()
    for side in ("from", "to"):
        key = f"{side} key"
        missing = df[key].isna()
        if not missing.any():
            continue
        names = f"{side} activity name"
        databases = f"{side} database"
        matches = {}
        for database, entries in df.loc[missing].groupby(databases):
            labels = entries[names].dropna().unique().tolist()
            for start in range(0, len(labels), 800):
                query = (ActivityDataset.select().where(
                    (ActivityDataset.database == database) & (ActivityDataset.name.in_(labels[start:start + 800]))
                ).namedtuples())
                for item in query.iterator():
                    if item.type in elementary_types:
                        metadata = (database, item.name, tuple(item.data.get("categories") or ()))
                    else:
                        metadata = (database, item.name, item.product, item.location)
                    matches[metadata] = None if metadata in matches else (database, item.code)

        def match(row):
            categories = row[f"{side} categories"]
            if isinstance(categories, (tuple, list)) or (side == "from" and row["flow type"] == "biosphere"):
                categories = tuple(categories) if isinstance(categories, (tuple, list)) else ()
                fields = (row[databases], row[names], categories)
            else:
                product, location = row[f"{side} reference product"], row[f"{side} location"]
                fields = (row[databases], row[names], product if pd.notna(product) else None, location if pd.notna(location) else None)
            return matches.get(fields) or np.nan

        df[key] = df[key].astype(object)
        df.loc[missing, key] = df.loc[missing].apply(match, axis=1)
    return df


def get_activities_from_keys(
    df: pd.DataFrame, db: str = bd.config.biosphere
) -> pd.DataFrame:
    """
    Uses the BW SQL database to generate a list of Activities from the input dataframe.
    Returns a pandas dataframe that contains any keys that do not identify to an Activity in BW.

    parameters
    ----------
    df: pandas dataframe for a scenario

    db: the database name to check the Activities from the dataframe to
    """
    # SQLite has a limit for bound query variables (often 999). Large scenario
    # files can easily exceed this when we query `code.in_(...)` in one go.
    max_sql_variables = 900

    def existing_flows_for_codes(codes) -> set[tuple[str, str]]:
        unique_codes = list(set(codes))
        if not unique_codes:
            return set()

        found = set()
        for i in range(0, len(unique_codes), max_sql_variables):
            chunk = unique_codes[i:i + max_sql_variables]
            query = (
                ActivityDataset.select(ActivityDataset.code, ActivityDataset.database)
                .where(
                    (ActivityDataset.database == db)
                    & (ActivityDataset.code.in_(chunk))
                )
                .namedtuples()
            )
            found.update((row.database, row.code) for row in query.iterator())
        return found

    data_f = df.loc[(df["from database"] == db)]
    data_t = df.loc[(df["to database"] == db)]
    flows = set()
    if not data_f.empty:
        _, f_keys = zip(*data_f.loc[:, "from key"])  # extract just the key, avoiding the database
        flows.update(existing_flows_for_codes(f_keys))
    if not data_t.empty:
        _, t_keys = zip(*data_t.loc[:, "to key"])  # look at the above code block
        flows.update(existing_flows_for_codes(t_keys))
    absent = pd.concat(
        [
            data_f.loc[
                ~(data_f["from key"].isin(flows)) & (data_f["from database"] == db)
            ],
            data_t.loc[~(data_t["to key"].isin(flows)) & (data_t["to database"] == db)],
        ],
        ignore_index=False,
        axis=0,
    )
    # absent includes those exchanges where one of the keys was not found in the respective database
    return absent
