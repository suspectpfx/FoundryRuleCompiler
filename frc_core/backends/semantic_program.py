"""Bounded geometry port. Original measurements retained; no process qualification."""

import hashlib
import json
import time
from types import SimpleNamespace


def canonical(v):
    return json.dumps(v, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def digest(v):
    return hashlib.sha256(canonical(v).encode()).hexdigest()


def norm(v):
    return " ".join(v.split())


def hypothesis():
    return {
        "schema": "frc.batch_geometry_hypothesis.v1",
        "merged_material": "minimum_coherence_net_area",
        "enclosed_void": "bounded_holes_minus_all_target_islands",
        "width": "minimum_side_of_rectangular_merged_component_only",
        "spacing": "unshielded_opposite_orthogonal_boundary_edges",
        "unconditional_spacing_prl": "strictly_positive",
        "complement_universe": "explicit_DOMAIN_layer",
        "interaction": "positive_area_intersection_only",
        "sd_normal_axis": "X",
        "gate_normal_axis": "Y",
        "purpose": "research_only_not_process_approval",
    }


class Geometry:
    def __init__(self, layout, mapping, k, *, work_limit=10000000, output_limit=100000):
        from foundry_rule_compiler.context_geometry import layer
        from foundry_rule_compiler.klayout_context import _simple_orthogonal
        from foundry_rule_compiler.layout.bbox_tree import BoundingBoxTree
        from foundry_rule_compiler.layout.rectilinear import WorkBudget

        if layout.manifest["geometry_view"] != "selected_top_flattened":
            raise ValueError("Actual placed top is required")
        if not isinstance(mapping, dict) or not mapping:
            raise ValueError("Explicit layer bindings required")
        mapped = {n: layer(v) for n, v in mapping.items()}
        if len(set(mapped.values())) != len(mapped):
            raise ValueError("Aliased layer identities")
        if type(output_limit) is not int or not 1 <= output_limit <= 1000000:
            raise ValueError("Invalid output limit")
        self.layout, self.k = layout, k
        self.budget = WorkBudget(work_limit)
        self.output_limit = output_limit
        self.regions, self.sources, self.trees, self.native = {}, {}, {}, {}
        by_number = {value: name for name, value in mapped.items()}
        selected = {name: [] for name in mapped}
        for src in layout.polygons:
            self.budget.spend(1)
            name = by_number.get((src.layer, src.datatype))
            if name is not None:
                _simple_orthogonal(src.points_nm, self.budget)
                selected[name].append(src)
        for name, srcs in selected.items():
            region = k.Region()
            self.native[name] = {}
            for src in srcs:
                poly = k.Polygon([k.Point(x, y) for x, y in src.points_nm])
                region.insert(poly)
                self.native[name][src.polygon_id] = poly
            self.regions[name] = region.merged(True, 1)
            self.sources[name] = srcs
            self.trees[name] = BoundingBoxTree(srcs)
        self.cache = {}

    def source_region(self, name):
        if name not in self.regions or not self.sources[name]:
            raise ValueError("Missing/empty input layer needs applicability decision: " + name)
        return self.regions[name]

    def region(self, target):
        if target in self.cache:
            return self.cache[target]
        self.budget.spend(1)
        if target == "Core_FILM":
            r = self.source_region("FILM") - self.source_region("WINDOW")
            names = ["FILM", "WINDOW"]
        elif target == "IO_FILM":
            r = self.source_region("FILM") & self.source_region("WINDOW")
            names = ["FILM", "WINDOW"]
        elif target == "IO_FIELD":
            r = self.source_region("WINDOW") - self.source_region("FILM")
            names = ["FILM", "WINDOW"]
        elif target == "Core_FIELD":
            r = self.source_region("DOMAIN") - (
                self.source_region("WINDOW") | self.source_region("FILM")
            )
            names = ["DOMAIN", "WINDOW", "FILM"]
        elif target == "FILM_OR_BASE":
            r = self.source_region("FILM") | self.source_region("BASE")
            names = ["FILM", "BASE"]
        else:
            r = self.source_region(target)
            names = [target]
        r = r.merged(True, 1)
        if r.size() > self.output_limit:
            raise ValueError("Derived component limit; no truncated success")
        self.cache[target] = r, names
        return r, names

    def objects(self, part, names):
        objects = []
        b = part.bbox()
        for name in names:
            for src in self.trees[name].query((b.left, b.bottom, b.right, b.top)):
                self.budget.spend(1)
                if not (part & self.k.Region(self.native[name][src.polygon_id])).is_empty():
                    objects.append(src.to_dict())
        return sorted(objects, key=lambda s: s["polygon_id"])

    def shape(self, p):
        from foundry_rule_compiler.material_checks import _shape

        return _shape(p)

    def component(self, p, target, names, *, void=False):
        part = self.k.Region(p)
        shape = self.shape(p)
        # For holes, include adjacent material. The hole is not an original source polygon.
        sources = self.objects(part.sized(1, 2) if void else part, names)
        return {
            "component_id": digest({"target": target, "shape": shape}),
            "target": target,
            **shape,
            "source_objects": sources,
            "area_nm2": str(int(p.area())),
        }

    def run(self, program, *, indexed=True):
        start = time.monotonic()
        op = program["operation"]
        rows = []
        domain_count = 0

        def emit(row):
            if len(rows) >= self.output_limit:
                raise ValueError("Output limit; no truncated success")
            rows.append(row)

        targets = program["targets"]
        threshold = program["threshold"]
        limit = self.output_limit
        if op in ("area", "void_area", "width"):
            target = targets[0]
            r, names = self.region(target)
            if op == "void_area":
                r = (r.holes() - r).merged(True, 1)
            if r.size() > limit:
                raise ValueError("Component limit; no partial success")
            domain_count = r.size()
            for poly in r.each():
                self.budget.spend(1)
                obj = self.component(poly, target, names, void=op == "void_area")
                if op == "width":
                    if not poly.is_box():
                        raise ValueError(
                            "Nonrectangular width domain unsupported; no bounding-box substitution"
                        )
                    b = poly.bbox()
                    value = min(b.width(), b.height())
                    unit = "nm"
                else:
                    value = int(poly.area())
                    unit = "nm2"
                emit(
                    {
                        "state": "satisfies_candidate"
                        if value >= threshold
                        else "violates_candidate",
                        "objects": [obj],
                        "measurement": {
                            "value": str(value),
                            "unit": unit,
                            "required_min": str(threshold),
                        },
                    }
                )
            comparisons = len(rows)
        elif op == "interaction":
            a, an = self.region(targets[0])
            b, bn = self.region(targets[1])
            overlap = (a & b).merged(True, 1)
            domain_count = a.size() + b.size()
            if overlap.size() > limit:
                raise ValueError("Interaction output limit")
            for poly in overlap.each():
                self.budget.spend(1)
                emit(
                    {
                        "state": "violates_candidate",
                        "objects": [
                            self.component(
                                poly, targets[0] + "&" + targets[1], sorted(set(an + bn))
                            )
                        ],
                        "measurement": {"positive_overlap_nm2": str(int(poly.area()))},
                    }
                )
            comparisons = overlap.size()
        elif op == "spacing":
            components = []
            for target in dict.fromkeys(targets):
                r, names = self.region(target)
                for poly in r.each():
                    self.budget.spend(1)
                    components.append((poly, self.component(poly, target, names)))
            if len(targets) == 2:
                a, _ = self.region(targets[0])
                b, _ = self.region(targets[1])
                if not (a & b).is_empty():
                    raise ValueError(
                        "Interacting cross-layer material outside declared spacing contract"
                    )
            comparisons = 0
            domain_count = len(components)
            for axis in program["axes"]:
                left, right = [], []
                for poly, obj in components:
                    for e in poly.each_edge():
                        self.budget.spend(1)
                        x1, y1, x2, y2 = e.p1.x, e.p1.y, e.p2.x, e.p2.y
                        if axis == "X" and x1 == x2:
                            edge = (x1, min(y1, y2), max(y1, y2), [[x1, y1], [x2, y2]], obj)
                            (right if y2 > y1 else left).append(edge)
                        elif axis == "Y" and y1 == y2:
                            edge = (y1, min(x1, x2), max(x1, x2), [[x1, y1], [x2, y2]], obj)
                            (left if x2 > x1 else right).append(edge)
                right.sort(key=lambda e: (e[0], e[1], e[2], e[4]["component_id"]))
                from foundry_rule_compiler.layout.bbox_tree import BoundingBoxTree

                # Degenerate boxes represent actual edges, not polygon substitutes.
                proxies = [
                    SimpleNamespace(
                        polygon_id="edge-" + str(i),
                        ordinal=i,
                        xmin_nm=e[0],
                        xmax_nm=e[0],
                        ymin_nm=e[1],
                        ymax_nm=e[2],
                    )
                    for i, e in enumerate(right)
                ]
                tree = BoundingBoxTree(proxies) if indexed else None
                for le in left:
                    # For a minimum-spacing violation, 0 <= gap < threshold is necessary.
                    # This exact necessary filter does not trim PRL or split components.
                    # Integer signed PRL > -T permits tangent separation at most
                    # T-1. Positive conditions require overlap, then exact PRL
                    # evaluation below. This is a necessary, not sufficient filter.
                    tangent_margin = max(0, -program["prl_gt_nm"] - 1)
                    candidates = (
                        (
                            right[p.ordinal]
                            for p in tree.query(
                                (
                                    le[0],
                                    le[1] - tangent_margin,
                                    le[0] + threshold - 1,
                                    le[2] + tangent_margin,
                                )
                            )
                        )
                        if indexed
                        else right
                    )
                    for re in candidates:
                        self.budget.spend(1)
                        comparisons += 1
                        if le[4]["component_id"] == re[4]["component_id"]:
                            continue
                        if len(targets) == 2 and le[4]["target"] == re[4]["target"]:
                            continue
                        gap = re[0] - le[0]
                        prl = min(le[2], re[2]) - max(le[1], re[1])
                        if not (0 <= gap < threshold and prl > program["prl_gt_nm"]):
                            continue
                        emit(
                            {
                                "state": "violates_candidate",
                                "objects": [le[4], re[4]],
                                "axis": axis,
                                "edge_pair_nm": [le[3], re[3]],
                                "measurement": {
                                    "normal_spacing_nm": str(gap),
                                    "signed_prl_nm": str(prl),
                                    "required_min_nm": str(threshold),
                                    "prl_strictly_gt_nm": str(program["prl_gt_nm"]),
                                },
                            }
                        )
        else:
            raise ValueError("No implemented operation")
        rows.sort(key=canonical)
        return {
            "schema": "frc.source_batch_native.v1",
            "program_sha256": digest(program),
            "operation": op,
            "rule_id": program["rule_id"],
            "occurrence_id": program["occurrence_id"],
            "geometry_execution_complete": True,
            "results": rows,
            "candidate_violation_count": sum(r["state"] == "violates_candidate" for r in rows),
            "candidate_comparisons": comparisons,
            "input_domain_objects": domain_count,
            "result_contract": "all_components"
            if op in ("area", "void_area", "width")
            else "violation_markers_only",
            "empty_declared_domain": domain_count == 0,
            "elapsed_seconds": round(time.monotonic() - start, 6),
            "process_qualified": False,
            "whole_design_signoff": False,
        }
