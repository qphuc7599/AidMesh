"""Independent certificate verifier using no LP solver."""

from fractions import Fraction as F


def check(cert):
    x = list(map(F, cert["primal"]))
    c = list(map(F, cert["c"]))
    if len(c) != len(x) or not c:
        raise ValueError("dimension")

    def dot(a, b):
        return sum((i * j for i, j in zip(a, b, strict=True) if i), F(0))

    constraints = {}
    for kind in ("eq", "ub"):
        for i, (a, v) in enumerate(zip(cert["A_" + kind], cert["b_" + kind], strict=True)):
            constraints[f"{kind}:{i}"] = (list(map(F, a)), F(v))
    for j, ((lo, hi), _) in enumerate(zip(cert["bounds"], x, strict=True)):
        for kind, value, sign in (("lower", lo, -1), ("upper", hi, 1)):
            if value is not None:
                constraints[f"{kind}:{j}"] = (
                    [sign * int(k == j) for k in range(len(x))],
                    sign * F(value),
                )
    for k, (a, b) in constraints.items():
        lhs = dot(a, x)
        if lhs > b or (k.startswith("eq:") and lhs != b):
            raise ValueError("primal")
    labels = cert["basis"]
    if len(set(labels)) != len(labels):
        raise ValueError("repeated row")
    y = dict(zip(labels, map(F, cert["basis_dual"]), strict=True))
    total = F(0)
    gradient = [F(0)] * len(c)
    for k, t in y.items():
        if k not in constraints or (not k.startswith("eq:") and t > 0):
            raise ValueError("dual")
        a, b = constraints[k]
        total += t * b
        for j, u in enumerate(a):
            if u:
                gradient[j] += u * t
    if gradient != c or total != dot(c, x) or total != F(cert["objective"]):
        raise ValueError("optimality")
    if "active" in cert:
        active = cert["active"]
        offset = len(cert["b_ub"]) - len(active)
        forced = [g for i, g in enumerate(active) if y.get(f"ub:{offset + i}", 0) < 0]
        if (
            not forced
            or forced != cert["fixed"]
            or sorted(set(active)) != active
            or F(cert["level"]) != x[-1]
            or total != -x[-1]
        ):
            raise ValueError("stage")
    return True
