"""Measure local geometry within the declared regions."""

import copy

from . import gap_flow as g

s = g.s


def scope():
    return {
        "schema": "frc.local_region_scope.v1",
        "predecessor": g.scope(),
        "width_domain": "rectangular_merged_components_both_orthogonal_axes",
        "regional_membership": "both_measuring_edges_inside_ZONE",
        "purpose": "research_only_not_process_approval",
    }


def validate_scope(h, f):
    f.exact(h, scope().keys())
    g.validate_scope(h["predecessor"], f)
    if (
        h["schema"] != scope()["schema"]
        or h["width_domain"] != scope()["width_domain"]
        or h["purpose"] != scope()["purpose"]
        or h["regional_membership"]
        not in ("both_measuring_edges_inside_ZONE", "either_measuring_edge_inside_ZONE")
    ):
        raise ValueError("Unknown regional interpretation")


class Geometry(g.Geometry):
    def marker(self, names):
        from foundry_rule_compiler.layout.rectilinear import RectilinearRegion

        boxes = []
        for name in names:
            if name not in self.regions:
                raise ValueError("Explicit marker mapping absent")
            for p in self.regions[name].each():
                self.budget.spend(1)
                if not p.is_box():
                    raise ValueError("Nonrectangular marker not approximated")
                b = p.bbox()
                boxes.append((b.left, b.bottom, b.right, b.top))
        return RectilinearRegion.from_rectangles(
            self.layout.manifest["selected_top_cell"], boxes, self.budget
        )

    def selected_fragments(self, lo, hi, edge1, edge2, axis, marker, h):
        from foundry_rule_compiler.layout.rectilinear import _merge

        a = self.masked_intervals(edge1, axis, marker)
        b = self.masked_intervals(edge2, axis, marker)
        if h["regional_membership"].startswith("either"):
            selected = _merge(a + b)
        else:
            selected = []
            for alo, ahi in a:
                for blo, bhi in b:
                    self.budget.spend(1)
                    if max(alo, blo) < min(ahi, bhi):
                        selected.append((max(alo, blo), min(ahi, bhi)))
            selected = _merge(selected)
        return [(max(lo, a), min(hi, b)) for a, b in selected if max(lo, a) < min(hi, b)]

    def run(self, p, indexed=True):
        if p["backend"] != "frc_local_region_geometry_v3":
            return super().run(p, indexed=indexed)
        from . import contracts as f

        op = p["operation"]
        h = p["scope"]
        validate_scope(h, f)
        if op == "local_masked_spacing":
            old = copy.deepcopy(p)
            old["backend"] = "frc_shared_dependency_geometry_v2"
            old["scope"] = h["predecessor"]
            result = super().run(old, indexed=indexed)
            result["program_sha256"] = s.digest(p)
            return result
        marker = self.marker(("ZONE",) if op.startswith("regional") else ("MASK", "ZONE"))
        region, names = self.region(p["target"])
        rows = []
        objects = []
        measured_fragments = 0
        for poly in region.each():
            self.budget.spend(1)
            if not poly.is_box():
                raise ValueError(
                    "Width/region domain requires actual rectangles, not bounding-box substitute"
                )
            objects.append((poly, self.component(poly, p["target"], names)))

        def emit(obj1, obj2, axis, width, fragments, edge1, edge2, *, full_prl=None):
            nonlocal measured_fragments
            measured_fragments += len(fragments)
            if width >= p["threshold_nm"]:
                return
            for a, b in fragments:
                context = {}
                if full_prl is not None:
                    policy = h["predecessor"]["local_PRL_context"]
                    observed = (
                        full_prl
                        if policy == "measure_full_facing_projection_before_mask"
                        else b - a
                    )
                    if observed < p["condition_endpoint_nm"]:
                        continue
                    context = {
                        "original_prl_nm": full_prl,
                        "context_prl_nm": observed,
                        "required_min_context_prl_nm": p["condition_endpoint_nm"],
                        "mask_context_contract": policy,
                    }
                if len(rows) >= self.output_limit:
                    raise ValueError("Output limit; no truncated success")
                edges = (
                    [[[edge1[0], a], [edge1[0], b]], [[edge2[0], a], [edge2[0], b]]]
                    if axis == "X"
                    else [[[a, edge1[0]], [b, edge1[0]]], [[a, edge2[0]], [b, edge2[0]]]]
                )
                rows.append(
                    {
                        "state": "violates_candidate",
                        "objects": [obj1] if obj1 == obj2 else [obj1, obj2],
                        "axis": axis,
                        "surviving_edge_pair_nm": edges,
                        "measurement": {
                            "actual_normal_width_nm"
                            if op.endswith("width")
                            else "normal_spacing_nm": width,
                            "required_min_nm": p["threshold_nm"],
                            "selected_fragment_nm": [a, b],
                            **context,
                            "regional_membership": h["regional_membership"]
                            if op.startswith("regional")
                            else "exclude_either_masked_edge",
                        },
                    }
                )

        if op.endswith("width"):
            for poly, obj in objects:
                b = poly.bbox()
                for axis, pos1, pos2, lo, hi in [
                    ("X", b.left, b.right, b.bottom, b.top),
                    ("Y", b.bottom, b.top, b.left, b.right),
                ]:
                    self.budget.spend(1)
                    e1, e2 = (pos1,), (pos2,)
                    if op == "local_min_width":
                        fragments = self.fragments(
                            lo,
                            hi,
                            self.masked_intervals(e1, axis, marker)
                            + self.masked_intervals(e2, axis, marker),
                        )
                    else:
                        fragments = self.selected_fragments(lo, hi, e1, e2, axis, marker, h)
                    emit(obj, obj, axis, pos2 - pos1, fragments, e1, e2)
        elif op == "regional_min_spacing":
            # Reuse the real facing-edge calculation without clipping source material.
            base = copy.deepcopy(p)
            base["backend"] = "frc_shared_dependency_geometry_v2"
            base["operation"] = "local_masked_spacing"
            base["scope"] = h["predecessor"]
            # A shorter regional fragment cannot meet a lower bound missed by
            # the full projection. Screen first, then recheck each selected span.
            candidates = self._run_shared(base, indexed=indexed, mask=self.marker(()))
            for row in candidates["results"]:
                self.budget.spend(1)
                a, b = row["edge_pair_nm"]
                axis = row["axis"]
                lo, hi = row["measurement"]["remaining_fragment_nm"]
                position = 0 if axis == "X" else 1
                e1, e2 = (a[0][position],), (b[0][position],)
                fragments = self.selected_fragments(lo, hi, e1, e2, axis, marker, h)
                emit(
                    row["objects"][0],
                    row["objects"][1],
                    axis,
                    row["measurement"]["normal_spacing_nm"],
                    fragments,
                    e1,
                    e2,
                    full_prl=row["measurement"]["original_prl_nm"],
                )
        else:
            raise ValueError("Unknown regional operation")
        rows.sort(key=s.canonical)
        return {
            "schema": "frc.local_region_execution.v3",
            "program_sha256": s.digest(p),
            "rule_id": p["rule_id"],
            "occurrence_id": p["occurrence_id"],
            "operation": op,
            "input_domain_objects": len(objects),
            "selected_measurement_fragments": measured_fragments,
            "candidate_violation_count": len(rows),
            "results": rows,
            "geometry_execution_complete": True,
            "process_qualified": False,
            "whole_design_signoff": False,
        }
