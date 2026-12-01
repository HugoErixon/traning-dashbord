# Planmotorn 2.0: en hel plan utan AI

Skrivet 2026-11-30 på laptopen. Det här är en förstudie, ingen kod är ändrad.
Hugos önskan: en planmotor som bygger löppass och styrkepass, tar hänsyn till
träningsbelastning (TL), ökar veckans km i sund takt och planerar hela vägen
till målet. Den ska vara regelbaserad, utan AI, och utformad för att löparen
ska hålla sig skadefri.

## 1. Det som redan finns

| Del | Fil | Vad den gör |
|---|---|---|
| Säsongsram | `season_plan.py` | Räknar faserna baklänges från loppet (bas, specifik, skärpning, nedtrappning, lopp). Volymen ökar linjärt från en fryst bas till en topp. Var 4:e vecka är en avlastningsvecka (−22 %). Julen är lite lättare. Långpasset växer till ett tak (HM 21 km). |
| Veckobyggare | `training_engine.py` | Fyller ramen med pass dag för dag. Tempon kommer från VDOT och passbanken följer norska modellen och Daniels. Daniels tak per pass, 80/20-fördelning, högst tre hårda dagar med 48 h mellan, långpass ≤ 30 % och ≤ 150 min. Styrkan läggs på hårda dagar. `check_week()` visar vilka regler veckan följer. |
| Styrkeprogram | `strength_program.py` | Har pass A och B med vikter från loggen. Det anpassas efter fas och skavanker. |
| Belastning | `training_load.py` | Räknar egen TRIMP per aktivitet samt CTL/ATL/TSB (42/7 d). Allt är klockoberoende. |
| Dagsjustering | `adaptive_plan.py` | Gör ett förslag per dag utifrån HRV, sömn, känsla, sjukdom och smärta. Skriver aldrig själv. |
| Träningsstatus | `training_status.py` | Räknar belastning 7 d mot 28 d samt formtrend, HRV och vilopuls. |
| Skavanker | `niggles.py` | Aktiva skavanker stryker styrkeövningar. |

Grunden är alltså bra. Det som saknas är det som håller löparen skadefri **när
verkligheten avviker från planen**.

## 2. Luckorna

1. **Volymen styrs bara av den frysta ramen, aldrig av vad som faktiskt blev sprunget.**
   Säg att Hugo missar två veckor (sjuk, lumpen, jul). Då ligger nästa veckas mål kvar på
   rampen, kanske 40 % över de senaste veckornas verkliga km. Ingen regel begränsar
   ökningen från *faktisk* volym.
2. **Långpasset växer mot taket utan att jämföras med det längsta passet nyligen.**
   Det tydligaste skadefyndet de senaste åren gäller just enskilda pass (se 3.1).
3. **TL används inte i planeringen.** `training_load` räknar belastning bakåt, men
   planerade pass har ingen beräknad belastning. Därför kan motorn inte säga "den här
   veckan blir 1,6 × din vanliga belastning". Annan träning som hockey och domaruppdrag
   syns i TL men inte i km.
4. **Ingen rullande omplanering.** Planen byggs 1–4 veckor framåt och skrivs in. Missade
   eller extra pass, skavanker och form ändrar inte nästa vecka automatiskt.
5. **Bara mål med lopp.** Utan lopp i `race-target:v1` finns ingen plan, till exempel för
   målen "kom igång", "springa 5 km utan att gå" eller "bygga bas". Nybörjare får samma
   upplägg som andra, bara med färre kvalitetspass. Det finns ingen gå-spring, ingen
   3:1-cykel och inget läge för att komma tillbaka efter uppehåll eller skada.
6. **Ingen rimlighetsbedömning.** Om målet kräver mer än tiden tillåter med säker ökning
   säger motorn inte det i förväg.
7. **Styrkan är en etikett i veckan**, inte ett pass med eget innehåll och egen belastning.
   Det finns ingen plyometrisk progression (hopp) och ingen plan för nybörjare som saknar logg.

## 3. Vad forskningen säger om skadefri uppbyggnad

### 3.1 Enskilda pass väger tyngst (Frandsen m.fl., BJSM 2025)
Studien följde 5 200 löpare med Garmin i 18 månader (Garmin-RUNSAFE). Det som hängde ihop
med överbelastningsskador var att **ett enskilt pass blev längre än det längsta passet de
senaste 30 dagarna**:

| Längre än längsta passet senaste 30 d | Risk (HR) |
|---|---|
| ≤ 10 % (referens) | 1,0 |
| > 10–30 % | 1,64 |
| > 30–100 % | 1,52 |
| > 100 % | 2,28 |

Kvoten vecka mot vecka gav **inget** samband i samma material. Studien är observationell
och författarna kallar idén ett förslag som behöver valideras, men den är den största
GPS-studien som finns och den går direkt att göra till en regel.

### 3.2 Veckans ökning: "10 %-regeln" är försiktig, inte magisk
- Nielsen m.fl. 2014 (JOSPT) följde 874 nybörjare i ett år. De som ökade mer än 30 % över
  två veckor fick fler skador av distans (knä, hälsena, löparknä) än de som ökade under
  10 %. Det samlade skademåttet var dock inte signifikant (HR 1,59, p = 0,07).
  Författarna rekommenderar att hålla ökningen under 30 % på två veckor.
- Buist m.fl. 2008 (RCT, nybörjare): ett schema som följde 10 %-regeln gav inte färre
  skador än ett snabbare.
- Damsted m.fl. (översikt): ingen skillnad mellan 10 % och 24 % snittökning per vecka.

Slutsatsen är att 10 % per vecka är en rimlig och säker standard, men inte en gräns som ska
tvinga fram onödigt långsam uppbyggnad vid låg volym. 10 % av 15 km är bara 1,5 km.

### 3.3 ACWR och TL: använd som skyddsräcke, inte som styrning
Kvoten mellan akut och kronisk belastning (Gabbett, "0,8–1,3") är omstridd. Impellizzeri
m.fl. 2020–2021 visar att kvoten skapar statistiska artefakter och att den akuta
belastningen ensam förklarar lika mycket. Tidskonstanter med EWMA (Williams m.fl.) är
bättre än rullande medelvärden men löser inte grundproblemet. Därför används TL bara för
att varna och sätta tak när belastningen sticker iväg mot ens egen vana. Den används inte
för att räkna fram planen.

### 3.4 Belastning mot kapacitet (Bertelsen m.fl. 2017)
En skada uppstår när belastningen i ett pass överstiger vävnadens kapacitet just då.
Kapaciteten byggs långsamt och sjunker vid uppehåll, sjukdom och dålig sömn. Det
motiverar tre saker: avlastningsveckor, att sänka planen efter uppehåll och att ta
hänsyn till dagsform (det sista finns redan i `adaptive_plan`).

### 3.5 Styrka minskar skador
Lauersen m.fl. 2014 (BJSM, metaanalys) fann att styrketräning ungefär halverade
överbelastningsskador, medan stretching inte gav någon effekt. Tung styrka förbättrar
också löpekonomin (Rønnestad och Mujika 2014, står redan i motorn). Två pass per vecka i
uppbyggnad och ett underhållspass nära loppet är väl underbyggt.

### 3.6 Intensitet
80/20 (Seiler), högst två till tre hårda dagar och tröskel i drag (norska modellen) finns
redan. Nybörjare får hög risk om både volym och intensitet höjs samtidigt (Nielsen m.fl.,
progressionsstudie 2018). Därför höjs bara en sak åt gången: volym eller intensitet.

## 4. Förslaget: kapacitetsankrad plan i tre lager

```
 Mål (lopp eller tillstånd) ──► 1. SÄSONG    faser, toppvolym, rimlighet
                                   │
 Faktisk träning (km, TL) ──────► 2. VECKA     ram ∩ skyddsräcken → pass + styrka
                                   │
 Dagsform, skavanker, missat ───► 3. JUSTERING omplanering varje måndag + dagsförslag
```

### 4.1 Säsong (bygger vidare på `season_plan.py`)
- Rampen räknas som i dag, men toppen väljs också så att den **går att nå** med
  skyddsräckena i 4.2 från dagens faktiska volym. Annars säger planen det direkt:
  "Med säker ökning når du 48 km/vecka, inte 60, före loppet."
- Avlastningscykel efter nivå: 3:1 för nybörjare (och för den som haft skada senaste
  halvåret), annars 4:1.
- **Mål utan lopp:** `goal: 'base' | 'start' | 'return'` ger en löpande ram utan
  nedtrappning: bygg till en vald veckovolym och håll den.
- **Nybörjarstegen:** gå-spring (till exempel 8 × 1 min spring / 1,5 min gång →
  30 min sammanhängande) styrd av minuter, inte km. Kvalitetspass först när man klarar
  30 min lugnt i 4 veckor.

### 4.2 Vecka: skyddsräcken mot faktisk träning (ny modul `load_guard.py`, ren)
Varje veckas mål blir det **lägsta** av ramens mål och följande tak:

| Regel | Standard | Källa |
|---|---|---|
| Veckans km ≤ 4-veckorssnittet × 1,10, men minst +3 km tillåtet | 10 %/vecka | Nielsen 2014, Buist 2008 |
| Två veckor i rad ≤ +20 % mot snittet | | Nielsen 2014 (< 30 % / 2 v) |
| Inget pass > 110 % av längsta passet senaste 30 dagarna | gäller långpass och kvalitetspass | Frandsen 2025 |
| Långpass ≤ 30 % av veckan och ≤ 150 min | finns redan | Daniels |
| Planerad veckobelastning (TL) ≤ 1,3 × kronisk veckobelastning, varning över 1,5 | inkl. annan idrott | Gabbett, med förbehåll (3.3) |
| Volym eller intensitet höjs, inte båda samma vecka (nybörjare och efter uppehåll) | | Nielsen 2018 |
| Efter uppehåll: 4-veckorssnittet < 50 % av basen → återkomstläge, rampen startar om från faktisk volym | | Bertelsen 2017 |

För att TL-regeln ska fungera behöver varje planerat pass en **beräknad belastning**.
Den räknas med samma TRIMP-formel som `training_load.compute_activity_load`, utifrån
passets minuter per zon och pulsandelarna i `training_engine.HR_SHARE`. Planerad och
genomförd belastning hamnar då på samma skala. Kronisk belastning tas från
`load_series()` och inkluderar hockey och domaruppdrag.

Varje regel som slår till syns i `check_week()` med en förklaring, till exempel:
"Långpasset kortades från 18 till 15,4 km: ditt längsta pass senaste 30 dagarna är 14 km."

### 4.3 Justering: rullande horisont
- **Varje måndag** (eller vid första synk efter söndag) byggs innevarande vecka och nästa
  vecka om utifrån verkligheten: faktisk volym, missade nyckelpass, aktiva skavanker och
  träningsstatus. Bara rader med `status='planned'` och `ai_note='Trainyze planmotor'`
  rörs. Egna pass och labbtest ligger kvar.
- Missat nyckelpass flyttas inte in i en full vecka. Är det tröskel prioriteras det framför
  intervaller veckan därpå, annars stryks det.
- Skavank ≥ 3 ger inga kvalitetspass eller backar och långpasset −20 %. Skavank ≥ 5
  ersätter löpning med alternativ träning, och planen säger det.
- Träningsstatus `strained`/`overreaching` gör nästa vecka till en avlastningsvecka.
- Dagsnivån ligger kvar i `adaptive_plan`. Den föreslår, Hugo bestämmer.

### 4.4 Styrka som riktiga pass
- `training_engine` lägger styrkepass som egna pass med innehåll från
  `strength_program.program()` och beräknad tid och belastning.
- Utan logg (nybörjare): kroppsvikt och lätta vikter, 2 × 30 min i uppbyggnad.
- Plyometri efter fas: pogohopp och skipping i bas, studs och språng i specifik fas,
  ingenting de sista 10 dagarna före loppet.
- Regeln "hårt hårt, lätt lätt" ligger kvar: tung styrka samma dag som kvalitet och aldrig
  dagen före långpass eller nyckelpass.

## 5. Ordningen att bygga i

1. `load_guard.py` (ren) med tester: taken i 4.2 mot faktisk historik. Börja med km-taket
   och regeln för enskilda pass, eftersom de har bäst stöd och är enklast.
2. Beräknad belastning per planerat pass och TL-regeln.
3. Koppla in skyddsräckena i `build_week()` och `check_week()`, och visa dem i appens
   Plan-vy.
4. Rimlighetsbedömning och toppvolym i `season_plan`.
5. Måndagens omplanering (jobb i schemaläggaren, skriver bara motorns egna rader).
6. Mål utan lopp, nybörjarstegen och återkomstläget.
7. Styrka och plyometri som riktiga pass.

Allt testas mot Hugos riktiga historik (simulatorn `--beta`) innan något går live.

## 6. Frågor till Hugo

- Är motorn bara för dig, eller ska nybörjare och andra användare också få planer (punkt 6
  i ordningen)?
- Ska måndagens omplanering skriva in passen direkt, eller visa ett förslag som du godkänner?
- Ska 10 %-regeln vara standard, eller vill du ha ett val mellan försiktig, normal och
  aggressiv takt?

## Källor
- Frandsen m.fl. 2025, BJSM 59(17):1203–1210, doi:10.1136/bjsports-2024-109380:
  https://pmc.ncbi.nlm.nih.gov/articles/PMC12421110
- Nielsen m.fl. 2014, JOSPT 44(10):739–747: https://core.ac.uk/display/60599525
- Impellizzeri m.fl. 2021, Sports Medicine ("What role do chronic workloads play in the ACWR?"):
  https://pmc.ncbi.nlm.nih.gov/articles/PMC7534938
- Buist m.fl. 2008 (AJSM), Damsted m.fl. (översikt), Bertelsen m.fl. 2017 (SJMSS),
  Lauersen m.fl. 2014 (BJSM), Rønnestad och Mujika 2014 (SJMSS): kända studier som inte
  slogs upp igen i dag.

## 7. Upplägg, skal och tempon som följer formen (2026-12-01, Claude)

Hugos önskan: flera upplägg att välja mellan för samma mål, ett skal för varje vecka fram till
loppet, och tempon som bara sätts för veckan man är i och följer hur de tidigare passen gick
(som Runna). Tempona utgår från **formen nu** och närmar sig målet när passen går bra. Målfarten
används bara i de loppspecifika passen nära loppet, som förut.

- **Upplägg (`plan_styles.py`, ren):** `few` Lite tid (3–4 dagar, 1 kvalitet), `classic` Två
  kvalitet (4–5 dagar, tröskel + intervaller enligt Daniels), `daily` Varje dag (6–7 dagar,
  korta lugna pass, lugna pass från 3 km), `threshold` Norsk tröskel (5–6 dagar, 3 sub-tröskel).
  Upplägget styr dagar, antal kvalitetspass och vilka. Säsongsramen (faser, km, långpass) och
  motorns skyddsräcken är desamma. Antalet kvalitetspass följer volymen (`quality_count`:
  ett pass per 15 km, 13 km för tröskel, 20 km för varje dag), så låg volym ger färre pass än
  upplägget säger. Valet sparas i cache `plan-style:v1` (`PUT /api/plan-style`, eller `style`
  till `/api/training-plan/apply`). Inget val = som förut, efter löparprofilens nivå.
- **Skalet:** `GET /api/training-plan/skeleton` ger varje vecka till loppet med dag, pass och km.
  Bara veckan man är i har tempon (`detail`, `structure`). Säsongsplanen (`plan-rum.js`) visar
  passen under varje vecka och veckan nu med tempon.
- **Tempon som följer formen (`pace_adapt.py`, ren):** utgångsläget är dagens VDOT
  (`vdot.current()`). De senaste kvalitetspassen (intervall och tröskel, högst fyra, 21 dagar)
  bedöms från `plan_sessions.execution`. Två eller fler klarade utan miss ger +0,5 VDOT (+0,8
  om de var tydligt snabbare), ett missat senaste pass ger oförändrat och två missar −0,5.
  Missade pass och pass som inte kan bedömas (löpband utan fart) räknas inte. Steget räknas
  om varje gång från de senaste tre veckorna och läggs inte på vecka för vecka, eftersom
  verklig formökning redan når VDOT via prognosen. Egna tempozoner går fortfarande före.
  `preview` och `skeleton` skickar `adapt` (`base`, `vdot`, `step`, `reason`, `sessions`).
