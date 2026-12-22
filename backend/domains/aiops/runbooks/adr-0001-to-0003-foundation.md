# ADR-0001 to ADR-0003: Platform Topology and Lean Component Discipline

## ADR-0001 and ADR-0002: Single-Node Cluster Topology
`ADR-0001` (later superseded by `ADR-0008` MLOps pivot) framed the boundary between shared platform infrastructure and AI workloads. `ADR-0002` established single-node k3s topology: 2-node splitting yields zero etcd HA quorum (needs 3+ nodes), duplicates OS/k3s overhead, and provides zero failover for `local-path` PVs pinned to a node. Consolidating onto a single server node avoids memory fragmentation.

## ADR-0003: Remove Unused Shared Redis
`ADR-0003` removed `platform-db-redis` because Keycloak stores sessions in PostgreSQL and Harbor used internal Redis (`helm template` failed with `lookup` when switching to external secret without plaintext passwords). Principle: never keep shared infrastructure components without real active consumers on a constrained node.
