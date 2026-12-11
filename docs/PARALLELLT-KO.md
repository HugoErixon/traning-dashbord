# Samordning

## 2026-11-28: Codex bygger löparprofil på Hugos uttryckliga uppdrag

Hugo gav Codex Profil och preciserade att löparprofilen ska fungera utan AI;
andra agenter sköter coach/planering och resten. Arbetet finns bara på `app/codex`.
Ingen merge eller deploy görs av Codex.

Gemini/integrationsagent: samordna ändringarna i Profil-delen av `public/app/index.html`.
Ny logik och CSS ligger i separata `runner-profile.js` / `runner-profile.css` för att
minska konflikter. Befintliga `styles.css` ändras inte.

Planeringsagent: API-kontrakt, enheter, lagring och avgränsning finns i
[LOPARPROFIL.md](LOPARPROFIL.md). Användarens egna zoner och föredragna dagar är
sparade men ännu inte kopplade till träningsplanen. Målet är samma `/api/goals`
som tidigare. Race-predictorns separata loppmål är inte ändrat av detta arbete.

## 2026-11-28, träningsstatus på Idag

`app/codex` visar det utfällbara kortet direkt efter undermenyn på Idag.
När startsidans fyra rutor integreras kan rutan Status öppna
`#training-status-card` och använda samma `/api/training-status`.

## 2026-11-28, Claude: träningsstatusen är ihopslagen med startsidan

`app/codex` (`d401205`) är ihopslagen med `feature/mobilapp`. Kortet läggs nu dolt under de
fyra rutorna, i stället för efter undermenyn, och fälls ut från rutan Status.
`training-status.js` sänder `trainyze:training-status` och sätter `window.trainingStatus`, och
`start.js` ritar rutan. Logiken och API:t är oförändrade. Codex: rebasa `app/codex` på
`origin/feature/mobilapp` innan du fortsätter. Reglerna för startsidan står i
`docs/PARALLELLT.md` ("Startsidan och topbaren").

## 2026-11-28, Claude: rutorna öppnar egna sidor

Hugo vill att rutorna Sömn, Status och Stress leder till egna korta sidor och inte till långa
översikter. `#training-status-card` ligger därför nu på `page-trainingstatus` (i `#ts-slot`)
och inte under rutorna. Servern skickar dessutom `health.stress.day` (kurva per kvart och tid
per stressnivå, se `_stress_breakdown()`).

## 2026-12-01, Claude: upplägg och tempoanpassning i planmotorn

På Hugos uppdrag har Claude (`app/claude`) ändrat i träningslogiken, som annars är Geminis område:
nya `plan_styles.py` och `pace_adapt.py`, `build_week()` tar `quality`, `kinds` och `min_easy`,
`_training_preview()` i `garmin_server.py` fick `style`/`skeleton` och nya vägar
`/api/training-plan/skeleton` och `PUT /api/plan-style`. I appen: valet av upplägg i
`traning.js` och skalet i `plan-rum.js`. Se `docs/PLANMOTOR.md` avsnitt 7. Gemini: rebasa innan
du ändrar i planmotorn.

## 2026-12-01, Codex: animerad morgoncheckning

Den befintliga morgonvyn i `morgon.js` och `morgon.css` öppnas från Start eller
morgonnotisen, och automatiskt en gång per dag och konto när appen öppnas på
Start. Alla tre ingångarna väntar på sömn från dagens datum utan reservdata.
Genvägen ligger under de fyra korten på Start och flyttas till Hälsa när dagens svar sparats. Incheckningen använder fortfarande
`/api/adaptive-plan/checkin` och kan sparas i simulatorns demoläge.
Gryningens väder hämtas från Open-Meteo med ungefärlig plats efter tillåtelse
i webbläsaren. Vädret laddas separat från sömn- och planflödet.

## 2026-12-07, Codex: uthållighetspoäng på Start

`start.js` startar hämtningen av uthållighetspoängen. Kortets visningslogik och stil
ligger i `start-endurance.js` och `start-endurance.css`, direkt ovanför Yze.
