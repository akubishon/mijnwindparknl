// Controles bij docs/invarianten.md tegen de echte code: uitputtend waar het domein eindig is, anders een concreet tegenvoorbeeld.
// Gebruik: npm run compose && node scripts/invarianten.mjs   (python3 ≥ 3.12 voor de vergelijking met zoneinfo en round)
import {readFileSync, readdirSync} from 'node:fs';
import {execFileSync} from 'node:child_process';
import * as K from '../src/electrolyser-kernel.mjs';
import * as F from '../src/number-format.mjs';
import * as S from '../src/electrolyser-setup.mjs';
import {dayHours} from '../src/electrolyser-wind.mjs';
import {isStale} from '../src/live-reading.mjs';
import {leadKey} from '../src/leads.mjs';
import {modelOptions, windPowerModel} from '../src/knmi.mjs';

const read = f => readFileSync(new URL('../' + f, import.meta.url), 'utf8');
let wrong = 0;
const check = (name, holds, expected, detail = '') => { if (holds !== expected) wrong++; console.log(`${holds ? 'HOUDT   ' : 'WEERLEGD'} ${name}${detail ? ' · ' + detail : ''}${holds !== expected ? '   <-- ONVERWACHT' : ''}`); };
const internals = async (file, names, edit = s => s) => import('data:text/javascript;base64,' + Buffer.from(edit(read(file)) + `\nexport {${names}};`).toString('base64'));
const python = code => JSON.parse(execFileSync('python3', ['-c', code], {maxBuffer: 1 << 28, encoding: 'utf8'}));

// ---- Rekenkern
const I = await internals('src/electrolyser-kernel.mjs', 'wallToTimestamp, desired_count');
const wall = python(`import json
from datetime import datetime,timedelta
from zoneinfo import ZoneInfo
z=ZoneInfo("Europe/Amsterdam");d=datetime(1997,1,1);e=datetime(2038,1,1);o=[]
while d<e:o.append(int(d.replace(tzinfo=z).timestamp()));d+=timedelta(minutes=30)
print(json.dumps(o))`);
const wall0 = Date.UTC(1997, 0, 1) * 1000;
check('T1 kloktijd → UTC is gelijk aan zoneinfo, elk half uur van 1997 t/m 2037', wall.every((v, i) => I.wallToTimestamp(wall0 + i * 1800e6) === v), true, `${wall.length} tijdstippen`);
const rounds = python('import json\nprint(json.dumps([round(i/800,2) for i in range(400001)]))');
check('T2 pyRound2 = round(x, 2) van Python voor x = i/800, 0–500 MW (alle exacte helften)', rounds.every((v, i) => K.pyRound2(i / 800) === v), true, `${rounds.length} waarden`);

const residual = r => r.extra.verbruik_mwh_gemeten + (r.extra.onder_minimum_mwh + r.extra.boven_maximum_mwh + r.extra.overig_mwh - r.aanbod_mwh) / r.extra.schaal;
const pem = {...K.TECHNOLOGIES.pem.waarden, onderhoud_dagen: 0, storingen_per_jaar: 0}, size = 11, full = K.draw_mw(size, size, pem), min = K.draw_mw(pem.minimumlast * size, size, pem);
const small = {jaar: 2025, mw: [4 * full, 4 * full, 4 * full, 4 * min * 1.0001]}; small.t = small.mw.map((_, i) => 1735689600 + i * 600);
for (const s of Object.keys(K.STRATEGIES)) { const x = residual(K.simulate(small, 4, pem, s)); check(`K3 opname ≤ aanbod, strategie ${s}`, Math.abs(x) < 1e-6, s !== 'bijschakelen', `${x.toFixed(3)} MWh te veel in vier stappen, PEM 4 × 11 MW`); }
let worst = {x: 0};
const years = [2022, 2023, 2024, 2025].map(y => JSON.parse(read(`src/opsplitsing/data/${y}.json`)));
for (const d of years) { const r = K.simulate_with_replacements(d, 12, K.TECHNOLOGIES.alkaline.waarden, 'bijschakelen'), x = residual(r); if (x > worst.x) worst = {x, y: d.jaar, pct: 100 * x / r.extra.verbruik_mwh_gemeten}; }
check('K3 idem op de echte windjaren (12 × alkaline, bijschakelen)', worst.x < 1e-3, false, `${worst.y}: ${worst.x.toFixed(1)} MWh = ${worst.pct?.toFixed(3)} % van de opname`);

// De memo-sleutel is (afgerond aanbod, beschikbaar), maar het antwoord hangt ook af van floor(aanbod/minimum).
let order = null;
search: for (const [tech, {waarden: a}] of Object.entries(K.TECHNOLOGIES)) for (let n = 2; n <= 20; n++) { const s = 44 / n, m = K.draw_mw(a.minimumlast * s, s, a);
 for (let j = 2; j <= n; j++) for (const d of [0.001, 0.002, 0.004]) { const lo = j * m - d, hi = j * m + d; if (K.pyRound2(lo) !== K.pyRound2(hi)) continue;
  const memo = new Map(), alone = I.desired_count(hi, n, s, a, 'verdelen', new Map()); I.desired_count(lo, n, s, a, 'verdelen', memo); const after = I.desired_count(hi, n, s, a, 'verdelen', memo);
  if (alone !== after) { order = {tech, n, lo, hi, alone, after}; break search; } } }
check('K6 het gekozen aantal modules hangt niet af van eerdere tijdstappen', !order, false, order && `${order.tech}, n=${order.n}: bij ${order.hi.toFixed(4)} MW ${order.alone} modules, na ${order.lo.toFixed(4)} MW ${order.after}`);
const G = await internals('src/electrolyser-kernel.mjs', '', s => s.replace("const rounded = pyRound2(power), key = rounded + '|' + n_avail;", "const rounded = pyRound2(power), key = rounded + '|' + n_avail + '|' + fits;"));
const drift = years.map(d => { const a = K.TECHNOLOGIES.pem.waarden, x = K.simulate(d, 8, a, 'verdelen').waterstof_t, y = G.simulate(d, 8, a, 'verdelen').waterstof_t; return Math.abs(x / y - 1) * 100; });
console.log(`         effect op waterstof (PEM, 8 modules, vier jaren): hoogstens ${Math.max(...drift).toExponential(1)} %`);

const t2025 = years[3].t, busy = n => { const down = K.outages(t2025, n, 2025, K.TECHNOLOGIES.pem.waarden); let most = 0; for (let i = 0; i < t2025.length; i += 6) { let c = 0; for (const d of down) c += d[i]; most = Math.max(most, c); } return most; };
check('K7 onderhoud valt na elkaar, 7 dagen, 22 modules', busy(22) === 1, true);
check('K7 idem, 23 modules (de start springt na 150 dagen terug)', busy(23) === 1, false, `${busy(23)} tegelijk; bij 120 modules ${busy(120)}`);

// ---- Windreeksen en curves
check('D1 windjaren: tijdas strikt stijgend op tienminuten, aanbod 0 – 48,67 MW, even lang', years.every(d => d.t.length === d.mw.length && d.t.every((t, i) => t % 600 === 300 && (!i || t > d.t[i - 1])) && d.mw.every(v => v >= 0 && v <= 48.6701)), true);
const priceFiles = readdirSync(new URL('../src/opsplitsing/data/', import.meta.url)).filter(f => f.startsWith('onbalans'));
check('D2 onbalans: elk bestand heeft precies alle kwartieren van zijn jaar', priceFiles.every(f => { const d = JSON.parse(read('src/opsplitsing/data/' + f)); return d.stap === 900 && d.start === Date.UTC(d.jaar, 0, 1) / 1000 - 3600 && d.prijs.length === K.hoursInYear(d.jaar) * 4 && d.prijs.filter(p => p === null).length === d.ontbrekend; }), true, `${priceFiles.length} bestanden`);
let rising = true, within = true, wake = null;
for (const park of ['fryslan', 'beabuorren']) { const query = extra => modelOptions(new URLSearchParams({park, ...extra})), p = windPowerModel('2025-01-15', query({}), 1), free = windPowerModel('2025-01-15', query({wake: '0'}), 1), max = park === 'fryslan' ? 382.7 : 10.4; let prev = 0;
 for (let i = 0; i < 4000; i++) { const v = i / 100, x = p(v); if (v <= 23 && x < prev - 1e-9) rising = false; if (x < 0 || x > max + 1e-9) within = false; if (x > free(v) + 1e-6 && (!wake || x - free(v) > wake.gain)) wake = {park, v, gain: x - free(v), x, free: free(v)}; prev = x; } }
check('W1 parkvermogen ligt altijd tussen 0 en het parkvermogen, 0 – 40 m/s op ashoogte', within, true);
check('W1 parkvermogen stijgt met de wind tot 23 m/s (daarna daalt de Fryslân-curve bewust)', rising, true);
check('W3 zogverlies verhoogt de opbrengst nooit', !wake, false, wake && `${wake.park} bij ${wake.v} m/s op ashoogte: ${wake.x.toFixed(1)} MW met zog, ${wake.free.toFixed(1)} MW zonder`);
const dst = []; for (let y = 2020; y <= 2040; y++) for (let t = Date.UTC(y, 0, 1); t < Date.UTC(y + 1, 0, 1); t += 86400000) dst.push(dayHours(new Date(t).toISOString().slice(0, 10)));
check('W2 elke dag 2020–2040 telt 23, 24 of 25 uur, met één korte en één lange dag per jaar', dst.every(h => h >= 23 && h <= 25) && dst.filter(h => h === 23).length === 21 && dst.filter(h => h === 25).length === 21, true, `${dst.length} dagen`);

// ---- Weergave, invoer en links
let bad = 0, total = 0; for (let i = 5; i < 100000; i += 10) { total++; const n = i / 1000; if (F.formatFixed(n, 2) !== F.formatFixed(F.roundTo(n, 2), 2)) bad++; }
check('N1 getoond verschil = verschil van de getoonde waarden', bad === 0, false, `1,005 en 1 staan er als ${F.formatFixed(1.005, 2)} en ${F.formatFixed(1, 2)}, verschil ${F.shownDifference(1.005, 1, 2)}; ${bad} van ${total} waarden x,xx5 tot 100`);
check('N2 een meting zonder geldig tijdstip geldt als verouderd', isStale('onbekend'), false);
const exact = S.fillToTarget(0.2, 44), capped = S.fillToTarget(0.21, 44);
check('S1 “vul aan tot doelvermogen” geeft hooguit 200 modules', exact.modules <= S.MAX_MODULES, false, `modules van 0,2 MW: ${exact.modules}, daarna afgekeurd door resolveSetup`);
check('S1 “vul aan tot doelvermogen” haalt het doel', capped.modules * 0.21 >= 44, false, `modules van 0,21 MW: ${capped.modules} × 0,21 = ${(capped.modules * 0.21).toFixed(0)} MW van 44 MW`);
let covered = true; for (let i = 1; i <= 4000; i++) { const mw = i / 100, f = S.fillToTarget(mw, 44); if (f.modules < 200 && f.modules * mw < 44 * (1 - 1e-9)) covered = false; }
check('S1 idem zolang er minder dan 200 modules nodig zijn', covered, true, '0,01 – 40 MW');
const pool = ['a', 'b', 'c', 'd', 'e'], rnd = new K.PyRandom(1), pick = () => pool.filter(() => rnd.random() < 0.5);
let round = true, sameOrder = true;
for (let i = 0; i < 2000; i++) { const p = {type: 'x', version: 1, reference: null, setups: Array.from({length: 1 + Math.floor(rnd.random() * 5)}, (_, j) => ({modelId: 'm' + j, modules: j, waterstof_t: 1, benutting: 1, lcoh_eur_kg: null, meerprijs_eur_kw: null, koude_starts: 0, kostenoordeel: null, aannameVelden: pick()}))};
 const q = S.expandWindResult(JSON.parse(JSON.stringify(S.compactWindResult(p)))), sort = o => JSON.stringify({...o, setups: o.setups.map(s => ({...s, aannameVelden: [...s.aannameVelden].sort()}))});
 if (S.canonical(JSON.parse(sort(p))) !== S.canonical(JSON.parse(sort(q)))) round = false; if (S.canonical(p) !== S.canonical(q)) sameOrder = false; }
check('S2 compact windresultaat uitpakken geeft dezelfde inhoud terug', round, true, '2000 willekeurige gevallen');
check('S2 idem met dezelfde volgorde van de aannamevelden', sameOrder, false, 'gedeelde velden komen vooraan');
check('A1 aanvragen sorteren nieuwste eerst', [0, 1, 999, 1e12, 1.8e12, 9999999999998].every((t, i, l) => !i || leadKey(t, 'a') < leadKey(l[i - 1], 'a')), true);

// ---- Worker: sitepoort
const worker = (await import('../worker/index.js')).default, env = {SITE_PASSWORD: 'lokale-controle'}, origin = 'https://fixture.test';
const login = async next => (await worker.fetch(new Request(origin + '/auth/site', {method: 'POST', headers: {Origin: origin, 'CF-Connecting-IP': next}, body: new URLSearchParams({password: env.SITE_PASSWORD, next})}), env)).headers.get('Location');
const target = await login('/.//evil.example');
check('B1 na inloggen blijf je altijd op de eigen site', new URL(target, origin).origin === origin, false, `next=/.//evil.example → Location: ${target}`);
const visited = await (await worker.fetch(new Request(origin + '/.//evil.example'), env)).text();
check('B1 idem via een bezochte link (het adres dat de loginpagina zelf invult)', /name="next" value="\/"/.test(visited), true);
const open = new Set(['/welkom', '/waterstofscan', '/robots.txt', '/favicon.svg']), paths = [...new Set([...read('src/worker-template.mjs').matchAll(/'(\/[a-z][\w./-]*)'/g)].map(m => m[1]))].filter(p => !open.has(p));
const leaks = []; for (const p of paths) { const r = await worker.fetch(new Request(origin + p), env); if (r.status === 200 && p !== '/inloggen') leaks.push(p); }
check('B2 zonder login geeft geen enkel pad uit de worker een 200 (behalve de openbare)', !leaks.length, true, `${paths.length} paden${leaks.length ? ', lek: ' + leaks : ''}`);

console.log(wrong ? `\n${wrong} uitkomsten wijken af van docs/invarianten.md.` : '\nAlle uitkomsten zoals beschreven in docs/invarianten.md.');
process.exitCode = wrong ? 1 : 0;
