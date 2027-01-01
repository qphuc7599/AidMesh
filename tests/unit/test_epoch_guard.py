from scripts.epoch_fixture import exercise


def test_restart_and_reissue(tmp_path):
    result = exercise(tmp_path)
    assert len(result["blocked"]) == 7
    assert result["prefix"][-1]["charged"] == 3
