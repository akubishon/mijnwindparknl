# Fryslân production explorer

Browse recorded days at Windpark Fryslân, view hourly energy in MWh, inspect exact kWh readings, and download CSV files. The live view checks the latest power reading every second and plots distinct source timestamps, with observed cadence and reading age.

## Run locally

Requires Node.js 22+ and `unzip`. Keep `WP Fryslân.apk` in the parent directory, then run:

```sh
npm install
npm run dev
```

Open `http://localhost:8787` (the main site) or `http://atlas.localhost:8787` (the Atlas; browsers resolve `*.localhost` to this machine). `worker/index.js` is generated and not in git: `npm run dev` and `npm test` compose it from `src/` first. Local development reads the public client's configuration from the APK into memory. Alternatively supply `WPF_PUBLIC_CLIENT_KEY` and `WPF_FIREBASE_API_KEY` as environment variables. The server binds to loopback.

The whole site is behind the site password, so set `SITE_PASSWORD` (any value you choose locally) before starting, or the site stays locked. The dev server reads environment variables and a local `.env` (copy `.env.example`); variables already set take precedence. Optional: `RESEARCH_PASSWORD`, `KNMI_EDR_API_KEY` (KNMI measurements on the park pages) and `KNMI_OPEN_DATA_API_KEY` (live HARMONIE). Stored HARMONIE snapshots and the Waterstofatlas catalogue and datasheets live in R2 and are not available locally.

## Edit and build

Install dependencies on a filesystem that supports symlinks (Android shared storage does not):

```sh
npm install
npm run compose
npm test
npm run build
```

Edit `src/explorer.tsx` and `src/styles.css` for the UI, `src/wpf.mjs` for upstream authentication and caching, and `src/worker-template.mjs` for API routes. `compose` embeds the browser bundle, CSS, and data client into `worker/index.js`; the Sites build packages that file. Recompose after source changes.

## Runtime configuration

Hosted configuration uses Sites secrets named `WPF_PUBLIC_CLIENT_KEY` and `WPF_FIREBASE_API_KEY`. Firebase session tokens stay server-side and are cached in memory for up to 50 minutes. No credential is sent to the browser, embedded in the bundle, or stored in the hosting manifest. The hosted Site is owner-private.

## Cloudflare Workers

De worker (`worker/index.js`) draait ongewijzigd op Cloudflare Workers; `wrangler.toml` beschrijft de deployment. Het R2-binding `BUCKET` bewaart de HARMONIE-snapshots en een Cron Trigger (`5 * * * *`, ieder uur om vijf over) roept `scheduled()` aan, dat de nieuwste P1- en P2b-run opslaat. Daarmee is de externe uurtaak met `FORECAST_WRITER_SHA256` op Cloudflare niet nodig; de route `/api/internal/harmonie/update` blijft bestaan voor handmatige of historische runs.

Eenmalig instellen:

1. Maak een Cloudflare-account en kies het **Workers Paid**-abonnement. Het gratis abonnement staat 10 ms CPU per aanvraag toe; dat is te weinig voor het verwerken van HARMONIE-bestanden. De gecomprimeerde worker (ongeveer 2,8 MB) zit bovendien vlak onder de gratis limiet van 3 MB.
2. Maak de R2-bucket: `npx wrangler r2 bucket create mijnwindpark`.
3. Zet de geheimen (nooit in de broncode):
   ```sh
   npx wrangler secret put SITE_PASSWORD
   npx wrangler secret put WPF_PUBLIC_CLIENT_KEY
   npx wrangler secret put WPF_FIREBASE_API_KEY
   npx wrangler secret put KNMI_EDR_API_KEY
   npx wrangler secret put KNMI_OPEN_DATA_API_KEY
   npx wrangler secret put RESEARCH_PASSWORD        # optioneel
   ```
4. Koppel de repository in Cloudflare (Workers → mijnwindparknl → Settings → Builds).

Daarna publiceert Cloudflare Workers Builds bij iedere push naar `main`; pull requests krijgen een preview. `worker/index.js` staat niet in git; `[build]` in `wrangler.toml` stelt hem ook bij een losse `wrangler deploy` samen. De build (`npm run build`) stelt `worker/index.js` eerst opnieuw samen uit `src/` en draait `npm test`; faalt een test, dan wordt er niets gepubliceerd. Handmatig kan ook met `npx wrangler deploy`.

De site staat eerst op `https://mijnwindparknl.<account>.workers.dev`. Voor `mijnwindpark.nl` voeg je het domein toe aan Cloudflare, zet je bij de registrar de nameservers op die van Cloudflare en koppel je het domein aan de worker (Workers → mijnwindparknl → Settings → Domains & Routes → Custom domain). Pas daarna stopt de oude hosting met verkeer ontvangen.

Lokaal in de echte Workers-runtime testen: zet de geheimen in `.dev.vars` (staat in `.gitignore`) en start `npx wrangler dev --test-scheduled`; `curl "http://localhost:8787/__scheduled?cron=5+*+*+*+*"` start de uurtaak. Bestaande HARMONIE-snapshots uit de oude opslag worden niet meegenomen; recente runs worden bij aanvraag opnieuw uit het KNMI-archief opgehaald.

## Data behavior

The calendar discovers years and recorded days through shallow Firebase reads. Dates use Europe/Amsterdam; requests use unpadded month/day references. The hourly series is shown exactly as returned, without inventing missing values. kWh is converted to MWh for display; live kW is converted to MW. Returned zeros may include unfinished hours, and daylight-saving days depend on the archive's own hour indexing.

Only the newest live snapshot is confirmed. During a short check, source timestamps changed by 10 seconds. Polling every second does not establish one-second source resolution. The live chart keeps the latest 900 distinct timestamped readings in browser memory while observing, pauses checks when hidden, and clears on refresh. The median interval measures the observed updates, which can include gaps. Historical second-by-second production is not available through the endpoints confirmed so far.

A live reading is stale when it is more than 2 minutes old (`STALE_AFTER_S` in `src/live-reading.mjs`): well above the ~10 s source cadence, so a few missed readings do not count, but a reading labelled as current is never older than that. A stale reading is no longer called “Vermogen op dit moment”: the tab shows it as the latest available reading, with its date when it is not today (Europe/Amsterdam) and its age in one unit, rounded down (seconds below 2 minutes, minutes below 2 hours, hours below 2 days, then days). When the server's own answer already contained a stale reading (`receivedAt` − `timestamp` above the threshold), the tab says plainly that the source has delivered no new readings since that moment; pausing or a failed connection on the viewer's side does not trigger that message. The calendar counts days with data up to and including today; the source can already hold an empty day for tomorrow.

Displayed results use one helper, `src/number-format.mjs`: computed values get three significant figures in Dutch notation, energy switches from MWh to GWh at 1.000 MWh, and values shown side by side (a table row, a tooltip) share the rounding of the largest; a difference is the difference of the values as shown. Measured source hours in the hourly table, input fields, datasheet values and CSV exports keep their full precision.

## Verification

Worker tests cover request validation, authentication, calendar filtering, hourly normalization, caching, live field projection, missing data, and upstream failures. Real API checks verified history years, recorded days, daily readings, and live snapshots. Browser interaction QA is unavailable on this host. See `../docs/graph-access.md` and `../analysis/live-cadence.json` for reverse-engineering evidence.

## Simple electrolyser research

`/onderzoek` guides users through (1) capacity comparison, (2) an optional hydrogen estimate, and (3) a follow-up question about capture, production or average loading. Source: `src/research.tsx`; calculations: `src/electrolysis.mjs`. Research password protection and the existing data endpoints remain in place.

Supply is `(0.1 × Fryslân + Beabuorren) / 1.1`, using the default KNMI wind source (see *Windbron* below). For each valid ten-minute interval, consumed power is capped at the selected electrolyser capacity. Capture is consumed energy / total supply energy after BoP; average loading is consumed energy / (capacity × hours with data). Missing hours are excluded and reported explicitly; no annual extrapolation is made. Users set minimum and maximum operating load as percentages of each nominal capacity (defaults 0% and 100%). Below minimum the electrolyser is off; equality at minimum is allowed; supply above maximum is capped. Limits must satisfy 0 <= minimum <= maximum <= 100 and maximum > 0. Changing them recalculates fetched data immediately, without new API requests. Operating hours and longest operating runs exclude off intervals and break at missing data. Energy not captured is split into supply below minimum and excess above maximum. Nominal full-load hours remain hours at 100% nominal; hours at the operating upper limit are separate. With minimum load, capture need not increase monotonically with nominal size. Follow-up answers use the actual comparison results, including the highest-production size when a hydrogen target is unattainable. Startup time and storage are not modeled.

Hydrogen is optional: `energyMWh × 1000 / kWhPerKg`. The user-entered consumption must exclude BoP because it has already been removed from supply. The value 50 is an explicitly selected example, not a device guarantee. CSV exports contain capture and loading as percentages, operating limits in percent and MW, operating hours, energy lost at each limit, period/data coverage and assumptions, and hydrogen only when a valid consumption scenario is active. CSV uses a UTF-8 BOM, semicolons and decimal commas for Dutch Excel. Results are not persisted across page reloads.

## Website house style

The approved Witteveen+Bos-inspired style is standard across all four pages: `/`, `/beabuorren`, `/elektrolyser`, `/onderzoek`. Former `/proefstijl` links redirect to the corresponding standard pages. No trial banner remains. Data, calculations and runtime configuration are unchanged.

`src/brand-style.css` supplies the house style via `body.brand-style`, set in the generated HTML to avoid a flash of the previous style. Colours and layout follow the supplied brandbook (2026 v2.1): dark blue `#0C2340`, bright blue `#00A6DE` accents, soft blue `#C3E4F2`, warm gray `#EFECE6` and white. TASA Orbiter, single rounded corners and thin navy outlines are used throughout. The licensed font is served locally at `/assets/tasa-orbiter.ttf`; its SIL OFL license is in `src/assets/TASA-Orbiter-OFL.txt`. The Windparken identity remains in place.

Reverting the commit `Make approved brandbook style standard across the website` restores the original pages and separate trial routes; recompose/build/deploy afterwards.

## Whole-site password protection

Every page, asset and API request is gated server-side, except the public home page `/welkom`, the public sales page `/waterstofscan`, `/robots.txt` and `/favicon.svg` (see *Openbare site* and *Openbare verkooppagina*); unauthenticated visitors of `/` are redirected to `/welkom` and the team logs in at `/inloggen`. Without authentication, visitors receive only the text Wachtwoord and a password field in default browser styling (Enter submits, no button or explanatory copy); APIs return 401 before fetching upstream data. The password is `SITE_PASSWORD` when configured, otherwise the existing secret `RESEARCH_PASSWORD`. If neither is configured the site stays locked (503). Set or change secrets directly in Site settings → Environment variables with Secret enabled; never add them to source. Redeploy after changing runtime secrets.

Successful login sets a signed `__Host-site_session` cookie for at most 12 hours, with Secure, HttpOnly, SameSite=Strict and Path=/. Login is same-origin, passwords are compared using fixed-length digests, and wrong guesses are throttled per IP within the Worker instance. Rotating the access password invalidates existing session signatures. Page responses use no-store. A visible logout form clears the browser cookie; it does not revoke copies of a stolen session token before expiry. Research requests obtain their existing short-lived token from the authenticated session, without asking for a second password. No password or token is stored in localStorage or embedded in HTML.

Research now includes an explicit technical A/B comparison: the selected nominal capacity versus any larger investigated size, under identical operating percentages and data coverage. It reports the change in consumed electricity, optional hydrogen (same explicit kWh/kg assumption), operating hours, captured-supply percentage points and remaining unused energy. Marginal energy per added MW is shown when production increases. A curve shows consumed electricity versus nominal size, including plateaus or declines caused by scaled minimum load. Zero baseline production has no invented relative percentage. Conclusions make no financial or automatic good/bad recommendation.

The research main view is now centred on “Wat verandert als je groter gaat?”: one selected size versus a suggested size at least 5 MW larger (or the next available size near the upper end), with a manual override. A plain-language summary compares percentage growth in device capacity and consumed electricity, and prominently shows MWh per added MW for the selected period. Optional hydrogen is shown only with an explicit valid kWh/kg assumption. A marginal-yield chart compares five-MW extensions between the available round sizes, plus the explicitly labelled shorter final extension to 44.25 MW; every value is normalised by the actual capacity difference. Negative yields and incomplete data stay visible. Detailed comparison tables, operating statistics, total-yield graphs and full-load terminology are behind technical details. Fetching, password protection and calculation assumptions remain unchanged.

## Official Waterstofatlas integration

The Waterstofatlas models are compared under `/elektrolyser` (see the next section); `/onderzoek` now refers there and keeps only the manual-capacity research. `/api/atlas/catalogue` is gated by the website session and first reads the live catalogue from `https://waterstofatlas.nl/api/integrations/mijnwindpark/catalogue` (Bearer `WINDPARK_CATALOG_TOKEN`, so including the Atlas additions and with disabled manufacturers filtered out) and falls back to `atlas/v1/catalogue.json` in the worker's own R2 bucket (`BUCKET`) when the token is missing or the live request fails or is invalid. The owner sets the same secret on both workers with `wrangler secret put WINDPARK_CATALOG_TOKEN`. That object is `data.json` from [`akubishon/datasheetextract`](https://github.com/akubishon/datasheetextract), uploaded by that repository's workflow on every push to `main`; the same workflow uploads the datasheet PDF/PNG files to `atlas/v1/datasheets/<technologie>/<bestand>`. `/api/atlas/datasheets/<technologie>/<bestand>` serves those files behind the same session, only for paths in the six technology folders. Online additions made on waterstofatlas.nl are not included. No external request or token is needed.

## Elektrolysers uit de Waterstofatlas vergelijken

Deze wijziging is in GitHub gemaakt en moet nog naar Sites worden overgezet; `SITES-SOURCE.json` beschrijft nog de laatst gespiegelde Sites-versie.

### Pagina-opbouw

`/elektrolyser` is één ingang met vier subtabbladen, elk met een eigen adres (terug-knop en links werken):

1. **Beschikbaar vermogen** (`/elektrolyser`): de bestaande dagweergave, ongewijzigd in data en berekening. Alleen de subtabbladen staan erboven.
2. **Catalogus** (`/elektrolyser/catalogus`): elektrolysers uit `/api/atlas/catalogue`, te filteren op fabrikant, technologie en zoekterm. Per model: modulevermogen, systeemverbruik, stackverbruik, minimumlast, leveringstype, brontekst en bron, elk met een statuslabel, en een link naar de Waterstofatlas. SANY, LONGi Hydrogen en Sungrow vallen weg, net als in de Atlas (`disabledManufacturers`); voedingen zonder stack (technologie Vermogenselektronica) ook.
3. **Samenstellen** (`/elektrolyser/samenstellen`): tot 120 opstellingen (A–Z, daarna AA, AB, …), genoeg voor een hele shortlist uit de Waterstofatlas. Per opstelling een model en een geheel aantal modules, met totaalvermogen, opname bij vollast inclusief BoP en alle rekenwaarden met status, regel en brontekst. **Vul aan tot doelvermogen** (standaard 44 MW) kiest het aantal modules zoals `modules()` in `configurations.js`: exact als het past, anders het eerstvolgende aantal erboven, met het aantal eronder als alternatief. Het doelvermogen is het totale stackvermogen; de BoP komt daar in de berekening bovenop (zie *Aanbod, 44 MW en BoP*). Een systeemvermogen wordt eerst omgerekend naar stackvermogen (÷ (1 + BoP-vast + BoP-variabel), standaard ÷ 1,10): 10 modules van 4,4 MW systeem zijn 40 MW stack, dus vult de knop aan tot 11.
4. **Vergelijken** (`/elektrolyser/vergelijken`): 2 of meer complete opstellingen (tot 120) naast elkaar bij dezelfde windreeks en dezelfde algemene aannames, met een tabel, verschillen ten opzichte van een gekozen referentieopstelling, waterstof per windjaar, één grafiek en een CSV.

**Open punten in één keer invullen.** Na het laden van een shortlist zijn veel opstellingen nog niet rekenbaar (bereik in de datasheet, minimumlast in waterstoftermen, losse stack zonder BoP, technologie zonder standaard). **Vul alle open punten in** (Samenstellen en Vergelijken) vult elk open punt met een voorzichtige, zichtbaar gelabelde aanname: bij een bereik de ongunstige kant (hoogste verbruik, hoogste minimumlast, hoogste modulevermogen), anders de technologiestandaard; de BoP-aanname wordt bevestigd en AEM rekent met PEM, SOEC en waterdamp met *Alkaline, hoge minimumlast*, membraanvrij met Alkaline (`autoResolve()` en `AUTO_PROFILE` in `src/electrolyser-setup.mjs`). Elke ingevulde waarde heet ‘Automatisch ingevuld …’ en is per veld terug te zetten.

**Conclusie bovenaan Vergelijken.** Na het rekenen staat eerst één conclusie: *Kies opstelling X*, met modules, waterstof per jaar en kostprijs, een ranglijst met labels (aanbevolen / gelijkwaardig op kosten / duurder) en een blok *Voordat je besluit* (aannames van de winnaar, kostenaannames, verschil in vermogen > 5 %). De regel (`comparisonConclusion()`): de laagste LCOH als die in alle toetsgevallen van `robustness()` de laagste blijft; anders, binnen de groep die op kosten gelijkwaardig is, de opstelling met de meeste waterstof; zonder kosten de meeste waterstof. Binnen 2 % waterstof wordt genoemd als ‘bijna evenveel’. De instellingen (windjaren, modulelimiet, besturing, referentie, aannames en kosten) staan daaronder in één uitklapblok. Tests: `tests/electrolyser-conclusion.test.mjs`.


`/onderzoek` verwijst voor Atlas-modellen naar Samenstellen en Vergelijken; de handmatige capaciteitsvergelijking blijft. `/opsplitsing` blijft de algemene studie *waarom opsplitsen*, met gevoeligheid, omslagkaart en de Python-kern, en verwijst voor een concreet model naar de Waterstofatlas en Vergelijken. Opstellingen, algemene aannames, doelvermogen en modulelimiet worden als gemak in `localStorage` van de browser bewaard; zonder opslag werkt de pagina gewoon.

### De route in vijf stappen

1. **Waterstofatlas, Eisen/Shortlist/Arena**: statische datasheetfilter tot 3–6 modellen.
2. **Doorrekenen op windpark ↗**: Samenstellen staat klaar met elk model aangevuld tot het doelvermogen (zie hieronder).
3. **Vergelijken met kosten**: waterstof, benutting, starts en LCOH per opstelling, en per model de *maximale meerprijs* ten opzichte van de referentie.
4. **Resultaat naar Waterstofatlas ↗** (knop in Vergelijken): de windprestatie wordt een Arena-criterium (LCOH, of waterstof als er geen kosten zijn) en het Dashboard toont het besluit met de open vragen.
5. **`/opsplitsing`**: de algemene studie met gevoeligheid en omslagkaart.

### Kosten en LCOH in Vergelijken

`src/electrolyser-economics.mjs` is een letterlijke port van het kostendeel van `opsplitsing.py` (`per_kw_eur`, `capex_eur`, `crf`, `power_price`, `subsidy_eur`, `revenue_eur_kg`, `stack_share`, `yearly_share`, `economics`; zelfde bewerkingsvolgorde, `pySum` voor de sommen). De invoer is de uitkomst van `simulate_with_replacements`. Kosten worden **na** de simulatie berekend en zitten niet in de cachesleutel (`jobFor`): een andere stroomprijs vraagt geen nieuwe berekening.

- **De formule**: `LCOH = (CAPEX × jaarpercentage + stroom × stroomprijs) / kg`. Het jaarpercentage (`yearly_share`) is wat de installatie per jaar kost als deel van de aanschafprijs: aflossing met rente (standaard 8,7 %), vaste OPEX (2 %) en een reservering voor nieuwe stacks (`stack_share` = stackaandeel × gemiddelde bedrijfsuren / stacklevensduur, ongeveer 1 %). Stroom is inclusief warmhouden. Een CAPEX-subsidie verlaagt alleen de aflossing. De macro's in `excel/Opsplitsing.xlsm` rekenen dezelfde uitkomst nog per module uit.
- **Algemene kostenaannames** (stroomprijs, netkosten, belasting, rente, looptijd, vaste OPEX, stackvervanging, subsidie, premie, korting, zuurstofprijs) staan in `general.values` met status *standaard technologie* (bron: EU LCOH-tool) of *eigen invoer*.
- **Per opstelling**: de prijs als €/kW stack of als totaal in M€, en de vaste kosten per module. Zonder invoer geldt de referentieofferte van `/opsplitsing` (60 M€ voor 50 MW in 10 units, 1 M€ vast per unit, dus 1.000 €/kW): status *standaard technologie* en een **eigen aanname**, geen offerte voor dit model.
- **Nieuwe uitkomstregels**: CAPEX, kapitaalkosten en vaste OPEX, stroomkosten, stackvervanging, kosten per jaar en LCOH, per windjaar en gemiddeld.
- **Maximale meerprijs t.o.v. referentie**: de CAPEX waarbij een opstelling dezelfde LCOH haalt als de referentie, uitgedrukt in €/kW boven (+) of onder (−) de aangenomen prijs. De jaarkosten zijn lineair in de CAPEX: `capex·jaarpercentage − subsidie·crf + stroom`; daaruit volgt `capex_max = (LCOH_ref·kg − stroom + subsidie·crf) / jaarpercentage`. Zo is bij leveranciers te onderhandelen zonder prijzen in de Atlas.
- **Robuustheid**: dezelfde regel als `materiality()` in `src/opsplitsing/report-model.js`. Een opstelling is pas duidelijk goedkoper als dat in elk toetsgeval zo blijft: elke kostsleutel 25 % lager en hoger, en de vaste kosten per module op 0,3 en 2 M€. De kop zegt dan *"A en C zijn binnen de onzekerheid gelijkwaardig"* in plaats van een winnaar te kronen. Bedrijfsaannames (minimumlast, opstarttijden) vragen een nieuwe berekening en vallen buiten deze toets.
- **CSV**: `aanname.kosten.*` (waarde en status) en `uitkomst.*` voor de kostenregels.
- **Pariteit**: `tests/fixtures/elektrolyser-kosten-python.json` (gegenereerd met `python3 -I scripts/kernel-reference.py kosten`) bevat `economics()` van Python voor acht gevallen met afwijkende kostenaannames; `tests/electrolyser-economics.test.mjs` vergelijkt de port met tolerantie 1e-9 relatief en controleert dat de LCOH bij de maximale meerprijs gelijk is aan die van de referentie. De kernfixture `elektrolyser-kern-python.json` blijft ongewijzigd: de Python-bron staat op MODEL_VERSION 18, de JS-kern en die fixture op 16.

### Shortlist uit de Waterstofatlas laden

De knop **Doorrekenen op windpark ↗** in de Waterstofatlas opent `/elektrolyser/samenstellen?atlas=<base64url-JSON>`. De parameter overleeft het inloggen (alleen pad en query worden bewaard). De hub toont een balk: *"Shortlist uit de Waterstofatlas (n modellen, doel X MW) laden? Dit vervangt je huidige opstellingen."* Bij **Laden** komt er per model een opstelling, aangevuld tot het doelvermogen met de modulegrootte uit de catalogus; een meegegeven `maxModules` zet de modulelimiet op *waarschuwen*. Bij **Negeren** of **Laden** wist `history.replaceState` de parameter uit het adres. Onbekende of uitgeschakelde model-ID's worden overgeslagen en gemeld. De payload wordt streng gevalideerd (`parseAtlasImport` in `src/electrolyser-setup.mjs`): type `atlas-shortlist`, versie 1, 1 tot 120 unieke ID's van 12 hex-tekens, doel 1 tot 200 MW. Het maximum is 120 opstellingen (`MAX_SETUPS`), meer dan de catalogus modellen heeft, zodat een hele shortlist meegaat. De berekening (een taak per opstelling en windjaar) wordt over meerdere rekenprocessen verdeeld, een per vrije processorkern (maximaal 6).

### Resultaat naar de Waterstofatlas

De knop **Resultaat naar Waterstofatlas ↗** (alleen na een volledige berekening) opent `https://waterstofatlas.nl/?windresultaat=<base64url-JSON>#arena`. De gegevens gaan in een queryparameter, omdat de wachtwoordpoort van de Atlas alleen pad en query bewaart. De payload (`windResultPayload()` in `src/electrolyser-setup.mjs`) is `{type:'windpark-result', version:1, kernel, years, windprofiel, target, reference, setups:[{modelId, modules, waterstof_t, benutting, lcoh_eur_kg, meerprijs_eur_kw, koude_starts, kostenoordeel, aannameVelden}], kostentoetsen}`, met de gemiddelden over de gekozen windjaren. `kostenoordeel` is per opstelling `goedkoopst`, `gelijkwaardig` of `duurder` volgens `robustness()` (null zonder kosten) en `kostentoetsen` het aantal toetsgevallen; de Arena geeft gelijkwaardige modellen daarmee dezelfde punten. Oudere Atlas-versies negeren deze velden. Een model in twee opstellingen gaat één keer mee, met het beste resultaat. `aannameVelden` zijn de sleutels van velden die nog op een technologiestandaard, aanname of open waarde rusten; de Atlas maakt daar vragen voor fabrikanten van. Er gaan geen ingevoerde prijzen of persoonsgegevens mee.

De Atlas leest hooguit 16.000 tekens van `?windresultaat=` (`WIND_RESULT_MAX_CHARS`). Past versie 1 daar niet in (bij een lange shortlist), dan gaat hetzelfde resultaat als **versie 2** mee (`compactWindResult()`): `{…, version:2, velden:[aannamevelden], algemeen:[indexen die elk model deelt], rijen:[[modelId, modules, waterstof_t, benutting, lcoh_eur_kg, meerprijs_eur_kw, koude_starts, kostenoordeel, [overige indexen]]]}`. Zo passen 120 modellen in ongeveer 10.000 tekens. De Atlas pakt versie 2 uit tot versie 1 (`expandWindResult()` in beide repositories). Past ook versie 2 niet, dan blijven de laatste modellen in de vergelijkingsvolgorde achter, nooit de referentie.

### Begrippen

- **Module**: de kleinste eenheid die zelfstandig aan en uit kan, met een eigen minimumlast. Een systeem met meerdere stacks telt als één module.
- **Opstelling**: één model × een geheel aantal modules (1–200). Verschillende modellen in één opstelling vallen erbuiten.
- **Vermogensgrens**: het modulevermogen geldt voor het systeem inclusief BoP of alleen voor de stack. `capaciteit_mw` in `opsplitsing.py` is stackvermogen; BoP komt daar bovenop (op vollast × (1 + BoP-vast + BoP-variabel), standaard × 1,10). Daarom is `capaciteit_mw = n × modulevermogen` bij een stackvermogen en `n × modulevermogen ÷ (1 + BoP-vast + BoP-variabel)` bij een systeemvermogen. Zo telt de BoP niet dubbel en draait een systeem van 4,4 MW op vollast ook 4,4 MW. De grens komt uit de brontekst ("systeem", "BoP + stack", "stack") of, als die niets zegt, uit een gelabelde aanname: losse stack of alleen stackverbruik → stack; DC → stack; anders systeem.

### Modulelimiet (optioneel)

Standaard staat de limiet **uit**: er wordt niets gemeld of geblokkeerd, alleen het vaste maximum van 200 modules per opstelling geldt. In Catalogus, Samenstellen en Vergelijken staat een paneel “Modulelimiet” waarin je zelf kiest:

- **Limiet**: *Uit*, *Waarschuwen* of *Blokkeren*. Bij waarschuwen krijgt een opstelling buiten de limiet een melding, maar blijft ze rekenbaar en zit ze in de vergelijking. Bij blokkeren is zo'n opstelling niet “klaar om te rekenen”: de stepper stopt bij het maximum, “Vul aan tot doelvermogen” blijft binnen het maximum en Vergelijken laat de opstelling weg, met de reden.
- **Maximaal aantal modules** (1–200, standaard 12).
- **Doel halen**: *Moet gehaald worden* (totaal stackvermogen minstens het doelvermogen) of *Mag er licht onder blijven* met een toegestaan tekort in procenten (standaard 5 %).

Een opstelling voldoet als ze ten hoogste het maximum aan modules heeft én met haar stackvermogen minstens het doelvermogen haalt (min het toegestane tekort). De Catalogus toont per model hoeveel modules het doelvermogen vraagt (stackvermogen; een systeemvermogen gedeeld door de standaard 1,10) en, bij een actieve limiet, of het model daarmee binnen de limiet blijft; een vinkje verbergt modellen daarbuiten. Modellen zonder eenduidig modulevermogen kunnen niet worden beoordeeld en blijven zichtbaar. De regels staan in `limitCheck()`, `modelFit()` en `fillWithinLimit()` in `src/electrolyser-setup.mjs`, met tests in `tests/electrolyser-limit.test.mjs`.

### Statussen en regels

Elk rekenveld heeft één status: **bron** (letterlijk uit de datasheet via de Atlas), **afgeleid** (vaste regel, die erbij staat; rust de regel op een aanname, dan staat er “afgeleid · aanname”), **standaard technologie** (`TECHNOLOGIES` in `opsplitsing.py`, met de bron uit `source()`: EU LCOH-tool, mijnwindpark.nl of plaatshouder) of **eigen invoer**. Een veld dat in de bron staat maar niet eenduidig is, heet **open** en levert geen resultaat tot je een keuze maakt.

- Modulevermogen volgt `modulePower()` uit `datasheetextract/configurations.js`, met de vaste uitzonderingen voor Oort, Hydrogenera en Plug (status afgeleid, met de regel). Een bereik zoals “0,3–1 MW” wordt nooit stilzwijgend één getal: je kiest een van de grenzen (eigen invoer). Bovengrenzen (“tot”, “≤”, “<”) en waarden met marge (“±”) blijven open.
- Systeemverbruik: één waarde aan het begin van de brontekst is bron; “≈” of “berekend” is afgeleid (rekenwerk van de Atlas). Bij alleen stackverbruik of een losse stack is er geen resultaat zonder expliciete BoP-aanname (vinkje); daarna is systeemverbruik = stackverbruik × (1 + BoP-vast + BoP-variabel), gelabeld als aanname. Een systeemverbruik in kWh/kg bevat de BoP al; het windaanbod is bruto en de BoP wordt niet nog eens afgetrokken.
- Minimumlast: alleen een expliciet elektrische basis (“elektrische last”, “stacklast”, “vermogensbereik”) is bron. Zonder vermelde basis is het een afgeleide aanname (gelezen als elektrisch percentage). Een minimumlast in waterstofproductie, Nm³/h of stroomsterkte, meerdere waarden of een tijdelijke ondergrens blijft open; als elektrisch percentage gebruiken kan alleen met een knop die er “(aanname)” bij zet. Ontbreekt de minimumlast, dan geldt de technologiestandaard (plaatshouder).
- AC/DC staat als bron als de tekst het noemt; anders is het een aanname die past bij de vermogensgrens.
- Deellast: standaard het `deellastvoordeel` van de technologie, als aanname. Levert de endpoint een deellastcurve, dan wordt die omgerekend (kWh/Nm³ × 11,12 Nm³/kg bij 0 °C en 1,013 bar) en is het deellastvoordeel de waarde (0–30 %, stap 0,1 %) waarbij de verhouding deellast/vollast van het model het best bij de curve past. De restafwijking staat erbij; valt de curve buiten wat het model kan volgen, dan staat dat er ook bij.
- Technologie: PEM en alkalisch gebruiken hun standaard; drukalkalisch rekent met alkaline (afgeleide aanname); voor AEM, SOEC en andere technologieën kies je zelf een rekenprofiel.
- Opstarttijden uit de Atlas worden getoond maar niet gebruikt: opstarttijden zijn algemene aannames.

“Rust op X bronwaarden en Y aannames” telt de veertien rekenvelden van het model: bron en afgeleid zonder aanname tellen als bronwaarde, de rest als aanname.

### Berekening

De vergelijking gebruikt `src/electrolyser-kernel.mjs`, een JavaScript-versie van `simulate()` en `simulate_with_replacements()` uit `opsplitsing.py` (MODEL_VERSION 15, zie `KERNEL_VERSION`; `simulate()` is sinds versie 14 ongewijzigd en de referentie `tests/fixtures/elektrolyser-kern-python.json` is met versie 15 gemaakt). De Python-kern kost 1–3 s per opstelling en windjaar; in de browser met Pyodide duurt een vergelijking van vier opstellingen over vier jaar daardoor al gauw een minuut. De JavaScript-versie doet hetzelfde in enkele seconden, in een aparte worker (`/assets/elektrolyser-rekenkern.js`) met voortgang. De port volgt de Python-bewerkingsvolgorde, inclusief `sum()` met compensatie, `round(x, 2)`, `random.Random` (MT19937) en Europe/Amsterdam-wandkloktijd voor onderhoud. Tests tonen gelijke uitkomsten (verschil 0 in alle referentiegevallen; toegestaan 1e-9 relatief).

Een opstelling wordt `Aannames(capaciteit_mw, minimumlast, systeemverbruik_vol, deellastvoordeel, BoP, …)` met n modules. De standaardbesturing is `verdelen`; `bijschakelen` en `samen` zijn te kiezen. Algemene aannames zijn voor alle opstellingen gelijk: besturing, minimale aan- en uit-tijd, startvertraging, opstarttijden, koud na, warmhouden, onderhoud, storingen, hersteltijd en stilstand per stackwissel. Standaard zijn dat de waarden van `Aannames()` (PEM/EU-tool, deels plaatshouders). Storingen volgen in elke opstelling dezelfde vaste trekking per module en jaar (zaad jaar × 100 + modulenummer); meer modules betekent meer, kleinere storingen.

Windaanbod: de jaarreeksen 2022–2025 van `/opsplitsing` (bruto toegewezen aanbod, 10 % Fryslân + Beabuorren), te kiezen per jaar, met een **windprofiel** bij de algemene aannames (dezelfde vier als in Opsplitsen, zie *Windprofiel en windparken*). Meetgaten zitten niet in de reeks en tellen nooit als nul; ontbrekende of ongeldige waarden worden weggelaten. Zoals in `/opsplitsing` wordt elk jaar naar 8.760 uur omgerekend; de datadekking per jaar staat in de tabel en de CSV. Uitkomsten staan per windjaar en als gemiddelde; de spreiding tussen jaren is geen betrouwbaarheidsinterval. Uitkomsten worden per invoerhash gecachet (canonieke JSON van rekenkernversie, windjaar, windprofiel, modules, besturing en alle aannames).

### Uitkomsten per opstelling

- Totaal nominaal vermogen = n × modulevermogen (op de vermogensgrens van de bron); opname bij vollast incl. BoP = n × stackvermogen × (1 + BoP).
- Waterstof (t per jaar), opgenomen stroom inclusief BoP (MWh of GWh per jaar) en stand-by (warmhouden).
- Deel van het windaanbod benut = opgenomen ÷ aanbod.
- Gemiddelde belasting = opgenomen ÷ (opname bij vollast incl. BoP × uren met data). Dezelfde grens als de opgenomen stroom, dus hooguit 100 %.
- Resterende windenergie = aanbod − opgenomen, gesplitst in **onder minimumlast** (niets draait en het aanbod ligt onder de minimumlast van één module; bij `samen` van alle modules samen), **boven maximum** (aanbod boven de opname bij vollast van alle modules) en **overig** (onderhoud, storingen, startvertraging, minimale uit-tijd).
- Werkelijk stroomverbruik = (opgenomen + stand-by) × 1000 ÷ kg, naast de nominale rekenwaarde.
- Draaiuren per module, uren met productie, starts per module en datadekking.

Weergave (`resultRow()` in `src/electrolyser-setup.mjs`): per regel één eenheid en één afronding voor alle opstellingen en verschillen, met drie significante cijfers van de grootste waarde. Waterstof staat in t per jaar, energie in MWh of vanaf 1.000 MWh in GWh per jaar, percentages met hoogstens één decimaal (verschil in procentpunt). Het verschil is dat van de getoonde waarden; het percentage komt uit de onafgeronde waarden en vervalt als het op 0 % afrondt. Vermogen, modules en de nominale rekenwaarde volgen uit invoer en staan zoals ingevoerd. De CSV houdt kg en MWh in volle precisie.

De vergelijking waarschuwt als het nominale vermogen meer dan 5 % van de referentie afwijkt, of als de opname bij vollast meer dan 5 % verschilt door een andere vermogensgrens, en biedt dan “Vul alle opstellingen aan tot doelvermogen”. Er is geen oordeel “beste” en geen financieel advies. De grafiek toont per aanbodklasse (0–2,5 … 45+ MW) welk deel van de windenergie elke opstelling opneemt, met het aandeel van het jaaraanbod per klasse.

Met `samen` zijn 10 × 4,4 MW en 2 × 22 MW alleen gelijk als ook beschikbaarheid en de minimale aan-tijd gelijk zijn: storingen en onderhoud gelden per module, en de minimale aan-tijd houdt net gestarte modules aan (zoveel als er bij het aanbod op minimumlast passen). Met de standaardaannames is het verschil in windjaar 2025 ongeveer 0,7 %.

### CSV

UTF-8 met BOM, puntkomma's en decimale komma's. Eén regel per opstelling per windjaar plus het gemiddelde. `bron.*`: catalogusversie, bijwerkdatum, versie van de aanvullingen, model en letterlijke bronteksten. `aanname.*`: elke rekenwaarde met `.status` (bron, afgeleid, afgeleid (aanname), standaard technologie, eigen invoer) en `.regel`, plus besturing, algemene aannames, windprofiel (met status), windreeks en storingstrekking. `uitkomst.*`: windjaar, “rust op”, alle uitkomsten hierboven, uren met data, invoerhash en rekenkernversie.

### Ontbrekende velden in de catalogus

`data.json` uit datasheetextract levert alle velden van de Atlas, waaronder `scope`, `stacks`, `partload` en `category`. Per model linkt de catalogus naar de datasheets die in `source` staan (zoals `sourceLinks()` in datasheetextract/app.js). Nog niet als aparte velden:

- een directe link per model (`url`), nu wordt naar de Atlas-startpagina gelinkt;
- de elektriciteitsbasis (AC/DC) en levensfase (BOL/EOL), nu gelezen uit de tekst.

De catalogus meldt welke velden ontbreken.

### Voorstellen voor `akubishon/windprofiel` (niet hier gewijzigd)

- `simulate()` zou de resterende windenergie per oorzaak (onder minimumlast, boven maximum, beschikbaarheid) en het aantal starts per aanbodklasse kunnen teruggeven; nu rekent deze site die naast de ongewijzigde beslissingen uit.
- Een deellastcurve per lastband (systeemverbruik in kWh/kg) als alternatief voor één `deellastvoordeel`. De curve van H₂ Energy 1 MW PEM laat meer verlies bij deellast zien dan BoP-vast en Faradayverlies verklaren; met `deellastvoordeel ≥ 0` valt de pasvorm op de grens.
- Bij `samen` houdt de minimale aan-tijd net gestarte modules afzonderlijk aan; als `samen` echt één installatie moet zijn, zou dat per opstelling moeten gelden.

### Controleren

`npm test` bevat `tests/electrolyser-compare.test.mjs` en `tests/electrolyser-routes.test.mjs`: hashes van de Python-bestanden, gelijkheid van de JavaScript-kern met `tests/fixtures/elektrolyser-kern-python.json` (native CPython, opnieuw te maken met `python3 -I scripts/kernel-reference.py > tests/fixtures/elektrolyser-kern-python.json`) en met de bestaande `/opsplitsing`-fixture, de acceptatiepunten (10 × 4,4 tegen 2 × 22 MW, BoP-aanname, minimumlast in waterstofproductie en vermogensbereiken, meetgaten en datadekking), CSV, cachesleutel, routes achter de login en de CSP. `node scripts/test-python-browser.mjs` vergelijkt daarnaast de JavaScript-kern live met de Python-kern in Pyodide voor `verdelen`, `samen` en `bijschakelen`. De testcatalogus `tests/fixtures/atlas-catalogue.json` bevat Atlas-waarden van twaalf modellen en één testmodel.

## KNMI ten-minute point display

Both park pages display each original KNMI ten-minute observation. The source hourly overview is shown first, followed by the ten-minute chart and model settings, with the daily-production summary at the bottom. The chart shows only modelled allocated power (MW), with per-point selection, a full point table and Dutch-format CSV. The wind-speed selector and wind-speed columns have been removed from this display and its CSV. Source timestamps are exposed separately from the existing ten-minute interval bounds: the KNMI timestamp equals the end of the corresponding mean interval. No interpolated minute values or hourly averages are used in this point chart. Missing readings and non-adjacent timestamps break chart lines; zero remains a real value. Local timestamps include the UTC offset to distinguish repeated daylight-saving hours. The original Fryslân measured hourly production remains in a separate section and is never presented as ten-minute measured production. Model settings remain available independently of that hourly archive. Existing research and electrolyser interval calculations are unchanged.

The source-hourly chart and the ten-minute model now share the same chart bounds, power ceiling and fixed Dutch 00:00–24:00 clock axis. Partial-day KNMI data is not stretched to the right edge. Ten-minute values are shown as individual dots without connecting lines. Both charts fit the same panel width; the hourly-source chart no longer overlays a second hourly KNMI line. At the winter-time transition, repeated local-clock points share the same x-coordinate (consistent with the source hourly archive); per-point UTC offsets and the full point table retain the distinct source timestamps.

The park pages now combine both series in one chart: pale hourly bars and dark KNMI ten-minute model dots. Both share the allocated park fraction, fixed Dutch day axis and power ceiling. For Fryslân the bars are measured archive energy converted to mean MW; for Beabuorren both series are modelled. Each series loads independently, with its own error/empty state, click/keyboard selection, table and CSV. There is no second model line or duplicate chart. Daily totals remain below the chart and model settings.

Combined charts now offer MW, MWh and kWh display modes. The preference is retained locally across dates and page navigation (only the unit, no credentials). Hour bars use their allocated source energy; ten-minute dots use model MW × actual interval duration in hours. kWh is MWh × 1000. Energy per ten-minute interval is therefore one sixth of one hour at the same power; the chart explains this duration difference. Both series determine the y-axis maximum, rounded up to a multiple of ten plus one further ten-unit margin in the active unit. Tooltips, point tables and both CSV exports follow the selected display unit while exports retain fixed base-unit columns. Research/production calculations are unchanged.

Display refinement: the `kWh` option now means **kWh (×1,000)**, with values expressed in thousands of kWh (numerically equal to MWh). For example 235 represents 235,000 kWh; its axis maximum is 240. Only this mode auto-scales, to the first higher ten. MW and MWh stay fixed at 45 in their respective units. The plot is clipped to those requested limits. MW retains ten-minute dots; both energy modes compare full-width source-hour bars with a KNMI-hour points-and-line series, without ten-minute dots. Adjacent KNMI points are connected; missing intervals break the line. MW uses the same points-and-line styling for its ten-minute series. KNMI hourly electrical energy is summed from the six original ten-minute power intervals; incomplete hours remain absent. At winter time, the repeated clock hour requires twelve valid intervals, sums their two-hour energy and computes the average power over two hours. Exports distinguish source and KNMI series and label the selected unit explicitly.

Iframe embedding is permitted: responses omit X-Frame-Options and CSP frame-ancestors restrictions. The existing password gate remains required.


## Aanbod, 44 MW en BoP

Overal op de site (startpagina, `/opsplitsing`, Samenstellen en Vergelijken) geldt dezelfde basis. Het aanbod is bruto: 10 % van Windpark Fryslân, volgens contract tot 38,3 MW, plus heel Windpark Beabuorren, tot 10,4 MW; samen tot 48,7 MW. Er gaat vooraf niets van af. 44 MW is het stackvermogen van de elektrolyser. De BoP (randvoorzieningen; standaard 3 % vast per module + 7 % variabel, samen 10 % op vollast) wordt pas in de berekening over het stackvermogen gerekend: bij vollast 44 + 4,4 = 48,4 MW uit het aanbod van tot 48,7 MW. Het stroomschema op de startpagina toont die balans. De verborgen pagina `/onderzoek` en `/api/electrolyser` rekenen nog met het oude aanbod na BoP (÷ 1,1, zie *Simple electrolyser research*).

## Elektrolyser opsplitsen

`/opsplitsing` (ook `/elektrolyser/opsplitsen`) bevat de pagina uit `akubishon/windprofiel`, bijgewerkt in oktober 2026 naar modelversie 11 (productie-onafhankelijke windbron, `windbron.py`). De Python-bestanden in `src/opsplitsing/python/` zijn kopieën van `windprofiel/`; herkomst en hashes staan in `src/opsplitsing/PROVENANCE.json`.

De site draait als JavaScript Worker en kan geen Python-processen starten. Daarom voert een aparte browserworker het oorspronkelijke model uit met Pyodide 0.29.3, geladen van de vaste versie op jsDelivr. De browseradapter vervangt multiprocessing door seriële uitvoering, en KNMI-verzoeken door de meegeleverde jaarreeksen 2022–2025. Daarnaast onthoudt ze elke simulatie in het geheugen van de worker (`SimulationMemo` in `browser-runtime.py`), met als sleutel alleen de aannames die de simulatie leest (afgeleid en getest in `tests/opsplitsing-simcache.test.mjs`): een andere stroomprijs, rente of offerte rekent dus niet opnieuw, en de basisrun van de gevoeligheid en de omslagkaart komen uit Bereken. Eén worker rekent één verzoek tegelijk en kan een lopende berekening niet onderbreken; `bridge.js` houdt daarom de wachtrij bij, zet de dagweergave vóór gevoeligheid en omslagkaart en laat een nog niet gestart verzoek vallen als er een nieuwer van dezelfde soort komt. De gevoeligheidsanalyse start niet vanzelf maar met een knop. Deze zijn met `supply_year` en de standaard windmethode `onafhankelijk` berekend: per tien minuten het gemiddelde van Houtribdijk en Stavoren, met de WINS50-hoogtevertaling uit `windprofiel/data/ashoogte.json`; de oude reeksen (hoogste van beide stations, op productie geijkte α) zijn vervangen. Andere windprofielen en een keuze van windparken worden daaruit afgeleid (zie *Windprofiel en windparken*). Opgeslagen scenario’s van vóór modelversie 17 staan als verouderd in de lijst: vóór 13 met de oude windmethode, 13–16 zonder BoP. Sinds modelversie 17 (browserversie, `MODEL_VERSION` in `browser-runtime.py`) rekent de pagina zoals het Python-model: `capaciteit_mw` (standaard 44 MW) is het totale stackvermogen en de BoP-velden (BoP-vast 3 %, BoP-variabel 7 %, bron mijnwindpark.nl) staan weer in de aannames en in de gevoeligheidsanalyse. Een verouderd scenario tonen zet de BoP-velden op de standaard, niet op de oude 0 %; het rapport rekent alleen voorbeeldmomenten bij uitkomsten van dezelfde modelversie. Minimumlast, technologieën, kosten, storingen, drie besturingen, dagvoorbeelden, gevoeligheidsanalyse, omslagkaart en CSV-export gebruiken de oorspronkelijke code. Grote analyses kunnen enkele minuten duren; de pagina moet openblijven. De vier historische windjaren zijn een momentopname en worden niet automatisch uitgebreid. Een voortgangsbalk toont wat er gebeurt: bij het eerste gebruik het laden van Pyodide en het rekenmodel, daarna het laden van windjaren (onbepaald, met de fase als label) en tijdens Bereken, gevoeligheid en omslagkaart de klare simulaties (“Simulaties 12 van 40 · windjaar 2024, 4 modules”), met na drie gerekende jobs een ruwe schatting van de resttijd (een job met n modules telt als n + 3 eenheden rekentijd). Eén job is één simulatie van één windjaar met één aantal modules; een cachetreffer telt meteen als klaar. `browser-runtime.py` meldt elke job vanuit `SerialPool.map`; de worker post die berichten (`{id, voortgang}`) terwijl Python nog rekent, en `bridge.js` geeft ze aan de callback `voortgang` van het lopende verzoek; een wachtend verzoek hoort waarop het wacht. De dagweergave duurt een paar seconden en krijgt alleen de fasen. De vier historische windjaren zijn een momentopname en worden niet automatisch uitgebreid.

### Windprofiel en windparken

Opsplitsen heeft onder Aannames een keuze **Windprofiel** en **Windparken**; Vergelijken heeft dezelfde vier windprofielen bij de algemene aannames (zonder parkkeuze).

- `onafhankelijk` (standaard): de meegeleverde jaarreeks, ongewijzigd. Uitkomsten zijn gelijk aan die van vóór de keuze.
- `productie_houtribdijk` en `productie_hoogste`: de oudere methoden uit `windbron.METHODS`, met een seizoens-α die op productie van Windpark Fryslân is geijkt.
- `gemeten_dagproductie`: de modelvorm van heel Windpark Fryslân (standaardwind), per kalenderdag (Europe/Amsterdam) geschaald zodat het gemiddelde vermogen over de aanwezige tienminutenmomenten gelijk is aan gemeten MWh ÷ uren van die dag (`productie_fryslan.csv`); zonder meetgaten is de dagopbrengst precies de meting. Begrensd op 382,7 MW (89 × 4,3 MW). Dagen zonder meting vallen weg en tellen nooit als nul; de omrekening naar 8.760 uur vult ze. Beabuorren heeft geen metingen en blijft gemodelleerd.

De andere profielen worden in de browser berekend uit de stationswind die al in `src/opsplitsing/data/20xx.json` staat (`stations.houtribdijk`/`stavoren`), met dezelfde stappen als `supply_year()`: `windbron.select` en `park_mw` in `browser-runtime.py` (Opsplitsen), de windstappen van `src/knmi.mjs` in `src/electrolyser-wind.mjs` (Vergelijken). `tests/electrolyser-wind.test.mjs` vergelijkt beide per tien minuten. Er zijn geen extra databestanden; Vergelijken leest de productiedagtotalen voor het geschaalde profiel uit de bestaande rekenbundel (`/opsplitsing-assets/bundle.json`). De bundel bevat alleen momenten waarop beide stations meten; voor `productie_hoogste` ontbreken daardoor de momenten met één station.

Windparken: Windpark Fryslân (10 %, max. 38,3 MW) en/of Windpark Beabuorren (100 %, 10,4 MW), minstens één. Het aanbod is de som van de gekozen aandelen; de teksten over het aanbod en het rekenvoorbeeld volgen de keuze.

Beide keuzes staan in elke cachesleutel: de `methode` van de afgeleide reeks (bijvoorbeeld `gemeten_dagproductie:beabuorren`) zit in `supply_key` en daarmee in `SimulationMemo` en de bestandscache; in Vergelijken in de invoerhash. Ze worden bewaard in de opgeslagen instellingen en met opgeslagen scenario's (`windprofiel` en `parken` in de uitkomst; zonder die velden geldt de standaard), staan in het rekenrapport, de Excel (Leeswijzer) en de CSV, en worden in Python gecontroleerd (`wind_choice`: onbekend profiel of lege parklijst geeft een melding). Komt een configuratie met het gekozen aanbod nooit boven de minimumlast (bijvoorbeeld alleen Beabuorren met één module van 44 MW), dan volgt een melding in plaats van een kostprijs. Naast de modelopbrengst staat één regel met de jaaropbrengst van heel Fryslân in het gekozen profiel tegenover de gemeten productie, beide omgerekend naar 8.760 uur; met de standaard over 2022–2025 ongeveer 1.608 tegenover 1.260 GWh per jaar.

Opgeslagen scenario’s worden op dit apparaat in localStorage bewaard, met een knop op de pagina. Er stonden geen scenario-JSON-bestanden in de bronrepository. De CLI-versie voor bulkberekeningen blijft beschikbaar als `src/opsplitsing/python/scenarios.py`. Alle nieuwe pagina’s en brongegevens vallen onder de bestaande sitewachtwoordcontrole.

De kop van `/opsplitsing` is gelijk aan die van de andere pagina's: de balk met taalknop en Uitloggen (POST naar `/auth/logout`) en daaronder het logo met het kleine stroomschema. Het is een vaste kopie van `.site-session` en `SiteHeader` (`src/client.tsx`, `src/site-navigation.tsx`) in `opsplitsing.html` en `opsplitsing.css`; pas die mee aan als de kop verandert. `src/i18n-page.mjs` zet de taalknop vóór Uitloggen.

Controleren: `node scripts/test-python-browser.mjs` vergelijkt de browser-Python-uitkomsten exact met het model met zijn eigen BoP voor 2025 en modules 1 en 2, en controleert het dagvoorbeeld. `tests/opsplitsing-bop.test.mjs` controleert de BoP-velden, modelversie 17 en dat de installatie bij vollast 48,4 MW afneemt. `npm run compose`, `npm test` en `npm run build` controleren routes, toegangscontrole, jaarreeksen en het publicatiebestand. De testfixture staat in `tests/fixtures/opsplitsing-2025-native.json`.

De opsplitsingspresentatie houdt marginale kosten en gemiddelde kostprijs naast elkaar zichtbaar. Elke stap vergelijkt de volgende gekozen configuratie bij hetzelfde totaalvermogen. De compacte tabel toont LCOH op twee decimalen, het verschil met de vorige configuratie in hele cent/kg en het verschil met de laagste doorgerekende kostprijs. De stappentabel onder Onderbouwing behoudt productieverschillen, uren, jaarkosten en LCOH vóór/na; geen of negatieve extra productie wordt niet als een geldige prijs van extra kilo's voorgesteld. Negatieve kosten en productieverschillen blijven zichtbaar. De markering ‘laagste berekend’ geldt uitsluitend binnen de getoonde instellingen.

### Conclusie binnen de modelonzekerheid

De kop van de uitkomst kroont geen aantal modules als het verschil kleiner is dan wat de onzekere kostenaannames kunnen verschuiven. De regel staat in `materiality()` en `describe()` in `src/opsplitsing/report-model.js` en rekent zonder nieuwe simulatie, met dezelfde kostenformule als het rekenrapport:

- **Toetsgevallen**: elke kostenaanname uit de gevoeligheidsanalyse (`SENSITIVE_COSTS`: offerte, vaste kosten per module, stroomprijs, netkosten, rente, looptijd, stackaandeel, OPEX-aandeel) apart 25 % lager en hoger, binnen de invoergrenzen. Zolang de vaste kosten per module de onzekere standaardwaarde zijn, ook 0,3 en 2 M€: de bandbreedte uit de feedback van 28 oktober. De kostprijs is lineair in de vaste kosten, dus de randen volstaan.
- **Gelijkwaardig**: een aantal dat in minstens één toetsgeval niet duurder is dan het aantal met de laagste berekende kostprijs. De kop noemt dan de groep (bijvoorbeeld “2–6 modules: gelijkwaardig binnen de modelonzekerheid”), de kostprijs op twee significante cijfers, het onderlinge verschil, welk aantal wint bij 0,3 en 2 M€ vaste kosten, de aantallen die in elk toetsgeval duurder zijn en de twee kostenaannames die de kostprijs het sterkst verschuiven (standaard stroomprijs ±1,2 €/kg en investering ±0,5 €/kg bij ±25 %; stroom is ongeveer 78 % van de jaarkosten).
- **Duidelijk het goedkoopst**: alleen als één aantal in elk toetsgeval het goedkoopst blijft. De kop geeft dan de voorsprong op het op één na goedkoopste aantal en de kleinste voorsprong over alle toetsgevallen.

Met de standaardinstellingen (PEM, vier windjaren, alle aantallen) zijn 2–6 modules gelijkwaardig (7,9–8,0 €/kg, onderling ≤ 0,09 €/kg); 1 module en 8–12 modules zijn in elk toetsgeval duurder. Bedrijfsvoering (minimumlast, opstarttijden) vraagt een nieuwe simulatie en valt buiten deze regel; die toets je met de omslagkaart en de gevoeligheidsanalyse.

Vaste kanttekeningen bij de uitkomst en in het rekenrapport:

- **Investering** is de referentieofferte (eigen aanname), omgerekend naar het gekozen vermogen, plus de vaste kosten per module. Installatie, civiele werken en netaansluiting tellen alleen mee als ze in de ingevoerde offerte zitten; het model heeft geen aparte post voor geïnstalleerde kosten.
- **Starts**: de tabel toont starts per module (warm/koud) en starts per jaar in totaal; de vergelijkingstegels en het rekenrapport ook. Start/stop-slijtage zit sinds de feedback van 28 oktober bewust niet in de kosten (`docs/degradatie-re-feedback-over-tools.md`). Meer modules starten in totaal vaker; daardoor lijken meer modules iets gunstiger dan ze zijn.
- **1 module** blijft de rekenreferentie, maar heet overal ‘theoretische referentie’ (in grafieken ‘1 (ref.)’): één unit van het totale vermogen die als geheel aan- en uitschakelt, bouwt niemand.

### Stand-by: vast of met voorspelling

Opsplitsen heeft naast **Besturing** een keuze **Stand-by** (`standby` in de aanvraag, `standbybeleid` in de uitkomst, `STANDBY` in `opsplitsing.py`). De standaard **vast** is het bestaande gedrag: een gestopte module blijft `koud_na_uur` warm (en kost zolang `standby` × modulevermogen) en is daarna in één keer koud; een extra module start na de startvertraging. Deze stand geeft dezelfde uitkomsten als modelversie 16/17.

**Met voorspelling** volgt het meertoestandenmodel uit Li e.a., *An Interactive Optimal Scheduling Method for Hydrogen Production System with Heat Recovery*, Entropy 2026, 28, 194 (productie, warme stand-by met externe warmte, en uit met afkoelen):

- **Voorspelling** (`forecast`): het gemeten uurgemiddelde × (1 + `voorspelfout` · z), met z deels per dag en deels per uur, vast per jaar/dag/uur, dus herhaalbaar. 0 % is een perfecte uurvoorspelling. `vooruitkijk_uur` (standaard 24) is de horizon.
- **Starten**: geen startvertraging. Een extra module start alleen als de voorspelling na deze stap nog minstens de minimale aan-tijd plus de opstarttijd genoeg wind voor die module geeft; anders telt de start als *vermeden*. Warme modules starten eerst.
- **Warm of koud**: per gestopte module en per stap vergelijkt de besturing de stroom voor warmhouden tot de volgende verwachte start (`standby` × modulevermogen × wachttijd) met de extra opstarttijd na afkoelen × het verwachte verbruik. Wordt de module binnen de horizon niet verwacht, dan koelt ze af. Warmhouden houdt de temperatuur vast; opwarmen vanuit stand-by kan niet.
- **Afkoelen** is geleidelijk: warmtegraad w = e^(−t/τ) met τ = `koud_na_uur` / 3; opstarttijd = warm + (koud − warm) · (1 − w). Een start telt als warm bij w ≥ 0,5.

De tabel toont dan ook uren warme stand-by en vermeden starts per module; de dagweergave toont per stilstaande module ‘warm’ of ‘koel’, het voorspelde aanbod en de redenen. Tests: `tests/opsplitsing-standby.test.mjs`.

### Significante cijfers

Getoonde uitkomsten op de pagina en in het rekenrapport hebben drie significante cijfers: waterstof in ton per jaar (3.130 t), energie in MWh of GWh, bedragen in M€ (24,7 M€), uren en starts. €/kg heeft hooguit twee decimalen en hooguit drie significante cijfers (7,95; 13,2; 132). Percentages hebben nul of één decimaal. Een verschil krijgt de resolutie van de grofste van de twee waarden die het vergelijkt (3.130 t − 2.870 t = +260 t; €/kg-verschillen in hele centen). Invoer, ook de stroomprijzen, staat zoals ingevoerd. CSV, JSON en Excel houden de volle precisie.

De uitkomst toont haar eigen aannames, windjaren en het gebruik van één vaste storingstrekking per module en jaar. Jaarspreiding is geen betrouwbaarheidsinterval. CSV exporteert alle oorspronkelijke rijvelden plus ongeronde stapverschillen en aannames (kommadecimalen, puntkomma's); contextkolommen hebben de prefix `berekening.`, stapvelden `stap.` en aannames `aanname.`. Aannames staan in oorspronkelijke rekeneenheden. JSON bewaart de volledige uitkomst en veldmetadata. Vervolgdiagrammen, de dagweergave en opgeslagen scenario's gebruiken dezelfde resultaataannames, ook nadat het formulier is aangepast. Een melding maakt zichtbaar wanneer invoer en getoonde uitkomst verschillen. De Pythonberekeningen, historische reeksen en aannames zijn niet gewijzigd. `tests/opsplitsing-presentation.test.mjs` controleert de omkering in 2022 (4/5/6 modules), ontbrekende en negatieve verschillen, verzoek-snapshots en exportbehoud.

Via **Leg deze berekening uit** opent een rekenrapport van de laatste berekende uitkomst. Het rapport bewaart een eigen snapshot, vergelijkt de eerste gekozen configuratie met een instelbare tweede en toont bronnen, ingevulde kostenformules, datadekking/jaaromrekening, vier exacte componenten van het kostprijsverschil en aansluiting op de opgeslagen totalen. Drie objectief gekozen momenten binnen een dag illustreren wind, module-inzet en waterstof per module; de dagtrace gebruikt twee dagen aanloop en afgeronde tussenwaarden en is geen uitsnede van de doorlopende jaarsimulatie. Oude of afwijkende modelversies vragen eerst een nieuwe berekening voor passende dagvoorbeelden.

**Afdrukken / PDF** opent de browserafdruk met alleen het rapport en alle rekenstappen. **Excel met formules** maakt lokaal een `.xlsx` waarin elke berekening een echte Excel-formule is, met celverwijzingen ook naar andere bladen (`'Aannames'!`, `'Jaarinvoer'!`, `'Narekenen'!`): de kostenketen tot LCOH, de uitsplitsing van het kostprijsverschil, alle toetsgevallen ±25 % voor elk gesimuleerd aantal modules, de som van de slijtage-uren en de drie tienminutenmomenten van wind op 10 m tot kilo's per module. Naast elke formulecel staan dezelfde formule symbolisch (`lcoh = jaarkosten / kg_waterstof`) en met de getallen ingevuld, zonder celadressen. Eén kleine formule-engine in `report-xlsx.js` rekent de opgeslagen uitkomsten en beide teksten uit dezelfde formule, zodat ze niet uiteen kunnen lopen; Excel rekent bij openen opnieuw. Het werkboek simuleert geen aangepaste technische bedrijfsvoering voor het hele jaar. Rapportdata zijn ook als JSON te bewaren. Er worden geen rapportgegevens naar een externe exportdienst gestuurd. `tests/report-*.test.mjs` controleren modelaansluiting, nulproductie, herkomst, snapshots, asynchrone antwoorden, dagrekenwerk en de Excel-formules.



De uitkomst begint met de conclusie binnen de modelonzekerheid, een vergelijking in gewone taal en twee opstellingen in vaste kleuren. Drie rekenblokken tonen ton waterstof per jaar, de vier jaarkostenposten in miljoen euro en €/kg, afgerond zoals hierboven beschreven. Ingevulde formules staan achter **Bekijk de berekening**; invoer staat daarin zoals ingevoerd, berekende tussenwaarden met drie significante cijfers. Excel en de rapportdata (JSON) behouden de volle precisie. Het rekenrapport toont één gekozen voorbeeldmoment tegelijk (weinig wind, veel wind of opstarten), met een keten van wind naar kilo’s. Bronnen, alle invoerwaarden, jaaromrekening en controles staan onder **Onderbouwing**. De belangrijkste aannames en de sterkste verschuiving uit de bestaande gevoeligheidscontrole blijven direct bij de uitkomst zichtbaar. Het rekenmodel is niet gewijzigd.

## Windbron (productie-onafhankelijk)

Sinds modelversie 11 van [windprofiel](https://github.com/akubishon/windprofiel) rekenen alle KNMI-modellen van de site (parkpagina's, `/elektrolyser`, `/onderzoek` en de opsplitsing) met dezelfde windbron als `windprofiel/windbron.py` (methode `onafhankelijk`):

- per tien minuten het gemiddelde van Houtribdijk (`06258`) en Stavoren (`06267`); ontbreekt één station, dan blijft dat interval leeg;
- wind op ashoogte = F × ff, met F per park en Nederlandse kalendermaand uit de KNMI-heranalyse WINS50 (2019–2021) op de parklocatie (`src/opsplitsing/python/data/ashoogte.json`, dezelfde tabel als de opsplitsing). Voor Fryslân is F 1,55 in januari en 1,25 in juli;
- geen productiegegevens van Windpark Fryslân. Er is geen meting op ashoogte, dus de vertaling blijft een onderbouwde aanname.

Kiest de gebruiker één station, dan krijgt dat station zijn eigen WINS50-factor; een station zonder eigen factor krijgt alleen de hoogtetoename boven het park. De oude methode blijft selecteerbaar met `hoogte=alpha` (formulier: ‘Oude methode: hoogte-exponent α’): (h/10)^α met de seizoens-α 0,115 ± 0,065 die eerder op productie is afgestemd, en in de stationsvergelijking de oude regel ‘hoogste wind, anders het andere station’. De API geeft in `windSource` een zin over station en hoogtevertaling terug. Afstanden tot het park gebruiken het parkmidden uit dezelfde tabel (Fryslân 53,010° N 5,290° E). Zie `docs/afhankelijkheden.md` en `docs/vergelijking.md` in windprofiel voor de onderbouwing.

## Stavoren + Houtribdijk comparison

Met de standaardwindbron neemt de **KNMI-combinatie** per tien minuten het gemiddelde van beide stations (beide moeten meten, geen terugval) en rekent die met de factor voor die bron; met de oude methode (`hoogte=alpha`) geldt de oude beschrijving hieronder. De antwoorden bevatten `rule` (`gemiddelde` of `hoogste`).


The park-day charts and `/elektrolyser` have independent **KNMI-combinatie** and **Verschilband** checkboxes, both initially off. The comparison aligns original ten-minute intervals in UTC, chooses the higher valid wind-speed observation and only then applies the active park model. It does not choose the maximum model power: above turbine cut-out, higher wind can yield less power. Each station retains a thin curve; the combination is a thicker navy curve. The translucent band follows the higher displayed station value and splits exactly at crossings. No band is drawn without two comparable observations. Hour-energy views aggregate each series independently and omit incomplete hours. Repeated winter-clock hours retain all distinct UTC intervals.

`/api/wind?comparison=1` returns both station profiles, the combination, wind-selection provenance and explicit fallback/missing slots. A failed station request may fall back to the other station without exposing upstream errors. The electrolyser endpoint supports the same parameter; each park is modelled from the highest wind first, before allocation and BoP. Turning on only the band leaves numerical results unchanged. Turning on the combination changes the model statistics, daily figures and totals, visibly labelled as a KNMI calculation. Switching it off restores the original source/model figures. Measured source bars remain a labelled reference in the park chart. Live measured production and capacity-research charts do not have comparable station series. The separate imported opsplitsing model remains unchanged.

Combination totals sum available original ten-minute energy, including available intervals of incomplete hours. Coverage and single-station fallback are reported; missing slots are never zeros. The highest-hour metric uses complete hours only. Point and hourly CSVs retain the existing source/base columns and append station models, combination, difference, highest-wind station, fallback and active-mode information. The electrolyser also has a comparison CSV. Exports are UTF-8 BOM, semicolon-separated and use decimal commas.

Verification: `npm test` covers the existing Worker behavior plus wind-before-power selection, cut-out, exact interval alignment, zero readings, fallback, missing slots, coverage, day-length changes, hourly aggregation and crossing geometry. Browser checks on desktop and a 390-pixel viewport cover both switches, restored totals, three display units, comparison details, CSV downloads and all three affected pages.


De daganalyse gebruikt een samenhangende werkruimte: daggrafiek, tijdschuif en productie per configuratie links; zes compacte rekenstappen rechts. De kernwaarden blijven zichtbaar, formules zijn per stap uit te klappen en ‘Alle rekenstappen tonen’ opent alles. De keuze blijft behouden bij wisselen van tijdstip. Vorige/volgende bedient één tienminutenstap. Brede schermen tonen maximaal twee grote resultaatgrafieken per rij; gewone tekst en tabellen zijn groter gezet. Op kleine schermen stapelen de onderdelen en scrolt alleen de daggrafiek horizontaal.


## Projectstudio (intern.mijnwindpark.nl)

Interne tool voor het team, volgens `docs/plan-projectstudio.md`. De hele host `intern.mijnwindpark.nl` (lokaal `intern.localhost:8787`) staat achter het sitewachtwoord en elke response heeft `X-Robots-Tag: noindex, nofollow`. De sessiecookie geldt per host: op `intern.` log je apart in, met hetzelfde wachtwoord.

Stroom: projectenlijst → locatie (kaart, adres zoeken, percelen vanaf zoom 16) → elektrolyservarianten uit de catalogus van de Waterstofatlas (één model × n units) → windparken uit `windparken.geojson` met MW voor de elektrolyser (aandeel = MW ÷ parkvermogen) → KNMI-stations (voorstel, zelf kiezen) → beschikbaar vermogen in windjaar 2025 (vollasturen, dekking, duurkromme) → Vergelijken in projectmodus (dezelfde weergave, rekenkern, kosten, CSV en *Resultaat naar Waterstofatlas*) → windparkpagina per park (daggrafiek en stationsvergelijking). Startinstelling **Bolsward** staat vast in de code; *Kopie maken* bewaart een eigen versie.

| Onderdeel | Bestand |
|---|---|
| Parkmodel (Fryslân/Beabuorren exact; andere parken standaardcurve + seizoens-α, aanname) | `src/studio/park-model.mjs` |
| Aanbod per tien minuten, zelfde vorm als `src/opsplitsing/data/20xx.json` | `src/studio/supply.mjs` |
| Stationsvoorstel en waarschuwingen | `src/studio/stations.mjs` |
| Winddata 2025 per station in R2 (`studio/v1/wind10/…`), op aanvraag opgehaald bij KNMI EDR | `src/studio/wind-data.mjs` |
| Project (C4), opslag in R2 (`studio/v1/projects/…`) | `src/studio/project.mjs`, `src/studio/server.mjs` |
| Parkdag-API (`/api/studio/park-dag`) | `src/studio/park-day.mjs` |
| Stapstatus (klaar, open, let op) en open punten, voor rail, overzicht en *Bereken aanbod* | `src/studio/status.mjs` |
| Interface: router en editor | `src/studio/client.tsx`, `src/studio/page.html` |
| Stappen (stap 1 en 4 als kaartpodium) en schermen | `src/studio/steps/*.tsx`, `src/studio/projects.tsx`, `src/studio/park-page.tsx`, `src/studio/map.tsx` |
| Bouwstenen, grafieken, minikaart, topbalk, stappenrail, overzicht, toasts | `src/studio/ui/*.tsx` |
| Opmaak in de huisstijl (tokens apart, klassen `s-`) | `src/studio/ui/tokens.css`, `src/studio/studio.css` |

Interface (volgens `docs/plan-projectstudio-ui.md`, concepten in `docs/projectstudio-concepten/` van commit `11e77d0`): navy topbalk met projectnaam (klik om te wijzigen), bewaarstatus, *Bewaren* (ook Ctrl/Cmd+S) en een menu; stappenrail links met status per stap, werkvlak in het midden en een projectoverzicht rechts (minikaart, kerngetallen, aanbod, referentievariant na Vergelijken, open punten). Stap 1 (locatie) en stap 4 (KNMI-stations) zijn een kaartpodium: de kaart vult het scherm, de stap staat in een donker paneel. Onder 1320 px klapt het overzicht in boven het werkvlak; op de telefoon worden de stappen een strook met een vaste onderbalk. De stap staat in de URL (`?stap=3`), de dag op de windparkpagina ook (`?dag=2025-10-03`). Weggaan met niet bewaarde wijzigingen vraagt eerst. Bij een nieuwe locatie zoekt de studio de woonplaats op (PDOK Locatieserver, omgekeerd) en bewaart die als `plaats`. De projectenlijst (`studio/v1/projects/index.json`) bevat per project ook `plaats`, `mw`, `varianten`, `compleet` en `punten` voor de projectkaarten. Grafieken zijn eigen SVG en canvas (geen grafiekbibliotheek); kaarten zijn MapLibre met PDOK, minikaarten zijn losse PDOK-tegels met SVG erover.

Vergelijken in projectmodus: het windprofiel heet `studio:<hash van de parkkeuze>` (`isStudioProfile` in `src/electrolyser-wind.mjs`); de rekenworker krijgt het projectaanbod met de opdrachten mee. De andere windprofielen blijven alleen voor mijnwindpark.nl.

Winddata: alleen windjaar 2025, en alleen op aanvraag. Vraagt de studio een station op dat nog niet in R2 staat, dan haalt de worker het jaar in één KNMI-verzoek op, bewaart het in `studio/v1/wind10/<station>/2025.json` en werkt de index (dekking, gemiddelde wind) bij. Er is geen bulkdownload. De bestaande pariteitstest blijft wel alle vier de bundeljaren 2022–2025 controleren.

Controles: `tests/studio-supply.test.mjs` (pariteit Bolsward 2022–2025 exact gelijk aan de opsplitsing), `tests/studio-wind-data.test.mjs`, `tests/studio-compare.test.mjs` (Bolsward in projectmodus = Vergelijken op mijnwindpark.nl), `tests/studio-park.test.mjs` (parkdag = `/api/wind` voor Fryslân en Beabuorren), `tests/studio-routes.test.mjs` (toegang, noindex, projecten, projectenlijst), `tests/studio-status.test.mjs` (stapstatus: leeg project, Bolsward, park zonder station, lage dekking).

HARMONIE voor projectparken: de uurlijkse taak (en `/api/internal/harmonie/update`) geeft de parken uit bewaarde projecten (hoogstens 50) als extra roosterpunten mee aan `updateHarmonieSnapshot`. Die komen in `studio/v1/harmonie/{model}/{run}.json` met een eigen `latest.json`; de snapshots in `harmonie/v1/…` blijven byte voor byte gelijk (gecontroleerd tegen productie). Staat een run al opgeslagen maar ontbreekt een nieuw projectpark, dan wordt die run één keer opnieuw gelezen. `/api/studio/harmonie?project=…&park=…` rekent de wind met hetzelfde parkmodel om naar vermogen. Archiefruns op aanvraag zijn er alleen voor Fryslân en Beabuorren (op mijnwindpark.nl).

KNMI EDR telt verzoeken per uur per sleutel (bij een vol quotum: HTTP 403 `Quota exceeded`). Daarom haalt de studio een windjaar in één verzoek op (vier kwartalen als het antwoord te groot is); bij een vol quotum geeft de API 429 met de melding het over een uur opnieuw te proberen.

Nog niet gebouwd: WINS50 voor elk park (fase 2).

## Openbare site: één menu voor mijnwindpark.nl en de Atlas

Voor bezoekers is het één website, ook al draait de kaart op een eigen host. Alle openbare pagina's hebben dezelfde balk ‘Conceptwebsite’, dezelfde kop met logo en menu en dezelfde voettekst:

| Menu | Pagina | Host |
|---|---|---|
| logo | **Startpagina** `/welkom`: wat je hier kunt doen, in drie keuzes (locatie bekijken, windpark opzoeken, opbrengst laten uitrekenen) en drie stappen | mijnwindpark.nl |
| Kaart | **Kaart** `/`: perceel kiezen en windparken eromheen (zie *Atlas*) | atlas.mijnwindpark.nl |
| Windparken | **Windparken** `/windparken` en de pagina per park | atlas.mijnwindpark.nl |
| Waterstofscan | **Waterstofscan** `/waterstofscan` (zie hieronder) | mijnwindpark.nl |
| Bespreek je project | het formulier `/waterstofscan#aanvraag` | mijnwindpark.nl |

- **Code:** `src/public-site.mjs` heeft het menu (`PUBLIC_MENU`, `PUBLIC_CONTACT`), de kop (`publicHeader`), de voettekst (`publicFooter`) en de opmaak (`PUBLIC_STYLE`, alleen klassen met `pub-`). Een menu-item toevoegen of hernoemen doe je daar; het verschijnt op beide hosts. `src/home-page.mjs` is de startpagina, met de basisopmaak van de Waterstofscan.
- **Links tussen de hosts:** `publicLinks(url)` maakt links binnen dezelfde host relatief en naar de andere host absoluut (`https://mijnwindpark.nl`, `https://atlas.mijnwindpark.nl`). Op `localhost` en `atlas.localhost` blijven ze lokaal. Een preview op workers.dev heeft geen eigen Atlas; daar gaan Kaart en Windparken naar de echte Atlas.
- **Samenvoegen:** `scripts/compose-worker.mjs` plakt `public-site.mjs`, `home-page.mjs`, `scan-page.mjs` en `leads.mjs` in de worker (importregels en het exportwoord verdwijnen; gebruik dat woord met een spatie erachter dus niet in teksten) en zet `PUBLIC_STYLE` in `/atlas.css`. De Atlas-server importeert `public-site.mjs` gewoon.
- **Startpagina:** openbaar, server-side, zonder scripts, met dezelfde CSP en dezelfde indexeerregel als de Waterstofscan (`SCAN.indexable`; met `true` staat `/robots.txt` ook `/welkom` toe). Ze noemt geen windparken of opdrachtgever. Het aantal windparken komt uit de Atlas (`atlasServer.pageParks`). Wie per ongeluk op de loginpagina komt, krijgt een link naar de startpagina.
- **Waterstofscan:** de oude ankerlinks in de kop staan nu in een balk *Op deze pagina* (op brede schermen blijft die bovenaan staan). De contactknop springt op deze pagina naar `#aanvraag`, zodat context uit de Atlas (`?bron=…&locatie=…`) in het adres blijft. Bij *Wat we van je nodig hebben* staat een link naar de kaart.

Tests: `tests/public-site.test.mjs` (zelfde menu op elke openbare pagina van beide hosts, links per host, startpagina, lokale navigatie, kaartkop, windparkenlijst en parkpagina).

## Openbare verkooppagina: de Waterstofscan

De **Waterstofscan** is een technische opbrengstanalyse voor de voorbereiding van OWE-aanvragen voor elektrolyseprojecten met wind op land. De pakketten, doelgroepen en berichten staan in het [verkoopplan](docs/sales/waterstofscan.md).

- **`/waterstofscan`** is openbaar (vóór de sitepoort), server-side HTML zonder scripts (`src/scan-page.mjs`), met een strikte CSP. Zolang de site een concept is, wordt ze niet geïndexeerd: `SCAN.indexable` staat op `false`, de pagina krijgt `X-Robots-Tag: noindex, nofollow` en `/robots.txt` sluit alles af. Met `true` staat `/robots.txt` alleen deze pagina toe. Prijzen en teksten staan in `SCAN` en de lijsten eronder. De opbouw volgt wat kopers willen zien (zie *Wat de markt wil zien* in het verkoopplan): pakketten, waarom de productieraming in OWE zwaar weegt, de zes RVO-onderdelen met wat de scan per onderdeel levert, oplevering, werkwijze met de benodigde gegevens, methode en afbakening, het aanvraagvenster, vragen en het formulier.
- **Leverancier:** `SCAN.provider` (naam, KvK, adres, e-mail, telefoon) staat op `null`. Ingevuld verschijnt het in de voettekst en bij het formulier; leeg toont de pagina geen bedrijfsgegevens. Vul het in vóór livegang.
- **Woord met spatie:** `scripts/compose-worker.mjs` haalt bij het samenvoegen elk exportwoord met een spatie erachter uit `src/scan-page.mjs` en `src/leads.mjs`. Gebruik dat woord in die bestanden dus alleen als sleutelwoord, niet in teksten.
- **Voordeur:** wie zonder login `/` opent (zonder query), gaat naar de startpagina **`/welkom`** (zie *Openbare site*). Het team logt in via **`/inloggen`**; alle andere pagina's, API's en `/leads` blijven achter het wachtwoord. `/favicon.svg` is openbaar.
- **Aanvragen:** pakketlinks openen het intakeformulier met het pakket vooraf geselecteerd. Het formulier vraagt naam, organisatie, e-mail, pakket, een optionele toelichting en toestemming. Verborgen velden houden bron (`?bron=`, standaard `direct`), locatie en vermogen bij, bijvoorbeeld uit de Atlas. Bij verzending controleert `parseLead()` (`src/leads.mjs`) de vereiste contactgegevens en toestemming en bewaart alleen die velden; de bron alleen als kleine letters, cijfers en streepjes, het vermogen alleen als getal. De worker controleert de herkomst en beperkt inzendingen tot vijf per IP per uur per instantie. Inzendingen met een ingevuld lokveld worden genegeerd. R2 bewaart geldige inzendingen onder `leads/v1/<omgekeerde tijd>-<id>.json`. Bij een opslagfout krijgt de bezoeker een melding (503).
- **`/leads`** en **`/leads.csv`** (achter login): alle aanvragen, nieuwste eerst, met bron, locatie en vermogen, en daarboven de Atlas-trechter over 7 en 30 dagen. De kolommen telefoon en aanvraagronde van het eerste formulier verschijnen alleen als een bewaarde aanvraag er een waarde in heeft. De CSV heeft een BOM voor Nederlandse Excel en beveiligt cellen tegen formule-injectie. Wijs één eigenaar aan die het overzicht elke werkdag controleert. Er gaat geen automatische e-mail uit. Verifieer vóór publicatie hoe je aanvragen uiterlijk twaalf maanden na ontvangst verwijdert.

Tests: `tests/scan.test.mjs`.

## Productweergave (voor verkoopgesprekken)

De knop **Productweergave** in de sessiebalk (naast de taalknop en Uitloggen) zet de hele site in verkoopstand: mijnwindpark.nl gepresenteerd als platform voor de energietransitie, met de bestaande schermen en echte data als demo-case. Nogmaals klikken zet de projectweergave terug. De achtergrond en het hypothetische marktplan staan in [`docs/productplan-mijnwindpark.md`](docs/productplan-mijnwindpark.md); het plan voor de Waterstofatlas in [`docs/productplan-waterstofatlas.md`](docs/productplan-waterstofatlas.md).

- **Keuze bewaren:** cookie `mwp_view` (`project` of `product`), net als de taalkeuze; `src/view-mode.mjs` houdt de keuze bij en meldt wijzigingen aan de React-pagina's en aan `/opsplitsing`. Een link met `?weergave=product` of `?weergave=project` zet de keuze en haalt de parameter uit het adres; hij overleeft het inloggen, omdat de loginpagina pad en query bewaart.
- **Startpagina:** in de productweergave toont `/` de productpagina (`src/product-landing.tsx`) in plaats van `src/landing.tsx`: een live-paneel met het actuele vermogen (`/api/live`, elke 15 s zolang de pagina zichtbaar is; na 2 minuten zonder nieuwe meting heet het "laatste meting", zoals `isStale` in `src/live-reading.mjs`), de jaren met meetdata (`/api/catalog`), het aantal elektrolysers en fabrikanten (`/api/atlas/catalogue`, gefilterd zoals de Catalogus) en de laatste opgeslagen HARMONIE-run (`/api/harmonie`). Een mislukte aanvraag toont alleen die regel als niet beschikbaar. Daaronder: waarom nu (marktcijfers met bron), het platform in drie lagen, zes doelgroepen, vier productvormen, wat het anders maakt, de demo-route, "van demo-case naar jouw project" en de demo-case zelf (het stroomschema `EnergyFlow` uit `landing.tsx`).
- **Andere pagina's:** onder de hoofdnavigatie staat een productnotitie met wat je ziet, waarom het telt, voor wie, een vraag voor het gesprek en de volgende stap in de demo-route (`ProductNote` in `src/product-view.tsx`, gerenderd door `SiteNavigation`). `/opsplitsing` heeft geen React: `src/i18n-page.mjs` zet daar de knop en de notitie (`src/product-note-dom.mjs`), met dezelfde stijl uit `/opsplitsing-assets/product.css`.
- **Inhoud:** alle tekst staat als data in `src/product-content.mjs`, met Engelse vertalingen in `src/i18n-en.mjs`. De marktcijfers zijn op 23 november 2026 in de bron nagelezen; werk ze bij met bron en datum. Prijzen staan bewust niet op de site, alleen in het productplan.
- **Stijl:** `src/product.css`, achter de andere stijlbestanden in de pagina.
- **Let op:** iedereen met het sitewachtwoord ziet de knop, ook de huidige opdrachtgever.

Tests: `tests/product-view.test.mjs` controleert de URL-parameter, dat elke link naar een bestaande pagina of een anker wijst, dat elke pagina een notitie en een volgende demo-stap heeft, dat alle tekst een Engelse vertaling heeft, dat het aantal KNMI-stations klopt met `src/stations.json`, dat er geen prijzen in de productvormen staan, en dat de samengestelde worker alle pagina's van de demo-route, de stijl en het script voor `/opsplitsing` levert.

## Navigatie en HARMONIE

De hoofdnavigatie bevat Start, Fryslân, Beabuorren, Elektrolyser en Onderzoek.
De startpagina toont vier directe keuzes zonder extra categoriefilters.
Elektrolyser opsplitsen staat onder Elektrolyser naast Beschikbaar vermogen,
Catalogus, Samenstellen en Vergelijken. Beide bestaande routes `/opsplitsing`
en `/elektrolyser/opsplitsen` blijven beschikbaar.

De losse proefpagina Slim schakelen is verwijderd. `/slim-schakelen` verwijst
door naar `/elektrolyser`. HARMONIE en de bijbehorende API blijven beschikbaar
voor de windgrafieken op de parkpagina’s; de gegevensverwerking is ongewijzigd.

### Onbegrensd windpotentieel op de parkpagina’s

In de MW-weergave staat ‘Theoretisch windpotentieel · onbegrensd’ standaard aan. De visuele KNMI-reeksen en HARMONIE-overlay gebruiken dan `src/wind-potential.mjs`: dezelfde ashoogte-/seizoens-/zogcorrectie en een kubische referentiecurve, zonder bovengrens op nominaal vermogen of uitschakelwind. Dit is een scenario in MW-equivalent, niet het leverbare vermogen van de bestaande turbines. Voor Beabuorren is dit expliciet een generieke kubische scenariocurve en geen extrapolatie van de gecertificeerde fabrikantcurve. De formule en referentiewindsnelheden staan op de pagina.

De bronpunten en API-resultaten blijven ongewijzigd; alleen kopieën voor de grafiek worden omgerekend. Productiebalken, dagtotalen, energie-/elektrolyserberekeningen en uur-CSV blijven het bestaande begrensde model gebruiken. In de tienminuten-CSV is het modeltype expliciet en blijft de energiecel leeg bij theoretisch potentieel. De MW-as begint bij 44 MW en groeit op basis van alle zichtbare reeksen. De schakelaar herstelt de begrensde weergave.


### Historische HARMONIE-runs

Op de windparkpagina’s kun je in de MW-weergave een datum en modeluur in Nederlandse tijd kiezen; de pagina rekent dit om naar het UTC-modeluur van KNMI (bij de overgang naar wintertijd telt het eerste 02:00, een uur dat door de zomertijd niet bestaat wordt geweigerd). Alle tijden op de parkpagina’s, ook berekentijden en de run van gisteravond, staan in Nederlandse tijd. De oranje lijn toont uitsluitend die oorspronkelijke modelrun binnen de Nederlandse grafiekdag, zonder terugval op een andere run. Bij eerdere grafiekdagen wordt standaard 18 UTC van de vorige dag gekozen, 19:00 of 20:00 Nederlandse tijd (begrensd tot de archiefstart). KNMI vermeldt P1-archiefdekking vanaf 8 januari 2026. Ontbrekende bestanden geven een melding; er worden geen actuele voorspellingen of metingen voor in de plaats gezet.

De server valideert dat de run niet in de toekomst ligt en binnen de modelhorizon van de grafiekdag valt, verifieert de GRIB-initialisatietijd tegen de selectie, en leest tot 23/24/25 uurpunten afhankelijk van de Nederlandse kalenderdag. Historische runs worden niet als verouderde actuele forecasts verborgen. De cache is per key, run en grafiekdag, met maximaal twintig items en een dag bewaartijd voor geslaagde historische aanvragen. Dit is geen duurzaam eigen archief. De exacte oorspronkelijke publicatie-/beschikbaarheidstijd is onbekend; de selectie is geen volledige toets op wat destijds op een beslismoment beschikbaar was.

### Voorspellingsvenster in de grafiek

HARMONIE wordt op de parkpagina’s pas opgehaald na een expliciete aanvraag. Vanaf het laatste bekende KNMI-/productiepunt tot het einde van de dag staat in de MW-grafiek een wazig venster met een aanvraagknop. Het venster toont geen verzonnen verloop: geen datapunten, geen invloed op asschaal, export of berekeningen. Bij succesvolle zichtbare HARMONIE-punten verdwijnt het venster. Tijdens laden blijft de knop herkenbaar; fouten en verouderde runs kunnen opnieuw worden opgevraagd. De HARMONIE-selectieschakelaar blijft geldig. Historische runs worden via de uitklapbare runkeuze aangevraagd.


### Overzichtelijke windparkpagina’s

De daggrafiek begint met een korte uitleg van productie, windaanbod en HARMONIE. De eenheid en het theoretische scenario zijn direct te kiezen; stationsvergelijking, formules, historische modeluren en downloads zijn gegroepeerd in uitklapbare onderdelen. De voorspellingsknop heet ‘Toon voorspelling’, met behoud van de bestaande branding en het wazige aanvraagvenster. Dagcijfers blijven over het hele park gaan; de grafiek vermeldt het gekozen parkaandeel. De berekeningen en bronnen zijn ongewijzigd.

### HARMONIE P1 en P2b kiezen

Bij de HARMONIE-verwachting op de parkpagina staat een modelkeuze. P1 blijft de
standaard. P2b gebruikt dezelfde beveiligde `KNMI_OPEN_DATA_API_KEY`-binding, een
eigen datasetendpoint en aparte cache. De pagina legt het verschil uit tussen
stationsmetingen, de deterministische P1-run en het P2b-ensembleproduct.

De P2b-lijn toont één beschikbaar lid uit één bestand: de eerste windveldidentiteit
(producerend centrum, proces en lokale GRIB1-extensie). Velden met een andere
identiteit worden overgeslagen; tegenstrijdige dubbele velden worden geweigerd.
Dit is geen selectie van controlelid 0, ensemblegemiddelde of onzekerheidsband.
Beide keuzes gebruiken in deze app wind op 10 meter, gevolgd door de hoogtevertaling
en turbineberekening van de KNMI-curve; de hogere modelniveaus worden niet benut. De P1-bestanden
bevatten u en v ook op 50, 100, 200 en 300 m (gecontroleerd op run 2026-10-22 00 UTC); zie
`docs/databronnen.md`. Hoogtevertaling: dezelfde methode als de KNMI-wind (`forecastFactor` in
`src/knmi.mjs`). Standaard is dat de WINS50-tabel voor hetzelfde park en dezelfde Nederlandse
kalendermaand. Roosterwind ligt al bij het park, dus HARMONIE krijgt alleen de WINS50-hoogtetoename
op de parklocatie (`schering`, Σ v_as / Σ v_10); de stationsfactor F bevat ook het verschil tussen
station en park. Voor Fryslân in oktober is dat 1,221 tegenover F = 1,511 voor de stations. Met
de oude methode (`hoogte=alpha`) krijgen beide dezelfde α. `/api/harmonie` geeft per park `heightFactor` terug.
P2b-runs ouder dan 72 uur worden vooraf geweigerd; P1 behoudt het bestaande archief.
API: `/api/harmonie?model=p2b`; onbekende modelnamen krijgen HTTP 400.

### Vooraf verwerkte HARMONIE-voorspellingen

De parkpagina’s lezen uitsluitend kleine, blijvend opgeslagen
R2-snapshots via `/api/harmonie`. Een snapshot bevat de beschikbare horizon van
één modelrun met de twee roosterlocaties. De gekozen turbine-instellingen worden
pas op die opgeslagen windsnelheden toegepast, zodat alle instellingen dezelfde
bronverwerking delen. Elke run blijft onder zijn model en UTC-uitgiftetijd
bewaard. Dagfilters gebruiken Europe/Amsterdam, inclusief zomer-/wintertijd.
Ontbrekende historische runs worden bij een expliciete aanvraag eenmaal uit het
KNMI-archief verwerkt en blijvend opgeslagen, met beide locaties en de volledige
horizon. Volgende aanvragen lezen alleen de opslag. Een oudere run vervangt
nooit de nieuwere actuele voorspelling.

Een gekoppelde cloudtaak controleert ieder uur om vijf minuten over het uur
(Europe/Amsterdam) beide modellen via
`POST /api/internal/harmonie/update?model=p1` (en `p2b`). Een reeds opgeslagen
run wordt overgeslagen. Een nieuwe TAR wordt eenmaal gestreamd en gevalideerd;
alleen een aaneengesloten horizon van minstens 48 uren vanaf het modeluur wordt
gepubliceerd. Een mislukte verwerking laat de vorige voorspelling intact;
verouderde verwachtingen blijven als verouderd gemarkeerd.

De writer staat los van de bezoekerslogin. De taak verkrijgt bij iedere uitvoering
Site-serviceaccess met Sites `get_site` en stuurt deze alleen naar deze Site in
`OAI-Sites-Authorization`. `scripts/update-harmonie.mjs` ontvangt via stdin
`{"url":"https://mijnwindpark.nl","serviceToken":"<runtime token>"}` en leidt
in geheugen een afzonderlijke writer-credential af: SHA-256 van
`harmonie-writer-v1:` gevolgd door het servicetoken. De server bewaart uitsluitend
de SHA-256 van deze afgeleide credential als geheime runtimevariabele
`FORECAST_WRITER_SHA256`. Geen credential staat in broncode, bestanden of logs.
Bij rotatie van Site-serviceaccess moet deze hash opnieuw worden ingesteld.
De bestaande geheime `KNMI_OPEN_DATA_API_KEY` blijft alleen server-side.

De taak moet de gepushte Site-broncode openen, het script met `node --use-env-proxy` uitvoeren met actuele
serviceaccess via verborgen stdin, en beide modelresultaten controleren op
`verifiedRun === run`. De update leest de duurzame opslag na iedere verwerking
terug. Bij fouten later opnieuw proberen; nooit leegmaken of voorbeelddata
publiceren. Hiervoor is geen nieuwe Site-publicatie nodig.

Productiecontrole: P1-run 2026-10-22T11:00Z met 61 uren opgeslagen en
teruggelezen; een tweede controle sloeg de download over. P2b heeft momenteel
conflicterende velden voor dezelfde lididentiteit en wordt veilig afgewezen
(`HARMONIE_MEMBER_CONFLICT`); er is hiervoor nog geen snapshot gepubliceerd.
De uurtaak controleert beide modellen opnieuw. De planner staat maximaal één
uitvoering per uur toe.

### Modelpaneel naast de parkgrafiek

Vanaf 1500 px staan de bestaande modelinstellingen rechts van het dagoverzicht,
standaard uitgeklapt en met eigen scrollruimte. Op kleinere schermen blijft het
paneel inklapbaar onder de grafiek. Invoer blijft een concept totdat Model
bijwerken wordt gebruikt; een statusmelding maakt dit zichtbaar. De uitleg
toont de hoogteformule (WINS50-factor F, of in de oude methode de actieve seizoensafhankelijke alfa), windreductie door zog,
turbinecurve en parkaandeel, met het onderscheid tussen begrensd vermogen en
het standaard ingeschakelde onbegrensde scenario. Het KNMI-station verandert
niet het vaste HARMONIE-roosterpunt. Alle parameters zijn ook bij Beabuorren
zichtbaar; start- en nominale wind gelden daar alleen voor het theoretische
scenario. De volgorde startwind < nominale wind < uitschakelwind wordt bij
toepassen gevalideerd.


### GitHub-import 23 oktober 2026

De wijzigingen tot en met `73565c8` uit `windpark-fryslan` zijn samengevoegd met de recentere Sites-bron. De Atlas-vergelijking en modelversie 11 waren daar al aanwezig. KNMI gebruikt standaard het gemiddelde van Houtribdijk en Stavoren met de WINS50-factor per maand. HARMONIE gebruikt inmiddels dezelfde WINS50-tabel, met de hoogtetoename op de parklocatie in plaats van de stationsfactor (zie HARMONIE P1 en P2b kiezen). De bestaande R2-binding, HARMONIE-archieven en modelzijbalk blijven behouden.


## Actieve turbinecurve Fryslân

De begrensde KNMI- en HARMONIE-berekeningen gebruiken de gedigitaliseerde
SWT-DD-130-curve bij 4,3 MW / 107 dB. De parkpagina start met dit model. De
jaarreeksen 2022–2025 voor elektrolyse zijn opnieuw uit de opgeslagen wind berekend.
De grens 28,01 m/s is een technische bereikgrens, geen bevestigde uitschakeling.
Zie [bron, omzetting en beperkingen](docs/curves/README.md).

## Atlas

Openbare kaart op `atlas.mijnwindpark.nl` (buiten de sitepoort; de rest is 404). Code in `src/atlas/`: `client.mjs` (MapLibre, PDOK BRT-achtergrond, Kadastrale Kaart vanaf zoom 16, Locatieserver, BRK OGC API), `server.mjs` (teaser, profiel, tellingen, windparkpagina's en LCOH; met kernel en economics gebundeld in de worker, nooit in de browser) en `windparken.geojson` (© OpenStreetMap-bijdragers; plaatsnamen © Kadaster/PDOK). Kop, menu en voettekst zijn die van de hele site (zie *Openbare site*); de server zet de kop met het zoekveld op de plek van `<!--KOP-->` in `page.html`. Bovenaan elke pagina staat de balk ‘Conceptwebsite’. Het verkoopplan erachter staat in [`docs/sales/atlas.md`](docs/sales/atlas.md).

- **Uitleg en legenda:** bij het eerste bezoek (zonder gedeelde link) toont het paneel *Zo werkt de kaart*: drie stappen en wat de bolletjes, de grijze parken, de KNMI-stations en het groene gebied betekenen. Na sluiten onthoudt de browser dat (`localStorage`, sleutel `mwp-kaart-uitleg`; zonder opslag komt de uitleg gewoon terug). De knop *Hoe werkt de kaart?* opent hem altijd weer; met een gekozen perceel heet de knop in de uitleg *Terug naar je keuze*.
- **Versies:** stijl en script hebben `?v=` met `ASSET_VERSION` uit `server.mjs` (ook in `page.html`); de kaartgegevens `?v=plaats1`. Verhoog beide na een wijziging, anders gebruiken browsers een uur lang een oude kopie.

- **Routes:** `GET /`, `/atlas.js`, `/atlas.css`, `/windparken.geojson`, `/api/atlas/stations`, `/api/atlas/teaser`, `/windparken`, `/windpark/<id>-<slug>`, `/robots.txt`, `/sitemap.xml`; `POST /api/atlas/event`, `/api/atlas/profiel` en `/api/atlas/lcoh`.
- **Geen kostprijs in het openbare deel.** De LCOH verschijnt alleen na Alt+klik op het logo en het sitewachtwoord (`SITE_PASSWORD`, max. 5 pogingen/min per IP). Het locatieprofiel en de windparkpagina's tonen geen €/kg.
- **Deelbare link:** het adres houdt de keuze bij: `?p=<lat>,<lon>&w=<park-id's>` (perceel en windparken), `?park=<id>` (omgekeerde route) en `?bron=<campagne>` (bijvoorbeeld `adviseur-x`). Een gedeelde link opent dezelfde keuze. De knop ‘Kopieer link naar deze keuze’ zet het adres op het klembord.
- **Knop naar de Waterstofscan:** `https://mijnwindpark.nl/waterstofscan?bron=atlas&locatie=…&vermogen=…#aanvraag` (met campagne: `bron=atlas-<campagne>`). `/waterstofscan` zet bron, locatie en vermogen in verborgen velden en toont de locatie boven de toelichting.
- **Tellingen zonder cookies:** de browser stuurt alleen de naam van een stap (`kaart`, `gedeeld`, `perceel`, `park`, `link`, `cta`; `profiel` telt de server) naar `POST /api/atlas/event`, max. 60 per minuut per IP. De worker telt per dag in R2 `atlas/v1/events/<JJJJ-MM-DD>.json`, met lezen-ophogen-schrijven. Bij gelijktijdige klikken kan een telling verloren gaan; de cijfers zijn dus indicatief. `/leads` toont de totalen over 7 en 30 dagen.
- **Locatieprofiel:** `POST /api/atlas/profiel` (eigen herkomst, max. 5 per uur per IP, zelfde controle als het formulier via `parseLead`) bewaart een aanvraag met `bron: atlas-profiel`, locatie en vermogen in `leads/v1/`. Het geeft terug: de gekozen parken, de vollasturen van het opgetelde aanbod (één windjaar, referentieturbine) en het percentiel. Het percentiel is het aandeel van de te kiezen windparken met minder vollasturen; elk park telt één keer, met de vollasturen van zijn KNMI-station. De vollasturen per station worden per worker-instantie één keer berekend (ongeveer 11 ms per station). Met een ingevuld lokveld komt er wel een profiel, maar wordt niets bewaard. In de browser is het profiel af te drukken; de afdrukstijl toont alleen het paneel.
- **Hubcheck** (alleen in de browser, zonder kosten): elektrolyservermogen standaard de helft van het gekozen windvermogen, begrensd op 2,5–25 MW. Daarbij controles op de bandbreedte van de hubregeling (interessepeiling RVO, april 2025) en op het windvermogen, een punt om zelf te toetsen (mobiliteit) en een link naar de capaciteitskaart van de netbeheerders.
- **Omgekeerde route:** een blauw windpark zonder gekozen perceel geeft ‘Zoek een locatie bij dit park’. De kaart toont dan een cirkel van 5 km, en het park staat al aangevinkt zodra je een perceel kiest.
- **Niet indexeren in de conceptfase:** `ATLAS_INDEXABLE` in `src/atlas/server.mjs` staat op `false`. Elke response krijgt dan `X-Robots-Tag: noindex, nofollow` en `/robots.txt` is `Disallow: /`. Met `true` gaan `robots.txt` (alles behalve `/api/`) en de verwijzing naar `/sitemap.xml` open.
- **Pagina per windpark:** server-side, zonder scripts, met `/sitemap.xml` (geïndexeerd pas met `ATLAS_INDEXABLE`). Alleen parken met een vermogen en een echte naam krijgen een pagina, en alleen parken op de kaart (304 van 720); OSM-namen als ‘Windturbines (3)’, ‘WT’ of namen die op ‘-’ eindigen niet, en ook niet de windparken die OSM in het Caribisch deel van het Koninkrijk tot NL rekent. Een verkeerde slug geeft 301 naar de canonieke. Elke pagina heeft een kruimelpad (Windparken › provincie), de ligging als plaats, gemeente en provincie, de windparken binnen 20 km, en links naar `/?park=<id>`, naar de Waterstofscan (`bron=windparkpagina`, met park en plaats in `locatie`) en naar het park in OpenStreetMap om fouten te melden. Controleer steekproefsgewijs of namen en vermogens kloppen.
- **Windparken (`/windparken`):** per provincie, op alfabet, met een sprongmenu; de parken op zee staan als laatste groep, ingeklapt. Binnen een groep sorteert de lijst op het eigen deel van de naam (‘Windpark Zuidwal’ bij de Z). Elke regel toont plaats en vermogen, zodat parken met dezelfde naam (‘EAZ Wind’) te onderscheiden zijn. Zoeken gaat met `?q=` (een gewoon formulier, ook zonder scripts; daarom staat in de CSP van de Atlas `form-action 'self'`): zonder hoofdletters en accenten, op naam, plaats, gemeente en provincie, en elk woord moet voorkomen.
- **Plaatsnamen:** `plaats`, `gemeente` en `provincie` per park in `windparken.geojson` komen uit de PDOK Locatieserver: `node scripts/atlas-data.mjs plaatsen` (draait ook na `windparken`). Ligt een park meer dan 500 m buiten elke gemeente, dan is de provincie `Noordzee` en de plaats de dichtstbijzijnde aan de kust. De browser krijgt alleen `plaats` (in de pop-ups en de parkenlijst in het paneel); gemeente en provincie gebruikt alleen de server.

Data eenmalig vooraf: `node scripts/atlas-data.mjs wind --upload` (KNMI-uurwind 2025 naar R2 `atlas/v1/wind-2025/`), `node scripts/atlas-data.mjs windparken` (Overpass; andere server via `OVERPASS_URL`) en `node scripts/atlas-data.mjs plaatsen` (PDOK; ongeveer een minuut).

## Onbalans (ENTSO-E Transparency Platform)

Vergelijken toont voor de windjaren 2024 en 2025 wat extra afnemen bij een negatieve onbalansprijs oplevert: draait een module en is de prijs van het kwartier negatief, dan gaat hij naar vollast met netstroom. De kern legt dat vast als toevoeging (`result.onbalans`) die de simulatie zelf niet verandert; `src/electrolyser-imbalance.mjs` trekt de netkosten en belasting uit de algemene aannames eraf en geeft per jaar de opbrengst, de extra waterstof en de LCOH met en zonder onbalans. In de tabel staat elk jaar in zijn eigen kolom; de kolom Gemiddelde toont het gemiddelde van de jaren met prijzen (LCOH uit de opgetelde kosten en waterstof van die jaren), niet van alle windjaren. De inzichtkaart toont één jaar tegelijk, standaard het laatste, met een knop per jaar. Het is een bovengrens: de prijs is pas achteraf zeker.

De prijzen komen van het ENTSO-E Transparency Platform (Imbalance Prices [17.1.G], documentType A85), per biedzone en per kwartier: de prijs voor wie kort staat (categorie A05). Voor Nederland is dat kwartier voor kwartier dezelfde prijs als TenneT's Settlement Prices ‘Price Shortage’ (gecontroleerd voor 2024 en 2025, 0 verschillen). Bestanden in `src/opsplitsing/data/`: `onbalans-<jaar>.json` voor Nederland (zoals voorheen) en `onbalans-<zone>-<jaar>.json` voor BE, DE, FR, DK1 en DK2.

| Zone | Netbeheerder | Opmerking |
|---|---|---|
| NL | TenneT | |
| BE | Elia | |
| DE | Duitse netbeheerders (reBAP) | |
| FR | RTE | |
| DK1, DK2 | Energinet | Grote Belt als grens (lengte 10,95° E); tot de overstap uurprijzen, per kwartier herhaald; ontbreekt A05, dan A04 (eenprijssysteem). 2025 mist ca. 10 % (6–30 januari en losse kwartieren in april–mei staan niet op ENTSO-E) |
| LU | (geen eigen prijs op ENTSO-E) | Duitse prijzen als benadering: zelfde biedzone DE-LU |

Projectstudio: de zone volgt het land van de elektrolyserlocatie (`land`, uit het omgekeerd zoeken; anders het land van het eerste park met vermogen, anders NL), zie `projectZone` in `src/studio/project.mjs`. Buiten Nederland staat de zone in de parkkeuze (`supplyConfig().onbalans`), zodat de rekencache per zone apart is; Bolsward en andere Nederlandse projecten houden hun profiel. Op mijnwindpark.nl blijft het Nederland.

Bijwerken of een jaar toevoegen: `ENTSOE_TOKEN=… node scripts/update-onbalans.mjs <jaar>` (Nederland), `--zone BE` voor één zone of `--alle` voor alle zones (12 verzoeken per zone; het platform is traag, reken op enkele minuten per zone). Daarna het jaar opnemen in `IMBALANCE_YEARS`. De sleutel (security token van transparency.entsoe.eu, ook als `transparency` in de omgeving) is alleen voor dit script nodig, niet voor de site. Tests: `tests/onbalans-entsoe.test.mjs`.
