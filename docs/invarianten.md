# Invarianten: bewezen of weerlegd

Regels waar de code stilzwijgend op rekent. Opgesteld op 26 december 2026 bij commit `11e77d0`. Er is niets aan het rekenmodel veranderd: de tegenvoorbeelden hieronder zitten nog in de code.

Naspelen:

```sh
pip install z3-solver && python scripts/invarianten-bewijs.py   # bewijzen
npm run compose && node scripts/invarianten.mjs                 # controles tegen de echte code
```

**Wat “bewezen” betekent.** *Z3*: bewezen voor alle reële getallen, voor een model van de formule dat met de hand uit de code is overgenomen; afrondingsruis (rond 1e-8 MWh per jaar) valt erbuiten. *Uitputtend*: elke waarde van het genoemde eindige domein is met de echte code nagerekend. *Getoetst*: steekproef, dus geen bewijs.

## Tegenvoorbeelden

| | Regel | Tegenvoorbeeld | Gevolg |
|---|---|---|---|
| K3 | De elektrolyser neemt nooit meer op dan het windaanbod | *Bijschakelen*, PEM 4 × 11 MW: drie stappen 48,4 MW, dan 13,1 MW. De minimale aan-tijd houdt 4 modules vast en `sequential_loads` zet de eerste twee op vollast: 2,4 MWh te veel | Echte windjaren: tot 17,9 MWh per jaar, 0,010 % (12 × alkaline, 2022). `verdelen` (de standaard) en `samen` hebben dit niet |
| K5 | Opgenomen + restposten = aanbod | Volgt uit K3: `max(0, …)` verbergt het tekort | Alleen bij *bijschakelen* |
| K4 | Bij *bijschakelen* draait elke gekozen module op of boven de minimumlast | Minimumlast (als opname) 75 % van vollast, 3 modules, aanbod 2,25 × vollast: de voorlaatste krijgt 50 % en gaat uit | Alleen bij een minimum boven de helft van vollast; de invoer staat tot 80 % toe |
| K6 | De keuze van het aantal modules hangt alleen af van deze tijdstap | `alkaline_hoog`, 4 modules: bij 10,077 MW 2 modules, maar 1 als eerder 10,075 MW voorkwam. De memo-sleutel mist `fits` | Hoogstens 0,005 % waterstof (PEM, 8 modules) |
| K7 | Onderhoud valt na elkaar | Vanaf 23 modules bij 7 dagen: de start springt na 150 dagen terug. Stilstand voor stackwissels verlaagt die grens | Bij 120 modules 6 tegelijk uit |
| W3 | Zogverlies verlaagt de opbrengst | Fryslân boven 23 m/s op ashoogte: de curve daalt daar en het zog verlaagt de wind. Bij 28 m/s 162 MW met zog, 77 MW zonder | 163 – 566 tienminutenstappen per jaar (0,3 – 1,1 %) liggen ongeveer in dat gebied |
| N1 | Getoond verschil = verschil van de getoonde waarden | 1,005 en 1 staan er als 1,01 en 1, met verschil 0. `toFixed` rondt de binaire waarde af, `Intl` de decimale | Alleen bij waarden die precies op 5 eindigen, zoals een ingevoerd vermogen |
| S1 | “Vul aan tot doelvermogen” geeft 1 – 200 modules en haalt het doel | 0,2 MW bij 44 MW: 220 modules, daarna afgekeurd. 0,21 MW: 200 modules, 42 MW | Alleen bij modules kleiner dan 0,22 MW; `fillToTarget` begrenst alleen de niet-exacte tak |
| B1 | Na inloggen blijf je op de eigen site | `next=/.//evil.example` geeft `Location: //evil.example` | Geen aanvalsroute gevonden: het veld komt van de loginpagina zelf, een browser vereenvoudigt zo'n adres vooraf en een POST van elders wordt geweigerd |
| N2 | Een meting zonder geldig tijdstip geldt als verouderd | `isStale('onbekend')` is `false` | Zo'n meting heet dan “op dit moment” |
| S2 | Uitpakken van het compacte windresultaat houdt de volgorde | Gedeelde aannamevelden komen vooraan | Geen: de inhoud is gelijk |

## Bewezen

| | Regel | Hoe |
|---|---|---|
| K1 | Bij gelijke verdeling (`verdelen`, `samen`) is de opname ≤ het aanbod | Z3 |
| K2 | Gelijke verdeling over k ≤ aanbod/minimum houdt elke module op of boven de minimumlast | Z3 |
| K3a | *Bijschakelen* neemt niet te veel op als k alleen telt wat nodig is | Z3 |
| K4a | *Bijschakelen* houdt dan ook de minimumlast aan, bij een minimum ≤ de helft van vollast | Z3 |
| K5a | Opname + onder minimum + boven maximum + overig = aanbod, zolang opname ≤ aanbod | Z3 |
| E1 | `researchResults`: opgenomen + onder minimum + boven maximum = aanbod | Z3 |
| L1 | Bij de maximale meerprijs is de LCOH precies die van de referentie | Z3 |
| O1 | Een meegetelde onbalansband levert na heffingen nooit verlies op | Z3 |
| W1 | Tussen twee curvepunten ligt het vermogen ertussen en stijgt het mee | Z3; hele curve per 0,01 m/s nagerekend: 0 – parkvermogen, stijgend tot 23 m/s |
| T1 | Kloktijd → UTC is gelijk aan `zoneinfo` | Uitputtend: elk half uur 1997 – 2037 |
| T2 | `pyRound2` is gelijk aan `round(x, 2)` in Python | Bewijs hieronder, plus 400.001 waarden |
| W2 | Een dag telt 23, 24 of 25 uur | Uitputtend: 2020 – 2040 |
| D1, D2 | Windjaren en onbalansbestanden hebben een kloppende tijdas en geldige waarden | Uitputtend: 4 en 12 bestanden |

**T2.** Een binair getal x heeft als noemer een macht van 2. Een exacte helft betekent dat 200x oneven en geheel is. Omdat 200x = 25 · 8x en 25 oneven is, geldt dat precies als 8x oneven en geheel is. Dat geval rondt de code naar even af; in elk ander geval is de dichtstbijzijnde waarde uniek en geeft `toFixed` die ook. Dezelfde redenering met 20.000x = 625 · 32x dekt `round4`.

## Alleen getoetst

- B2: zonder login geeft geen van de 39 paden uit de worker een 200, behalve de openbare.
- S1: het doel wordt gehaald zolang er minder dan 200 modules nodig zijn (0,01 – 40 MW, stap 0,01).
- S2: inhoud van het compacte windresultaat (2.000 willekeurige gevallen).
- A1: aanvragen sorteren nieuwste eerst.

Niet onderzocht: de Python-kern en de VBA-versie apart, het lezen van HARMONIE-bestanden, de Excel-rapporten en de interface.
