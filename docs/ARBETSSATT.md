# Arbetssättet för mobilappen: flera agenter, en integration

Skrivet 2026-11-28 på stationären, för att fortsätta likadant på laptopen
(ThinkPad T14s, `hugo-thinkpad-t14s-gen-3`). Läs det här först, sedan `AGENTS.md`,
`docs/MOBILAPP.md` och `docs/PARALLELLT.md`.

## Arbetssättet i korthet

1. **En integrationsagent** (i dag Claude på stationären) äger `feature/mobilapp`. Den slår
   ihop de andra agenternas grenar, löser krockar, kontrollerar i simulatorn och pushar.
2. **Varje agent har ett eget område och en egen gren**, `app/<agent>`, i en egen worktree.
   Ingen agent slår ihop, driftsätter eller rör `main`.
3. **Hugo ger uppdrag i korta meningar** och tittar på resultatet i simulatorn.
   Integrationsagenten visar alltid resultatet, beskriver vad som ändrats och hur man ser det,
   och committar och pushar direkt.
4. **Allt nytt är regelbaserat.** Daniels VDOT, Seilers 80/20 och den norska tröskelmodellen.
   Inga AI-anrop, inga AI-knappar.
5. **Allt nytt är klockoberoende (`docs/DATAKONTRAKT.md`).** Bygg bara på universell rådata
   (miniminivå Apple Watch: passens tid/distans/GPS/varv/puls, sömntid/stadier, vilopuls,
   HRV och steg) — aldrig på Garmins egna poäng (Body Battery, Training Readiness, Garmins
   stress/sömnpoäng, `activityTrainingLoad` m.m.). Använd Trainyzes egna motorer.
6. **Nytt läggs i egna filer** per område. `app.js` växer inte; där ändras bara
   `NAV_SECTION` och en rad i `goto()`.
7. **Ingenting går live förrän Hugo säger "gör det live".** Betan uppdateras också bara på
   begäran.

## Vem gjorde vad den 2026-11-28

| Agent | Område i dag | Grenar och commits |
|---|---|---|
| **Claude** (stationären, integration) | Den nya startsidan: fyra rutor, dagens pass och prognoskortet. Topbaren med tillbaka, ladda om och profil. Egna sidor för CNS, Sömn, Stress, Träningsstatus och Mot målet. Stresskurvan per dygn i servern (`_stress_breakdown`). Ihopslagning av allt. | Direkt på `feature/mobilapp` |
| **Codex** | Löparprofilen i Profil. Den regelbaserade träningsstatusen (`training_status.py`, `/api/training-status`, `training-status.js`). De nya flikarna Start · Löpning · Styrka · Hälsa. Hälsa-fliken med klockans mätningar (`halsa.js`, `halsa.css`). | `app/codex`: `d401205`, `b26a372` och `fa87083`, alla ihopslagna |
| **Gemini** | Profil uppdelad i Löparprofil, Fysiologi och Inställningar. En tidig omskrivning av Kropp. | `app/gemini`: `73d5c2a` ihopslagen. `20b6b17` registrerad men inte intagen (se nedan). |

**Geminis Kropp-commit (`20b6b17`)** byggdes på morgonens gamla Kropp-sida, innan Kropp flyttades
till `kropp.js` och innan Codex ersatte Kropp med Hälsa. Den är ihopslagen med `-s ours`:
historiken visar att den är behandlad, men koden togs inte in. Idéerna i den, HRV-rutor med
minikurvor och dagbok med humör och energi, kan byggas in i Hälsa.

## Appen som den ser ut nu

- **Bottenmenyn:** Start · Löpning · Styrka · Hälsa. Löpning och Styrka är tomma sidor.
  Hälsa visar klockans mätningar: sömn, vilopuls, HRV, stress, Body Battery, andning och
  syremättnad.
- **Topbaren:** loggan, eller "‹ föregående sida" på alla sidor utom startsidan. Till höger
  finns ladda om all data och profil.
- **Startsidan:** fyra rutor (Sömn · CNS · Status · Stress), dagens pass och Mot målet.
  Varje ruta öppnar en egen kort sida. Inga långa översiktssidor.
- Detaljerna, filerna och API:erna står i `docs/MOBILAPP.md`. Reglerna för startsidan står i
  `docs/PARALLELLT.md` under "Startsidan och topbaren".

## Grenar, mappar och portar på laptopen

| Agent | Mapp | Gren | Simulatorport | Debugport |
|---|---|---|---|---|
| Integration | `~/trainyze` | `feature/mobilapp` | 3100 | 9333 |
| Claude | `~/trainyze-claude` | `app/claude` | 3101 | 9334 |
| Codex | `~/trainyze-codex` | `app/codex` | 3102 | 9335 |
| Gemini | `~/trainyze-gemini` | `app/gemini` | 3103 | 9336 |

Simulatorn väljer port och Chrome-profil efter mappnamnet. På laptopen pushar man via
SSH-nyckeln (`github.com-traning-dashbord`), inte via HTTPS.

## Kom igång på laptopen (en gång)

```bash
cd ~/trainyze && git switch feature/mobilapp && git pull --ff-only
# Agentgrenarna har redan sitt arbete i feature/mobilapp och kan därför följa med
# utan merge-commit. --ff-only gör inget om grenen har något eget som saknas.
for a in claude codex gemini; do
  (cd ~/trainyze-$a && git fetch -q && git merge --ff-only origin/feature/mobilapp)
done
```

Har en agentgren egna commits som inte är ihopslagna stoppar `--ff-only`. Slå då ihop den
grenen i `~/trainyze` först, enligt flödet nedan.

## Flödet varje gång

**1. Ge uppdrag.** Starta agenten i sin mapp och börja alltid med:

> Läs AGENTS.md, docs/ARBETSSATT.md, docs/MOBILAPP.md och docs/PARALLELLT.md. Du är
> <Claude/Codex/Gemini>, ditt område står i PARALLELLT.md. Jobba på din gren app/<namn>.
> Uppgift: …

Ge en avgränsad uppgift med tydliga filer. Två agenter ska aldrig ändra samma fil samtidigt.
Behöver en agent ändra i en annans område skriver den en rad i `docs/PARALLELLT-KO.md`.

**2. Agenten jobbar, kontrollerar och pushar.**
- Kör simulatorn i sin egen mapp: `node tools/iphone-sim.mjs --beta`.
- Tar en skärmbild för att se resultatet: `node tools/sim-shot.mjs bild.png --page <sida>`.
  Den skriver ut vilken sida som är aktiv och alla fel i konsolen.
- Committar och pushar till sin egen gren.

**3. Integrationen** (i `~/trainyze`, av Hugo eller integrationsagenten):

```bash
cd ~/trainyze && git pull --ff-only && git fetch
git log --oneline feature/mobilapp..origin/app/codex     # vad som är nytt
git merge --no-ff origin/app/codex                       # en gren i taget
# lös krockar, kör testerna, titta i simulatorn, sedan:
git push
```

Krockar uppstår nästan alltid i `NAV_SECTION` och `goto()` i `app.js`, i listan i
`_asset_version()` i `garmin_server.py` och i listan över filer i `tests/test_mobile_app.py`.
Behåll båda sidornas rader. Bygger en gren på en gammal version av något som har gjorts om
sedan dess, ta inte in den rakt av. Ta in det som fortfarande passar och skriv varför i
commiten, som med Geminis Kropp.

**4. Efter ihopslagningen** följer de andra agenterna med:
`git fetch && git rebase origin/feature/mobilapp`, aldrig `--force` på delade grenar.

## Tester

- **Små ändringar**, som att flytta en knapp, ta bort en meny eller ändra en text: kör bara
  apptesterna, `python3 -m unittest tests.test_mobile_app`, som tar under en sekund, och
  titta i simulatorn.
- **Större ändringar**, som en ny sida, ny serverlogik eller en ihopslagning av en annan agents
  gren, och alltid innan något går live: kör hela sviten,
  `python3 -m unittest discover -s tests`.
- På laptopen (Linux) går hela sviten snabbt. På Windows tar den över en halvtimme, eftersom
  varje anslutning mot den avstängda testdatabasen (`127.0.0.1:1`) väntar i cirka 4 sekunder.
  Fem tester (`test_claude_cli`, `test_morning_report`, `test_stale_night_and_plan_pinning`)
  fallerar bara på Windows.
- Testerna körs aldrig mot den riktiga databasen.

## Simulatorn

| Kommando | Data |
|---|---|
| `node tools/iphone-sim.mjs --beta` | Betan på G3, den nyaste servern. **Rekommenderat** för appjobb. |
| `node tools/iphone-sim.mjs --g3` | Produktionen på G3. |
| `node tools/iphone-sim.mjs --prod` | Via trainyze.com. |
| `node tools/iphone-sim.mjs` | Påhittad data. |

- Alla riktiga lägen är skrivskyddade. `--skriv` används bara när Hugo vill att något ändras.
- Verktygsfältet, som syns när musen når fönstrets överkant, visar vilken data som används.
  Står det fel läge kör en dev-server från tidigare kvar på porten. Stäng den och starta om.
- **Ny serverkod syns inte i simulatorn förrän betan är uppdaterad**, eftersom API-anropen går
  till G3. Det gäller till exempel `/api/training-status` och stresskurvan per dygn. Betan
  uppdateras bara när Hugo ber om det:
  `ssh g3 'cd ~/trainyze-beta && git pull --ff-only && systemctl --user restart trainyze-beta.service'`.

## Läget just nu och nästa steg

- [x] Codex Hälsa-flik (`fa87083`) är ihopslagen. Alla tre agentgrenarna är nu helt inne i
      `feature/mobilapp` och kan följa med med `--ff-only`.
- [ ] Löpning och Styrka är tomma flikar. Plan, Fysiologi, Intensitet och Utveckling
      respektive styrkesidan finns kvar och kan flyttas dit.
- [ ] Betan på G3 är inte uppdaterad med dagens arbete. Uppdatera den när Hugo vill se allt i
      telefonen.
- [ ] Inget av dagens arbete är live. `main` är orört.
- Den gamla Idag-vyn ligger dold i `index.html` (`home-legacy`). Översikt (`overview`) finns
  kvar men saknar länk.
