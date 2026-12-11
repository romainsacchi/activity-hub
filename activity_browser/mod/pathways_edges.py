"""Bridge Pathways 1.0.3 inventory metadata to edges 1.5.2."""


def characterization_matrix(model, multilca_obj, methods, indices, classifications, classification_system):
    """Apply static biosphere methods to the inventory edges built by Pathways."""
    import sparse
    from edges import EdgeLCIA
    from edges.utils import load_builtin_topologies
    from scipy.sparse import csr_matrix

    topology = load_builtin_topologies()[model]
    inventories = multilca_obj.inventories.values()
    shape = next(iter(inventories)).shape
    positions = {(row, col) for inventory in inventories for row, col in zip(*inventory.nonzero())}
    zero = csr_matrix(shape, dtype=float)
    if not positions:
        return sparse.stack([sparse.COO.from_scipy_sparse(zero) for _ in methods]), multilca_obj

    # Index IDs in a package need not equal positions in the solved matrices.
    suppliers = set(row for row, _ in positions)
    consumers = set(col for _, col in positions)
    biosphere = multilca_obj.dicts.biosphere
    activities = multilca_obj.dicts.activity
    flows = []
    for key, flow in indices["biosphere"].items():
        if key not in biosphere or biosphere[key] not in suppliers:
            continue
        categories = tuple(flow["categories"])
        # Premise's matrix index pads a compartment without a subcategory.
        if len(categories) == 2 and categories[1] in {"unspecified", ""}:
            categories = categories[:1]
        flows.append({**flow, "categories": list(categories), "position": biosphere[key]})
    providers = []
    for key, flow in indices["technosphere"].items():
        if key not in activities or activities[key] not in consumers:
            continue
        provider = {**flow, "position": activities[key]}
        code = classifications.get((flow["name"], flow["reference product"]))
        if code and code not in {"unclassified", "undefined"}:
            provider["classifications"] = {classification_system: [code]}
        providers.append(provider)
    multilca_obj.inventory = zero
    planes = []
    for method in methods:
        engine = EdgeLCIA(demand={}, method=method, lca=multilca_obj, additional_topologies=topology)
        engine.biosphere_edges = positions
        engine.biosphere_flows = flows
        engine.technosphere_flows = providers
        engine.position_to_technosphere_flows_lookup = {
            flow["position"]: {key: value for key, value in flow.items() if key != "position"}
            for flow in providers
        }
        engine.apply_strategies()
        engine.evaluate_cfs()
        matrix = engine.characterization_matrices["biosphere"]
        planes.append(sparse.COO.from_scipy_sparse(matrix if matrix is not None else zero))
    return sparse.stack(planes), multilca_obj
