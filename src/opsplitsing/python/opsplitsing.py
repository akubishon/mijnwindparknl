"""Elektrolyser opsplitsen in modules: simulatie op het eigen windprofiel.

Vraag: levert een 44 MW-elektrolyser in N modules meer waterstof en een lagere
LCOH op dan in minder, grotere modules? De voeding is hetzelfde aandeel als op
mijnwindpark.nl: 10 % van de gemodelleerde mogelijke opbrengst van Windpark Fryslân
plus die van Windpark Beabuorren, uit KNMI-tienminutenwaarden. Station en hoogtevertaling
komen uit `windbron.py`, dezelfde methode als het dagprofiel.

Alle elektrolyser- en kostengetallen in `Aannames` zijn plaatshouders, geen
leveranciers- of literatuurwaarden. Vervang ze door datasheets en offertes;
pas dan zegt de uitkomst iets over jouw installatie.

Windaanbod per jaar en uitkomsten per set aannames worden in `.cache/opsplitsing`
bewaard, zodat KNMI alleen de eerste keer wordt bevraagd.
"""

import argparse
import csv
import hashlib
import json
import os
import random
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass, fields, replace
from datetime import date, datetime, timedelta, timezone
from math import ceil, exp, floor
from pathlib import Path
from zoneinfo import ZoneInfo

from . import windbron
from .application import HYDROGEN_SHARE, PARKS, ROOT, load_curve, park_power_mw, parse_wind
from .knmi import KNMIClient, KNMIError, load_env_file

MODEL_VERSION = 18  # 18: stand-by-beleid "voorspelling" (warme/koude stand-by en startbesluit op een windvoorspelling); voorspelfout en vooruitkijktijd (17 was de BoP-correctie van het browsermodel). 16: 16: storingen als vaste beschikbaarheidsafslag in plaats van een willekeurige trekking. 15: omslagkaart en scenario's rond minimumlast 25–30 % per module. 14: degradatie als lineair meerverbruik per jaar; starts tellen niet meer als bedrijfsuren. 13: minimumlast PEM 25 %, alkaline 30 %. 12: gedigitaliseerde SWT-DD-130-curve als standaard; oude caches vervallen.
STEP_H = 1 / 6
FRYSLAN_SHARE = HYDROGEN_SHARE["fryslan"]
CACHE = ROOT / ".cache" / "opsplitsing"
LOCAL = ZoneInfo("Europe/Amsterdam")
FIRST_YEAR = 2022   # eerste volledige jaar met Windpark Fryslân in bedrijf
STATIONS = windbron.STATIONS
MODULE_COUNTS = list(range(1, 13))                # keuzelijst op de pagina: 1 tot en met 12
MAX_MODULES = 12                                     # bovengrens: bij modules van ~5 MW kosten meer dan 12 te veel ruimte en maken de installatie lastig; herzien als de modulegrootte verandert
STRATEGIES = {
    "verdelen": "Per tijdstap het aantal modules dat de meeste waterstof geeft, last gelijk verdeeld.",
    "bijschakelen": "Modules één voor één bijschakelen; hooguit één module in deellast.",
    "samen": "Alle modules tegelijk aan of uit, alsof het één grote installatie is.",
}
# Wat een gestopte module doet. Naar het meertoestandenmodel van Li e.a. (Entropy 2026, 28, 194): een module in warme
# stand-by wordt met externe warmte op temperatuur gehouden en start meteen; zonder die warmte koelt ze af en duurt opwarmen lang.
STANDBY = {
    "vast": "Een gestopte module blijft altijd ‘koud na’ uur warm en is daarna in één keer koud. Starten na de startvertraging.",
    "voorspelling": "Op de windvoorspelling: een module start alleen als er lang genoeg wind voor wordt verwacht, en blijft "
                    "alleen warm als warmhouden minder stroom kost dan het opstartverlies na afkoelen. Afkoelen gaat geleidelijk.",
}


@dataclass(frozen=True)
class Aannames:
    """Standaard: PEM volgens de EU LCOH-tool, aangevuld met plaatshouders (zie BRONNEN)."""
    capaciteit_mw: float = 44.0
    minimumlast: float = 0.25
    systeemverbruik_vol: float = 53.3
    deellastvoordeel: float = 0.10
    faradayverlies_10: float = 0.03
    bop_vast: float = 0.03
    bop_variabel: float = 0.07
    degradatie_jaar: float = 0.01
    degradatie_jaren: float = 10.0
    min_aan_min: float = 30.0
    min_uit_min: float = 20.0
    startvertraging_min: float = 20.0
    standby: float = 0.01
    koud_na_uur: float = 2.0
    opstart_warm_min: float = 1.0
    opstart_koud_min: float = 10.0
    voorspelfout: float = 0.20
    vooruitkijk_uur: float = 24.0
    onderhoud_dagen: float = 7.0
    storingen_per_jaar: float = 2.0
    hersteltijd_uur: float = 48.0
    stack_levensduur_uur: float = 60000.0
    stackwissel_weken: float = 4.0
    offerte_meur: float = 60.0
    offerte_mw: float = 50.0
    offerte_modules: float = 10.0
    vaste_kosten_module_meur: float = 1.0
    stack_aandeel: float = 0.14
    opex_aandeel: float = 0.02
    stroomprijs_eur_mwh: float = 88.91
    netkosten_eur_mwh: float = 18.20
    belasting_eur_mwh: float = 3.80
    rente: float = 0.06
    looptijd_jaar: float = 20.0
    capex_subsidie_eur_kw: float = 0.0
    waterstofpremie_eur_kg: float = 0.0
    korting_net_belasting_eur_mwh: float = 0.0
    zuurstofprijs_eur_t: float = 0.0


# Standaardwaarden per technologie. EU-waarden: Clean Hydrogen Partnership, LCOH-calculator,
# standaardinstellingen. Minimumlast en opstarttijden staan daar niet in en zijn plaatshouders.
TECHNOLOGIES = {
    "pem": ("PEM", Aannames()),
    "alkaline": ("Alkaline", replace(Aannames(), minimumlast=0.30, systeemverbruik_vol=52.4,
                                     koud_na_uur=4.0, opstart_warm_min=5.0, opstart_koud_min=45.0,
                                     stack_levensduur_uur=80000.0)),
}
# Scenario waarin 4 modules winnen: alkaline met een hoge minimumlast (gasvermenging bij lage last) en
# goedkope losse units (containers met gedeelde BoP). Kleine modules draaien dan veel vaker.
TECHNOLOGIES["alkaline_hoog"] = ("Alkaline, hoge minimumlast", replace(TECHNOLOGIES["alkaline"][1], minimumlast=0.40,
                                                                      vaste_kosten_module_meur=0.3))
TOELICHTING = {
    "alkaline_hoog": "Veel alkaline-stacks mogen niet onder 30 à 50 % last draaien: daaronder mengt waterstof te veel met "
                     "zuurstof. Eén module van 44 MW staat dan stil zolang er minder dan ~18 MW wind is; een module van 11 MW "
                     "draait al vanaf ~4,5 MW. Met goedkope losse units (0,3 M€ vaste kosten, bijvoorbeeld containers met "
                     "gedeelde BoP) wegen die extra draaiuren zwaarder dan de extra modules kosten.",
}
EU_TOOL = {"systeemverbruik_vol", "stack_levensduur_uur", "stack_aandeel",
           "opex_aandeel", "stroomprijs_eur_mwh", "netkosten_eur_mwh", "belasting_eur_mwh", "rente", "looptijd_jaar",
           "capex_subsidie_eur_kw", "waterstofpremie_eur_kg", "korting_net_belasting_eur_mwh", "zuurstofprijs_eur_t"}
OXYGEN_KG_PER_KG = 8.0   # 2 H2O → 2 H2 + O2: 32 / 4
WEBSITE = {"capaciteit_mw", "bop_vast", "bop_variabel"}
OWN = {"offerte_meur", "offerte_mw", "offerte_modules"}
# Geen losse PCU-prijzen beschikbaar; de kosten hangen af van de modulegrootte. Alleen te gebruiken via de gevoeligheid.
UNCERTAIN = {"vaste_kosten_module_meur"}


def source(key: str) -> str:
    return ("EU LCOH-tool" if key in EU_TOOL else "mijnwindpark.nl" if key in WEBSITE
            else "eigen aanname" if key in OWN else "onzekere aanname" if key in UNCERTAIN else "plaatshouder")


# Uitleg, eenheid en grenzen per aanname; de webpagina bouwt haar formulier hieruit.
# "schaal" zet de opgeslagen waarde om naar de getoonde (0,2 → 20 %).
AANNAMES_META = [
    ("Installatie", [
        ("capaciteit_mw", "Totaal stackvermogen", "MW", 1, 200, 1,
         "Opgesplitst over N gelijke modules. 44 MW past bij het gezamenlijke maximum na BoP op mijnwindpark.nl."),
    ]),
    ("Rendement per module", [
        ("minimumlast", "Minimumlast", "%", 0, 80, 100,
         "Per module: onder deze last mag een module niet draaien (één PEM-module ca. 25–30 %, alkaline vergelijkbaar). "
         "Bij N parallelle modules daalt de ondergrens van het systeem naar ca. 1/N hiervan. Grootste factor voor de winst van opsplitsen; staat in de datasheet."),
        ("systeemverbruik_vol", "Energieverbruik bij vollast", "kWh/kg", 35, 80, 1,
         "Stroom per kilo inclusief BoP, voor een nieuwe stack op nominaal vermogen. Dit is de ‘energy consumption’ uit de EU-tool."),
        ("deellastvoordeel", "Deellastvoordeel stack", "%", 0, 30, 100,
         "Hoeveel zuiniger de stack vlak boven nul last is dan op vollast, door lagere celspanning; daartussen lineair."),
        ("faradayverlies_10", "Faradayverlies bij 10 % last", "%", 0, 20, 100,
         "Gasdoorlek kost bij lage last relatief veel waterstof; het verlies schaalt met 1 / last."),
        ("bop_vast", "BoP-vast", "% van module", 0, 20, 100,
         "Pompen, koeling en besturing die draaien zodra de module aan staat, los van de last."),
        ("bop_variabel", "BoP-variabel", "% van stack", 0, 30, 100,
         "Gelijkrichter- en compressieverlies, evenredig met het stackvermogen. Vast + variabel is 10 % op vollast, net als op mijnwindpark.nl."),
        ("degradatie_jaar", "Stackdegradatie", "% meer verbruik per jaar", 0, 3, 100,
         "Minder waterstof bij hetzelfde vermogen: het energieverbruik per kg stijgt lineair met dit percentage per jaar. "
         "Fabrikanten geven vaak 0,8–1,0 % per jaar op. Starts en lastwisselingen tellen niet als extra bedrijfsuren."),
        ("degradatie_jaren", "Degradatieperiode", "jaar", 1, 30, 1,
         "Over deze periode loopt het extra verbruik lineair op; het model rekent met het gemiddelde, de helft van het eindverlies."),
    ]),
    ("Bedrijfsvoering", [
        ("min_aan_min", "Minimale aan-tijd", "min", 0, 240, 1, "Een gestarte module blijft minstens zo lang draaien als er genoeg wind is."),
        ("min_uit_min", "Minimale uit-tijd", "min", 0, 240, 1, "Een gestopte module mag pas na deze tijd opnieuw starten."),
        ("startvertraging_min", "Startvertraging", "min", 0, 240, 1,
         "Een extra module start pas als er al zo lang genoeg wind voor is. Voorkomt starts op korte windvlagen."),
        ("standby", "Warmhouden", "% van module", 0, 10, 100, "Verbruik van een gestopte module zolang ze warm blijft."),
        ("koud_na_uur", "Koud na", "uur", 0, 48, 1, "Na zoveel uur stilstand is een start een koude start."),
        ("opstart_warm_min", "Opstarttijd warm", "min", 0, 120, 1, "Tijd zonder productie na een warme start."),
        ("opstart_koud_min", "Opstarttijd koud", "min", 0, 240, 1, "Tijd zonder productie na een koude start."),
        ("voorspelfout", "Voorspelfout wind", "%", 0, 100, 100,
         "Alleen bij stand-by ‘met voorspelling’. Typische fout van het voorspelde windvermogen per uur, als deel van het werkelijke. "
         "Deels per dag (de hele dag te hoog of te laag), deels per uur; vast per uur, dus elke berekening geeft hetzelfde. 0 % is een perfecte voorspelling."),
        ("vooruitkijk_uur", "Vooruitkijken", "uur", 1, 48, 1,
         "Alleen bij stand-by ‘met voorspelling’. Zo ver kijkt de besturing vooruit bij het besluit om te starten of warm te houden."),
    ]),
    ("Beschikbaarheid", [
        ("onderhoud_dagen", "Gepland onderhoud", "dagen per module per jaar", 0, 60, 1,
         "Modules gaan na elkaar in onderhoud, in het windarme voorjaar en de zomer."),
        ("storingen_per_jaar", "Storingen", "per module per jaar", 0, 20, 1, "Vaste afslag: elke module is (storingen × hersteltijd) / 8.760 uur minder beschikbaar, ongeacht wanneer het waait."),
        ("hersteltijd_uur", "Hersteltijd per storing", "uur", 0, 720, 1, "Zolang ligt een module stil na een storing."),
    ]),
    ("Slijtage", [
        ("stack_levensduur_uur", "Stacklevensduur", "bedrijfsuren", 10000, 200000, 1, "Daarna wordt de stack vervangen."),
        ("stackwissel_weken", "Stilstand per stackwissel", "weken", 0, 26, 1,
         "Zolang staat een module stil bij vervanging. Verdeeld over het stackleven en gepland in het windarme voorjaar."),
    ]),
    ("Kosten", [
        ("offerte_meur", "Referentieofferte: prijs", "M€", 1, 2000, 1,
         "Totaalprijs van een bekende installatie. Standaard 60 M€ voor 50 MW in 10 units van 5 MW."),
        ("offerte_mw", "Referentieofferte: vermogen", "MW", 1, 500, 1, ""),
        ("offerte_modules", "Referentieofferte: aantal units", "", 1, 100, 1, ""),
        ("vaste_kosten_module_meur", "Vaste kosten per module", "M€", 0, 50, 1,
         "Gelijkrichter, transformator, besturing en leidingwerk per extra unit. De rest van de offerte wordt een prijs per kW. "
         "Onzekere aanname, geen gevalideerde prijs: er zijn geen losse PCU-prijzen en de kosten hangen af van de modulegrootte. "
         "Beoordeel de uitkomst met de gevoeligheid: het omslagpunt en de omslagkaart van 0 tot 2 M€."),
        ("stack_aandeel", "Stackvervanging", "% van module-CAPEX", 0, 100, 100, ""),
        ("opex_aandeel", "Vaste OPEX", "% van CAPEX per jaar", 0, 10, 100, ""),
        ("stroomprijs_eur_mwh", "Stroomprijs", "€/MWh", 0, 300, 1, "Voor alle verbruikte stroom, ook warmhouden."),
        ("netkosten_eur_mwh", "Netkosten", "€/MWh", 0, 100, 1, "Zet op 0 als de parken de elektrolyser direct voeden, zonder net."),
        ("belasting_eur_mwh", "Energiebelasting", "€/MWh", 0, 100, 1, ""),
        ("rente", "Rente", "%", 0, 20, 100, ""),
        ("looptijd_jaar", "Looptijd", "jaar", 5, 40, 1, ""),
    ]),
    ("Subsidies en opbrengsten", [
        ("capex_subsidie_eur_kw", "CAPEX-subsidie", "€/kW", 0, 5000, 1,
         "Eenmalig per kW geïnstalleerd vermogen; verlaagt de te financieren investering. OPEX en stackvervanging blijven op de volle CAPEX."),
        ("waterstofpremie_eur_kg", "Waterstofpremie", "€/kg", 0, 20, 1, "Vaste vergoeding of groene premie per kilo waterstof."),
        ("korting_net_belasting_eur_mwh", "Korting netkosten en belasting", "€/MWh", 0, 200, 1,
         "Verlaagt netkosten plus energiebelasting, nooit onder nul."),
        ("zuurstofprijs_eur_t", "Zuurstofprijs", "€/t", 0, 1000, 1, "Per kilo waterstof ontstaat 8 kilo zuurstof; hier aangenomen dat alles wordt verkocht."),
    ]),
]


def per_kw_eur(a: Aannames) -> float:
    """Prijs per kW uit de referentieofferte, na aftrek van de vaste kosten per unit."""
    return (a.offerte_meur - a.offerte_modules * a.vaste_kosten_module_meur) * 1e6 / (a.offerte_mw * 1000)


def capex_eur(a: Aannames, n: int) -> float:
    """CAPEX = prijs per kW × vermogen + vaste kosten × aantal modules."""
    return per_kw_eur(a) * a.capaciteit_mw * 1000 + n * a.vaste_kosten_module_meur * 1e6


def parse_aannames(data: dict) -> Aannames:
    """Valideer opgestuurde aannames in getoonde eenheden tegen de grenzen uit AANNAMES_META."""
    values = {}
    for _, items in AANNAMES_META:
        for key, label, _, low, high, scale, _ in items:
            if key not in data:
                continue
            value = data[key]
            if not isinstance(value, (int, float)) or isinstance(value, bool) or not low <= value <= high:
                raise ValueError(f"{label}: kies een waarde van {low} tot {high}.")
            values[key] = value / scale
    a = replace(Aannames(), **values)
    if per_kw_eur(a) <= 0:
        raise ValueError("Vaste kosten per module × aantal units moeten onder de prijs van de referentieofferte blijven.")
    return a


def shown(a: Aannames) -> dict:
    """Aannames in getoonde eenheden (minimumlast 0,2 → 20)."""
    values = asdict(a)
    return {key: round(values[key] * scale, 6) for _, items in AANNAMES_META for key, _, _, _, _, scale, _ in items}


def meta_json() -> dict:
    base = shown(Aannames())
    return {"groepen": [{"naam": name, "velden": [
        {"key": key, "label": label, "eenheid": unit, "min": low, "max": high, "schaal": scale, "uitleg": hint,
         "standaard": base[key], "bron": source(key)}
        for key, label, unit, low, high, scale, hint in items]} for name, items in AANNAMES_META],
        "technologieen": {key: {"naam": name, "waarden": shown(a), "toelichting": TOELICHTING.get(key, "")}
                          for key, (name, a) in TECHNOLOGIES.items()},
        "strategieen": STRATEGIES, "standbybeleid": STANDBY, "modules": MODULE_COUNTS, "jaren": available_years(),
        "windmethode": {"standaard": windbron.DEFAULT, "uitleg": windbron.LABELS, "aandeel": HYDROGEN_SHARE}}


def available_years() -> list[int]:
    return list(range(FIRST_YEAR, datetime.now(LOCAL).year))


# ---------------------------------------------------------------- windaanbod

def supply_year(year: int, client: KNMIClient | None = None, method: str = windbron.DEFAULT) -> dict:
    """Bruto toegewezen modelvermogen (MW) per tien minuten met tijdstempels; meetgaten vallen weg.

    Een moment telt alleen mee als beide parken wind hebben volgens de methode; er wordt geen station
    ingevuld voor een ander. Bewaard per jaar, methode en parkmodel, zodat een volgende run niets bij
    KNMI hoeft op te halen.
    """
    methods = windbron.method(method)
    keys = windbron.stations_needed(methods)
    heights = (hashlib.sha256(windbron.TABLE.read_bytes()).hexdigest()
               if any(pm.height == "wins50" for pm in methods.values()) else None)
    curves = {park_id: load_curve(park_id) for park_id in PARKS}
    model = hashlib.sha256(json.dumps([PARKS, {k: asdict(pm) for k, pm in methods.items()}, heights, HYDROGEN_SHARE, curves],
                                      sort_keys=True, default=str).encode()).hexdigest()[:12]
    path = CACHE / f"aanbod5-{method}-{year}-{model}.json"
    if path.exists():
        return json.loads(path.read_text())
    client = client or KNMIClient(ROOT / ".cache" / "knmi")
    start = datetime(year, 1, 1, tzinfo=LOCAL).astimezone(timezone.utc)
    end = datetime(year + 1, 1, 1, tzinfo=LOCAL).astimezone(timezone.utc)
    measured = {}
    for key in keys:
        station = windbron.station_id(key)
        samples = parse_wind(client.observations_range(station, start, end), station)
        measured[key] = {moment: speed for moment, speed in samples if speed is not None and start <= moment < end}
    rows = []
    for moment in sorted(set().union(*(values.keys() for values in measured.values()))):
        values = {key: measured[key].get(moment) for key in keys}
        fryslan, source = windbron.select(methods["fryslan"], values)
        beabuorren, _ = windbron.select(methods["beabuorren"], values)
        if fryslan is not None and beabuorren is not None:
            rows.append((moment, fryslan, source, beabuorren))
    parks = {"fryslan": [park_mw("fryslan", v, t, curves["fryslan"], methods["fryslan"]) for t, v, _, _ in rows],
             "beabuorren": [park_mw("beabuorren", v, t, curves["beabuorren"], methods["beabuorren"]) for t, _, _, v in rows]}
    data = {"jaar": year, "methode": method, "t": [int(t.timestamp()) for t, _, _, _ in rows],
            "mw": [round(HYDROGEN_SHARE["fryslan"] * a + HYDROGEN_SHARE["beabuorren"] * b, 4)
                   for a, b in zip(parks["fryslan"], parks["beabuorren"])],
            "v10": {"fryslan": [v for _, v, _, _ in rows], "beabuorren": [v for _, _, _, v in rows]},
            "bron": [source for _, _, source, _ in rows],
            "stations": {key: [measured[key].get(t) for t, _, _, _ in rows] for key in keys},
            # Volledige parkopbrengst over de aanwezige momenten, om het toegewezen deel zichtbaar te maken.
            "park_mwh": {park_id: sum(values) * STEP_H for park_id, values in parks.items()}}
    CACHE.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data))
    temporary.replace(path)
    return data


def park_mw(park_id: str, speed: float, moment: datetime, curve: dict | None, pm: windbron.ParkMethod) -> float:
    """KNMI-wind op 10 m naar gemodelleerd mogelijk parkvermogen, met hetzelfde model als het dagprofiel."""
    return park_power_mw(windbron.hub_wind(park_id, pm, speed, moment), park_id, curve, wake=True)


def wind_steps(park_id: str, speed: float, stamp: int, curve: dict | None, pm: windbron.ParkMethod) -> dict:
    """Tussenwaarden van KNMI-wind tot parkvermogen, voor het rekenvoorbeeld."""
    park = PARKS[park_id]
    moment = datetime.fromtimestamp(stamp, timezone.utc)
    factor = windbron.factor(park_id, pm, moment)
    hub = speed * factor
    mw = park_power_mw(hub, park_id, curve, wake=True)
    return {"v10": speed, "factor": round(factor, 4), "alpha": round(windbron.alpha_equivalent(park_id, factor, pm), 4),
            "hoogtevertaling": pm.height, "ashoogte": park["hub_height"], "v_as": round(hub, 3),
            "zog": park["wake_deficit"], "v_turbine": round(hub * (1 - park["wake_deficit"]), 3),
            "turbines": park["count"], "turbine_kw": round(mw * 1000 / park["count"], 1), "mw": round(mw, 3),
            "aandeel": HYDROGEN_SHARE[park_id]}


# ---------------------------------------------------------------- module

def stack_sec_full(a: Aannames) -> float:
    """Stackverbruik op vollast (kWh/kg), zo gekozen dat het systeem inclusief BoP en Faradayverlies
    voor een nieuwe stack precies `systeemverbruik_vol` haalt."""
    return a.systeemverbruik_vol * (1 - a.faradayverlies_10 * 0.1) / (1 + a.bop_variabel + a.bop_vast)


def degradation(a: Aannames) -> float:
    """Gemiddeld extra energieverbruik per kg: lineair oplopend met degradatie_jaar over degradatie_jaren."""
    return a.degradatie_jaar * a.degradatie_jaren / 2


def stack_kg_h(stack_mw: float, size_mw: float, a: Aannames) -> float:
    """Waterstof per uur uit het stackvermogen van één module."""
    x = stack_mw / size_mw
    if x <= 0 or x < a.minimumlast - 1e-9:
        return 0.0
    faraday = max(0.0, 1 - a.faradayverlies_10 * 0.1 / x)
    ageing = degradation(a)
    sec = stack_sec_full(a) * (1 - a.deellastvoordeel * (1 - x)) * (1 + ageing)
    return stack_mw * 1000 / sec * faraday


def draw_mw(stack_mw: float, size_mw: float, a: Aannames) -> float:
    """Elektrisch verbruik van een draaiende module inclusief BoP."""
    return stack_mw * (1 + a.bop_variabel) + a.bop_vast * size_mw


def equal_share(power: float, k: int, size: float, a: Aannames) -> float:
    """Stackvermogen per module als k modules het aanbod gelijk delen."""
    return min(size, (power / k - a.bop_vast * size) / (1 + a.bop_variabel))


def desired_count(power: float, n_avail: int, size: float, a: Aannames, strategy: str, memo: dict) -> int:
    minimum = draw_mw(a.minimumlast * size, size, a)
    fits = min(n_avail, floor(power / minimum)) if minimum > 0 else n_avail
    if strategy == "samen":
        return n_avail if fits >= n_avail and n_avail else 0
    if strategy == "bijschakelen":
        # Zoveel modules als nodig om het aanbod op te nemen; een kleine rest wordt herverdeeld (sequential_loads).
        return min(fits, ceil(power / draw_mw(size, size, a))) if power >= minimum else 0
    key = (round(power, 2), n_avail)
    if key not in memo:
        best, best_k = 0.0, 0
        for k in range(1, fits + 1):
            kg = k * stack_kg_h(equal_share(key[0], k, size, a), size, a)
            if kg > best + 1e-9:
                best, best_k = kg, k
        memo[key] = best_k
    return memo[key]


def sequential_loads(power: float, k: int, size: float, a: Aannames) -> list[float]:
    """Stackvermogen per module bij bijschakelen: vol op één na, de laatste krijgt de rest.

    Valt de rest onder de minimumlast, dan levert de voorlaatste module in tot de laatste precies op
    minimumlast draait. Zo gaat geen aanbod verloren dat de modules samen kunnen opnemen.
    """
    full, minimum = draw_mw(size, size, a), draw_mw(a.minimumlast * size, size, a)
    k = min(k, floor(power / minimum)) if minimum > 0 else k
    if k <= 0:
        return []
    total = min(power, k * full)
    draws = [full] * (k - 1) + [total - (k - 1) * full]
    if k > 1 and draws[-1] < minimum:
        draws[-2] -= minimum - draws[-1]
        draws[-1] = minimum
    return [max(0.0, min(size, (d - a.bop_vast * size) / (1 + a.bop_variabel))) for d in draws]


def storing_availability(a: Aannames) -> float:
    """Deel van de tijd dat een module niet door een storing stilligt.

    Storingen zijn geen losse gebeurtenissen in de tijd maar een vaste afslag: elke module is
    altijd (storingen per jaar × hersteltijd) / 8.760 uur minder beschikbaar. Daarmee is er geen
    toevalsruis meer, maar ook geen extra verlies als een storing in een winderige periode valt.
    """
    if a.storingen_per_jaar <= 0 or a.hersteltijd_uur <= 0:
        return 1.0
    return max(0.0, 1 - a.storingen_per_jaar * a.hersteltijd_uur / 8760)


def outages(times: list[int], n: int, year: int, a: Aannames) -> list[list[bool]]:
    """Per module per tijdstap: True als de module in gepland onderhoud is.

    Onderhoud valt na elkaar vanaf half april, als het het minst waait. Storingen zitten hier
    niet in: die werken als vaste beschikbaarheidsafslag (storing_availability).
    """
    year_start = datetime(year, 1, 1, tzinfo=LOCAL)
    blocks = []
    for i in range(n):
        spans = []
        if a.onderhoud_dagen > 0:
            begin = year_start + timedelta(days=105 + i * a.onderhoud_dagen % 150)
            spans.append((begin.timestamp(), (begin + timedelta(days=a.onderhoud_dagen)).timestamp()))
        blocks.append(spans)
    return [[any(lo <= t < hi for lo, hi in spans) for spans in blocks] for t in times]


def forecast(supply: dict, a: Aannames) -> list[float]:
    """Voorspeld aanbod per tijdstap: het gemeten uurgemiddelde × (1 + fout · z), nooit onder nul.

    z = (z_dag + z_uur) / √2, standaardnormaal: een voorspelling zit vaak een hele dag te hoog of te laag, en daarbovenop per uur.
    De trekkingen hangen alleen af van jaar, dag en uur, dus dezelfde invoer geeft altijd dezelfde voorspelling. Bij fout 0 is
    de voorspelling het werkelijke uurgemiddelde: binnen het uur ziet ze geen vlagen, net als een echte uurvoorspelling.
    """
    times, mw = supply["t"], supply["mw"]
    hours: dict[int, list[float]] = {}
    for stamp, power in zip(times, mw):
        hours.setdefault(stamp // 3600, []).append(power)
    year = supply["jaar"]
    factor = {}
    for hour, values in hours.items():
        z = 0.0
        if a.voorspelfout:
            z = (random.Random(f"{year}-dag-{hour // 24}").gauss(0, 1) + random.Random(f"{year}-uur-{hour}").gauss(0, 1)) / 2 ** 0.5
        factor[hour] = max(0.0, sum(values) / len(values) * (1 + a.voorspelfout * z))
    return [factor[stamp // 3600] for stamp in times]


def startup_min(heat: float, a: Aannames) -> float:
    """Opstarttijd bij warmtegraad `heat` (1 = op bedrijfstemperatuur, 0 = koud): geleidelijk van warm naar koud."""
    return a.opstart_warm_min + (a.opstart_koud_min - a.opstart_warm_min) * (1 - heat)


def need_tables(kf: list[int], times: list[int], n: int) -> tuple[list[list[int]], list[list[int]]]:
    """Per rang r (1..n) en tijdstap: de eerste stap vanaf hier waarop de voorspelling ≥ r modules wil (nodig), en de eerste
    stap vanaf hier waarop ze < r wil (einde). len(times) betekent: niet meer binnen de reeks."""
    size = len(kf)
    need, end = [[size] * (size + 1) for _ in range(n + 1)], [[size] * (size + 1) for _ in range(n + 1)]
    for r in range(1, n + 1):
        nr, er = need[r], end[r]
        for j in range(size - 1, -1, -1):
            hit = kf[j] >= r
            nr[j] = j if hit else nr[j + 1]
            er[j] = er[j + 1] if hit else j
    return need, end


def simulate(supply: dict, n: int, a: Aannames, strategy: str, trace: range | None = None, standby_mode: str = "vast",
             detail: int | None = None) -> dict:
    """Eén jaar (of venster) per tien minuten. `detail` is de index van één tijdstap waarvan de volledige toestand vóór en na
    de stap en alle tussenuitkomsten onafgerond worden teruggegeven (voor moment_trace); de uitkomst verandert er niet door."""
    times, mw = supply["t"], supply["mw"]
    size = a.capaciteit_mw / n
    min_on, min_off, delay = a.min_aan_min / 60, a.min_uit_min / 60, a.startvertraging_min / 60
    minimum = draw_mw(a.minimumlast * size, size, a)
    want_h = 0.0    # hoe lang er al wind is voor meer modules dan er draaien
    down = outages(times, n, supply["jaar"], a)
    avail_f = storing_availability(a)   # vaste afslag voor storingen op alle jaartotalen
    on = [False] * n
    on_h = [0.0] * n
    off_h = [a.koud_na_uur + min_off] * n   # het jaar begint koud
    startup = [0.0] * n
    stack = [0.0] * n
    eq = [0.0] * n
    hours = [0.0] * n
    warm = [0] * n
    cold = [0] * n
    kg = used = standby = producing = 0.0
    daily: dict[str, list[float]] = {}
    steps = []
    memo = {}
    # Stand-by met voorspelling. De velden worden altijd gelezen, zodat de simulatiecache ze in elke stand meeneemt.
    error, horizon_s = a.voorspelfout, a.vooruitkijk_uur * 3600
    predict = standby_mode == "voorspelling"
    heat = [0.0] * n        # warmtegraad per module; het jaar begint koud
    hot_h = [0.0] * n       # uren in warme stand-by
    avoided = 0             # starts die de voorspelling tegenhield
    blocked_before = 0
    if predict:
        tau = a.koud_na_uur / 3   # na ‘koud na’ uur is nog 5 % van de warmte over
        cool_step = exp(-STEP_H / tau) if tau > 0 else 0.0
        fc = forecast(supply, a)
        kf = [desired_count(p, sum(not d for d in down[j]), size, a, strategy, memo) for j, p in enumerate(fc)]
        need_at, end_at = need_tables(kf, times, n)
        count = len(times)

        def seconds_until(j: int, stamp: int) -> float:
            return (times[j] - stamp) if j < count else float("inf")
    detail_out = None
    for step, (stamp, power) in enumerate(zip(times, mw)):
        if step == detail:
            before = {"aan": on[:], "aan_uur": on_h[:], "uit_uur": off_h[:], "opstart_rest_min": startup[:], "warmte": heat[:],
                      "eq_uur": eq[:], "zoeken_uur": want_h, "kg": kg, "used": used, "standby": standby}
        avail = [i for i in range(n) if not down[step][i]]
        running = [i for i in avail if on[i]]
        must = [i for i in running if on_h[i] < min_on]
        starters = [i for i in avail if not on[i] and off_h[i] >= min_off]
        fits = min(len(avail), floor(power / minimum)) if minimum > 0 else len(avail)
        k = desired_count(power, len(avail), size, a, strategy, memo)
        wanted = k
        if step == detail:
            decision = {"beschikbaar": avail[:], "draaiend": running[:], "verplicht": must[:], "startklaar": starters[:], "passen": fits,
                        "gewenst": k}
        resting = [i for i in avail if not on[i] and off_h[i] < min_off]
        want_h = want_h + STEP_H if k > len(running) else 0.0
        blocked = []
        if predict:
            # Geen startvertraging: een extra module (rang r) start als er vanaf nu (na deze stap volgens de voorspelling) minstens de
            # minimale aan-tijd plus de opstarttijd genoeg wind voor r modules is. Warme modules gaan voor.
            waiting = False
            starters.sort(key=lambda i: (-heat[i], eq[i]))
            allowed = len(running)
            for r, i in zip(range(len(running) + 1, min(k, len(running) + len(starters)) + 1), starters):
                needed = (min_on + startup_min(heat[i], a) / 60) * 3600
                ahead = seconds_until(end_at[r][step + 1], stamp) if step + 1 < count else 0.0
                if ahead < needed - 1e-6:
                    blocked.append((r, ahead, needed))
                    break
                allowed = r
            blocked_count = max(0, min(k, len(running) + len(starters)) - allowed)
            avoided += max(0, blocked_count - blocked_before)
            blocked_before = blocked_count
            starters = starters[:allowed - len(running)]
        else:
            waiting = bool(starters) and want_h < delay - 1e-9
        if waiting:
            starters = []
        k = max(min(k, len(running) + len(starters)), min(len(must), fits))
        k = min(k, fits, len(running) + len(starters))
        # Lopende modules eerst (verplichte vooraan), bij starten de minst versleten.
        keep = sorted(running, key=lambda i: (i not in must, eq[i]))[:k]
        chosen = keep + (starters if predict else sorted(starters, key=lambda i: eq[i]))[:k - len(keep)]
        loads = [0.0] * n
        if strategy == "bijschakelen":
            for i, x in zip(chosen, sequential_loads(power, len(chosen), size, a)):
                loads[i] = x
        elif chosen:
            share = equal_share(power, len(chosen), size, a)
            for i in chosen:
                loads[i] = share
        step_kg = 0.0
        module_kg = [0.0] * n
        starting = [0.0] * n
        state = [""] * n
        if predict:
            # Welke rang krijgt een gestopte module bij de volgende start? Na de draaiende, de warmste eerst.
            producing_now = sum(1 for x in loads if x >= a.minimumlast * size - 1e-9 and x > 0)
            idle = sorted((i for i in range(n) if not (loads[i] >= a.minimumlast * size - 1e-9 and loads[i] > 0) and not down[step][i]),
                          key=lambda i: (-heat[i], eq[i]))
            rank = {i: producing_now + 1 + p for p, i in enumerate(idle)}
        for i in range(n):
            x = loads[i]
            if x >= a.minimumlast * size - 1e-9 and x > 0:
                if not on[i]:
                    if predict:
                        startup[i] = startup_min(heat[i], a)
                        if heat[i] >= 0.5:
                            warm[i] += 1
                        else:
                            cold[i] += 1
                    elif off_h[i] >= a.koud_na_uur:
                        cold[i] += 1; startup[i] = a.opstart_koud_min
                    else:
                        warm[i] += 1; startup[i] = a.opstart_warm_min
                    on[i], on_h[i] = True, 0.0
                heat[i] = 1.0
                state[i] = "draait"
                productive = max(0.0, 10 - startup[i]) / 10
                starting[i] = min(10.0, startup[i])
                startup[i] = max(0.0, startup[i] - 10)
                module_kg[i] = stack_kg_h(x, size, a) * STEP_H * productive
                step_kg += module_kg[i]
                used += draw_mw(x, size, a) * STEP_H
                eq[i] += STEP_H
                hours[i] += STEP_H
                on_h[i] += STEP_H
                stack[i] = x
            else:
                if on[i]:
                    on[i], off_h[i] = False, 0.0
                if predict:
                    keep_warm = False
                    if not down[step][i] and heat[i] > 0.01 and step + 1 < count:
                        j = need_at[rank[i]][step + 1]
                        gap = seconds_until(j, stamp)
                        if gap <= horizon_s:
                            # Warmhouden tot de volgende start tegen het extra opstartverlies als de module tot dan afkoelt.
                            gap_h = gap / 3600
                            hold = a.standby * size * gap_h
                            cooled = heat[i] * (exp(-gap_h / tau) if tau > 0 else 0.0)
                            lost_h = (startup_min(cooled, a) - startup_min(heat[i], a)) / 60
                            draw = min(draw_mw(size, size, a), fc[j] / max(kf[j], 1))
                            keep_warm = hold < lost_h * draw
                    if keep_warm:
                        standby += a.standby * size * STEP_H
                        hot_h[i] += STEP_H
                        state[i] = "warm"
                    else:
                        heat[i] *= cool_step
                        state[i] = "onderhoud" if down[step][i] else "koelt af"
                elif not down[step][i] and off_h[i] < a.koud_na_uur:
                    standby += a.standby * size * STEP_H
                off_h[i] += STEP_H
                stack[i] = 0.0
        kg += step_kg
        # Verwachte productietijd: de stap valt pas weg als alle producerende modules tegelijk in storing zijn.
        producers = sum(1 for v in module_kg if v > 0)
        producing += STEP_H * (1 - (1 - avail_f) ** producers) if producers else 0.0
        day = datetime.fromtimestamp(stamp, LOCAL).date().isoformat()
        entry = daily.setdefault(day, [0.0, 0.0])
        entry[0] += step_kg
        entry[1] = max(entry[1], float(len(avail) < n))
        if step == detail:
            detail_out = {"index": step, "t": stamp, "aanbod": power, "voor": {key: before[key] for key in
                          ("aan", "aan_uur", "uit_uur", "opstart_rest_min", "warmte", "eq_uur", "zoeken_uur")},
                          "onderhoud": list(down[step]), **decision, "zoeken_uur_na": want_h, "wachten": waiting,
                          "starters_toegestaan": len(starters), "k": k, "gekozen": chosen[:], "stack": loads[:],
                          "opstart_min": starting[:], "kg_module": module_kg[:], "kg_stap": step_kg,
                          "verbruik_mwh": used - before["used"], "standby_mwh": standby - before["standby"],
                          "toestand": state[:] if predict else None,
                          "na": {"aan": on[:], "aan_uur": on_h[:], "uit_uur": off_h[:], "opstart_rest_min": startup[:], "warmte": heat[:],
                                 "eq_uur": eq[:]}}
        if trace is not None and step in trace:
            reasons = []
            if waiting and wanted > len(running):
                reasons.append(f"startvertraging: al {round(want_h * 60)} van {round(a.startvertraging_min)} min genoeg wind")
            if resting and wanted > len(running) + len(starters):
                reasons.append(f"{len(resting)} net gestopt, minimale uit-tijd")
            if len(must) > wanted and k > wanted:
                reasons.append(f"{len(must)} houden minimale aan-tijd vast")
            if len(avail) < n:
                reasons.append(f"{n - len(avail)} in onderhoud")
            extra = {}
            if predict:
                for r, ahead, needed in blocked:
                    reasons.append(f"module {r} niet gestart: voorspelling geeft nog {round(ahead / 60)} min wind voor "
                                   f"{r} modules, nodig {round(needed / 60)} min (minimale aan-tijd + opstarten)")
                warm_now = sum(1 for v in state if v == "warm")
                if warm_now:
                    reasons.append(f"{warm_now} warm gehouden: volgens de voorspelling binnenkort weer nodig")
                extra = {"warmte": [round(h, 2) for h in heat], "toestand": state,
                         "voorspelling": round(fc[step], 3), "voorspeld_gewenst": kf[step]}
            steps.append({**extra, "t": stamp, "aanbod": power, "stack": [round(v, 3) for v in loads],
                          "verbruik": round(sum(draw_mw(v, size, a) for v in loads if v > 0), 3),
                          "uit": [down[step][i] for i in range(n)], "kg": [round(v, 3) for v in module_kg],
                          "opstart_min": starting, "gewenst": wanted, "passen": fits, "redenen": reasons})
    scale = 8760 / (len(mw) * STEP_H) if mw else 0   # meetgaten: herschalen naar een vol jaar
    supply_mwh = sum(mw) * STEP_H
    # Storingen: elke module levert, verbruikt en slijt een vast deel minder. Tijdstappen en daggetallen
    # hierboven blijven zonder deze afslag, zodat het dagbeeld na te rekenen blijft.
    kg, used, standby = kg * avail_f, used * avail_f, standby * avail_f
    hours, eq = [h * avail_f for h in hours], [e * avail_f for e in eq]
    warm, cold = [w * avail_f for w in warm], [c * avail_f for c in cold]
    return {
        "modules": n, "module_mw": size, "strategie": strategy, "jaar": supply["jaar"],
        "waterstof_t": kg * scale / 1000, "verbruik_mwh": used * scale, "standby_mwh": standby * scale,
        "aanbod_mwh": supply_mwh * scale,
        "benutting": used / supply_mwh if supply_mwh else 0.0,
        "bedrijfsuren_gem": sum(hours) / n * scale, "productie_uur": producing * scale,
        "starts_warm_per_module": sum(warm) / n * scale, "starts_koud_per_module": sum(cold) / n * scale,
        "standbybeleid": standby_mode, "standby_uur_per_module": sum(hot_h) * avail_f / n * scale,
        "starts_vermeden_per_module": avoided * avail_f / n * scale,
        "eq_uren_per_module": [e * scale for e in eq],
        "dekking_uur": len(mw) * STEP_H, "beschikbaarheid_storing": avail_f,
        "dagen": {d: [round(v[0], 1), v[1]] for d, v in daily.items()},
        "stappen": steps,
        **({"detail": detail_out} if detail is not None else {}),
    }


# ---------------------------------------------------------------- kosten

def power_price(a: Aannames) -> float:
    levies = max(0.0, a.netkosten_eur_mwh + a.belasting_eur_mwh - a.korting_net_belasting_eur_mwh)
    return a.stroomprijs_eur_mwh + levies


def subsidy_eur(a: Aannames) -> float:
    return a.capex_subsidie_eur_kw * a.capaciteit_mw * 1000


def revenue_eur_kg(a: Aannames) -> float:
    """Opbrengsten per kilo waterstof: premie en verkochte zuurstof."""
    return a.waterstofpremie_eur_kg + a.zuurstofprijs_eur_t * OXYGEN_KG_PER_KG / 1000


def crf(a: Aannames) -> float:
    return a.rente / (1 - (1 + a.rente) ** -a.looptijd_jaar) if a.rente else 1 / a.looptijd_jaar


def stack_share(result: dict, a: Aannames) -> float:
    """Deel van de CAPEX dat per jaar opzij gaat voor nieuwe stacks: stackaandeel × gemiddelde bedrijfsuren / levensduur."""
    hours = sum(result["eq_uren_per_module"]) / result["modules"]
    return a.stack_aandeel * hours / a.stack_levensduur_uur


def yearly_share(result: dict, a: Aannames) -> float:
    """Jaarpercentage: het deel van de CAPEX dat de installatie per jaar kost (aflossing met rente + OPEX + stacks)."""
    return crf(a) + a.opex_aandeel + stack_share(result, a)


def economics(result: dict, a: Aannames) -> dict:
    """LCOH = (CAPEX × jaarpercentage + stroom × stroomprijs) / kilo's; een CAPEX-subsidie verlaagt alleen de aflossing."""
    capex = capex_eur(a, result["modules"])
    installation = capex * yearly_share(result, a) - subsidy_eur(a) * crf(a)
    power = (result["verbruik_mwh"] + result["standby_mwh"]) * power_price(a)
    annual = installation + power
    stack = capex * stack_share(result, a)
    kg = result["waterstof_t"] * 1000
    wear = [e for e in result["eq_uren_per_module"] if e]
    return {"capex_meur": capex / 1e6, "stack_meur_jaar": stack / 1e6, "kosten_meur_jaar": annual / 1e6,
            "stroom_meur_jaar": power / 1e6,
            "kapitaal_meur_jaar": (installation - stack) / 1e6,
            "lcoh_eur_kg": annual / kg if kg else None,
            "netto_eur_kg": annual / kg - revenue_eur_kg(a) if kg else None,
            "jaren_tot_stackwissel": a.stack_levensduur_uur / max(wear) if wear else None,
            "prijs_per_kw": per_kw_eur(a)}


def summarise(per_year: list[dict], a: Aannames) -> dict:
    """Gemiddelde over windjaren, plus de spreiding tussen jaren voor waterstof en LCOH."""
    out = {key: value for key, value in per_year[0].items() if key not in ("dagen", "stappen", "jaar")}
    for key, value in out.items():
        if key == "eq_uren_per_module":
            out[key] = [sum(r[key][i] for r in per_year) / len(per_year) for i in range(len(value))]
        elif isinstance(value, float):
            out[key] = sum(r[key] for r in per_year) / len(per_year)
    out.update(economics(out, a))
    costs = [economics(r, a) for r in per_year]
    out["jaren"] = {r["jaar"]: {"waterstof_t": r["waterstof_t"], "lcoh_eur_kg": c["lcoh_eur_kg"], "netto_eur_kg": c["netto_eur_kg"]}
                    for r, c in zip(per_year, costs)}
    return out


def break_even(rows: list[dict], a: Aannames) -> None:
    """Hoogste CAPEX waarbij elke configuratie dezelfde LCOH haalt als één module.

    Het getal waaraan offertes te toetsen zijn, los van de aangenomen kostenschaal.
    """
    single = rows[0]
    previous = None
    for row in rows:
        power = (row["verbruik_mwh"] + row["standby_mwh"]) * power_price(a)
        target = (single["lcoh_eur_kg"] or 0) * row["waterstof_t"] * 1000
        # Bruto CAPEX; de subsidie is per kW en dus voor elke configuratie even groot.
        row["capex_break_even_meur"] = (target - power + subsidy_eur(a) * crf(a)) / yearly_share(row, a) / 1e6
        limit = fixed_cost_break_even(single, row, a)
        row["vaste_kosten_break_even_meur"] = limit
        # Onder een halve ton is het verschil afrondingsruis: dan loont opsplitsen niet, ook niet gratis.
        row["opsplitsen"] = None if row is single else "loont" if limit is not None and limit >= 0.005 else "loont_niet"
        row["uitsplitsing"] = None if row is single else decompose(single, row)
        if previous:
            row["extra_waterstof_t"] = row["waterstof_t"] - previous["waterstof_t"]
            row["extra_kosten_meur_jaar"] = row["kosten_meur_jaar"] - previous["kosten_meur_jaar"]
            row["extra_productie_uur"] = row["productie_uur"] - previous["productie_uur"]
            # Wat de extra kilo's van deze stap kosten. Lager dan de LCOH van de vorige stap: de stap verlaagt de LCOH.
            extra_kg = row["extra_waterstof_t"] * 1000
            row["marginale_eur_kg"] = row["extra_kosten_meur_jaar"] * 1e6 / extra_kg if extra_kg > 0 else None
            row["stap_loont"] = row["lcoh_eur_kg"] < previous["lcoh_eur_kg"]
        previous = row
    best = min(rows, key=lambda r: r["lcoh_eur_kg"] if r["lcoh_eur_kg"] is not None else float("inf"))
    for row in rows:
        row["beste"] = row is best


def fixed_cost_break_even(single: dict, row: dict, a: Aannames) -> float | None:
    """Vaste kosten per module (M€) waarbij deze configuratie even duur per kilo is als de eerste.

    De kosten per kilo zijn lineair in de vaste kosten; twee punten geven het snijpunt.
    """
    if row is single:
        return None
    gap = lambda f: (economics(row, replace(a, vaste_kosten_module_meur=f))["lcoh_eur_kg"]
                     - economics(single, replace(a, vaste_kosten_module_meur=f))["lcoh_eur_kg"])
    slope = gap(1.0) - gap(0.0)
    return -gap(0.0) / slope if slope > 1e-12 else None


def decompose(single: dict, row: dict) -> dict:
    """Verschil in kosten per kilo met de eerste configuratie, exact in vier delen (€/kg).

    K = kapitaal + vaste OPEX, S = stackvervanging, E = stroom, H = kilo's per jaar.
    """
    h1, hn = single["waterstof_t"] * 1000, row["waterstof_t"] * 1000
    k1, kn = single["kapitaal_meur_jaar"] * 1e6, row["kapitaal_meur_jaar"] * 1e6
    s1, sn = single["stack_meur_jaar"] * 1e6, row["stack_meur_jaar"] * 1e6
    e1, en = single["stroom_meur_jaar"] * 1e6, row["stroom_meur_jaar"] * 1e6
    kwh = lambda r: (r["verbruik_mwh"] + r["standby_mwh"]) * 1000 / (r["waterstof_t"] * 1000)
    return {"meer_waterstof": (k1 + s1) * (1 / hn - 1 / h1), "duurdere_installatie": (kn - k1) / hn,
            "stroom_per_kilo": en / hn - e1 / h1, "stackvervanging": (sn - s1) / hn,
            "kwh_per_kg": [kwh(single), kwh(row)]}


def replacement_days(result: dict, a: Aannames) -> float:
    """Gemiddelde stilstand per module per jaar door stackwissels, uit de gemeten slijtage."""
    wear = sum(result["eq_uren_per_module"]) / result["modules"]
    return a.stackwissel_weken * 7 * wear / a.stack_levensduur_uur


def simulate_with_replacements(supply: dict, n: int, a: Aannames, strategy: str, trace: range | None = None,
                               standby_mode: str = "vast") -> dict:
    """Eerst de slijtage meten, dan opnieuw rekenen met de bijbehorende stilstand voor stackwissels."""
    first = simulate(supply, n, a, strategy, standby_mode=standby_mode)
    days = replacement_days(first, a) if a.stackwissel_weken else 0.0
    if not days and trace is None:
        return {**first, "stackwissel_dagen": 0.0}
    result = simulate(supply, n, replace(a, onderhoud_dagen=a.onderhoud_dagen + days), strategy, trace, standby_mode)
    return {**result, "stackwissel_dagen": days}


def _job(args):
    """Eén simulatie: (aanbod, n, aannames, besturing[, stand-by-beleid]); zonder beleid is het ‘vast’."""
    supply, n, a, strategy, *rest = args
    return simulate_with_replacements(supply, n, a, strategy, standby_mode=rest[0] if rest else "vast")


def check_standby(standby_mode: str) -> None:
    if standby_mode not in STANDBY:
        raise ValueError("Kies een stand-by-beleid uit de lijst.")


def supply_key(supplies: dict) -> list:
    """Wat van het aanbod in een cachesleutel hoort: methode, lengte en een controlesom van de reeks."""
    return [[s.get("methode"), len(s["t"]), hashlib.sha256(json.dumps(s["mw"]).encode()).hexdigest()[:16]]
            for s in supplies.values()]


def supply_summary(supplies: dict) -> dict:
    """Aanbod per jaar, herschaald naar 8.760 uur, met het deel dat elk park levert."""
    out = {}
    for year, s in supplies.items():
        hours = len(s["mw"]) * STEP_H
        scale = 8760 / hours if hours else 0.0
        parks = s.get("park_mwh", {})
        out[year] = {"mwh": sum(s["mw"]) * STEP_H * scale, "dekking_uur": hours, "methode": s.get("methode"),
                     "parken": {park_id: {"park_mwh": value * scale, "aandeel": HYDROGEN_SHARE[park_id],
                                          "naar_waterstof_mwh": value * scale * HYDROGEN_SHARE[park_id]}
                                for park_id, value in parks.items()}}
    return out


def run(a: Aannames, years: list[int], counts: list[int], strategy: str, workers: int | None = None,
        method: str = windbron.DEFAULT, standby_mode: str = "vast") -> dict:
    """Alle configuraties over alle windjaren; uitkomst bewaard per set invoer."""
    if strategy not in STRATEGIES or not years or not counts:
        raise ValueError("Kies een besturing, minstens één windjaar en minstens één moduleaantal.")
    check_standby(standby_mode)
    counts = sorted(set(counts))
    supplies = {year: supply_year(year, method=method) for year in years}
    key = hashlib.sha256(json.dumps([MODEL_VERSION, asdict(a), years, counts, strategy, standby_mode,
                                     supply_key(supplies)]).encode()).hexdigest()[:20]
    path = CACHE / f"uitkomst-{key}.json"
    began = time.perf_counter()
    steps = sum(len(s["t"]) for s in supplies.values())
    if path.exists():
        data = json.loads(path.read_text())
        return {**data, "uit_cache": True, "rekentijd_s": time.perf_counter() - began}
    jobs = [(supplies[y], n, a, strategy, standby_mode) for n in counts for y in years]
    with ProcessPoolExecutor(workers) as pool:
        results = list(pool.map(_job, jobs))
    rows = []
    for index, n in enumerate(counts):
        rows.append(summarise(results[index * len(years):(index + 1) * len(years)], a))
    break_even(rows, a)
    example = example_day(results, counts, years)
    data = {"sleutel": key, "aannames": asdict(a), "strategie": strategy, "standbybeleid": standby_mode, "jaren": years, "rijen": rows,
            "voorbeelddag": example, "windmethode": method, "windmethode_uitleg": windbron.LABELS[method],
            "model_versie": MODEL_VERSION, "aanbod": supply_summary(supplies),
            "omvang": {"tijdstappen": steps, "configuraties": len(counts), "modules": sum(counts),
                       "modulestappen": steps * sum(counts), "processen": workers or os.cpu_count()}}
    data["eerste_rekentijd_s"] = time.perf_counter() - began
    CACHE.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))
    return {**data, "uit_cache": False, "rekentijd_s": data["eerste_rekentijd_s"]}


# Aannames voor de gevoeligheid. Kosten rekenen opnieuw zonder simulatie; bedrijfsvoering vraagt een nieuwe simulatie.
SENSITIVE_COSTS = ["offerte_meur", "vaste_kosten_module_meur", "stroomprijs_eur_mwh", "netkosten_eur_mwh", "rente",
                   "looptijd_jaar", "stack_aandeel", "opex_aandeel"]
SENSITIVE_OPERATION = ["minimumlast", "bop_vast", "deellastvoordeel", "standby", "opstart_koud_min", "startvertraging_min",
                       "onderhoud_dagen", "stackwissel_weken"]
# Alleen bij stand-by ‘met voorspelling’ van invloed; daar komt de voorspelfout erbij en valt de startvertraging weg.
SENSITIVE_PREDICTION = ["voorspelfout"]


def sensitive_operation(standby_mode: str) -> list[str]:
    if standby_mode == "voorspelling":
        return [k for k in SENSITIVE_OPERATION if k != "startvertraging_min"] + SENSITIVE_PREDICTION
    return SENSITIVE_OPERATION
SENSITIVITY_STEP = 0.25


def variants(a: Aannames, key: str) -> list[tuple[float, Aannames]]:
    """De aanname 25 % omlaag en omhoog, binnen de grenzen van het veld; ongeldige combinaties vallen weg."""
    meta = {k: (low, high, scale) for _, items in AANNAMES_META for k, _, _, low, high, scale, _ in items}
    low, high, scale = meta[key]
    value = getattr(a, key)
    out = []
    for factor in (1 - SENSITIVITY_STEP, 1 + SENSITIVITY_STEP):
        shown_value = min(max(value * scale * factor, low), high)
        changed = replace(a, **{key: shown_value / scale})
        if value and per_kw_eur(changed) > 0:
            out.append((shown_value, changed))
    return out


def sensitivity(a: Aannames, years: list[int], n: int, strategy: str, workers: int | None = None,
                method: str = windbron.DEFAULT, standby_mode: str = "vast") -> dict:
    """Hoe het voordeel van n modules boven één module (€/kg) verschuift als elke aanname 25 % verandert."""
    if not 1 < n <= MAX_MODULES or strategy not in STRATEGIES or not years:
        raise ValueError("Kies een aantal modules groter dan 1, een besturing en minstens één windjaar.")
    check_standby(standby_mode)
    operation = sensitive_operation(standby_mode)
    supplies = {year: supply_year(year, method=method) for year in years}
    key = hashlib.sha256(json.dumps([MODEL_VERSION, "gevoeligheid", asdict(a), years, n, strategy, SENSITIVITY_STEP,
                                     supply_key(supplies)] + ([standby_mode] if standby_mode != "vast" else [])).encode()).hexdigest()[:20]
    path = CACHE / f"gevoeligheid-{key}.json"
    if path.exists():
        return json.loads(path.read_text())
    cases = [("basis", a)] + [(f"{k}:{i}", v) for k in operation for i, (_, v) in enumerate(variants(a, k))]
    jobs = [(supplies[y], count, case, strategy, standby_mode) for _, case in cases for count in (1, n) for y in years]
    with ProcessPoolExecutor(workers) as pool:
        results = list(pool.map(_job, jobs))
    size = len(years)
    runs = {name: (results[2 * i * size:(2 * i + 1) * size], results[(2 * i + 1) * size:(2 * i + 2) * size])
            for i, (name, _) in enumerate(cases)}

    def advantage(name: str, variant: Aannames) -> float:
        one, many = runs[name]
        return summarise(one, variant)["lcoh_eur_kg"] - summarise(many, variant)["lcoh_eur_kg"]

    base = advantage("basis", a)
    labels = {k: (label, unit, scale) for _, items in AANNAMES_META for k, label, unit, _, _, scale, _ in items}
    items = []
    for k in SENSITIVE_COSTS + operation:
        label, unit, scale = labels[k]
        ends = [{"waarde": shown_value, "voordeel": advantage("basis" if k in SENSITIVE_COSTS else f"{k}:{i}", variant)}
                for i, (shown_value, variant) in enumerate(variants(a, k))]
        if len(ends) == 2:
            items.append({"key": k, "label": label, "eenheid": unit, "nu": getattr(a, k) * scale,
                          "soort": "kosten" if k in SENSITIVE_COSTS else "bedrijfsvoering", "laag": ends[0], "hoog": ends[1],
                          "bereik": abs(ends[1]["voordeel"] - ends[0]["voordeel"])})
    items.sort(key=lambda item: item["bereik"], reverse=True)
    data = {"modules": n, "voordeel": base, "stap": SENSITIVITY_STEP, "aannames": items}
    CACHE.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))
    return data


OMSLAG_MINIMUMLAST = [0.20, 0.25, 0.30, 0.40, 0.50]
OMSLAG_VASTE_KOSTEN = [0.0, 0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0]


def omslagkaart(a: Aannames, years: list[int], counts: list[int], strategy: str, workers: int | None = None,
                method: str = windbron.DEFAULT, standby_mode: str = "vast") -> dict:
    """Het goedkoopste aantal modules per combinatie van minimumlast en vaste kosten per module.

    De minimumlast vraagt een nieuwe simulatie; de vaste kosten alleen een nieuwe kostenberekening.
    """
    counts = sorted(set(counts))
    if len(counts) < 2 or strategy not in STRATEGIES or not years:
        raise ValueError("Kies minstens twee moduleaantallen, een besturing en minstens één windjaar.")
    check_standby(standby_mode)
    supplies = {year: supply_year(year, method=method) for year in years}
    key = hashlib.sha256(json.dumps([MODEL_VERSION, "omslag", asdict(a), years, counts, strategy, OMSLAG_MINIMUMLAST,
                                     OMSLAG_VASTE_KOSTEN, supply_key(supplies)]
                                    + ([standby_mode] if standby_mode != "vast" else [])).encode()).hexdigest()[:20]
    path = CACHE / f"omslag-{key}.json"
    if path.exists():
        return json.loads(path.read_text())
    cases = [replace(a, minimumlast=m) for m in OMSLAG_MINIMUMLAST]
    jobs = [(supplies[y], n, case, strategy, standby_mode) for case in cases for n in counts for y in years]
    with ProcessPoolExecutor(workers) as pool:
        results = list(pool.map(_job, jobs))
    size = len(years)
    grid = []
    for i, case in enumerate(cases):
        line = []
        for f in OMSLAG_VASTE_KOSTEN:
            variant = replace(case, vaste_kosten_module_meur=f)
            if per_kw_eur(variant) <= 0:
                line.append(None)
                continue
            lcoh = []
            for j, n in enumerate(counts):
                start = (i * len(counts) + j) * size
                lcoh.append(summarise(results[start:start + size], variant)["lcoh_eur_kg"])
            best = min(range(len(counts)), key=lambda j: lcoh[j] if lcoh[j] is not None else float("inf"))
            line.append({"beste": counts[best], "lcoh_eur_kg": lcoh[best], "lcoh_een_eur_kg": lcoh[0]})
        grid.append(line)
    data = {"minimumlast": [m * 100 for m in OMSLAG_MINIMUMLAST], "vaste_kosten_meur": OMSLAG_VASTE_KOSTEN,
            "modules": counts, "cellen": grid, "nu": {"minimumlast": a.minimumlast * 100,
                                                     "vaste_kosten_meur": a.vaste_kosten_module_meur}}
    CACHE.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))
    return data


def example_day(results: list[dict], counts: list[int], years: list[int]) -> str | None:
    """Een representatieve dag waarop opsplitsen (4 modules, of het dichtstbijzijnde aantal) helpt.

    Niet de uitschieter: die valt vaak op een stormdag waarop Fryslân rond cut-out aan en uit gaat.
    Wel het 75e percentiel van de dagwinst, op dagen zonder onderhoud.
    """
    if len(counts) < 2:
        return None
    other = min(counts[1:], key=lambda n: abs(n - 4))
    by = {(r["modules"], r["jaar"]): r["dagen"] for r in results}
    gains = []
    for year in years:
        one, many = by[(counts[0], year)], by[(other, year)]
        for day, (kg, outage) in many.items():
            if day in one and not outage and not one[day][1] and kg > one[day][0]:
                gains.append((kg - one[day][0], day))
    return sorted(gains)[int(len(gains) * .75)][1] if gains else None


def day_trace(a: Aannames, day: date, counts: list[int], strategy: str, method: str = windbron.DEFAULT,
              standby_mode: str = "vast") -> dict:
    """Tijdstappen van één dag per configuratie; de simulatie start twee dagen eerder om warm te lopen.

    Bij ‘voorspelling’ kijkt de voorspelling over het eind van het venster heen: het venster loopt daarom door tot
    `vooruitkijk_uur` na de dag, al toont de trace alleen de dag zelf."""
    check_standby(standby_mode)
    supply = supply_year(day.year, method=method)
    methods = windbron.method(method)
    start = datetime.combine(day, datetime.min.time(), LOCAL)
    lo = (start - timedelta(days=2)).timestamp()
    first, end = start.timestamp(), (start + timedelta(days=1)).timestamp()
    reach = end + (a.vooruitkijk_uur * 3600 if standby_mode == "voorspelling" else 0)
    picked = [i for i, t in enumerate(supply["t"]) if lo <= t < reach]
    if not picked:
        raise ValueError("Geen windgegevens voor deze dag.")
    window = {"jaar": supply["jaar"], "t": [supply["t"][i] for i in picked], "mw": [supply["mw"][i] for i in picked]}
    visible = range(next(i for i, t in enumerate(window["t"]) if t >= first),
                    next((i for i, t in enumerate(window["t"]) if t >= end), len(picked)))
    out = {}
    for n in sorted(set(counts)):
        # Stilstand voor stackwissels volgt uit de slijtage over het hele jaar, niet uit dit venster.
        extra = replacement_days(simulate(supply, n, a, strategy, standby_mode=standby_mode), a) if a.stackwissel_weken else 0.0
        result = simulate(window, n, replace(a, onderhoud_dagen=a.onderhoud_dagen + extra), strategy, trace=visible,
                          standby_mode=standby_mode)
        out[n] = {"module_mw": result["module_mw"], "stappen": result["stappen"],
                  "waterstof_kg": result["dagen"].get(day.isoformat(), [0])[0],
                  "drempel_mw": draw_mw(a.minimumlast * result["module_mw"], result["module_mw"], a)}
    curves = {park_id: load_curve(park_id) for park_id in PARKS}
    wind = [{**{park_id: wind_steps(park_id, supply["v10"][park_id][picked[i]], window["t"][i], curves[park_id], methods[park_id])
                for park_id in PARKS},
             "knmi": {key: supply["stations"][key][picked[i]] for key in supply["stations"]}, "gekozen": supply["bron"][picked[i]]}
            for i in visible]
    return {"datum": day.isoformat(), "standbybeleid": standby_mode, "configuraties": out, "wind": wind, "aandeel_fryslan": FRYSLAN_SHARE,
            "aandeel": HYDROGEN_SHARE, "windmethode": method, "windmethode_uitleg": windbron.LABELS[method],
            "stations": {key: STATIONS[key][0] for key in supply["stations"]},
            "station_per_park": {park_id: [STATIONS[k][0] for k in pm.stations] for park_id, pm in methods.items()},
            "regel_fryslan": methods["fryslan"].rule, "regel_per_park": {park_id: pm.rule for park_id, pm in methods.items()},
            "hoogtevertaling": {park_id: windbron.describe(park_id, pm, datetime.combine(day, datetime.min.time(), LOCAL))
                                for park_id, pm in methods.items()},
            "parken": {park_id: park["name"] for park_id, park in PARKS.items()}}


HALF_STEP_S = 300   # een tijdstempel in het aanbod is het midden van het KNMI-tienminuteninterval


def moment_index(supply: dict, day: date, clock: str) -> int:
    """Index van het interval dat op `day` om `clock` (UU:MM, Nederlandse tijd) begint. Bij de wintertijdwissel komt 02:00–02:50
    twee keer voor; dan het eerste. Zonder windgegevens een foutmelding met het dichtstbijzijnde moment dat wel gegevens heeft."""
    starts = [datetime.fromtimestamp(t - HALF_STEP_S, LOCAL) for t in supply["t"]]
    for i, start in enumerate(starts):
        if start.date() == day and start.strftime("%H:%M") == clock:
            return i
    try:
        hour, minute = (int(part) for part in clock.split(":"))
        target = datetime.combine(day, datetime.min.time(), LOCAL).replace(hour=hour, minute=minute).timestamp()
    except ValueError:
        raise ValueError("Kies een tijd als UU:MM, in stappen van tien minuten.") from None
    if not starts:
        raise ValueError("Geen windgegevens in dit jaar.")
    near = min(range(len(starts)), key=lambda i: abs(starts[i].timestamp() - target))
    raise ValueError(f"Geen windgegevens voor {day.isoformat()} {clock} (meetgat of buiten de windjaren). Dichtstbijzijnde moment met "
                     f"gegevens: {starts[near].date().isoformat()} {starts[near].strftime('%H:%M')}.")


def moment_trace(a: Aannames, day: date, clock: str, counts: list[int], strategy: str, method: str = windbron.DEFAULT,
                 standby_mode: str = "vast") -> dict:
    """Eén tijdstap van tien minuten uit de doorlopende jaarsimulatie, precies zoals Bereken hem rekent.

    Anders dan day_trace (een apart dagvenster dat twee dagen eerder begint) is dit dezelfde simulatie als de jaaruitkomst,
    met dezelfde stilstand voor stackwissels. De toestand vóór de stap (aan of uit, aan- en uit-tijd, resterende opstartminuten,
    warmte, slijtage-uren, startvertraging) en elke tussenuitkomst komen onafgerond terug, zodat de stap volledig na te rekenen is.
    Bij stand-by ‘vast’ hangt de toestand alleen van eerdere stappen af; de simulatie stopt daarom na deze stap. Met voorspelling
    kijkt de besturing vooruit en loopt het hele jaar mee."""
    check_standby(standby_mode)
    supply = supply_year(day.year, method=method)
    index = moment_index(supply, day, clock)
    upto = supply if standby_mode == "voorspelling" else {**supply, "t": supply["t"][:index + 1], "mw": supply["mw"][:index + 1]}
    out = {}
    for n in sorted(set(counts)):
        year = _job((supply, n, a, strategy, standby_mode))   # de jaarsimulatie van Bereken (in de browser uit het geheugen)
        days = year.get("stackwissel_dagen", 0.0)
        used = replace(a, onderhoud_dagen=a.onderhoud_dagen + days)
        result = simulate(upto, n, used, strategy, trace=range(index, index + 1), standby_mode=standby_mode, detail=index)
        size = result["module_mw"]
        out[n] = {"module_mw": size, "drempel_mw": draw_mw(a.minimumlast * size, size, a), "vollast_mw": draw_mw(size, size, a),
                  "stackwissel_dagen": days, "onderhoud_dagen": used.onderhoud_dagen, "stap": result["detail"],
                  "redenen": result["stappen"][0]["redenen"] if result["stappen"] else [],
                  "jaar_waterstof_t": year["waterstof_t"]}
    start = datetime.fromtimestamp(supply["t"][index] - HALF_STEP_S, LOCAL)
    previous = supply["t"][index - 1] if index else None
    return {"datum": day.isoformat(), "tijd": clock, "begin": start.isoformat(), "eind": (start + timedelta(minutes=10)).isoformat(),
            "t": supply["t"][index], "index": index, "jaar": supply["jaar"], "stappen_in_jaar": len(supply["t"]),
            "vorige_t": previous, "aansluitend": previous is None or supply["t"][index] - previous == 600,
            "aanbod_mw": supply["mw"][index], "strategie": strategy, "standbybeleid": standby_mode, "windmethode": method,
            "aannames": asdict(a), "model_versie": MODEL_VERSION, "configuraties": out}


# ---------------------------------------------------------------- opdrachtregel

CSV_FIELDS = ["scenario", "windmethode", "strategie", "modules", "module_mw", "waterstof_t", "benutting", "bedrijfsuren_gem", "productie_uur",
              "starts_warm_per_module", "starts_koud_per_module", "jaren_tot_stackwissel", "capex_meur",
              "stack_meur_jaar", "kosten_meur_jaar", "lcoh_eur_kg", "netto_eur_kg", "capex_break_even_meur", "vaste_kosten_break_even_meur", "extra_waterstof_t",
              "extra_kosten_meur_jaar", "marginale_eur_kg", "beste"]


def main() -> int:
    parser = argparse.ArgumentParser(description="Simuleer een elektrolyser in N modules op het windprofiel.")
    parser.add_argument("--jaren", type=int, nargs="+", default=available_years())
    parser.add_argument("--modules", type=int, nargs="+", default=MODULE_COUNTS)
    parser.add_argument("--technologie", choices=TECHNOLOGIES, default="pem")
    parser.add_argument("--aannames", type=Path, help="JSON-bestand met afwijkende aannames, in getoonde eenheden (minimumlast 25 = 25 %).")
    parser.add_argument("--uit", type=Path, default=ROOT / "uitvoer" / "opsplitsing")
    parser.add_argument("--windmethode", choices=windbron.METHODS, default=windbron.DEFAULT,
                        help="Standaard productie-onafhankelijk; de oude methoden zijn er om te vergelijken.")
    args = parser.parse_args()
    load_env_file(ROOT / ".env")
    try:
        preset = shown(TECHNOLOGIES[args.technologie][1])
        base = parse_aannames({**preset, **(json.loads(args.aannames.read_text()) if args.aannames else {})})
        for year in args.jaren:
            supply_year(year, method=args.windmethode)
    except (KNMIError, ValueError) as exc:
        print(str(exc))
        return 1
    scenarios = {"basis": ({}, list(STRATEGIES)),
                 "minimumlast 30 %": ({"minimumlast": 0.30}, ["verdelen"]),
                 "minimumlast 40 %": ({"minimumlast": 0.40}, ["verdelen"]),
                 "offerte -25 %": ({"offerte_meur": base.offerte_meur * 0.75}, ["verdelen"]),
                 "offerte +25 %": ({"offerte_meur": base.offerte_meur * 1.25}, ["verdelen"]),
                 "vaste kosten 0,5 M€": ({"vaste_kosten_module_meur": 0.5}, ["verdelen"]),
                 "vaste kosten 2 M€": ({"vaste_kosten_module_meur": 2.0}, ["verdelen"])}
    scenarios.update({f"windjaar {y}": ({}, ["verdelen"]) for y in args.jaren})
    rows = []
    for name, (changes, strategies) in scenarios.items():
        years = [int(name[-4:])] if name.startswith("windjaar") else args.jaren
        for strategy in strategies:
            for row in run(replace(base, **changes), years, args.modules, strategy, method=args.windmethode)["rijen"]:
                rows.append({"scenario": name, "windmethode": args.windmethode, **row})
    args.uit.mkdir(parents=True, exist_ok=True)
    with (args.uit / "resultaten.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    for row in rows:
        if row["scenario"] == "basis" or row["modules"] in (1, 4, 11):
            print(f'{row["scenario"]:18} {row["strategie"]:12} N={row["modules"]:2} '
                  f'H2 {row["waterstof_t"]:7.1f} t  LCOH {row["lcoh_eur_kg"]:5.2f} €/kg  '
                  f'starts/mod {row["starts_warm_per_module"] + row["starts_koud_per_module"]:5.0f}  '
                  f'CAPEX {row["capex_meur"]:5.1f} (max {row["capex_break_even_meur"]:5.1f}) M€  '
                  f'stackwissel {row["jaren_tot_stackwissel"]:4.1f} j')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
