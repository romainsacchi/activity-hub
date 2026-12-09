# Share result cases within a calculation run

Results views share one explicit result case per completed calculation run. Links restore that case while the run is available, and comparison views change it through an explicit handoff. This lets a practitioner follow one result across contributions, traversals, and sensitivity analysis while keeping independent runs and their evidence separate.

Cross-view selection uses exact source identities. A Contribution Tree visit belongs to a path, a Sankey node represents a process, and a sensitivity result inherits the identity and scenario of its source Monte Carlo simulation. These distinctions preserve the separate traversal models in [ADR 0007](0007-sankey-calculated-graph-continues.md) and [ADR 0008](0008-graph-traversal-package.md).
