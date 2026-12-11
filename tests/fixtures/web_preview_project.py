"""Create reproducible local Brightway data for browser verification."""

import argparse
import os

import bw2data as bd


def create_project(suppliers):
    bd.projects.set_current("Alpine materials", update=False)
    dust = ("biosphere", "dust")
    stone = ("inventory", "stone")
    bd.Database("biosphere").write({
        dust: {"name": "Mineral dust", "unit": "kilogram", "type": "emission"},
    })

    def process(key, name, product, emissions, inputs=()):
        return {
            "name": name, "reference product": product, "unit": "kilogram",
            "location": "CH", "type": "processwithreferenceproduct",
            "exchanges": [
                {"input": key, "amount": 1, "type": "production"},
                {"input": dust, "amount": emissions, "type": "biosphere", "uncertainty type": 3,
                 "loc": emissions, "scale": 0.125},
                *inputs,
            ],
        }

    inventory = {}
    inputs = []
    for index in range(suppliers):
        key = ("inventory", f"supplier-{index + 1:03}")
        product = ("Gravel", "Transport", "Limestone", "Cement", "Steel", "Electricity")[index % 6]
        emissions = ((index % 8) - 2) / 7
        inventory[key] = process(key, f"{product} supplier {index + 1:02}", product, emissions)
        inputs.append({"input": key, "amount": (index % 5 + 1) / 4, "type": "technosphere"})
    inventory[stone] = process(stone, "Stone quarry", "stone", 1.5, inputs)
    bd.Database("inventory").write(inventory)
    bd.databases["inventory"].update(read_only=False, workspace_output_id="preview-inventory")
    bd.databases.flush()
    method = bd.Method(("Illustrative", "Air emissions"))
    method.register(unit="kg eq")
    method.write([(dust, 2)])
    bd.calculation_setups["Quarry assessment"] = {"inv": [{stone: 2}], "ia": [method.name]}
    bd.calculation_setups["Empty setup"] = {"inv": [], "ia": []}
    bd.calculation_setups.serialize()

    os.environ["ACTIVITY_HUB_WORKER"] = "1"
    from activity_browser.bwutils.workspace_outputs import record_output

    record_output(
        bd.projects.dir, title="Alpine quarry inventory", workspace="Premise",
        kind="Database", version="fixture", project_name=bd.projects.current,
        provenance={"Database identity": "preview-inventory", "Source": "Web preview fixture"},
        database="inventory",
    )
    bd.projects.set_current("Archive", update=False)
    key = ("reference", "archive")
    bd.Database("reference").write({
        key: {"name": "Archive process", "unit": "kilogram", "type": "processwithreferenceproduct",
              "exchanges": [{"input": key, "amount": 1, "type": "production"}]},
    })
    bd.databases["reference"]["read_only"] = True
    bd.databases.flush()

    import bw_functional as functional
    from basic import DATABASE

    database = functional.FunctionalSQLiteDatabase("functional")
    database.write(database.relabel_data(DATABASE, "basic", "functional"), process=False, signal=False)

    bd.projects.set_current("Legacy quarry", update=False)
    legacy = ("legacy inventory", "quarry")
    legacy_dust = ("legacy biosphere", "dust")
    bd.Database(legacy_dust[0]).write({
        legacy_dust: {"name": "Legacy mineral dust", "unit": "kilogram", "type": "emission"},
    })
    bd.Database("legacy inventory").write({
        legacy: {"name": "Legacy quarry", "reference product": "stone", "unit": "kilogram", "type": "process",
                 "exchanges": [{"input": legacy, "amount": 1, "type": "production"},
                               {"input": legacy_dust, "amount": 1.5, "type": "biosphere"}]},
    })
    legacy_method = bd.Method(("Legacy", "Dust"))
    legacy_method.register(unit="kg eq")
    legacy_method.write([(legacy_dust, 4)])
    legacy_activity = bd.get_node(key=legacy)
    legacy_activity["type"] = "process"
    legacy_activity.save(signal=False)
    bd.calculation_setups["Legacy quarry assessment"] = {
        "inv": [{legacy: 1}, {legacy_activity.id: 2}], "ia": [legacy_method.name],
    }
    bd.calculation_setups.serialize()
    bd.projects.dataset.data["25"] = False
    bd.projects.dataset.save()


    bd.projects.set_current("Alpine materials", update=False)
    bd.projects.copy_project("Scenario provider fixtures", switch=True)
    future = bd.Database("inventory").copy("Future inventory")
    for exchange in bd.get_node(key=("Future inventory", "stone")).biosphere():
        exchange["amount"] = 5
        exchange.save()
    future.process()
    bd.databases["Future inventory"]["workspace_provenance"] = {"Tool": "Premise", "Source database": "inventory"}
    bd.databases.flush()
    bd.projects.set_current("CLIC fixtures", update=False)
    bio = "clic-biosphere"
    carbon = (bio, "flow")
    bd.Database(bio).write({
        carbon: {"name": "Carbon dioxide", "categories": ("air",), "unit": "kilogram", "type": "emission"},
    })
    for release in ("3.12", "3.10", "3.10.1"):
        background = f"ecoinvent-{release}-cutoff"
        supply = (background, "supplier")
        bd.Database(background).write({
            supply: {"name": "Test supply", "reference product": "input", "location": "CH", "unit": "kilogram",
                     "type": "processwithreferenceproduct", "exchanges": [
                         {"input": supply, "amount": 1, "type": "production"},
                         {"input": carbon, "amount": 3, "type": "biosphere"},
                     ]},
        })


def create_results_cases():
    bd.projects.set_current("Alpine materials", update=False)
    bd.projects.copy_project("Results cases", switch=True)
    database = bd.Database("inventory")
    quarry = database.get("stone")
    alternate = database.new_activity(code="alternate", name="Stone quarry", location="DE", unit="kilogram",
                                      type="processwithreferenceproduct", **{"reference product": "stone"})
    alternate.save()
    alternate.new_exchange(input=alternate.key, amount=1, type="production").save()
    alternate.new_exchange(input=("biosphere", "dust"), amount=2, type="biosphere", **{
        "uncertainty type": 3, "loc": 2, "scale": 0.125,
    }).save()
    alternate.new_exchange(input=quarry.key, amount=0.5, type="technosphere").save()
    first, second = database.get("supplier-001"), database.get("supplier-002")
    first.new_exchange(input=second.key, amount=0.2, type="technosphere").save()
    second.new_exchange(input=first.key, amount=0.3, type="technosphere").save()
    biosphere = bd.Database("biosphere")
    runoff = biosphere.new_activity(code="dust-runoff", name="Mineral dust", type="emission", unit="kilogram", categories=("water",))
    runoff.save()
    biosphere.process()
    alternate.new_exchange(input=runoff.key, amount=.2, type="biosphere", **{
        "uncertainty type": 3, "loc": .2, "scale": .02,
    }).save()
    balancing = database.new_activity(code="balance", name="Balance control", unit="kilogram",
                                      type="processwithreferenceproduct", **{"reference product": "balance"})
    balancing.save()
    balancing.new_exchange(input=balancing.key, amount=1, type="production").save()
    balancing.new_exchange(input=runoff.key, amount=-(1 - 1e-9), type="biosphere").save()
    balancing.new_exchange(input=first.key, amount=0.5, type="technosphere").save()
    balancing.new_exchange(input=("biosphere", "dust"), amount=1 - (.5 / (1 - .2 * .3)) * (-2 / 7 + .2 * -1 / 7),
                           type="biosphere").save()
    for index in range(24):
        supplier = database.new_activity(code=f"balance-{index:02d}", name=f"Balance supplier {index:02d}",
                                         unit="kilogram", type="processwithreferenceproduct",
                                         **{"reference product": "balance input"})
        supplier.save()
        supplier.new_exchange(input=supplier.key, amount=1, type="production").save()
        supplier.new_exchange(input=runoff.key, amount=.025 * (-1) ** index, type="biosphere").save()
        balancing.new_exchange(input=supplier.key, amount=1, type="technosphere").save()
    database.process()
    baseline = bd.Method(("Illustrative", "Air emissions"))
    baseline.write([(("biosphere", "dust"), 2), (runoff.key, 2)])
    method = bd.Method(("Illustrative", "Alternate emissions"))
    method.register(unit="kg eq")
    method.write([(("biosphere", "dust"), 3), (runoff.key, 4)])
    bd.calculation_setups["Multi-case assessment"] = {
        "inv": [{quarry.key: 1}, {alternate.key: 1}],
        "ia": [("Illustrative", "Air emissions"), method.name],
    }
    bd.calculation_setups["Near-zero balance"] = {"inv": [{balancing.key: 1}], "ia": [baseline.name]}
    bd.calculation_setups.serialize()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--suppliers", type=int, default=0)
    cli.add_argument("--results-cases", action="store_true")
    args = cli.parse_args()
    create_project(args.suppliers)
    if args.results_cases:
        create_results_cases()
