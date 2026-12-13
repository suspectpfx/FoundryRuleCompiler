"""Bounded geometry port. Original measurements retained; no process qualification."""

import copy

from . import region_rules as r


class Geometry(r.Geometry):
    def run(self, p, indexed=True):
        if p["backend"] != "frc_conditional_masked_max_spacing_v1":
            return super().run(p, indexed=indexed)
        base = copy.deepcopy(p)
        base["backend"] = "frc_shared_dependency_geometry_v2"
        base["operation"] = "conditional_max_spacing"
        base["scope"] = p["scope"]["predecessor"]
        result = super().run(base, indexed=indexed)
        mask = self.marker(("MASK",))
        rows = []
        for row in result["results"]:
            axis = row["axis"]
            a, b = row["edge_pair_nm"]
            normal = 0 if axis == "X" else 1
            along = 1 - normal
            lo = max(min(x[along] for x in a), min(x[along] for x in b))
            hi = min(max(x[along] for x in a), max(x[along] for x in b))
            e1, e2 = (a[0][normal],), (b[0][normal],)
            excluded = self.masked_intervals(e1, axis, mask) + self.masked_intervals(e2, axis, mask)
            for start, end in self.fragments(lo, hi, excluded):
                if len(rows) >= self.output_limit:
                    raise ValueError("Result limit, no truncated pass")
                item = copy.deepcopy(row)
                item["measurement"].update(
                    remaining_fragment_nm=[start, end],
                    excluded_projected_intervals_nm=excluded,
                    printed_expect_as_exception_unqualified=True,
                )
                item["surviving_edge_pair_nm"] = (
                    [[[e1[0], start], [e1[0], end]], [[e2[0], start], [e2[0], end]]]
                    if axis == "X"
                    else [[[start, e1[0]], [end, e1[0]]], [[start, e2[0]], [end, e2[0]]]]
                )
                rows.append(item)
        rows.sort(key=r.s.canonical)
        result.update(
            schema="frc.conditional_masked_spacing_execution.v1",
            program_sha256=r.s.digest(p),
            operation=p["operation"],
            results=rows,
            candidate_violation_count=len(rows),
            full_rule_scope_closed=False,
            process_qualified=False,
            whole_design_signoff=False,
        )
        return result
