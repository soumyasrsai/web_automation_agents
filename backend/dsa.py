"""
core/dsa.py — DSA Structures: N-ary Agent Tree + Directed Page Dependency Graph

AgentTree (N-ary Tree):
  - GrandPlanner (root)
      └── PagePlanner per page
            ├── DOMAnalyst → LocatorOptimizer
            ├── TestDataAgent
            ├── CodeAgent
            └── HealingLoop → TestRunner / DebugAgent / CriticAgent / PatchAgent
  - ReportAgent (global leaf)

PageDependencyGraph (Directed Graph, adjacency list):
  - Vertices: pages
  - Edges: next_page links + sequential default edges
  - Topological sort: Kahn's algorithm for deterministic execution order
  - Cycle detection: falls back to insertion order on cycle
"""
from __future__ import annotations
from typing import Optional, List, Dict, Any


# ═══════════════════════════════════════════════════════════════════════
# N-ary Tree: Agent Hierarchy
# ═══════════════════════════════════════════════════════════════════════

class TreeNode:
    """N-ary tree node representing one agent in the hierarchy."""

    def __init__(self, agent_name: str, agent_type: str = "agent"):
        self.agent_name = agent_name
        # Types: root | planner | scanner | generator | runner | healer | reporter
        self.agent_type = agent_type
        self.children: List[TreeNode] = []
        self.status: str = "idle"   # idle | running | done | failed | skipped
        self.result: Any = None
        self.started_at: Optional[float] = None
        self.finished_at: Optional[float] = None
        self.metadata: Dict[str, Any] = {}

    def add_child(self, node: TreeNode) -> TreeNode:
        self.children.append(node)
        return node

    def find(self, agent_name: str) -> Optional[TreeNode]:
        """DFS search for a node by agent name."""
        if self.agent_name == agent_name:
            return self
        for child in self.children:
            result = child.find(agent_name)
            if result:
                return result
        return None

    def set_status(self, status: str, **metadata):
        """Update node status and optionally attach metadata."""
        import time
        self.status = status
        if status == "running" and self.started_at is None:
            self.started_at = time.time()
        elif status in ("done", "failed", "skipped"):
            import time as t
            self.finished_at = t.time()
        self.metadata.update(metadata)

    def elapsed(self) -> str:
        import time
        if self.started_at is None:
            return ""
        end = self.finished_at or time.time()
        secs = end - self.started_at
        return f"{secs:.1f}s"

    def depth(self) -> int:
        if not self.children:
            return 1
        return 1 + max(c.depth() for c in self.children)

    def node_count(self) -> int:
        return 1 + sum(c.node_count() for c in self.children)

    def to_dict(self) -> dict:
        return {
            "agent": self.agent_name,
            "type": self.agent_type,
            "status": self.status,
            "elapsed": self.elapsed(),
            "metadata": self.metadata,
            "children": [c.to_dict() for c in self.children],
        }

    def __repr__(self):
        return f"TreeNode({self.agent_name!r}, {self.status!r})"


def build_agent_tree(pages: list) -> TreeNode:
    """
    Build the full N-ary agent hierarchy tree for a session.
    Time complexity: O(P) where P = number of pages.
    """
    root = TreeNode("GrandPlanner", "root")

    for page in pages:
        page_node = TreeNode(f"PagePlanner:{page['name']}", "planner")
        root.add_child(page_node)

        # DOM scanning subtree
        dom_node = TreeNode("DOMAnalyst", "scanner")
        loc_node = TreeNode("LocatorOptimizer", "scanner")
        dom_node.add_child(loc_node)
        page_node.add_child(dom_node)

        # Data + Code generators
        page_node.add_child(TreeNode("TestDataAgent", "generator"))
        page_node.add_child(TreeNode("CodeAgent", "generator"))

        # Healing subtree
        healing = TreeNode("HealingLoop", "healer")
        healing.add_child(TreeNode("TestRunner", "runner"))
        healing.add_child(TreeNode("DebugAgent", "healer"))
        healing.add_child(TreeNode("CriticAgent", "healer"))
        healing.add_child(TreeNode("PatchAgent", "healer"))
        page_node.add_child(healing)

    root.add_child(TreeNode("ReportAgent", "reporter"))
    return root


# ═══════════════════════════════════════════════════════════════════════
# Directed Graph: Page Dependency Graph
# ═══════════════════════════════════════════════════════════════════════

class PageDependencyGraph:
    """
    Directed graph (adjacency list) of page execution dependencies.

    Vertices: page configs  (O(P) space)
    Edges:    next_page links + sequential defaults  (O(P) edges)

    Topological sort: Kahn's BFS algorithm — O(V + E)
    Cycle detection: falls back to insertion order if cycle found
    """

    def __init__(self):
        self.vertices: Dict[str, dict] = {}          # page_name → page config
        self.edges: Dict[str, List[str]] = {}        # page_name → [next_name, ...]
        self.in_degree: Dict[str, int] = {}          # page_name → # incoming edges
        self._insertion_order: List[str] = []         # for fallback

    def add_page(self, page: dict):
        name = page["name"]
        if name not in self.vertices:
            self._insertion_order.append(name)
        self.vertices[name] = page
        self.edges.setdefault(name, [])
        self.in_degree.setdefault(name, 0)

    def add_edge(self, from_page: str, to_page: str):
        """Add directed edge from_page → to_page."""
        if to_page not in self.vertices:
            return  # dangling edge — skip
        if to_page not in self.edges[from_page]:
            self.edges[from_page].append(to_page)
            self.in_degree[to_page] = self.in_degree.get(to_page, 0) + 1

    def topological_sort(self) -> List[str]:
        """
        Kahn's algorithm: BFS-based topological sort.
        Returns [] if cycle detected (caller checks has_cycle()).
        """
        in_deg = dict(self.in_degree)
        # Start with all zero in-degree vertices (in insertion order for stability)
        queue = [n for n in self._insertion_order if in_deg.get(n, 0) == 0]
        order = []
        visited: set = set()

        while queue:
            node = queue.pop(0)
            if node in visited:
                continue
            visited.add(node)
            order.append(node)
            for neighbor in self.edges.get(node, []):
                in_deg[neighbor] = in_deg.get(neighbor, 1) - 1
                if in_deg[neighbor] == 0 and neighbor not in visited:
                    queue.append(neighbor)

        return order

    def has_cycle(self) -> bool:
        return len(self.topological_sort()) < len(self.vertices)

    def get_execution_order(self) -> List[dict]:
        """Return pages in topologically sorted execution order."""
        order = self.topological_sort()
        if len(order) < len(self.vertices):
            # Cycle — fall back to insertion order
            return [self.vertices[n] for n in self._insertion_order]
        return [self.vertices[n] for n in order if n in self.vertices]

    def neighbors(self, page_name: str) -> List[str]:
        return self.edges.get(page_name, [])

    def describe(self) -> str:
        lines = ["PageDependencyGraph (adjacency list):"]
        for name in self._insertion_order:
            neighbors = self.edges.get(name, [])
            suffix = f" → {', '.join(neighbors)}" if neighbors else " (terminal)"
            in_d = self.in_degree.get(name, 0)
            lines.append(f"  {name}  [in={in_d}]{suffix}")
        return "\n".join(lines)

    def summary(self) -> dict:
        return {
            "vertices": len(self.vertices),
            "edges": sum(len(v) for v in self.edges.values()),
            "has_cycle": self.has_cycle(),
            "execution_order": [p["name"] for p in self.get_execution_order()],
        }


def build_page_graph(pages: list) -> PageDependencyGraph:
    """
    Build PageDependencyGraph from config pages list.
    Adds explicit next_page edges and sequential default edges.
    """
    g = PageDependencyGraph()

    # Add all vertices first
    for page in pages:
        g.add_page(page)

    # Add edges: explicit next_page + sequential defaults
    for i, page in enumerate(pages):
        next_explicit = page.get("next_page", "")
        if next_explicit:
            g.add_edge(page["name"], next_explicit)
        # Sequential default edge
        if i + 1 < len(pages):
            g.add_edge(page["name"], pages[i + 1]["name"])

    return g
