from scripts.draft_overlay import verify, sha
import zipfile, json, pytest


@pytest.mark.parametrize("member", ["../escape", "a", "missing", "A", "corrupt"])
def test_reject_bad_zip(tmp_path, member):
    p = tmp_path / "t.zip"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("index.json", json.dumps({"a": sha(b"valid")}))
        if member != "missing":
            z.writestr("a", b"wrong" if member == "corrupt" else b"valid")
        if member not in ("missing", "corrupt"):
            z.writestr(member, b"more")
    with pytest.raises(ValueError):
        verify(p, sha(p.read_bytes()))
