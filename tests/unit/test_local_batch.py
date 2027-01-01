from scripts.local_batch import validate
import pytest


def test_never_omit_stage_gas():
    with pytest.raises(AssertionError):
        validate(
            dict(
                credits=[100, 50],
                escrow=0,
                stageTransactions=[dict(gasUsed=7)] * 5,
                maxGas=12,
                finalize=dict(gasUsed=12),
                totalGas=12,
            )
        )
