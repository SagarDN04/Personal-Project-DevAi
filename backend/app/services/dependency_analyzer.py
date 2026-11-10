"""Dependency Graph Analyzer Service for DevPilot AI.

Extracts directed dependency graphs, tracks import relationships,
identifies external dependencies, and detects circular import cycles.
"""

import logging
from typing import Any, Dict, List, Set, Tuple

from app.schemas.code_intelligence_schema import (
    CircularDependencyInfo,
    DependencyGraphResponse,
    FileIndexResponse,
    ImportRelationshipResponse,
)
from app.services.symbol_resolver import SymbolResolver

logger = logging.getLogger(__name__)


class DependencyAnalyzer:
    """Analyzes import relationships to build directed dependency graphs and detect cycles."""

    def __init__(self, indexed_files: List[FileIndexResponse]):
        self.indexed_files = indexed_files
        self.resolver = SymbolResolver(indexed_files)

    def analyze_dependencies(self, repository_id: str) -> DependencyGraphResponse:
        """Construct full dependency graph and detect circular dependencies.

        Args:
            repository_id: Repository workspace identifier.

        Returns:
            DependencyGraphResponse containing nodes, edges, external packages, and cycles.
        """
        nodes: List[str] = [f.file_path for f in self.indexed_files if f.file_path.endswith(".py")]
        edges: List[Dict[str, Any]] = []
        adjacency_list: Dict[str, List[str]] = {node: [] for node in nodes}
        external_dependencies: Set[str] = set()
        seen_edges: Set[Tuple[str, str]] = set()

        for file_info in self.indexed_files:
            source_file = file_info.file_path

            for import_info in file_info.imports:
                relationships = self.resolver.resolve_import(source_file, import_info)

                for rel in relationships:
                    if rel.import_type == "internal" and rel.resolved_target_file:
                        target = rel.resolved_target_file

                        # Avoid self-referencing loops in adjacency list unless explicitly imported
                        edge_key = (source_file, target)
                        if edge_key not in seen_edges and source_file != target:
                            seen_edges.add(edge_key)
                            edges.append(
                                {
                                    "source": source_file,
                                    "target": target,
                                    "imported_module": rel.imported_module,
                                    "symbol": rel.imported_symbol,
                                }
                            )
                            if source_file not in adjacency_list:
                                adjacency_list[source_file] = []
                            if target not in adjacency_list[source_file]:
                                adjacency_list[source_file].append(target)

                    elif rel.import_type == "external":
                        top_pkg = rel.imported_module.split(".")[0]
                        if top_pkg and not top_pkg.startswith("."):
                            external_dependencies.add(top_pkg)

        # Detect circular dependencies in adjacency graph
        cycles = self._detect_cycles(adjacency_list)

        return DependencyGraphResponse(
            repository_id=repository_id,
            nodes=sorted(nodes),
            edges=edges,
            adjacency_list={k: sorted(v) for k, v in adjacency_list.items() if v},
            internal_dependencies_count=len(edges),
            external_dependencies=sorted(list(external_dependencies)),
            circular_dependencies=cycles,
        )

    def _detect_cycles(self, adjacency_list: Dict[str, List[str]]) -> List[CircularDependencyInfo]:
        """Detect directed cycles in the dependency graph using DFS.

        Returns:
            List of unique CircularDependencyInfo objects.
        """
        cycles: List[CircularDependencyInfo] = []
        visited: Set[str] = set()
        recursion_stack: Set[str] = set()
        current_path: List[str] = []
        found_cycle_signatures: Set[str] = set()

        def dfs(node: str) -> None:
            visited.add(node)
            recursion_stack.add(node)
            current_path.append(node)

            for neighbor in adjacency_list.get(node, []):
                if neighbor not in visited:
                    dfs(neighbor)
                elif neighbor in recursion_stack:
                    # Cycle detected: extract sub-path from neighbor to current node
                    try:
                        cycle_start_idx = current_path.index(neighbor)
                        cycle_path = current_path[cycle_start_idx:] + [neighbor]

                        # Create canonical signature for cycle deduplication
                        # E.g., ['a.py', 'b.py', 'a.py'] and ['b.py', 'a.py', 'b.py'] are the same cycle
                        cycle_nodes = cycle_path[:-1]
                        min_node = min(cycle_nodes)
                        min_idx = cycle_nodes.index(min_node)
                        canonical = cycle_nodes[min_idx:] + cycle_nodes[:min_idx]
                        signature = " -> ".join(canonical)

                        if signature not in found_cycle_signatures:
                            found_cycle_signatures.add(signature)
                            chain_str = " -> ".join(cycle_path)
                            cycles.append(
                                CircularDependencyInfo(
                                    cycle=cycle_path,
                                    description=f"Circular dependency cycle detected: {chain_str}",
                                )
                            )
                    except ValueError:
                        pass

            current_path.pop()
            recursion_stack.remove(node)

        for node in adjacency_list.keys():
            if node not in visited:
                dfs(node)

        return cycles

