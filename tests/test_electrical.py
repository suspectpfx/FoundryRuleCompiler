import copy

import pytest

from frc_core.electrical import (
    Rejected,
    compare_device,
    compare_devices,
    compare_voltages,
)


def device():
    return {
        "object_id": "M1",
        "instance_path": "TOP/U1/M1",
        "model": "SYNTHETIC_FIN",
        "terminals": {"D": "OUT", "G": "IN", "S": "VSS", "B": "BODY"},
        "parameters": {"l": "20", "nfin": "2"},
        "parameter_units": {"l": "nm", "nfin": "count"},
    }


def policy():
    return {
        "dimension_relative_tolerance": "0.001",
        "integer_parameters": ["nfin"],
        "dimension_parameters": ["l"],
        "source_drain_symmetric": False,
        "terminal_names": ["D", "G", "S", "B"],
    }


def limit(operator=">="):
    return {
        "limit_id": "SYNTHETIC_N0_N1",
        "nets": ["N0", "N1"],
        "limit_V": "2.5",
        "operator": operator,
        "scenario_ids": ["A", "B"],
    }


def scenarios():
    return [
        {"scenario_id": "A", "voltage_V": {"N0": "0", "N1": "0"}},
        {"scenario_id": "B", "voltage_V": {"N0": "6", "N1": "6"}},
    ]


def test_exact_parameter_endpoint_and_unit_conversion():
    actual, expected = device(), device()
    actual["parameters"]["l"] = "0.020020"
    actual["parameter_units"]["l"] = "um"
    assert compare_device(actual, expected, policy())["matched"]
    actual["parameters"]["l"] = "0.020021"
    assert compare_device(actual, expected, policy())["differences"] == ["l"]


def test_exact_integer_parameters_do_not_use_dimension_tolerance():
    actual = device()
    actual["parameters"]["nfin"] = "3"
    assert compare_device(actual, device(), policy())["differences"] == ["nfin"]


@pytest.mark.parametrize(
    "field,value", [("model", "OTHER_VT"), ("object_id", "M2"), ("instance_path", "TOP/U2/M1")]
)
def test_identity_and_model_comparison(field, value):
    actual = device()
    actual[field] = value
    assert field in compare_device(actual, device(), policy())["differences"]


def test_body_terminal_cannot_be_replaced_by_source_or_label():
    actual = device()
    actual["terminals"]["B"] = "VSS"
    assert compare_device(actual, device(), policy())["differences"] == ["terminal_net_mapping"]


def test_source_drain_symmetry_is_explicit_and_does_not_swap_body():
    actual, expected = device(), device()
    actual["terminals"]["D"], actual["terminals"]["S"] = (
        actual["terminals"]["S"],
        actual["terminals"]["D"],
    )
    assert not compare_device(actual, expected, policy())["matched"]
    profile = policy()
    profile["source_drain_symmetric"] = True
    result = compare_device(actual, expected, profile)
    assert result["matched"] and result["source_drain_swap_used"]
    actual["terminals"]["B"] = "VSS"
    assert not compare_device(actual, expected, profile)["matched"]


@pytest.mark.parametrize(
    "damage",
    [
        "missing_parameter",
        "extra_parameter",
        "missing_unit",
        "area_unit",
        "fractional_count",
        "zero",
        "nan",
        "inf",
        "float",
        "missing_body",
        "empty_net",
        "extra_field",
    ],
)
def test_invalid_extracted_records_fail_closed(damage):
    actual = device()
    if damage == "missing_parameter":
        actual["parameters"].pop("nfin")
    if damage == "extra_parameter":
        actual["parameters"]["unknown"] = "1"
    if damage == "missing_unit":
        actual["parameter_units"].pop("l")
    if damage == "area_unit":
        actual["parameter_units"]["l"] = "nm2"
    if damage == "fractional_count":
        actual["parameters"]["nfin"] = "2.5"
    if damage == "zero":
        actual["parameters"]["l"] = "0"
    if damage == "nan":
        actual["parameters"]["l"] = "NaN"
    if damage == "inf":
        actual["parameters"]["l"] = "Infinity"
    if damage == "float":
        actual["parameters"]["l"] = 20.0
    if damage == "missing_body":
        actual["terminals"].pop("B")
    if damage == "empty_net":
        actual["terminals"]["B"] = ""
    if damage == "extra_field":
        actual["approved"] = True
    with pytest.raises(Rejected):
        compare_device(actual, device(), policy())


@pytest.mark.parametrize(
    "damage", ["unknown", "duplicate", "overlap", "bool", "negative_tolerance", "large_tolerance"]
)
def test_unknown_or_ambiguous_policies_fail_closed(damage):
    profile = policy()
    if damage == "unknown":
        profile["ignore_body"] = True
    if damage == "duplicate":
        profile["terminal_names"].append("B")
    if damage == "overlap":
        profile["dimension_parameters"].append("nfin")
    if damage == "bool":
        profile["source_drain_symmetric"] = "false"
    if damage == "negative_tolerance":
        profile["dimension_relative_tolerance"] = "-0.1"
    if damage == "large_tolerance":
        profile["dimension_relative_tolerance"] = "0.02"
    with pytest.raises(Rejected):
        compare_device(device(), device(), profile)


def test_batch_compares_identity_instead_of_equal_counts():
    actual = device()
    actual["instance_path"] = "TOP/U2/M1"
    result = compare_devices([actual], [device()], policy())
    assert not result["matched"]
    assert result["missing_devices"] == [{"instance_path": "TOP/U1/M1", "object_id": "M1"}]
    assert result["extra_devices"] == [{"instance_path": "TOP/U2/M1", "object_id": "M1"}]


def test_batch_positive_remains_comparison_not_process_qualification():
    result = compare_devices([device()], [device()], policy())
    assert result["matched"] and result["status"] == "completed"
    assert not result["device_extraction_qualified"] and not result["whole_design_signoff"]


@pytest.mark.parametrize("side", ["actual", "expected"])
def test_duplicate_device_identities_rejected(side):
    records = [device(), device()]
    with pytest.raises(Rejected):
        compare_devices(
            records if side == "actual" else [device()],
            records if side == "expected" else [device()],
            policy(),
        )


def test_explicit_generic_terminals_supported_without_mos_body_claim():
    rec = {
        "object_id": "R1",
        "instance_path": "TOP/R1",
        "model": "SYNTHETIC_R",
        "terminals": {"P": "A", "N": "B"},
        "parameters": {"l": "100"},
        "parameter_units": {"l": "nm"},
    }
    profile = {
        "dimension_relative_tolerance": "0",
        "integer_parameters": [],
        "dimension_parameters": ["l"],
        "source_drain_symmetric": False,
        "terminal_names": ["P", "N"],
    }
    assert compare_devices([rec], [copy.deepcopy(rec)], profile)["matched"]
    profile["source_drain_symmetric"] = True
    with pytest.raises(Rejected):
        compare_devices([rec], [rec], profile)


def test_no_cross_mode_voltage_extrema():
    result = compare_voltages(scenarios(), [limit()])
    assert result["limits"][0]["same_scenario_max_delta_V"] == "0"
    assert result["violations"] == 0
    assert not result["voltage_propagation_implemented"] and not result["safety_limits_qualified"]


@pytest.mark.parametrize(
    "value,operator,violation",
    [("2.499", ">=", False), ("2.5", ">=", True), ("2.5", ">", False), ("2.501", ">", True)],
)
def test_voltage_exact_endpoint(value, operator, violation):
    modes = scenarios()
    modes[0]["voltage_V"]["N1"] = value
    result = compare_voltages(modes, [limit(operator)])
    assert result["limits"][0]["comparisons"][0]["violation"] is violation


def test_voltage_pair_can_select_specific_legal_mode():
    modes = scenarios()
    modes[0]["voltage_V"]["N1"] = "12"
    rule = limit()
    rule["scenario_ids"] = ["B"]
    assert compare_voltages(modes, [rule])["violations"] == 0


@pytest.mark.parametrize(
    "damage",
    [
        "unknown_mode",
        "duplicate_mode",
        "duplicate_limit",
        "missing_net",
        "nan",
        "inf",
        "float",
        "same_net",
        "empty_modes",
        "extrema",
        "unknown_operator",
        "zero_limit",
    ],
)
def test_voltage_unknown_values_or_modes_cannot_pass(damage):
    modes, rules = scenarios(), [limit()]
    if damage == "unknown_mode":
        rules[0]["scenario_ids"] = ["C"]
    if damage == "duplicate_mode":
        modes.append(copy.deepcopy(modes[0]))
    if damage == "duplicate_limit":
        rules.append(copy.deepcopy(rules[0]))
    if damage == "missing_net":
        modes[0]["voltage_V"].pop("N1")
    if damage == "nan":
        modes[0]["voltage_V"]["N1"] = "NaN"
    if damage == "inf":
        modes[0]["voltage_V"]["N1"] = "Infinity"
    if damage == "float":
        modes[0]["voltage_V"]["N1"] = 1.0
    if damage == "same_net":
        rules[0]["nets"] = ["N0", "N0"]
    if damage == "empty_modes":
        rules[0]["scenario_ids"] = []
    if damage == "extrema":
        modes[0]["voltage_V"]["N1"] = {"min": "0", "max": "6"}
    if damage == "unknown_operator":
        rules[0]["operator"] = "<"
    if damage == "zero_limit":
        rules[0]["limit_V"] = "0"
    with pytest.raises(Rejected):
        compare_voltages(modes, rules)
