"""Measure gap, width and parallel runs along orthogonal axes."""

import copy
from types import SimpleNamespace

from . import semantic_program as s


def scope():
    return {
        "schema": "frc.shared_dependency_research_scope.v1",
        "baseline": s.hypothesis(),
        "conditional_pair_domain": "all_distinct_rectangular_merged_components_unshielded_positive_PRL",
        "width_condition_binding": "either_facing_component_normal_width",
        "local_exclusion": "remove_projected_fragments_if_either_edge_is_inside_closed_rectangle_marker_union",
        "local_PRL_context": "measure_full_facing_projection_before_mask",
        "empty_exception_layers": "explicit_research_absence_not_process_approval",
        "vertical_frame": "global_Y_research_only",
        "square_orientation": "not_a_strictly_vertical_rectangle",
        "purpose": "research_only_not_process_approval",
    }


def validate_scope(value, f):
    f.exact(value, scope().keys())
    expected = scope()
    for key in ("width_condition_binding", "local_PRL_context"):
        expected[key] = value[key]
    if (
        value != expected
        or value["width_condition_binding"]
        not in ("either_facing_component_normal_width", "both_facing_component_normal_width")
        or value["local_PRL_context"]
        not in (
            "measure_full_facing_projection_before_mask",
            "remeasure_each_surviving_fragment_after_mask",
        )
    ):
        raise ValueError("Unknown or implicit context interpretation")


class Geometry(s.Geometry):
    def region(self, target):
        if target in self.cache:
            return self.cache[target]
        if target in ("FILM_OR_WINDOW", "FRAME_OR_MARK_A"):
            a, b = ("FILM", "WINDOW") if target == "FILM_OR_WINDOW" else ("FRAME", "MARK_A")
            self.budget.spend(1)
            r = (self.source_region(a) | self.source_region(b)).merged(True, 1)
            if r.size() > self.output_limit:
                raise ValueError("Derived component limit")
            self.cache[target] = (r, [a, b])
            return self.cache[target]
        return super().region(target)

    def marker_union(self):
        from foundry_rule_compiler.layout.rectilinear import RectilinearRegion

        boxes = []
        for name in ("MASK", "ZONE"):
            if name not in self.regions:
                raise ValueError("Exception mapping must be explicit: " + name)
            for p in self.regions[name].each():
                self.budget.spend(1)
                if not p.is_box():
                    raise ValueError(
                        "This local mask domain supports rectangular merged markers only"
                    )
                b = p.bbox()
                boxes.append((b.left, b.bottom, b.right, b.top))
        return RectilinearRegion.from_rectangles(
            self.layout.manifest["selected_top_cell"], boxes, self.budget
        )

    def masked_intervals(self, edge, axis, region):
        from foundry_rule_compiler.layout.rectilinear import _merge

        position = edge[0]
        values = []
        for xlo, xhi, ys in region.slabs:
            self.budget.spend(1)
            if axis == "X":
                if xlo <= position <= xhi:
                    values.extend(ys)
            elif any(lo <= position <= hi for lo, hi in ys):
                values.append((xlo, xhi))
        return _merge(values)

    def fragments(self, lo, hi, intervals):
        from foundry_rule_compiler.layout.rectilinear import _merge

        cursor = lo
        parts = []
        for a, b in _merge(intervals):
            self.budget.spend(1)
            if b <= cursor or a >= hi:
                continue
            if a > cursor:
                parts.append((cursor, min(a, hi)))
            cursor = max(cursor, b)
            if cursor >= hi:
                break
        if cursor < hi:
            parts.append((cursor, hi))
        return parts

    def run(self, p, *, indexed=True):
        if p["backend"] != "frc_shared_dependency_geometry_v2":
            return super().run(p, indexed=indexed)
        mask = self.marker_union() if p["operation"] == "local_masked_spacing" else None
        return self._run_shared(p, indexed=indexed, mask=mask)

    def _run_shared(self, p, *, indexed, mask):
        """Compute candidates against an explicit exclusion region."""
        op = p["operation"]
        target = p["target"]
        r, names = self.region(target)
        h = p["scope"]
        rows = []
        components = []
        comparisons = 0

        def emit(row):
            if len(rows) >= self.output_limit:
                raise ValueError("Output limit; no partial pass")
            rows.append(row)

        for poly in r.each():
            self.budget.spend(1)
            obj = self.component(poly, target, names)
            components.append((poly, obj))
        if op == "vertical_rectangle":
            for poly, obj in components:
                b = poly.bbox()
                is_box = poly.is_box()
                legal = is_box and b.height() > b.width()
                emit(
                    {
                        "state": "satisfies_candidate" if legal else "violates_candidate",
                        "objects": [obj],
                        "measurement": {
                            "actual_shape_is_rectangle": is_box,
                            "width_nm": b.width(),
                            "height_nm": b.height(),
                            "orientation_frame": h["vertical_frame"],
                        },
                    }
                )
        elif op == "vertical_edge_lattice":
            for poly, obj in components:
                for e in poly.each_edge():
                    self.budget.spend(1)
                    if e.p1.x != e.p2.x:
                        continue
                    length = abs(e.p1.y - e.p2.y)
                    legal = length >= 20 and (length - 20) % 20 == 0
                    emit(
                        {
                            "state": "satisfies_candidate" if legal else "violates_candidate",
                            "objects": [obj],
                            "edge_nm": [[e.p1.x, e.p1.y], [e.p2.x, e.p2.y]],
                            "measurement": {
                                "length_nm": length,
                                "base_nm": 20,
                                "step_nm": 20,
                                "n_min": 0,
                                "n_integer": (length - 20) // 20 if legal else None,
                                "remainder_nm": (length - 20) % 20,
                            },
                        }
                    )
        elif op in ("conditional_max_width", "conditional_max_spacing", "local_masked_spacing"):
            if op != "local_masked_spacing" and any(not poly.is_box() for poly, obj in components):
                raise ValueError(
                    "Conditional normal width requires rectangular material; no bbox approximation"
                )
            from foundry_rule_compiler.layout.bbox_tree import BoundingBoxTree

            for axis in p["axes"]:
                left, right = [], []
                for poly, obj in components:
                    box = poly.bbox()
                    w = box.width() if axis == "X" else box.height()
                    for e in poly.each_edge():
                        self.budget.spend(1)
                        x1, y1, x2, y2 = e.p1.x, e.p1.y, e.p2.x, e.p2.y
                        if axis == "X" and x1 == x2:
                            edge = (x1, min(y1, y2), max(y1, y2), [[x1, y1], [x2, y2]], obj, w)
                            (right if y2 > y1 else left).append(edge)
                        elif axis == "Y" and y1 == y2:
                            edge = (y1, min(x1, x2), max(x1, x2), [[x1, y1], [x2, y2]], obj, w)
                            (left if x2 > x1 else right).append(edge)
                proxies = [
                    SimpleNamespace(
                        polygon_id=str(i),
                        ordinal=i,
                        xmin_nm=e[0],
                        xmax_nm=e[0],
                        ymin_nm=e[1],
                        ymax_nm=e[2],
                    )
                    for i, e in enumerate(right)
                ]
                tree = (
                    BoundingBoxTree(proxies)
                    if indexed and op != "conditional_max_spacing"
                    else None
                )
                for le in left:
                    radius = (
                        p["condition_endpoint_nm"]
                        if op == "conditional_max_width"
                        else p["threshold_nm"] - 1
                    )
                    candidates = (
                        (
                            right[item.ordinal]
                            for item in tree.query((le[0], le[1], le[0] + radius, le[2]))
                        )
                        if tree
                        else right
                    )
                    for re in candidates:
                        self.budget.spend(1)
                        comparisons += 1
                        if le[4]["component_id"] == re[4]["component_id"]:
                            continue
                        gap = re[0] - le[0]
                        lo, hi = max(le[1], re[1]), min(le[2], re[2])
                        prl = hi - lo
                        if gap < 0 or prl <= 0:
                            continue
                        base = {
                            "objects": [le[4], re[4]],
                            "axis": axis,
                            "edge_pair_nm": [le[3], re[3]],
                            "measurement": {
                                "normal_spacing_nm": gap,
                                "original_prl_nm": prl,
                                "normal_widths_nm": [le[5], re[5]],
                            },
                        }
                        if op == "conditional_max_width":
                            if gap > p["condition_endpoint_nm"]:
                                continue
                            for index, edge in enumerate((le, re)):
                                if edge[5] > p["threshold_nm"]:
                                    row = copy.deepcopy(base)
                                    row.update(
                                        state="violates_candidate", violating_component_index=index
                                    )
                                    row["measurement"].update(
                                        required_max_width_nm=p["threshold_nm"],
                                        spacing_condition_max_nm=p["condition_endpoint_nm"],
                                    )
                                    emit(row)
                        elif op == "conditional_max_spacing":
                            widths = [
                                le[5] <= p["condition_endpoint_nm"],
                                re[5] <= p["condition_endpoint_nm"],
                            ]
                            condition = (
                                any(widths)
                                if h["width_condition_binding"].startswith("either")
                                else all(widths)
                            )
                            if condition and gap > p["threshold_nm"]:
                                row = copy.deepcopy(base)
                                row.update(state="violates_candidate")
                                row["measurement"].update(
                                    required_max_spacing_nm=p["threshold_nm"],
                                    width_condition_max_nm=p["condition_endpoint_nm"],
                                    width_condition_binding=h["width_condition_binding"],
                                )
                                emit(row)
                        else:
                            if gap >= p["threshold_nm"]:
                                continue
                            excluded = self.masked_intervals(
                                le, axis, mask
                            ) + self.masked_intervals(re, axis, mask)
                            parts = self.fragments(lo, hi, excluded)
                            for a, b in parts:
                                observed = (
                                    prl
                                    if h["local_PRL_context"].startswith("measure_full")
                                    else b - a
                                )
                                if observed < p["condition_endpoint_nm"]:
                                    continue
                                row = copy.deepcopy(base)
                                row.update(state="violates_candidate")
                                row["measurement"].update(
                                    required_min_spacing_nm=p["threshold_nm"],
                                    context_prl_nm=observed,
                                    required_min_context_prl_nm=p["condition_endpoint_nm"],
                                    remaining_fragment_nm=[a, b],
                                    excluded_projected_intervals_nm=excluded,
                                    mask_context_contract=h["local_PRL_context"],
                                )
                                pos1, pos2 = le[0], re[0]
                                row["surviving_edge_pair_nm"] = (
                                    [[[pos1, a], [pos1, b]], [[pos2, a], [pos2, b]]]
                                    if axis == "X"
                                    else [[[a, pos1], [b, pos1]], [[a, pos2], [b, pos2]]]
                                )
                                emit(row)
        else:
            raise ValueError("Unknown operation")
        rows.sort(key=s.canonical)
        return {
            "schema": "frc.shared_dependency_execution.v2",
            "program_sha256": s.digest(p),
            "rule_id": p["rule_id"],
            "occurrence_id": p["occurrence_id"],
            "operation": op,
            "input_domain_objects": len(components),
            "candidate_comparisons": comparisons,
            "results": rows,
            "candidate_violation_count": sum(x["state"] == "violates_candidate" for x in rows),
            "geometry_execution_complete": True,
            "result_contract": "all_edges_or_shapes"
            if op in ("vertical_edge_lattice", "vertical_rectangle")
            else "violation_markers_only",
            "process_qualified": False,
            "whole_design_signoff": False,
        }
