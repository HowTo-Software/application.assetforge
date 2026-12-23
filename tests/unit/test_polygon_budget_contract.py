import pytest
from assetforge_contract.engines import ReconstructionParams
from pydantic import ValidationError

BASE = {"engine": "trellis2-gguf", "references": {"front": "ref_0123456789ab"}}


def test_defaults_deliver_a_ten_thousand_triangle_model():
    params = ReconstructionParams.model_validate(BASE)
    assert params.polygon_budget == 10_000 and params.skip_decimation is False
    assert params.keep_master is False and params.lowpoly_texture_size == 2048 and params.bake_normals is True


def test_budget_can_be_switched_off_or_changed_but_not_made_tiny():
    assert ReconstructionParams.model_validate({**BASE, "polygon_budget": 0}).polygon_budget == 0
    assert ReconstructionParams.model_validate({**BASE, "polygon_budget": 3000}).polygon_budget == 3000
    for bad in (50, -1, 2_000_001):
        with pytest.raises(ValidationError):
            ReconstructionParams.model_validate({**BASE, "polygon_budget": bad})
