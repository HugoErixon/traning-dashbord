# Klockoberoende datakontrakt för Trainyze (miniminivå: Apple Watch)

Detta dokument styr **allt nytt som byggs i mobilappen (`/app/`) och i backend**.
Trainyze ska fungera lika bra oavsett vilken klocka eller datakälla användaren har
(Apple Watch, Garmin, Polar, Coros, Suunto, Samsung Galaxy Watch, WHOOP/Oura,
Intervals.icu, Strava eller filimport).

## Grundregel

**Allt nytt ska bygga på universell rådata som finns på en vanlig Apple Watch (eller motsvarande).**
Inga nya funktioner, beräkningar, poäng eller vyer får vara beroende av
tillverkarspecifika/Garmin-beräknade nyckeltal.

---

## 1. Tillåten rådata att bygga på (miniminivå: Apple Watch)

### Träningspass (aktiviteter)
- **Tid & metadata:** start- och sluttid (`startTimeLocal`), varaktighet (`duration` / `elapsedDuration`), sporttyp (`activityType.typeKey`).
- **Rörelse & GPS:** distans (`distance`), GPS-spår / rutt, varv/splits (tid, distans, fart/tempo), höjdmeter (`elevationGain`).
- **Puls:** snittpuls (`averageHR`), maxpuls (`maxHR`), pulskurva / varvpuls.
- **Övrigt standard:** kadens (`averageCadence`), aktiva kalorier (`calories`).
- *Valfritt utan krav:* löpeffekt i watt (`avgPower`), manuellt angiven löpbandshastighet (`treadmill.py`).

### Sömn
- **Sömnlängd:** total sömntid (`totalSec` / `sleep_hours`).
- **Sömntider:** läggtid och uppvakningstid (`sleep_start`, `sleep_end`).
- **Sömnstadier (när det finns):** djup (`deepPct`), REM (`remPct`), lätt (`lightPct`), vaken (`awakePct`). *Beräkningar måste alltid ha fallback till enbart sömnlängd om stadier saknas (t.ex. vissa synkar via Intervals.icu).*

### Hjärta & återhämtning
- **Vilopuls:** nattens/dagens vilopuls (`resting_hr`).
- **HRV:** nattlig eller morgon-HRV (`hrv_avg`), samt valfri nattserie (`hrvReadings`) när den finns.
- **Dygnspuls i vila:** löpande pulsmätningar under dygnet (t.ex. var 2–15 min) när klockan ger det.

### Vardagsrörelse
- **Steg:** steg per dag (`steps`) och per intervall (t.ex. 15 min) när klockan ger det.
- **Aktivitetsenergi / rörelseminuter:** aktiva kalorier (`caloriesActive`) och träningstid.

### Valfria hälsosensorer *(får visas som information, aldrig krav i kärnmodeller)*
- Andningsfrekvens (`respiration`)
- Syremättnad (`spo2`)
- Handleds-/hudtemperatur (t.ex. Apple Watch / Oura)

### Användarens egen data i Trainyze
- Löparprofil (ålder, maxpuls, vilopuls, mål, egna pulszoner, föredragna träningsdagar)
- Styrkelogg (övningar, set, reps, kg, RIR)
- Känningar/smärta (`niggles`), labbtest (`lab_tests`), Google Kalender, morgonincheckning.

---

## 2. Förbjudna tillverkarspecifika mått i nya funktioner

Använd **inte** följande Garmin/Firstbeat-beräknade värden som indata i nya funktioner eller modeller:

- `Body Battery` (`bodyBattery`, `bodyBatteryImpact`)
- `Training Readiness` (`get_training_readiness`, `readiness.score`)
- Garmins stresspoäng och stresskurva (`get_stress_data`, `stressValuesArray`)
- Garmins sömnpoäng (`sleepScores.overall.value`)
- Garmins HRV-status och baslinjeintervall (`hrv.status`, `balancedLow`, `balancedUpper`, `lowUpper`, `hrv_component`)
- Garmins aktivitetsbelastning & träningsstatus (`activityTrainingLoad`, `chronicLoad`, `acuteLoad`, `get_training_status`)
- Garmins `Training Effect` (`aerobicTrainingEffect`, `anaerobicTrainingEffect`)
- Garmins färdigräknade pulszonstider (`hrTimeInZone_1..5`) — räkna hellre från pulskurva/varvpuls + användarens egna zoner
- Garmins uppskattade laktattröskel (`get_lactate_threshold`), `VO₂max` (`get_max_metrics`), `Endurance Score`, `Hill Score`, `Race Predictor` (`get_race_predictions`) och `gradeAdjustedSpeed`.

---

## 3. Trainyzes egna klockoberoende motorer (använd dessa)

Alla agenter ska bygga vidare på våra egna modeller som bara använder rådatan i avsnitt 1:

| Område | Modul & funktion | Indata |
|---|---|---|
| **Training Load (TL)** | `training_load.py` (`compute_activity_load`) | Varaktighet, snittpuls, maxpuls, sport, 28d vilopulsbaslinje |
| **Stress (0–100 + kurva)** | `stress_model.py` (`compute_intraday_stress`, `compute_daily_stress_series`) | Dygnspuls, steg/intervall, passtider, HRV, vilopuls, sömn, rå TRIMP |
| **Sömnpoäng (0–100)** | `recovery_model.py` (`compute_sleep_score`) | Sömnlängd, sömnstadier, nattlig HRV, vilopuls, läggtid |
| **CNS-poäng (0–100)** | `recovery_model.py` (`compute_cns`) | HRV, egen sömnpoäng, vilopuls minus avdrag från dagens TL |
| **Löpprognos & VDOT** | `race_predictor.py`, `vdot.py` | Varvfart, varvpuls, loppresultat, egna tröskelvärden/labbtest |
| **Träningsstatus & Plan** | `training_status.py`, `training_engine.py` | Egen TL, egen prognos, HRV, vilopuls, löparprofil |

---

## 4. Två konstruktionsregler för alla agenter

1. **Alltid relativ HRV, aldrig absoluta ms-gränser:**
   Apple Watch rapporterar HRV som **SDNN**, medan Garmin, Polar, Samsung och WHOOP rapporterar **RMSSD**. Siffrorna i millisekunder går därför inte att jämföra rakt av mellan klockor. Jämför alltid `ln(HRV)` mot användarens egen rullande **28-dagarsbaslinje** (z-poäng eller procent av eget snitt).
2. **Graceful degradation (vackert bortfall):**
   Saknar användarens klocka en valfri råsignal (t.ex. dygnspuls var 2:e minut, 15-minuterssteg eller sömnstadier) ska den signalen viktas bort eller falla tillbaka på vår dagliga modell — aldrig visa tomma kort, nollor eller krascher.
