"""Bewijzen bij docs/invarianten.md met Z3, over de reële getallen (floating-pointruis valt erbuiten).

Gebruik: pip install z3-solver && python scripts/invarianten-bewijs.py
Elke stelling is bewezen als de ontkenning onvervulbaar is (unsat). Bij een weerlegging toont Z3 een tegenvoorbeeld.
"""
import sys
from z3 import And, If, Not, Or, Reals, Solver, sat, unsat

fout = 0


def toets(naam, aannames, stelling, verwacht):
    global fout
    s = Solver()
    s.set("timeout", 20000)
    s.add(*aannames, Not(stelling))
    r = s.check()
    uitkomst = "BEWEZEN" if r == unsat else "WEERLEGD" if r == sat else "ONBESLIST"
    fout += uitkomst != verwacht
    print(f"{uitkomst:9} {naam}" + (f"\n          {s.model()}" if r == sat else ""))


def kleinste(x, y):
    return If(x <= y, x, y)


def grootste(x, y):
    return If(x >= y, x, y)


# P aanbod, k modules, s modulegrootte, m minimumlast, v/f BoP variabel/vast. mn, fu: opname van één module bij minimum en vollast.
P, k, s, m, v, f = Reals("P k s m v f")
mn, fu = m * s * (1 + v) + f * s, s * (1 + v) + f * s
basis = [P >= 0, k >= 1, s > 0, m >= 0, m <= 1, v >= 0, f >= 0, mn > 0]
x = kleinste(s, (P / k - f * s) / (1 + v))
toets("K1 gelijke verdeling neemt nooit meer op dan het aanbod", basis, k * (x * (1 + v) + f * s) <= P, "BEWEZEN")
toets("K2 gelijke verdeling: k ≤ P/minimum houdt elke module op of boven de minimumlast", basis + [k * mn <= P], x >= m * s, "BEWEZEN")

# Bijschakelen in eenheden van opname: mn ≤ fu. last = rest voor de laatste module, voor = de voorlaatste.
mi, vol, B = Reals("minimum vol bop")
last = kleinste(P, k * vol) - (k - 1) * vol
voor = If(last < mi, vol - (mi - last), vol)
laatste = If(last < mi, mi, last)
reeks = [P >= 0, B >= 0, B < mi, mi <= vol, k * mi <= P]
# Een module met een deel d onder het minimum wordt uitgezet; de som van wat echt draait:
aan = lambda d: If(d >= mi, d, 0)
som = (k - 2) * vol + aan(voor) + aan(laatste)
nodig = (k - 1) * vol < P  # k ≤ ⌈P/vol⌉: alleen modules die nodig zijn
toets("K3a bijschakelen: opname ≤ aanbod als k alleen telt wat nodig is", reeks + [Or(k == 2, k >= 3), nodig], som <= P, "BEWEZEN")
toets("K3b bijschakelen: opname ≤ aanbod als de minimale aan-tijd k verhoogt", reeks + [k == 4, mi == vol / 4], som <= P, "WEERLEGD")
toets("K4a bijschakelen: niemand onder minimum, bij minimum ≤ helft van vollast", reeks + [Or(k == 2, k >= 3), nodig, 2 * mi <= vol], voor >= mi, "BEWEZEN")
toets("K4b idem bij een minimum boven de helft van vollast", reeks + [k == 3, nodig, vol == 1], voor >= mi, "WEERLEGD")

# Restposten van één stap in simulate(): boven + onder + overig + opname = aanbod.
D, drempel, geheel = Reals("opname drempel geinstalleerd")
rest = grootste(0, P - D)
boven = kleinste(rest, grootste(0, P - geheel))
onder = If(And(D == 0, P < drempel), rest, 0)
balans = D + boven + onder + grootste(0, rest - boven - onder) == P
grens = [P >= 0, D >= 0, 0 <= drempel, drempel <= geheel]
toets("K5a energiebalans per stap, als opname ≤ aanbod", grens + [D <= P], balans, "BEWEZEN")
toets("K5b energiebalans per stap zonder die voorwaarde", grens, balans, "WEERLEGD")

# researchResults() in electrolysis.mjs.
lo, hi = Reals("laag hoog")
gebruikt = If(And(P > 0, P >= lo), kleinste(hi, P), 0)
toets("E1 onderzoek: opgenomen + onder minimum + boven maximum = aanbod", [P >= 0, 0 <= lo, lo <= hi, hi > 0],
      gebruikt + If(P < lo, P, 0) + grootste(0, P - hi) == P, "BEWEZEN")

# LCOH en maximale meerprijs (electrolyser-economics.mjs): capexForLcoh is de inverse van economics().
C, L, kg, R, o, w, sub, stroom = Reals("capex doel kg crf opex stack subsidie stroom")
cmax = (L * kg - stroom + sub * R) / (R + o + w)
toets("L1 bij de maximale CAPEX is de LCOH precies het doel", [kg > 0, R > 0, o >= 0, w >= 0],
      ((cmax - sub) * R + o * cmax + w * cmax + stroom) == L * kg, "BEWEZEN")

# Onbalans: een meegetelde band (bovenrand ≤ −heffing) levert netto nooit verlies op.
p, rand, hef, e = Reals("prijs rand heffing energie")
toets("O1 onbalans: netto opbrengst per meegetelde band ≥ 0", [p < rand, rand <= -hef, hef >= 0, e >= 0], -p * e - hef * e >= 0, "BEWEZEN")

# Turbinecurve: lineair tussen twee punten blijft ertussen en is stijgend.
a0, a1, p0, p1, u, z = Reals("v0 v1 p0 p1 u z")
lijn = lambda q: p0 + (p1 - p0) * (q - a0) / (a1 - a0)
seg = [a0 < a1, 0 <= p0, p0 <= p1, a0 <= u, u <= z, z <= a1]
toets("W1 curvestuk: tussen p0 en p1, en meer wind geeft niet minder vermogen", seg, And(p0 <= lijn(u), lijn(u) <= lijn(z), lijn(z) <= p1), "BEWEZEN")

print("Alle uitkomsten zoals beschreven." if not fout else f"{fout} uitkomsten wijken af van docs/invarianten.md.")
sys.exit(bool(fout))
