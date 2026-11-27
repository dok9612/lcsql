"""Stage 8 of TEMPLATE.md for the worked example: every claim in curriculum.json that can be executed, executed.

Each number stated in the file is recomputed and compared; each general statement (an inequality, an identity) is
checked over a grid, exactly where floating point would blur it. Run: uv run python template/example/verify.py
Exit code 1 if anything in the file disagrees with the computation.
"""
import sys
from fractions import Fraction as F
from math import isclose

a = lambda n, r: (1 - (1 + r) ** -n) / r
npv = lambda r, fl: sum(c / (1 + r) ** t for t, c in enumerate(fl))
bad = 0
def eq(label, got, want, tol=0.005):
    global bad
    ok = abs(got - want) <= tol
    bad += not ok
    print(("ok   " if ok else "FAIL ") + f"{label}: computed {got:.6f}, file says {want}")

eq("T1.1 interest", 2000 * 0.03, 60); eq("T1.1 balance", 2000 * 1.03, 2060)
eq("T1.1 p4 monthly", 12 * 1000 * 0.01, 120); eq("T1.2 p3", 10 - 3, 7); eq("T1.2 p4 count", 20 * 12, 240)
eq("T1.3 p2", 1.10 * 1.20, 1.32); eq("T1.3 p3", 1000 * 1.05 ** 30, 4321.94); eq("T1.3 motivation gap", 1000 * 1.05 ** 30 - 2500, 1821.94)
eq("T1.3 p4", 800 * 1.04 ** 3, 899.89); eq("T1.3 p5", (1.1 ** 2 - 1) * 100, 21)
eq("T1.4 p2", 1000 * 1.01 ** 12, 1126.83); eq("T1.4 p3", (1.01 ** 12 - 1) * 100, 12.6825, 5e-5)
eq("T1.4 p4", (1.12 ** (1 / 12) - 1) * 100, 0.9489, 5e-5); eq("T1.4 p5", (1.005 ** 12 - 1) * 100, 6.1678, 5e-5)
eq("T1.5 p1", 200 * 1.05, 210); eq("T1.5 p3", 1.08 / 1.05, 1.028571, 5e-7); eq("T1.5 p4", 0.03 / 1.05, 0.028571, 5e-7)
eq("T1.5 p5 identity", (1.08 / 1.05 - 1) * 1.05, 0.03, 1e-12)
eq("T2.1 p2", 10000 / 1.06 ** 5, 7472.58); eq("T2.1 p3 a", 10000 / 1.06 ** 10, 5583.95); eq("T2.1 p3 b", 10000 / 1.08 ** 5, 6805.83)
eq("T2.1 p5", 100 / 1.1, 90.91); eq("T2.1 p5 interest", 100 / 1.1 * 0.1, 9.09); eq("T2.1 p5 check", 90 * 1.1, 99)
eq("T2.2 p2", 100 * 1.05 + 100 / 1.05, 200.24); eq("T2.2 p3", 100 * 1.05 ** 2 + 100, 210.25)
eq("T2.2 p3 factor", (100 * 1.05 + 100 / 1.05) * 1.05, 210.25); eq("T2.2 p4", 1000 * 1.05 ** 2, 1102.50); eq("T2.2 p5", 1080 / 1.05 ** 2, 979.59)
eq("T3.1 p2", 100 / 1.1 + 100 / 1.1 ** 2 + 100 / 1.1 ** 3, 248.69); eq("T3.1 p2 terms", 100 / 1.1 ** 2, 82.64); eq("T3.1 p2 terms", 100 / 1.1 ** 3, 75.13)
eq("T3.1 p3", 2000 * a(15, .07), 18215.83); eq("T3.1 p3 by sum", sum(2000 / 1.07 ** k for k in range(1, 16)), 18215.83)
eq("T3.1 p4", 100 * (1.01 ** 12 - 1) / 0.01, 1268.25); eq("T3.1 p4 by sum", sum(100 * 1.01 ** (12 - k) for k in range(1, 13)), 1268.25)
eq("T3.1 p5", sum(2000 / 1.07 ** k for k in range(0, 15)), 19490.94)
C = 10000 * 0.01 / (1 - 1.01 ** -12); eq("T3.2 p3", C, 888.49); eq("T3.2 p2", 10000 * 1.01 - 900, 9200)
bal, hist = 10000.0, {}
for k in range(1, 13):
    i = bal * 0.01; bal = bal * 1.01 - C; hist[k] = (i, C - i, bal)
eq("T3.2 p4", 10000 * 1.01 ** 6 - C * (1.01 ** 6 - 1) / 0.01, 5149.21)
eq("T3.2 p4 = schedule", hist[6][2], 5149.21); eq("T3.2 p5", C * a(6, .01), 5149.21); eq("T3.2 final balance", hist[12][2], 0)
eq("T3.2 p6", hist[1][0], 100); eq("T3.2 p6", hist[1][1], 788.49); eq("T3.2 p6", hist[12][0], 8.80); eq("T3.2 p6", hist[12][1], 879.69)
eq("T3.2 p6 total", sum(h[0] for h in hist.values()), 661.85)
eq("T3.3 p2", 30000 / 0.04, 750000); eq("T3.3 p3", 750000 * 0.04, 30000); eq("T3.3 p4", 50 / 0.05 / 1.05 ** 3, 863.84)
eq("T3.3 p4 by sum", sum(50 / 1.05 ** t for t in range(4, 4000)), 863.84)
eq("T3.3 p5", 2000 / 0.07, 28571.43); eq("T3.3 p5", 2000 / 0.07 - 2000 / 0.07 / 1.07 ** 15, 18215.83); eq("T3.3 p6", 30000 / 1.04 ** 100, 594.00)
eq("T4.1 p1", -100 + 121 / 1.05 ** 2, 9.75)
m = [-10000, 3000, 3000, 3000, 3000]
eq("T4.1 p3", 3000 * a(4, .08), 9936.38); eq("T4.1 p3", npv(.08, m), -63.62); eq("T4.1 p4", npv(.07, m), 161.63)
lo, hi = 0.0, 0.2
for _ in range(200):
    mid = (lo + hi) / 2
    lo, hi = (mid, hi) if npv(mid, m) > 0 else (lo, mid)
eq("T4.1 p5 irr %", lo * 100, 7.71); eq("T4.1 p2", -100 + 110 / 1.1, 0, 1e-9)
x = [-100, 230, -132]
eq("T4.1 p6 10%", npv(.10, x), 0, 1e-9); eq("T4.1 p6 20%", npv(.20, x), 0, 1e-9); eq("T4.1 p6 15%", npv(.15, x), 0.19)
eq("T4.1 p6 5%", npv(.05, x), -0.68); eq("T4.1 p6 25%", npv(.25, x), -0.48)
eq("T4.1 p6 terms", 230 / 1.1, 209.09); eq("T4.1 p6 terms", 132 / 1.21, 109.09); eq("T4.1 p6 terms", 230 / 1.2, 191.67); eq("T4.1 p6 terms", 132 / 1.44, 91.67)
eq("T1.4 motivation", (1.005 ** 12 - 1) * 100 - 6.1, 0.0678, 5e-5)
eq("T1.3 motivation", 1000 * 1.05, 1050); eq("T1.4 p2 %", (1126.83 / 1000 - 1) * 100, 12.683, 5e-4)
eq("T1.5 p2", 10.5 / 10, 1.05, 1e-12); eq("T1.5 p3 %", (1.08 / 1.05 - 1) * 100, 2.857, 5e-4)
# general claims, spot-checked over a grid
for r in (0.001, 0.03, 0.5, 2.0):
    for n in (2, 3, 12, 40):
        assert (1 + r) ** n - 1 > n * r, ("T1.3 p5", r, n)
        assert (1 + r / n) ** n - 1 > r, ("T1.4 p5", r, n)
        S = sum(1 / (1 + r) ** k for k in range(1, n + 1))
        assert isclose(S, a(n, r)), ("T3.1 p3", r, n)
        assert isclose(S * (1 + r) ** n, ((1 + r) ** n - 1) / r), ("T3.1 p4", r, n)
        assert isclose(1 / r - 1 / r / (1 + r) ** n, a(n, r)), ("T3.3 p5", r, n)
        R = F(r).limit_denominator(1000); A = lambda q: (1 - (1 + R) ** -q) / R    # exact: T3.2 p4 = p5 = the schedule of p3
        c = 1 / A(n); b = F(1)
        for k in range(0, n + 1):
            assert b == (1 + R) ** k - c * ((1 + R) ** k - 1) / R, ("T3.2 p4", r, n, k)
            assert b == (c * A(n - k) if k < n else 0), ("T3.2 p5", r, n, k)
            b = b * (1 + R) - c
for h in (0.01, 0.05, 0.3):
    for r in (0.02, 0.08, 0.5):
        real = (1 + r) / (1 + h) - 1
        assert isclose(real, (r - h) / (1 + h)) and isclose(r - h, real * (1 + h), abs_tol=1e-12)
        if r > h: assert r - h > real
prev = None
for r in [k / 1000 for k in range(1, 400)]:            # T4.1 p4: NPV falls as r rises
    v = npv(r, m); assert prev is None or v < prev; prev = v
print("general claims: ok"); print("FAILURES:", bad)
sys.exit(1 if bad else 0)
