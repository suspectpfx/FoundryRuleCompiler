"""Evaluate directional, enclosure and connectivity rules."""

import copy

from . import conditional_rules as base

s = base.r.s


def scope():
    return {
        "schema": "frc.source_context_hypothesis.v1",
        "predecessor": base.r.scope(),
        "material_domain": "actual_merged_rectangles_only_no_bbox_substitution",
        "DIFF_normal_axis": "X",
        "gate_normal_axis": "Y",
        "cut_relation": "positive_interaction_not_inside",
        "AA_extension": "move_vertical_edges_along_DIFF",
        "GATE_width": "unique_intersecting_rectangle_width_along_DIFF_even_nm",
        "exception_membership": "whole_object_only_partial_intersection_blocks",
        "net_region_membership": "both_whole_well_components_inside_ZONE",
        "net_interaction": "positive_area",
        "net_upper_layer": "ROUTE_bounded_research_not_complete_BEOL",
        "purpose": "research_only_not_process_approval",
    }


def validate_scope(h, f):
    f.exact(h, scope().keys())
    base.r.validate_scope(h["predecessor"], f)
    allowed = {
        "DIFF_normal_axis": ("X", "Y"),
        "gate_normal_axis": ("X", "Y"),
        "cut_relation": ("positive_interaction_not_inside", "crossing_neither_inside"),
        "AA_extension": ("move_vertical_edges_along_DIFF", "extend_edge_ends_along_gate"),
        "net_interaction": ("positive_area", "closed_touch"),
    }
    expected = scope()
    for key, values in allowed.items():
        if h[key] not in values:
            raise ValueError("Unsupported interpretation: " + key)
        expected[key] = h[key]
    expected["predecessor"] = h["predecessor"]
    if h != expected or h["DIFF_normal_axis"] == h["gate_normal_axis"]:
        raise ValueError("Implicit or unbounded context")


class Geometry(base.Geometry):
    def material(self, name):
        self.budget.spend(1)
        if name == "Core_FILM":
            for key in ("FILM", "WINDOW"):
                if key not in self.regions:
                    raise ValueError("Explicit derived-layer input missing: " + key)
            region = self.regions["FILM"] - self.regions["WINDOW"]
            names = ["FILM", "WINDOW"]
        elif name == "IO_FILM":
            for key in ("FILM", "WINDOW"):
                if key not in self.regions:
                    raise ValueError("Explicit derived-layer input missing: " + key)
            region = self.regions["FILM"] & self.regions["WINDOW"]
            names = ["FILM", "WINDOW"]
        else:
            if name not in self.regions:
                raise ValueError("Named material mapping absent: " + name)
            region = self.regions[name]
            names = [name]
        region = region.merged(True, 1)
        if region.is_empty():
            raise ValueError("Empty target requires explicit applicability decision: " + name)
        values = []
        for poly in region.each():
            self.budget.spend(1)
            if not poly.is_box():
                raise ValueError(
                    "Nonrectangular material outside bounded domain, no bbox approximation"
                )
            values.append((poly, self.component(poly, name, names)))
        return values

    def membership(self, poly, name):
        if name not in self.regions:
            raise ValueError("Explicit exception layer missing: " + name)
        region = self.k.Region(poly)
        marker = self.regions[name]
        if (region - marker).is_empty():
            return True
        if not (region & marker).is_empty():
            raise ValueError(
                "Partial exception membership is not implemented; cannot skip whole object"
            )
        return False

    def excluded(self, p, poly):
        if p["operation"] in ("euclidean_cut_spacing", "expanded_cut_spacing") and p["rule_id"] in (
            "SYN.CUT",
            "SYN.EXTEND",
        ):
            if any(name not in self.regions for name in ("MARK_A", "MARK_B")):
                raise ValueError("Complete compound exception mapping required")
            return self.membership(poly, "MARK_A") and not self.membership(poly, "MARK_B")
        if "enclosure" in p["operation"]:
            return self.membership(poly, "EXCLUSION")
        return False

    def expanded(self, p, poly, obj):
        if not p["operation"].startswith("expanded"):
            return poly, obj, []
        gates = self.material("GATE")
        self.budget.spend(len(gates))
        matches = [
            (g, o) for g, o in gates if not (self.k.Region(poly) & self.k.Region(g)).is_empty()
        ]
        if len(matches) != 1:
            raise ValueError("Local GATE association absent or ambiguous")
        gate, gobj = matches[0]
        b = gate.bbox()
        axis = p["scope"]["DIFF_normal_axis"]
        width = b.width() if axis == "X" else b.height()
        if width % 2:
            raise ValueError("Half GATE width is off declared integer-nm grid; no rounding")
        d = width // 2
        box = poly.bbox()
        if p["scope"]["AA_extension"] == "extend_edge_ends_along_gate":
            axis = p["scope"]["gate_normal_axis"]
        points = (
            (box.left - d, box.bottom, box.right + d, box.top)
            if axis == "X"
            else (box.left, box.bottom - d, box.right, box.top + d)
        )
        derived = self.k.Polygon(self.k.Box(*points))
        output = copy.deepcopy(obj)
        output["derived_geometry_nm"] = list(points)
        output["derived_operation"] = "half_local_GATE_width_extension"
        return derived, output, [gobj]

    @staticmethod
    def inside(a, b):
        return b.left <= a.left and a.right <= b.right and b.bottom <= a.bottom and a.top <= b.top

    def cut(self, a, b, h):
        positive = min(a.right, b.right) > max(a.left, b.left) and min(a.top, b.top) > max(
            a.bottom, b.bottom
        )
        return (
            positive
            and not self.inside(a, b)
            and (h["cut_relation"] != "crossing_neither_inside" or not self.inside(b, a))
        )

    @staticmethod
    def distance(a, b):
        def coord(a0, a1, b0, b1):
            if a1 < b0:
                return a1, b0
            if b1 < a0:
                return a0, b1
            v = max(a0, b0)
            return v, v

        x1, x2 = coord(a.left, a.right, b.left, b.right)
        y1, y2 = coord(a.bottom, a.top, b.bottom, b.top)
        return (x1 - x2) ** 2 + (y1 - y2) ** 2, [[x1, y1], [x2, y2]]

    @staticmethod
    def directional(a, b, axis):
        if axis == "X":
            a0, a1, b0, b1, al, ah, bl, bh = (
                a.left,
                a.right,
                b.left,
                b.right,
                a.bottom,
                a.top,
                b.bottom,
                b.top,
            )
        else:
            a0, a1, b0, b1, al, ah, bl, bh = (
                a.bottom,
                a.top,
                b.bottom,
                b.top,
                a.left,
                a.right,
                b.left,
                b.right,
            )
        if a1 <= b0:
            gap = b0 - a1
            e1, e2 = a1, b0
        elif b1 <= a0:
            gap = a0 - b1
            e1, e2 = a0, b1
        else:
            return None
        prl = min(ah, bh) - max(al, bl)
        lo = max(al, bl)
        hi = min(ah, bh)
        # Signed negative PRL describes real edges, not a fictitious gap-spanning edge.
        alo, ahi = (lo, hi) if prl > 0 else (al, ah)
        blo, bhi = (lo, hi) if prl > 0 else (bl, bh)
        edges = (
            [[[e1, alo], [e1, ahi]], [[e2, blo], [e2, bhi]]]
            if axis == "X"
            else [[[alo, e1], [ahi, e1]], [[blo, e2], [bhi, e2]]]
        )
        return gap, prl, edges

    def graph(self, h):
        if hasattr(self, "net_graph"):
            return self.net_graph
        required = ("FILM", "TAP_A", "LOCAL", "VIA", "ROUTE")
        if any(key not in self.regions for key in required):
            raise ValueError("Incomplete synthetic connectivity inputs")
        if self.regions["FILM"].is_empty():
            raise ValueError("Empty film")
        materials = {key: self.regions[key] for key in required}
        originals = {}
        nodes = {}
        by_layer = {}
        parent = {}
        edges = []
        for name, region in materials.items():
            by_layer[name] = []
            for poly in region.merged(True, 1).each():
                self.budget.spend(1)
                key = s.digest({"material": name, "shape": self.shape(poly)})
                nodes[key] = (poly, self.component(poly, name, originals.get(name, [name])))
                by_layer[name].append(key)
                parent[key] = key

        def root(key):
            while key != parent[key]:
                parent[key] = parent[parent[key]]
                key = parent[key]
            return key

        pairs = [("FILM", "TAP_A"), ("TAP_A", "LOCAL"), ("LOCAL", "VIA"), ("VIA", "ROUTE")]
        for a, b in pairs:
            for x in by_layer[a]:
                for y in by_layer[b]:
                    self.budget.spend(1)
                    ra, rb = self.k.Region(nodes[x][0]), self.k.Region(nodes[y][0])
                    connected = (
                        not (ra & rb).is_empty()
                        if h["net_interaction"] == "positive_area"
                        else not ra.interacting(rb).is_empty()
                    )
                    if connected:
                        rx, ry = root(x), root(y)
                        if rx != ry:
                            parent[max(rx, ry)] = min(rx, ry)
                        edges.append({"a": x, "b": y, "materials": [a, b]})
        ids = {key: root(key) for key in nodes}
        self.net_graph = {
            "nodes": nodes,
            "by_layer": by_layer,
            "ids": ids,
            "edges": edges,
            "scope": h["net_upper_layer"],
        }
        return self.net_graph

    def well_net(self, poly, h):
        graph = self.graph(h)
        region = self.k.Region(poly)
        self.budget.spend(len(graph["by_layer"]["FILM"]))
        matches = [
            key
            for key in graph["by_layer"]["FILM"]
            if (region - self.k.Region(graph["nodes"][key][0])).is_empty()
        ]
        if len(matches) != 1:
            raise ValueError("Derived well component does not bind one actual FILM component")
        return graph["ids"][matches[0]]

    def run(self, p, indexed=True):
        if p["backend"] != "frc_source_context_v1":
            return super().run(p, indexed=indexed)
        h = p["scope"]
        op = p["operation"]
        a_values = self.material(p["a"])
        b_values = self.material(p["b"])
        rows = []
        comparisons = 0

        def emit(state, objects, measurement, **extra):
            if len(rows) >= self.output_limit:
                raise ValueError("Output truncated; cannot report completion")
            rows.append(dict(state=state, objects=objects, measurement=measurement, **extra))

        for i, (original, obj) in enumerate(a_values):
            if self.excluded(p, original):
                emit(
                    "excluded_by_research_exception",
                    [obj],
                    {"exception": "whole-object region policy", "approved_NA": False},
                )
                continue
            poly, aobj, gates = self.expanded(p, original, obj)
            a = poly.bbox()
            if "enclosure" in op:
                self.budget.spend(len(b_values))
                comparisons += len(b_values)
                enclosing = [(bp, bo) for bp, bo in b_values if self.inside(a, bp.bbox())]
                if len(enclosing) != 1:
                    emit(
                        "violates_candidate",
                        [aobj],
                        {"enclosed": False, "required_min_nm": p["threshold_nm"]},
                        GATE_source_objects=gates,
                    )
                    continue
                bp, bo = enclosing[0]
                b = bp.bbox()
                margins = {
                    "X": [a.left - b.left, b.right - a.right],
                    "Y": [a.bottom - b.bottom, b.top - a.top],
                }
                axes = [h["DIFF_normal_axis"]] if op.startswith("expanded") else ["X", "Y"]
                value = min(n for axis in axes for n in margins[axis])
                emit(
                    "violates_candidate" if value < p["threshold_nm"] else "satisfies_candidate",
                    [aobj, bo],
                    {
                        "minimum_enclosure_nm": value,
                        "margins_nm": margins,
                        "measured_axes": axes,
                        "required_min_nm": p["threshold_nm"],
                    },
                    GATE_source_objects=gates,
                )
                continue
            for j, (bp, bo) in enumerate(b_values):
                if p["a"] == p["b"] and j <= i:
                    continue
                self.budget.spend(1)
                comparisons += 1
                b = bp.bbox()
                objects = [aobj, bo]
                if op == "different_net_spacing":
                    na, nb = self.well_net(poly, h), self.well_net(bp, h)
                    if na == nb:
                        emit(
                            "same_geometric_DRC_net",
                            [aobj, bo],
                            {"same_net": True, "actual_net_id": na},
                        )
                        continue
                    rid = p["rule_id"]
                    inside_a = (
                        self.membership(poly, "ZONE")
                        if "ZONE" in rid or rid in ("SYN.NET", "SYN.LONG")
                        else False
                    )
                    inside_b = (
                        self.membership(bp, "ZONE")
                        if "ZONE" in rid or rid in ("SYN.NET", "SYN.LONG")
                        else False
                    )
                    regional = "ZONE" in rid
                    excluded = (regional and not (inside_a and inside_b)) or (
                        not regional and (inside_a or inside_b)
                    )
                    if rid == "SYN.NET":
                        excluded = (
                            excluded or self.membership(poly, "MASK") or self.membership(bp, "MASK")
                        )
                    if excluded:
                        emit(
                            "excluded_by_research_exception",
                            objects,
                            {"actual_net_ids": [na, nb], "approved_NA": False},
                        )
                        continue
                    axes = ["X", "Y"]
                    endpoint = 300 if rid == "SYN.LONG" else 400 if rid == "SYN.ZONE.LONG" else 0
                    strict = rid != "SYN.LONG"
                else:
                    if "cut" in op and self.cut(a, b, h):
                        emit(
                            "violates_candidate",
                            objects,
                            {"cut_relation": h["cut_relation"], "forbidden_cut": True},
                            GATE_source_objects=gates,
                        )
                        continue
                    if "cut" in op and (self.inside(a, b) or self.inside(b, a)):
                        emit(
                            "contained_nonspacing_research_context",
                            objects,
                            {
                                "inside_second_material": self.inside(a, b),
                                "contains_second_material": self.inside(b, a),
                            },
                        )
                        continue
                    if op.startswith("euclidean"):
                        squared, points = self.distance(a, b)
                        emit(
                            "violates_candidate"
                            if squared < p["threshold_nm"] ** 2
                            else "satisfies_candidate",
                            objects,
                            {
                                "distance_squared_nm2": squared,
                                "required_squared_nm2": p["threshold_nm"] ** 2,
                            },
                            point_pair_nm=points,
                        )
                        continue
                    axes = [
                        h["gate_normal_axis"]
                        if op == "signed_cut_spacing" and p["rule_id"] == "SYN.CUT.Y"
                        else h["DIFF_normal_axis"]
                    ]
                    endpoint = (
                        -80
                        if op == "signed_cut_spacing" and p["rule_id"] == "SYN.CUT.Y"
                        else -60
                        if op == "signed_cut_spacing"
                        else 0
                    )
                    strict = True
                for axis in axes:
                    measured = self.directional(a, b, axis)
                    if measured is None:
                        continue
                    gap, prl, edges = measured
                    triggered = prl > endpoint if strict else prl >= endpoint
                    measurement = {
                        "normal_spacing_nm": gap,
                        "signed_PRL_nm": prl,
                        "PRL_operator": ">" if strict else ">=",
                        "PRL_endpoint_nm": endpoint,
                        "condition_triggered": triggered,
                        "required_min_nm": p["threshold_nm"],
                    }
                    if op == "different_net_spacing":
                        measurement["actual_net_ids"] = [na, nb]
                    emit(
                        "condition_not_triggered"
                        if not triggered
                        else "violates_candidate"
                        if gap < p["threshold_nm"]
                        else "satisfies_candidate",
                        objects,
                        measurement,
                        axis=axis,
                        edge_pair_nm=edges,
                        GATE_source_objects=gates,
                    )
        rows.sort(key=s.canonical)
        result = {
            "schema": "frc.source_context_execution.v1",
            "program_sha256": s.digest(p),
            "rule_id": p["rule_id"],
            "occurrence_id": p["occurrence_id"],
            "operation": op,
            "input_domain_objects": len(a_values) + len(b_values),
            "candidate_comparisons": comparisons,
            "candidate_violation_count": sum(r["state"] == "violates_candidate" for r in rows),
            "results": rows,
            "geometry_execution_complete": True,
            "process_qualified": False,
            "full_semantics_approved": False,
            "whole_design_signoff": False,
        }
        if op == "different_net_spacing":
            graph = self.graph(h)
            result["actual_DRC_connectivity"] = {
                "scope": graph["scope"],
                "nodes": len(graph["nodes"]),
                "edges": graph["edges"],
                "net_ids": graph["ids"],
                "caller_net_names_used": False,
                "complete_BEOL_or_LVS_model": False,
            }
        return result
