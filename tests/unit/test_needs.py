from scripts.needs import parse
import pytest


def test_exclude_missing_and_duplicates():
    def row(g, k):
        return {
            "Admin 1 PCode": g,
            "Admin 2 PCode": "",
            "Category": "total",
            "Cluster": k,
            "In Need": "10",
        }

    rows = [row("UA1", k) for k in ["ALL", "FSC", "WSH"]] + [row("UA2", "ALL")]
    d, missing = parse(rows)
    assert missing == ["UA2"] and d["UA1"]["WSH"] == 10
    with pytest.raises(ValueError):
        parse(rows + [row("UA1", "FSC")])
