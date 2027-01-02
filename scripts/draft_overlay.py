"""Offline preparation only. Use a clean candidate checkout, never auto-publish."""

from pathlib import Path
import json, yaml, re, hashlib, zipfile, subprocess, datetime, sys

BASE = "7e6f824ca113dfbf9374df82de535e9c7c2eda48"
URL = "https://github.com/qphuc7599/AidMesh/releases/"


def sha(b):
    return hashlib.sha256(b).hexdigest()


def safe(p):
    if (
        not p
        or any(t in p for t in (":", "\\", "\0"))
        or any(
            t in ("", ".", "..")
            or t.endswith((" ", "."))
            or re.match(r"(?i)^(con|prn|aux|nul|com\d|lpt\d)(\.|$)", t)
            for t in p.split("/")
        )
    ):
        raise ValueError(p)


def verify(z, expected):
    if sha(Path(z).read_bytes()) != expected:
        raise ValueError("outer checksum")
    with zipfile.ZipFile(z) as archive:
        names = archive.namelist()
        if len(names) != len(set(p.casefold() for p in names)):
            raise ValueError("duplicate")
        for x in archive.infolist():
            safe(x.filename)
            if x.file_size > 100_000_000 or x.external_attr >> 28 == 10:
                raise ValueError("unsupported member")
        data = json.loads(archive.read("index.json"))
        if "index.json" in data or set(names) != set(data) | {"index.json"}:
            raise ValueError("inventory")
        for p, h in data.items():
            if sha(archive.read(p)) != h:
                raise ValueError("corrupt: " + p)
        return len(data)


def build(dest, refs=()):
    def git(*a):
        return subprocess.check_output(["git", *a]).decode().strip()

    if git("status", "--porcelain"):
        raise ValueError("require clean checkout")
    tag = "artifact-" + datetime.date.today().isoformat()
    z = json.loads(Path(".zenodo.json").read_text())
    c = yaml.safe_load(Path("CITATION.cff").read_text())
    if (
        [a["name"] for a in z["creators"]]
        != [a["family-names"] + ", " + a["given-names"] for a in c["authors"]]
        or c["license"] != z["license"]
        or len(c["authors"]) != 3
    ):
        raise ValueError("author/license mismatch")
    url = URL + "tag/" + tag
    desc = "AidMesh source and derived experiment tables. Dependencies on the October 2026 evidence archives are pinned in configs/todo_202701/A5/historical.sha256. External contact traces are excluded. See LICENSE_SCOPE.md for attribution and redistribution limits."
    c.update(version=tag, url=url, abstract=desc)
    c["date-released"] = datetime.date.today()
    z.update(
        version=tag,
        publication_date=tag[9:],
        description=desc,
        related_identifiers=[dict(identifier=url, relation="isSupplementedBy")],
    )
    if refs:
        if len(refs)!=6 or {s.split("/")[-1].split("-")[0] for s in refs} != {f"A{x}" for x in range(1,7)}:
            raise ValueError("need exactly six A refs")
        if not all(re.fullmatch(r"origin/todo/A[1-6]-[a-z0-9-]+", ref) for ref in refs):
            raise ValueError("remote A refs only")
    heads = {ref:git("rev-parse","--verify",ref+"^{commit}") for ref in (refs or ("HEAD",))}
    items = {
        "draft/CITATION.cff": yaml.safe_dump(c, sort_keys=False).encode(),
        "draft/.zenodo.json": json.dumps(z, indent=2).encode(),
        "candidate.txt": json.dumps(dict(base=BASE,heads=heads,
            scope="unmerged A review snapshot" if refs else "single candidate"),indent=2).encode(),
    }
    changes = {}
    for head in heads.values():
        git("merge-base","--is-ancestor",BASE,head)
        for line in git("diff","--raw","--no-abbrev","--no-renames",BASE,head).splitlines():
            meta,p = line.split("\t")
            _,mode,_,blob,status = meta.split()
            if status not in ("A","M") or p in changes or mode not in ("100644","100755"):
                raise ValueError("deletion or overlapping edits require review: " + p)
            changes[p] = blob
    import io
    response = io.BytesIO(subprocess.check_output(["git","cat-file","--batch"],
                            input="".join(v+"\n" for v in changes.values()).encode()))
    for p, blob in changes.items():
        safe(p)
        if not p.startswith(
            ("aidmesh/", "docs/", "tests/", "configs/", "scripts/", "results/", "formal/", "schemas/")
        ) and p not in ("README.md", "EVIDENCE_GUIDE.md", "pyproject.toml"):
            raise ValueError(p)
        if (
            Path(p).suffix
            not in (".json", ".csv", ".md", ".py", ".yaml", ".toml", ".sha256", "")
            or Path(p).name.startswith(".")
        ):
            raise ValueError(p)
        obj,typ,size = response.readline().decode().split()
        if obj != blob or typ != "blob" or int(size)>100_000_000:
            raise ValueError("object " + p)
        data = response.read(int(size))
        if response.read(1)!=b"\n" or len(data)!=int(size):
            raise ValueError("incomplete " + p)
        if re.search(
            rb"(?i)(?:BEGI[N] [^\n]*PRIVATE KEY|gh[pousr]_[a-zA-Z0-9]{25}|github_pa[t]_|[A-Z]:\\|/User[s]/|/hom[e]/|@gmail\.com|Bearer\s+[a-z0-9_.-]{20})",
            data,
        ):
            raise ValueError("review " + p)
        items[p] = data
    dest.mkdir(parents=True, exist_ok=False)
    target = dest / "candidate.zip"
    with zipfile.ZipFile(target, "x", zipfile.ZIP_DEFLATED) as out:
        for p, b in items.items():
            out.writestr(p, b)
        out.writestr("index.json", json.dumps({p: sha(b) for p, b in items.items()}))
    h = sha(target.read_bytes())
    (dest / "SHA256SUMS").write_text(h + "  candidate.zip\n")
    print(verify(target, h), target.stat().st_size, h)


if __name__ == "__main__":
    build(Path(sys.argv[1]),sys.argv[2:])
