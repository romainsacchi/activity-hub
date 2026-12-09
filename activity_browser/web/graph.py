"""Browser adapter for the shared Brightway Graph Explorer."""

from uuid import uuid4

from activity_browser.bwutils.commontasks import database_is_locked, is_node_process
from activity_browser.bwutils.graph_explorer.explorer import FlowKey, GraphExplorer
from activity_browser.bwutils.graph_explorer.inventory import BrightwayInventory

from .activity_actions import get_activity, require_writable


class ExplorerViews:
    def __init__(self):
        self.views = {}

    def dispatch(self, values):
        operation = values.get("operation")
        result = {}
        if operation == "open":
            node = get_activity(values.get("activity"))
            if not is_node_process(node):
                raise ValueError("Open the Graph Explorer from a process.")
            identifier = uuid4().hex
            explorer = GraphExplorer(node.id, BrightwayInventory())
            if len(self.views) >= 24:
                self.views.pop(next(iter(self.views)))
            self.views[identifier] = explorer
        else:
            identifier = values.get("id")
            explorer = self.views.get(identifier)
            if explorer is None:
                raise ValueError("Reopen the Graph Explorer for this Project.")
            if operation == "all-links":
                explorer.direct_only = values.get("enabled") is not True
            elif operation == "reset":
                explorer.inventory.invalidate()
                fresh = GraphExplorer(explorer.center_id, explorer.inventory)
                fresh.direct_only = explorer.direct_only
                self.views[identifier] = explorer = fresh
            elif operation == "drop-providers":
                from .flow_actions import drop_providers

                activity = get_activity(str(explorer.center_id))
                require_writable(activity.key[0])
                result = drop_providers(activity, values.get("providers"))
                self.edit(explorer, {"operation": "refresh"}, explorer.center_id)
            else:
                default_host = explorer.center_id if operation == "refresh" else 0
                host = int(values.get("host", default_host))
                if host not in explorer.visible:
                    raise ValueError("Choose a visible process in the graph.")
                self.edit(explorer, values, host)
        graph = explorer.payload()
        for node in graph["nodes"]:
            if node["kind"] == "process":
                node["readOnly"] = database_is_locked(node["database"])
        return {"id": identifier, "directOnly": explorer.direct_only, **graph, **result}

    @staticmethod
    def edit(explorer, values, host):
        operation = values.get("operation")
        side = values.get("side")
        if operation in {"expand", "expand-listed", "collapse"} and side not in {"upstream", "downstream"}:
            raise ValueError("Choose suppliers or consumers.")
        match operation:
            case "expand":
                explorer.expand_side(host, side)
            case "expand-listed":
                explorer.expand_listed_side(host, side)
            case "collapse":
                explorer.collapse_side(host, side)
            case "expand-flow":
                key = FlowKey.from_dict(values["flow"])
                explorer.expand_flow(host, key, all_remaining=values.get("all") is True)
            case "remove":
                explorer.remove_process(host)
            case "select":
                explorer.select(host)
            case "refresh":
                explorer.inventory.invalidate()
                explorer.refresh_listed_exchanges(host)
            case _:
                raise ValueError("Choose a graph action.")
