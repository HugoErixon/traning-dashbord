# Trainyze för Android (Capacitor)

Ett Android-skal runt mobilappen. Skalet laddar **https://trainyze.com/app/** i en WebView
(`server.url` i `capacitor.config.json`). Den webbapp som körs är alltså den som är live på
trainyze.com, inte grenen `feature/mobilapp`. När `feature/mobilapp` går live syns den i
Android-appen utan att appen behöver byggas om.

Senare blir skalet bryggan till **Health Connect**, via en Capacitor-plugin. Plugins som
läggs till kräver en ny APK, men vanliga webbändringar gör det inte.

## Vad skalet gör

- Laddar trainyze.com/app/. Inloggningen sker med vanliga cookies, eftersom sidan och API:t
  har samma ursprung.
- Flyttar in WebViewen från status- och navigationsfältet (Android 15+ ritar alltid kant
  till kant, och sidan saknar `viewport-fit=cover`). Fälten får sidans `theme-color`:
  `#F2F6FC` i ljust läge och `#0A1220` i mörkt (`MainActivity.java`).
- Visar `www/offline.html` när servern inte går att nå.
- Webbpush fungerar inte i Androids WebView. Notiser kräver i stället Firebase Cloud
  Messaging (`@capacitor/push-notifications`), vilket är ett senare steg.

## Verktyg (en gång per dator)

Installerat i hemkatalogen, utan sudo:

- JDK 21 (Temurin) i `~/.local/jdk/jdk-21*`
- Android SDK i `~/Android/Sdk` (cmdline-tools, platform 36, build-tools, platform-tools,
  emulator)
- Node 22 räcker för Capacitor 8. Capacitor 9 kräver Node 24.

`bygg.sh` hittar JDK:n och SDK:n själv. Lägg filen `android/local.properties` med
`sdk.dir=$HOME/Android/Sdk`, eftersom git ignorerar den.

## Signeringsnyckeln

Den ligger **utanför repot**, i `~/.trainyze-android/`:

- `trainyze-release.jks`, själva nyckeln
- `keystore.properties`, med sökväg, alias och lösenord, som `app/build.gradle` läser

**Säkerhetskopiera båda filerna** till exempelvis en lösenordshanterare. Android installerar
bara en uppdatering som är signerad med samma nyckel som den installerade appen. Försvinner
nyckeln måste alla testare avinstallera och installera om. I Google Play blir den här
nyckeln *uppladdningsnyckeln*, och Google håller själva appsigneringsnyckeln (Play App Signing).

## Bygga

```bash
cd android-app
./bygg.sh        # → dist/trainyze-<versionName>-<versionCode>.apk och .aab
```

- `.apk` installeras direkt på en telefon (testare, sidladdning).
- `.aab` laddas upp till Google Play Console.

## Dela ut till en testare (utan Play)

1. Skicka `dist/trainyze-…apk` (Drive-länk, mejl, Signal).
2. Testaren öppnar filen på telefonen och tillåter *Installera okända appar* för den app
   filen öppnas i (Drive, Chrome eller Filer). Play Protect kan varna för en okänd
   utvecklare. Välj *Installera ändå*.
3. Testaren skapar ett konto i appen (Registrera dig, med e-postverifiering) och kopplar
   Garmin eller Strava under Inställningar.

## Uppdateringar

| Ändring | Vad som krävs |
|---|---|
| Webbappen (`public/app/`, servern) | Deploya till trainyze.com. Appen hämtar den nya versionen vid nästa start. |
| Skalet (plugins, behörigheter, ikoner, `MainActivity`) | Höj `versionCode` (och `versionName`) i `android/app/build.gradle`, kör `./bygg.sh` och dela ut den nya APK:n, som installeras ovanpå den gamla. I Play: ladda upp `.aab` till ett spår. |

## Testa i emulatorn

```bash
~/Android/Sdk/emulator/emulator -avd trainyze36 &          # Pixel 7, Android 16
~/Android/Sdk/platform-tools/adb install -r dist/trainyze-*.apk
~/Android/Sdk/platform-tools/adb shell cmd uimode night yes   # mörkt läge
```

Med en riktig telefon: slå på USB-felsökning och kör samma `adb install`.

## Google Play, längre fram

- Utvecklarkonto: 25 USD, en gång.
- Nya personliga konton måste ha ett **stängt test med minst 12 testare i 14 dagar** innan
  appen får publiceras öppet. Internt test (upp till 100 personer) går att använda direkt.
- Health Connect kräver en deklaration per datatyp i Play Console och en integritetspolicy
  som visas i appen.
