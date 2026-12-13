from __future__ import annotations

from typing import Any

from .model import LayoutDatabase
from .polygon import edges


def build_layout_semantic_graph(
    layout: LayoutDatabase, max_nodes: int | None = None
) -> dict[str, Any]:
    layer_count = len({(p.layer, p.datatype) for p in layout.polygons})
    edge_count = sum(len(p.points_nm) for p in layout.polygons)
    node_count = (
        len(layout.cells) + len(layout.instances) + len(layout.polygons) + layer_count + edge_count
    )
    if max_nodes is not None and node_count > max_nodes:
        return {
            "schema": "frc.layout_semantic_graph.v1",
            "node_count": node_count,
            "edge_count": 2 * len(layout.instances) + 2 * len(layout.polygons) + edge_count,
            "representation": "counts_only",
        }
    nodes: list[dict[str, Any]] = []
    graph_edges: list[dict[str, str]] = []
    for cell in layout.cells:
        cell_id = f"cell:{cell.name}"
        nodes.append({"node_id": cell_id, "node_type": "cell", "attributes": cell.to_dict()})
    for instance in layout.instances:
        instance_id = f"instance:{instance.instance_id}"
        nodes.append(
            {"node_id": instance_id, "node_type": "instance", "attributes": instance.to_dict()}
        )
        graph_edges.append(
            {
                "source": f"cell:{instance.parent_cell}",
                "target": instance_id,
                "relation": "contains",
            }
        )
        graph_edges.append(
            {
                "source": instance_id,
                "target": f"cell:{instance.referenced_cell}",
                "relation": "instance_of",
            }
        )
    layers: set[tuple[int, int]] = set()
    for polygon in layout.polygons:
        layers.add((polygon.layer, polygon.datatype))
        polygon_id = f"polygon:{polygon.polygon_id}"
        nodes.append(
            {"node_id": polygon_id, "node_type": "polygon", "attributes": polygon.to_dict()}
        )
        graph_edges.append(
            {"source": f"cell:{polygon.cell_name}", "target": polygon_id, "relation": "contains"}
        )
        for edge in edges(polygon):
            edge_id = f"edge:{edge.edge_id}"
            nodes.append({"node_id": edge_id, "node_type": "edge", "attributes": edge.to_dict()})
            graph_edges.append({"source": polygon_id, "target": edge_id, "relation": "contains"})
    for layer, datatype in sorted(layers):
        layer_id = f"layer:{layer}:{datatype}"
        nodes.append(
            {
                "node_id": layer_id,
                "node_type": "layer",
                "attributes": {"layer": layer, "datatype": datatype},
            }
        )
        for polygon in layout.polygons:
            if polygon.layer == layer and polygon.datatype == datatype:
                graph_edges.append(
                    {
                        "source": layer_id,
                        "target": f"polygon:{polygon.polygon_id}",
                        "relation": "classifies",
                    }
                )
    return {
        "schema": "frc.layout_semantic_graph.v1",
        "nodes": sorted(nodes, key=lambda item: item["node_id"]),
        "edges": sorted(
            graph_edges, key=lambda item: (item["source"], item["target"], item["relation"])
        ),
    }
