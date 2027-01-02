import json
from itertools import product
from scripts.overlap import CFG, stream


def test_stream_injectivity():
    c = json.loads(CFG.read_text())
    cells = list(product(range(30), c["loadFactors"], c["partitionHours"], c["invalidPriorityFractions"]))
    assert len({1703151000+j+int(l*1000)+int(p*10)+int(f*100) for j,l,p,f in cells}) == 180
    assert {stream(c, 1703153000+j,l,p,f) for j,l,p,f in cells} == set(range(1703153000,1703153360))
