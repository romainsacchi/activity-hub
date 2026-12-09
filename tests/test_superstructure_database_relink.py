"""Tests for scenario database relinking during superstructure import."""

import pandas as pd
import bw2data as bd
from bw2data.tests import bw2test

from activity_browser.bwutils.superstructure import dataframe as ss_df
from activity_browser.bwutils.superstructure.activities import fill_df_keys_with_fields


def _activity_metadata():
    df = pd.DataFrame(
        [{
            "id": 1,
            "code": "act1",
            "database": "local_db",
            "name": "Process A",
            "product": "steel",
            "location": "GLO",
            "categories": None,
            "key": ("local_db", "act1"),
            "type": "process",
            "synonyms": None,
            "unit": "kg",
            "CAS number": None,
            "processor": None,
            "allocation": None,
            "allocation_factor": float("nan"),
            "properties": None,
        }]
    )
    df.index = pd.MultiIndex.from_tuples([("local_db", "act1")], names=["database", "code"])
    return df


def test_scenario_replace_databases_relinks_foreign_name():
    df = pd.DataFrame([{
        "from database": "foreign_db",
        "to database": "local_db",
        "from activity name": "Process A",
        "from categories": float("nan"),
        "from reference product": "steel",
        "from location": "GLO",
        "to activity name": "Other",
        "to categories": float("nan"),
        "to reference product": "other",
        "to location": "GLO",
        "from key": None,
        "to key": ("local_db", "act1"),
        "flow type": "technosphere",
    }])

    result = ss_df.scenario_replace_databases(df.copy(), {"foreign_db": "local_db"}, metadata_frame=_activity_metadata())

    assert result.loc[0, "from database"] == "local_db"
    assert result.loc[0, "from key"] == ("local_db", "act1")


def test_relinking_a_biosphere_flow_without_categories_keeps_the_flow_type():
    frame = pd.DataFrame([{
        "from database": "archived_biosphere", "to database": "local_db",
        "from activity name": "Mineral dust", "from categories": float("nan"),
        "from reference product": float("nan"), "from location": float("nan"),
        "to activity name": "Process A", "to categories": float("nan"),
        "to reference product": "steel", "to location": "GLO",
        "from key": ("archived_biosphere", "dust"), "to key": ("local_db", "act1"), "flow type": "biosphere",
    }])
    candidates = pd.DataFrame([
        {"database": "local_db", "name": "Mineral dust", "code": "dust", "type": "emission",
         "categories": None, "product": None, "location": None},
        {"database": "local_db", "name": "Mineral dust", "code": "other-dust", "type": "emission",
         "categories": ("air",), "product": None, "location": None},
        {"database": "local_db", "name": "Mineral dust", "code": "dust-process", "type": "process",
         "categories": None, "product": None, "location": None},
    ])
    linked = ss_df.scenario_replace_databases(frame, {"archived_biosphere": "local_db"}, metadata_frame=candidates)
    assert linked.loc[0, "from key"] == ("local_db", "dust")
    assert linked.loc[0, "to key"] == ("local_db", "act1")


@bw2test
def test_missing_biosphere_keys_match_only_the_listed_database_and_keep_explicit_keys():
    for database, codes in (("Imported elementary flows", ["flow-one"]), ("Other elementary flows", ["duplicate-a", "duplicate-b"])):
        bd.Database(database).write({(database, code): {"name": "Mineral dust", "categories": ("air",),
                                                       "unit": "kilogram", "type": "emission"} for code in codes})
    destination = ("inventory", "known-process")
    frame = pd.DataFrame([
        {"from database": database, "from activity name": "Mineral dust", "from categories": ("air",),
         "from key": None, "flow type": "biosphere", "to key": destination}
        for database in ("Imported elementary flows", "Other elementary flows")
    ])

    linked = fill_df_keys_with_fields(frame)

    assert linked.loc[0, "from key"] == ("Imported elementary flows", "flow-one")
    assert pd.isna(linked.loc[1, "from key"])
    assert linked["to key"].tolist() == [destination, destination]
