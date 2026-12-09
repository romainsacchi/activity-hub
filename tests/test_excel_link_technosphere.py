"""Excel import linking must respect the exchange's database."""
from copy import deepcopy

from activity_browser.bwutils.strategies import link_biosphere_by_database, link_technosphere_same_database


def _ev_case_like_dataset():
    """Local market plus a same-named technosphere input from another database."""
    return [
        {
            "database": "EV case",
            "code": "local_market",
            "name": "market for electricity, low voltage",
            "location": "NL",
            "unit": "kilowatt hour",
            "reference product": "electricity, low voltage",
            "exchanges": [
                {
                    "type": "production",
                    "amount": 1,
                    "name": "market for electricity, low voltage",
                    "database": "EV case",
                    "location": "NL",
                    "unit": "kilowatt hour",
                    "reference product": "electricity, low voltage",
                },
                {
                    "type": "technosphere",
                    "amount": 1,
                    "name": "market for electricity, low voltage",
                    "database": "ei3.11-REMIND",
                    "location": "NL",
                    "unit": "kilowatt hour",
                    "reference product": "electricity, low voltage",
                },
                {
                    "type": "technosphere",
                    "amount": 0.25,
                    "name": "market for electricity, low voltage",
                    "database": "EV case",
                    "location": "NL",
                    "unit": "kilowatt hour",
                    "reference product": "electricity, low voltage",
                },
            ],
        }
    ]


def test_foreign_database_technosphere_not_self_linked():
    data = link_technosphere_same_database(deepcopy(_ev_case_like_dataset()))
    exchanges = data[0]["exchanges"]
    production = next(e for e in exchanges if e["type"] == "production")
    foreign = next(e for e in exchanges if e.get("database") == "ei3.11-REMIND")
    local = next(
        e
        for e in exchanges
        if e["type"] == "technosphere" and e.get("database") == "EV case"
    )

    assert production.get("input") == ("EV case", "local_market")
    assert local.get("input") == ("EV case", "local_market")
    assert "input" not in foreign


def test_explicit_internal_elementary_flow_prefers_workbook(monkeypatch):
    dust = {"name": "Mineral dust", "unit": "kilogram", "categories": ("air",)}
    other_dust = {**dust, "name": "Other dust"}
    providers = [
        {**dust, "database": "default emissions", "code": "identical-external", "type": "emission"},
        {**other_dust, "database": "default emissions", "code": "external-only", "type": "emission"},
    ]
    monkeypatch.setattr("activity_browser.bwutils.strategies.bd.Database", lambda _name: providers)
    internal = {**dust, "database": "Workbook", "type": "biosphere"}
    external = {**dust, "database": "default emissions", "type": "biosphere"}
    unknown = {**other_dust, "database": "Workbook", "type": "biosphere"}
    data = [
        {**dust, "database": "Workbook", "code": "internal-dust", "type": "emission"},
        {"name": "Process", "database": "Workbook", "code": "construction", "type": "process",
         "exchanges": [internal, external, unknown]},
    ]

    assert link_biosphere_by_database(data) is data
    assert internal["input"] == ("Workbook", "internal-dust")
    assert external["input"] == ("default emissions", "identical-external")
    assert "input" not in unknown
