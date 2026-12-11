# Trainyze mobilapp – läge och hur man fortsätter

Senast uppdaterad 2026-11-28. Gäller grenen **`feature/mobilapp`**, som är en sidogren.
**Ingenting här är live**: `main` och produktionen på G3 står på `f737d5f`.

## Mål

Trainyze delas i två delar mot samma API (`garmin_server.py`):

- **Webbsidan** på `/`: `public/index.html`, `public/app.js`, `public/styles.css`. Den rörs inte av appjobbet.
- **Mobilappen (PWA)** på `/app/`: `public/app/`. Den installeras på iPhone via Safari → Dela →
  *Lägg till på hemskärmen* och utvecklas för sig, med sikte på "världens bästa träningsapp".

## Så kom vi hit (commits på grenen, äldst först)

| Commit | Vad |
|---|---|
| `29fb888` | `/app/`-route i backend, eget manifest (scope `/app/`), dev-server och iPhone-simulator. Den första appen var en omskrivning. |
| `f4c5fd6` | AGENTS.md beskriver de två frontendarna. |
| `920900f` | Simulatorn: fönstret är bara en telefon och skalas för att rymmas på en 1280×800-skärm. |
| `a7e54ec` | **Appen ersattes med en exakt kopia av webbsidan som körs i produktion** (`f737d5f`). `app.js`, `styles.css` och `ambient-fibers.js` var byte-identiska, `index.html` skilde bara i manifestlänken. Omskrivningen finns kvar i historiken (`29fb888`). |
| `3f4ed9f` | **Fyra flikar** i bottenmenyn, bara omstrukturering. |
| `9b53fec` | **Anpassad för flera användare**: personliga funktioner flyttade till Profil, inget hårdkodat "Hugo". |
| `f593783` | Simulatorn kan visa **riktig data direkt från G3** (`--g3`). |

## Appens struktur nu

Bottenmenyn (Codex, 2026-11-28): **Start · Löpning · Styrka · Hälsa**. Profil och inställningar
nås från profilknappen uppe till höger, och loggan uppe till vänster är bara ett märke.
Startsidan har ingen undermeny (Idag · Morgon · Översikt togs bort 2026-11-28). Morgon öppnas
fortfarande av morgonnotisen, och Översikt (`overview`) finns kvar som sida men saknar länk.

| Flik | Sida | Innehåll |
|---|---|---|
| **Start** | `home` | Den nya startsidan med rutor, dagens pass och Mot målet. Rutorna leder till `night`, `trainingstatus`, `stress` och `prognosis`. |
| **Löpning** | `running` | **Sedan 2026-12-07 (gren `app/planbyggare`):** överst kortet "Din plan" (`planbyggare.js`), sedan veckan som en dagslista uppifrån och ner (`kalender.js`), "+ Lägg till pass" och därefter km-grafen. Se "Planbyggaren" nedan. Tidigare: överst en stapelgraf med löpta km per vecka de senaste tio veckorna (`lopning.js`, `runKm` från `/api/intensity?weeks=10`, snittlinje över de nio hela veckorna; ett tryck öppnar Intensitet). Sedan 2026-12-02 i stället för rutorna Veckan · 80/20 · Form · VDOT. Under den veckoremsan och "Hur det går" med samma rader som på Styrka (klasserna `sy-how-*`): Senaste passet (tempo på tid i rörelse, öppnar passet), 80/20, Form, Tempon (VDOT och tröskelfart), Säsongsplan (`window.seasonPlanNow()` i `plan-rum.js`, öppnar `planroom`) och Prognos (öppnar `prognosis`). Plan, Fysiologi, Intensitet och Utveckling (`upcoming`, `physiology`, `intensity`, `analysis`) markerar den här fliken. |
| **Styrka** | `strength-tab` | Styrkeutvecklingen, nästa styrkepass och "Hur det går" (`styrka.js`). Se nedan. |
| **Hälsa** | `health-tab` | Tom än så länge. Läget, Sömn, Känningar och Vanor markerar fliken. |

- Flik ↔ sida-kartan finns i `NAV_SECTION` i `public/app/app.js`. Underflikarna är `.subnav`-rader i `public/app/index.html`.
- Laddningen följer sidan i `goto()`: Profil laddar labbtest och tempon. Kropp-sidorna laddas via `window.loadBody`/`loadHabits` i `kropp.js`.
- Admin-saker visas bara för admin (`isAdmin`). Hälsningen använder inloggad användare.
- Hittills har vi **bara strukturerat om, inga nya funktioner**. Användaren har uttryckligen bett om det.

## Utveckla och testa på laptopen

Repo: `~/trainyze` (laptop). Det kräver bara Python 3 och Node, ingen Postgres eller venv.

| Starta | Data |
|---|---|
| Programmenyn **Trainyze iPhone (data från G3)**, eller `node tools/iphone-sim.mjs --g3` | Riktig data direkt från Trainyze på G3, port 3000, via Tailscale `100.82.234.62` och annars LAN `192.168.1.195`. **Rekommenderat.** |
| **Trainyze iPhone (data via trainyze.com)**, eller `--prod` | Riktig data via internet |
| **Trainyze iPhone**, eller utan flagga | Påhittad data. Många kort blir tomma eftersom testdatan byggdes för den första appen. |

- Alla riktiga lägen är **skrivskyddade**. Bara inloggning och utloggning släpps igenom, och coachfrågor
  stoppas också eftersom de kan flytta pass. `--skriv` tillåter ändringar.
- Man loggar in en gång. Kakan sparas i simulatorns Chrome-profil `~/.cache/trainyze-iphone/` i upp till 30 dagar.
- Simulatorn: iPhone 15 Pro, 393×852. Innehållet ligger under statusfältet precis som en hemskärmsapp
  utan `viewport-fit=cover`, och statusfältet har sidans `theme-color`. Den har touch-emulering och
  iPhone-UA via DevTools-protokollet och laddar om när en fil sparas. Verktygsfältet visas när musen
  når fönstrets överkant.
- Dev-servern (`tools/dev_shell.py`, port 3100) skickar samma CSP som produktionen, utom
  `frame-ancestors 'self'`.
- VS Code-uppgifter finns i `.vscode/tasks.json`. Det är samma verktyg i VS Code som i programmenyn.
- Fallgrop: VS Code är en snap. Chrome som startas därifrån kraschar på GNOME-schemat ("antialiasing").
  `iphone-sim.mjs` rensar därför snap-sökvägar ur miljön innan Chrome startas.

## Beta på telefonen (utan att röra trainyze.com)

Sedan 2026-11-28 kör G3 en beta av `feature/mobilapp` vid sidan av produktionen:

| | |
|---|---|
| Adress | **https://g3.tail91d6c1.ts.net:8444/app/**, bara inom tailnet (Tailscale måste vara på i telefonen) |
| Kod | `~/trainyze-beta` på G3, gren `feature/mobilapp` |
| Tjänst | `systemctl --user status trainyze-beta.service`, port 3010, bara 127.0.0.1 |
| HTTPS | `tailscale serve --https=8444` → 127.0.0.1:3010 (av: `tailscale serve --https=8444 off`) |
| Data | Samma databas och Garmin-inloggning som produktionen. `.env` är en kopia med `PORT=3010`, `BIND_HOST=127.0.0.1` och **`BACKGROUND_JOBS=false`**, så att synk, notiser och MQTT bara körs av produktionen. |

Installera: öppna adressen i Safari → Dela → *Lägg till på hemskärmen* → öppna appen → logga in →
Profil → Notiser → *Slå på notiser*. Morgonnotisen skickas av produktionens server (som står på
`main`); appens service worker öppnar ändå morgonvyn.

Uppdatera betan efter nya commits på `feature/mobilapp`:

```bash
ssh g3 'cd ~/trainyze-beta && git pull --ff-only && systemctl --user restart trainyze-beta.service'
```

## Tester

Hela sviten (633 tester, varav 7 för appen i `tests/test_mobile_app.py`) körs på G3 i en
tillfällig klon med produktionens venv, så att produktionen inte rörs:

```bash
ssh g3 'T=/tmp/tz-test; rm -rf $T; git clone -q ~/traning-dashbord $T && cd $T &&
  git fetch -q git@github.com-traning-dashbord:HugoErixon/traning-dashbord.git feature/mobilapp &&
  git checkout -q FETCH_HEAD && ~/traning-dashbord/venv/bin/python -m unittest discover -s tests 2>&1 | tail -3;
  cd / && rm -rf $T'
```

## Att veta innan man fortsätter

- **Inget går live utan att användaren säger till.** Live-flödet: slå ihop `feature/mobilapp` →
  `main`, sedan på G3 `git pull --ff-only` och `sudo systemctl restart dashboard.service`. Därefter
  öppnar man trainyze.com/app/ i Safari → Lägg till på hemskärmen.
- Appen är en *fork* av webbsidan från `f737d5f`. Ändringar på webbsidan följer inte med automatiskt, och tvärtom.
- CSP blockerar inline-skript, så temaskriptet i `index.html` körs aldrig, varken i produktion eller i simulatorn.
- På laptopen finns git-identiteten bara satt för det här repot (`HugoErixon@users.noreply.github.com`).

## Nästa steg (förslag)

1. Gå igenom varje flik med riktig data i simulatorn och notera vad som känns fel på mobil.
2. Bestämma vad som ska bli **nytt** i appen. Hittills har vi bara strukturerat om.
3. När appen är bättre än webbens mobilvy: driftsätt `/app/` och installera den på iPhone 15 Pro.

## Startsidan och topbaren (2026-11-28)
Koden ligger i `public/app/start.js` och `start.css`. Den gamla Idag-vyn finns kvar i
`index.html` inuti `<div class="home-legacy" hidden>` så att delar kan flyttas in igen.
- **Fyra rutor:** sömnpoäng (`/api/health`), CNS (`/api/today.readiness`, zoner <45/45–69/70+),
  träningsstatus och dagens stress (Garmins dagssnitt, 0–25 vila, 26–50 låg, 51–75 medel,
  76+ hög). Alla fyra öppnar egna korta sidor
  (`start-detalj.js`):
  - **CNS** (`page-cns`): talet i en mätare med zonerna, dagens besked, de fyra delarna
    (HRV 40 %, sömnpoäng 30 %, klockans beredskap 20 %, låg stress 10 %) med poängen var och en
    bidrar med, och gränserna 70+/45–69/0–44.
    Kortet **Över tid** har två lägen och läser `GET /api/health/cns-history?days=14`. CNS sparas inte per
    dag, så servern räknar om varje dag ur `health_history` och passen med samma modell som dagens tal
    (`recovery_model.cns_history`), och dagens punkt tas ur hälsocachen.
    - **7 d** (förval): morgonens CNS dag för dag med veckodagar, och passdagarnas avdrag som streck ned
      till dagens slutliga tal. Jämförelsen mot veckan innan använder de sju dagarna före.
    - **24 h**: svarets `today` (`recovery_model.cns_intraday`). Morgonens tal från uppvaknandet
      (`sleep.endGMT`), och under varje pass sluttar kurvan ned till nivån efter passet. Avdraget räknas
      på dagens samlade TL dittills med samma formel (`workout_penalty`), så sista steget är talet överst.
      Efter "nu" fortsätter en streckad linje: CNS om du inte tränar mer.
    Zonerna ligger som band bakom, och ett tryck i grafen visar dagen eller klockslaget.
  - **Sömn i natt** (`page-night`): poäng, tid och sovtider, sömnstadier mot mål (djup 15–25 %,
    REM 20–25 %), HRV, vilopuls och Body Battery mot 7 dagar, och de senaste 14 nätterna mot
    7,5 h.
  - **Stress** (`page-stress`): dagväljaren (‹ dag ›, upp till 30 dagar bakåt, som Sömn) styr hela
    sidan. Dagssnitt och högsta mot ditt normala (medel ± 1 sd av dagarna före), och kortet med
    lägena **24 h** (den dagens kurva per kvart och tid per nivå) och **7 d** (dagssnitten fram till
    och med dagen, med ditt normala skuggat). I dag kommer från `health.stress.day`; en tidigare dag
    från `GET /api/health/day/<dag>/stress`, som räknar dygnskurvan med samma `stress_model` ur den
    dagens puls, steg och HRV från Garmin (utan Garmin bara dagssnittet). Body Battery bara i dag.
  - **Träningsstatus** (`page-trainingstatus`): Codex kort med signalerna och alla lägen förklarade.
- **Mot målet** (`page-prognosis`, `prognos.js`): öppnas från prognoskortet. Prognosen stort med
  spann och förändring på 4 veckor, målet (kvar, per km, veckor), en mätare över hur stor del av
  glappet sedan 90 dagar som är stängd, din förbättringstakt mot den takt som behövs, en graf som
  man drar fingret över (distans och period går att välja), alla fyra distanser, underlaget som
  etiketter, loppen som kontroll och Ändra mål (`PUT /api/race-target`, tröskelpulsen lämnas
  orörd). Lite text: siffrorna och grafen ska tala för sig själva. Garmins jämförelse visas inte.
- **Träningsstatus** (Codex, `training_status.py`, `/api/training-status`,
  `public/app/training-status.js`): den regelbaserade motsvarigheten till klockans
  träningsstatus. Den jämför belastningen senaste veckan mot vecka 3–6 bakåt,
  konditionstrenden (egen prognos, annars tröskelfart eller VO₂max) och HRV/vilopuls mot
  baslinjen. Lägen: produktiv, bibehåller, återhämtning, formtopp, ansträngd, oproduktiv,
  tappad form, mycket hög belastning, ökad belastning och samlar underlag. Rutan visar läget
  och öppnar sidan Träningsstatus.
- **Regler för alla agenter** om startsidan finns i `docs/PARALLELLT.md`, under
  "Startsidan och topbaren".
- **Dagens pass** (`/api/today.session`, eller dagens genomförda aktivitet). Ett tryck öppnar
  passdetaljerna (`openPlanSessionDetails`) eller aktiviteten.
- **Mot målet:** Trainyzes egen prognos för måldistansen (`/api/race-predictor`), med mål,
  glapp, trenden på 4 veckor och en graf över 90 dagar. Garmins jämförelse visas inte här.
  Ett tryck leder till Översikt.
- **Topbaren:** ladda om all data (`refreshData()`) och profil, uppe till höger. På alla sidor
  utom startsidan ersätts loggan av en tillbaka-knapp. Stegen sparas i `start.js`, eftersom
  `goto()` inte använder webbläsarhistoriken.

## Träning-fliken (overhaul 2026-11-28)
Undersidorna är Plan, Fysiologi, Intensitet, Styrka och Utveckling. Allt är regelbaserat.
- **Plan:** fas-kort, veckorna från planmotorn (`training_engine.py`) och regelkontroller
  enligt Daniels och Seiler. Knappen "Lägg in i kalendern" anropar
  `POST /api/training-plan/apply`, som bara ersätter planerade pass, från och med nästa
  vecka om man inte väljer annat.
- **Fysiologi:** VDOT, zoner med tempo och puls (sub-tröskel enligt norska modellen),
  loppekvivalenter, målglapp, VDOT-trend och passbanken (`/api/physiology`,
  `/api/training-library`).
- **Intensitet:** 80/20 per vecka från Garmins pulszoner, och CTL/ATL/TSB från
  `activityTrainingLoad` (`/api/intensity`, beräknat i `training_load.py`).
- **Koden** ligger i `public/app/traning.js` och `traning.css`. Bakgrunden och forskningen
  finns i `docs/OVERHAUL.md`.
- **Simulatorn mot betans nyaste server:** `node tools/iphone-sim.mjs --beta`.

## Flytta pass (premium, 2026-11-30)

Tryck på ett planerat pass (kalendern, veckokortet eller startsidan). Under datumet finns
**Flytta passet**: en rad med de kommande 14 dagarna. Ett tryck på en dag visar hur planen anpassar sig
(`POST /api/plan/<id>/move` med `dryRun`), och **Flytta** sparar exakt det. Reglerna står i
`plan_adjust.py` och i `AGENTS.md`. Utan premium visas ett låst kort; spärren sitter i servern (402).
I mockläget (`node tools/iphone-sim.mjs` utan flagga) fungerar flytten mot påhittad data.
Betan behöver `PREMIUM_FOR_ALL=true` i `~/trainyze-beta/.env` för att alla testare ska ha funktionen.

## Varvdetalj (2026-11-30)

Tryck på ett varv i passdetaljens varvtabell. En ruta visar varvets tid, distans, tempo, snabbaste tempo,
snitt- och maxpuls, kadens, effekt och höjd, och grafer för just det varvet. Längst ner finns föregående och
nästa varv. Mer om hur varvet klipps ut ur mätserien står i `AGENTS.md`.

## Snabb data (2026-11-30)

`public/app/snabbdata.js` visar senast hämtade data direkt när en sida öppnas eller appen laddas om, och
hämtar ny data i bakgrunden. Ikonen för att ladda om i topbaren snurrar medan det pågår. Om datan har ändrats
ritas sidan om. Cachen finns per användare i webbläsarens Cache Storage och töms vid utloggning.
Undantag och regler står i `AGENTS.md`.

## Ta bort pass (2026-11-30, ingår för alla)

`public/app/tabort.js` lägger **Ta bort passet** längst ner i två rutor. Inget tas bort förrän man
har bekräftat.
- **Planpass** (passets detaljruta): `DELETE /api/plan/<id>` tar bort raden ur planen, oavsett status.
  Ett genomfört planpass försvinner ur planen, men aktiviteten finns kvar.
- **Genomfört pass** (passdetaljen): `DELETE /api/activities/<id>` tar bort passet ur Trainyze, inte ur
  Garmin eller Strava. Id:t sparas i `deleted_activities`, och `ingest_activities()` och
  `/api/activities` hoppar över det, så att nästa synk inte lägger in passet igen. Planpass som
  bedömts mot passet blir planerade igen, eller missade om dagen har passerat. Omdömet i
  `session_verdicts` och passets cache tas bort.

## Egna passnamn (2026-12-02)

En penna vid rubriken i passvyn (`passnamn.js`, `passnamn.css`, prefix `pn-`) gör rubriken till ett textfält.
`PUT /api/activities/<id>/name` sparar namnet i cache `activity-names:v1` ({"<activityId>": namn}, `activity_names.py`);
tomt namn återställer Garmins. `GET /api/activities` och passvyn lägger det egna namnet över `activityName`/`name`
och behåller Garmins i `originalName`. Garmin och `activities.raw` rörs inte, så synken kan inte skriva över namnet,
och produktionen (som delar databas med betan) ignorerar nyckeln. Bara Garminpass; Strava-passen ligger inte i
databasen. Coachens prompter använder fortfarande Garmins namn. Mock i `dev_shell` (även en enkel passvy).

## Bandets fart per varv (2026-12-02)

Kortet "Ange bandets fart" i passvyn för löpbandspass (`activityTreadmillCard` i `app.js`, `PUT /api/activities/<id>/treadmill`,
`treadmill.py`) var en tabell där km/h-fältet krympte till ett par pixlar på telefonen. Nu är det en lista med en rad per
varv: varv, tid och puls, ett eget fartfält (km/h eller tempo "4:00") och tempot, uträknat medan man skriver. Ståvila
(< 50 m) är en smal grå rad utan fält. "Fyll i" fyller fortfarande alla tomma fält med samma fart. Varv med angiven
bandfart räknas nu också med i `race_predictor` (ej ifyllda varv och ståvila utelämnas) och uppdaterar loppprognosen
när man sparar.

## Lägg till pass själv (2026-12-02, ingår för alla)

Knappen "+ Lägg till pass" under veckoremsan på Löpning och överst i kalendern öppnar en ruta (`nytt-pass.js`,
`nytt-pass.css`, prefix `np-`, `window.openAddSession(datum?)`, knappar med `data-np-open`/`data-np-date`).
Ett textfält tolkar t.ex. "i morgon 8k easy", "lör 18 km långpass", "6x1000 tisdag 10 km" (regler på svenska och
engelska, ingen AI) och fyller i knapparna för dag (14 dagar), sort och km, som också går att välja direkt.
`POST /api/plan/sessions` (`plan_add.py`) lägger till ett planerat pass bredvid det som redan finns den dagen:
sort → planens `type` och en rubrik som `classify_session` känner igen ("Lugnt 8 km", "Tröskel 10 km"), och
detaljen får tempot ur VDOT-zonerna. Bara i dag och upp till tolv veckor framåt. Mock i `dev_shell`.

## Planbyggaren (2026-12-07, gren `app/planbyggare`)

Hugos önskan: ta bort den nuvarande planen, och om man inte har någon plan ska det finnas en knapp på
Löpning där man väljer en plan och Trainyze bygger den. Användaren bestämmer dagar, långpassdag och vilka
dagar som passar för kvalitet; Trainyze säger vad målet kräver ("halvmara på 1:22 kräver runt 70 km/vecka
på toppen, minst två kvalitetspass med progression, volymen byggs sakta") utan att nämna källorna.

- **Kortet "Din plan"** (`#lp-plan`, `planbyggare.js`/`.css`): utan plan "Ingen plan än" och knappen
  "Skapa min plan". Med plan: loppet, veckor kvar, fasremsan, fas och veckans km, knapparna Hela säsongen ·
  Ändra planen · papperskorg (frågar först). Ta bort = `DELETE /api/plan-builder`: alla planerade pass från
  i dag och framåt och valen. Genomförda pass, målet och säsongsramen ligger kvar.
- **Sidan `planbuilder`**, fyra steg: Mål (distans, måltid, loppdag, namn) → Dagar (löpdagar, långpassdag) →
  Kvalitet (1–3 pass, vilka dagar, tröskel + intervaller eller norsk tröskel) → Planen (vad som krävs, ditt
  läge, toppvolym med − / +, sammanfattning, "Bygg planen").
- **Servern:** `plan_builder.py` (ren). `requirements()` ger toppvolym ur en tabell mot målets VDOT per distans
  (HM 1:22 ≈ 70 km), vad som hinns med ≤ 10 %/vecka och var 4:e vecka lättare (tak bas × 1,6 som
  `season_plan`), kvalitetspass (1 för nybörjare/låg volym, annars 2), långpassets tak och en bedömning av målet
  mot dagens VDOT (~0,15 VDOT/vecka är realistiskt). Valen sparas i cache `plan-setup:v1` och går före
  löparprofilen och upplägget i `_training_preview()`; `training_engine.build_week(quality_days=…)` lägger bara
  kvalitet på de valda dagarna. `POST /api/plan-builder/build` sparar `race-target:v1`, valen och upplägget,
  bygger om säsongen med toppvolymen och skriver de fyra första veckorna (`_write_training_weeks`,
  `clear_future=True`). `GET /api/plan-builder`, `POST /api/plan-builder/check` (bara kraven, sparar inget).
- **Veckokortet** är en dagslista: varje pass ett kort med typfärg till vänster (lugnt grönt, kvalitet gult,
  långpass turkos, styrka blått) och läget till höger; vilodagar en smal rad; i dag markerad; överst km mot planen.
  Den gamla remsan med sju rutor är borta.
- **Mockläget** (`tools/dev_shell.py`) har hela flödet: börjar med den påhittade planen, "Ta bort" tömmer den
  och "Bygg planen" fyller kalendern med motorns pass för valen.
- Tester: `tests/test_plan_builder.py` och planbyggartesterna i `tests/test_training_api.py`.

## Språk och översättningar

- `/app/` serveras på engelska som standard. Svenska går att välja under
  **Settings → Language**. Valet sparas i `trainyze_app_language` per enhet och appinstallation.
- Befintlig svensk källtext fungerar som nyckel i `public/app/locales/en.json`.
  Ändra källtext och engelsk motsvarighet samtidigt. Svensk källtext i `index.html`
  översätts när Flask eller den lokala utvecklingsservern serverar sidan.
- Använd `appText('Spara')` för text och `appMarkup` som tagg för HTML-mallar
  med text. Etiketter som interpoleras i markup översätts med `appText` innan de
  HTML-escapas. För den taggade mallen `` appText`Vecka ${week}` `` är katalogens nyckel `Vecka {0}`
  och det engelska värdet `Week {0}`. Lokalisera datum och tal med `appLocale`.
- Mobilappen skickar `X-Trainyze-Language` med sina API-anrop. Lokalisera därför
  systemgenererad text i `app_language.py` när den levereras till appen.
  Behåll koder, lagrade värden, träningsnamn från importer och användarnas fritext i original.
  Webbplatsen på `/` använder sitt befintliga språk.
- Kontrollera båda språken i simulatorn. Kör `python -m unittest tests.test_mobile_app`
  för att verifiera standardvalet, svenska via cookie, manifestet och språkvalet i API:t.

## Matlogg i den lokala simulatorn

Öppna **Hälsa → Kost** i den befintliga simulatorn. Matloggen sparas per konto i webbläsaren.
Streckkoder läses från en bild eller skrivs in. Uppslag skickar produktkoden till Open Food Facts.
Matbilder analyseras av utvecklingsservern på datorn. Välj ett av förslagen och kontrollera portionens vikt.
För varianter utan typvärden kan näringsvärden fyllas i manuellt.

Bildfunktionerna använder Pillow, NumPy, ZXing-C++ och ONNX Runtime. På en dator där de saknas installerar du dem
för samma Python som kör utvecklingsservern eller i matloggens lokala cache:

```bash
python3 -m pip install --target "${XDG_CACHE_HOME:-$HOME/.cache}/trainyze-nutrition/python" \
  pillow numpy zxing-cpp==3.2.0.post1 onnxruntime==1.32.0
```

Food-101-modellen hämtas första gången ett matfoto analyseras och sparas i samma cache. Förhandsvisningen
aktiveras av utvecklingsservern på loopback och kan provas med simulatorn ansluten till betans övriga, skrivskyddade API.

## Styrka-fliken (`styrka.js`, `styrka.css`, 2026-12-01)

- **Styrkeutveckling** överst, ett kort i prognoskortets stil (`st-goal`), 3 eller 6 månader (förval 6).
  Talet är `index` i `/api/strength/overview` (`strength_overview.strength_index`): varje lyft med minst två
  pass med vikt i perioden jämförs med sitt eget första e1RM, och veckans värde är **medianen** av lyftens
  senaste kvot, så att en övning som bytt variant inte drar med sig allt. Under kurvan visas tre lyft
  (knäböj, marklyft och bänkpress när de finns) med e1RM och förändringen i perioden.
- **Nästa styrkepass** öppnar `page-stpass`: övningarna (set × reps och vikt, inga motiveringar), Pass A/B
  att välja mellan och knappen "Logga passet" (`data-action="st-start-program"`, app.js). Loggningen
  (`#st-log`, app.js) flyttade hit från den gamla styrkesidan. När loggningen har en övning fälls listan
  ihop (`#sy-pass[data-started]`). `goto('stpass')` kör `loadStrengthPage()` som den gamla sidan.
- **Hur det går**: en rad per rum: veckan (gjort mot mål), senaste passet, volym 4 veckor och rekord.
- Veckans program (`page-stprogram`) visar bara dosen, utan motiveringar per övning.
