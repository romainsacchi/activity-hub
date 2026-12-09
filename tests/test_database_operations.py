import json

import bw2data as bd
from bw2data.tests import bw2test

from activity_browser.bwutils.database_operations import delete_databases


@bw2test
def test_database_deletion_records_external_exchange_before_database():
    bd.Database("provider").register()
    provider = bd.Database("provider").new_activity("provider", name="Provider", type="process")
    provider.save()
    bd.Database("consumer").register()
    consumer = bd.Database("consumer").new_activity("consumer", name="Consumer", type="process")
    consumer.save()
    edge = consumer.new_exchange(input=provider.key, amount=1, type="technosphere")
    edge.save()
    bd.projects.dataset.set_sourced()

    delete_databases(["provider"])

    assert "provider" not in bd.databases
    assert not list(consumer.exchanges())
    revisions = [json.loads(path.read_text()) for path in (bd.projects.dir / "revisions").glob("*.rev")]
    deleted_edge = next(revision for revision in revisions if any(
        item["type"] == "lci_edge" and item["change_type"] == "delete" and item["id"] == edge.id
        for item in revision["data"]
    ))
    deleted_database = next(revision for revision in revisions if any(
        item["type"] == "lci_database" and item["change_type"] == "database_delete" and item["id"] == "provider"
        for item in revision["data"]
    ))
    assert deleted_database["metadata"]["parent_revision"] == deleted_edge["metadata"]["revision"]
