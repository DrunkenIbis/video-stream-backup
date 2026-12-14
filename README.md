# TV Stream Backup

Linux-program med grafisk brugerflade til privat offlinebackup af legitimt tilgængeligt, DRM-frit TV-indhold. Vælg episoder, kvalitet og undertekster, og gem verificerede MP4-filer lokalt eller på et allerede monteret netværksdrev.

> Brug kun programmet til indhold, du har ret til at kopiere. Login, geografiske begrænsninger, DRM og andre adgangsbegrænsninger omgås ikke. Projektet er uofficielt og ikke tilknyttet nogen TV-udbyder.

## Funktioner

- **Episodevalg:** hent kun de markerede episoder. Downloadknappen viser antal valgte.
- **Kvalitetsstyring:** bedste tilgængelige eller højst 1080p, 720p eller 480p.
- **Ingen opskalering eller videogenkodning:** video og lyd kopieres fra den valgte kilde.
- **Undertekster:** indlejret i MP4, separate UTF-8 SRT-filer eller begge dele. Ingen burn-in.
- **Læsbare filnavne:** `Serienavn S01E02 Episodetitel.mp4`, med danske tegn bevaret.
- **Verificering:** lyd/video, varighed, fuld dekodning og SHA-256 kontrolleres før en download meldes færdig.
- **Genoptagelse og kontrolleret skip:** delvise downloads bevares, og eksisterende filer kontrolleres før de springes over.
- **Filstatus:** se om episoder findes i den aktuelt valgte mappe.
- **Lokale mapper og netværksdrev:** vælg allerede monterede delinger og undermapper.
- **Hastighed og pauser:** begræns overførselshastigheden og vælg tilfældige pauser mellem episoder.
- **Mørkt eller lyst tema:** kompakte knapper, systemskrifter og gemte præferencer.

## Installation

### Krav

- Linux med grafisk desktop og Python 3.10 eller nyere.
- Python `venv`, `pip` og Tkinter.
- Komplet **FFmpeg og FFprobe**, inklusive H.264- og AAC-dekodere.
- Plads til både midlertidige downloads og færdige filer.
- Normal adgang til den understøttede TV-tjeneste.

På Debian/Ubuntu kan systemafhængighederne installeres med:

```bash
sudo apt update
sudo apt install python3 python3-venv python3-tk ffmpeg
```

På Fedora skal distributions-Pythons Tkinter-pakke og en komplet FFmpeg-udgave installeres fra betroede pakkekilder. En codec-begrænset FFmpeg kan samle filen, men fejle den obligatoriske dekodningskontrol.

Hent projektet og installer Python-afhængighederne:

```bash
git clone https://github.com/DrunkenIbis/video-stream-backup.git
cd video-stream-backup
bash install.sh
./start-gui.sh
```

Installationsscriptet opretter `.venv`, installerer de fastlagte versioner i `requirements.txt` og henter Playwright Chromium. Det ændrer ikke systemets pakkekilder. Playwright kan også kræve systembiblioteker til Chromium.

Launcheren foretrækker systemets Python/Tkinter til GUI'en for at bruge systemets skriftrendering. Downloadprocesser bruger fortsat projektets virtuelle miljø. Mangler system-Tkinter, falder GUI'en tilbage til `.venv`.

## Brug

1. Start programmet med `./start-gui.sh`.
2. Brug login-knappen, og log selv ind i browseren. Vælg profil, hvis tjenesten kræver det.
3. Indsæt et understøttet TV-link til en serie eller sæson, og klik **Vis episoder**.
4. Vælg gemmested og eventuelt mappen med dine `ffmpeg`- og `ffprobe`-programmer. Et tomt FFmpeg-felt bruger systemets `PATH`.
5. Vælg kvalitet, undertekstplacering og eventuelt hastighedsgrænse eller pauser.
6. Markér episoder med Ctrl+klik, Shift+klik eller **Markér alle**.
7. Klik **Download N valgte**. Status og log viser forløbet.

Tallet på knappen angiver valgte episoder, ikke nødvendigvis nye downloads: allerede verificerede filer kan blive sprunget over. Aktivitetsbjælken viser aktivitet, ikke en beregnet downloadprocent.

**Stop** afbryder jobbet og bevarer delvise downloads. Start samme udvalg mod samme mappe igen for at genoptage. Lukning under et aktivt job kræver bekræftelse. Undgå samtidige jobs mod samme outputmappe eller private session.

### Videokvalitet

**Højst 720p** vælger 720p, hvis den tilbydes, ellers den bedste lavere opløsning. En 480p-kilde bliver ikke opskaleret til 720p. Hvis ingen strøm med kendt højde passer under grænsen, afvises episoden i stedet for at hente en højere opløsning.

Dette er valg af en eksisterende kildestrøm, **ikke lokal nedkonvertering**. Eventuel opskalering hos udbyderen kan programmet ikke identificere.

Et nyt kvalitetsvalg ændrer ikke eksisterende filer med det samme. Ved næste job kan en markeret episode blive hentet i den nye kvalitet og erstatte den gamle MP4 efter kontrol. Tag selv en kopi, hvis begge versioner ønskes bevaret. Fejlet kvalitetsudskiftning bevarer den tidligere MP4 og verifikationsrecord.

### Undertekster

| Valg | Resultat |
|---|---|
| Indlejret | Valgbare `mov_text`-spor i MP4 |
| Separat | UTF-8 SRT ved siden af videoen |
| Begge dele | Indlejrede spor og separate SRT-filer; standard |

Kun tilbudte undertekster kan hentes. Formatering kan forenkles ved konvertering til SRT eller `mov_text`. Ekstra spor får sprogsuffiks. JSON-filer indeholder metadata og verifikation — **ikke undertekster**.

Brug afspillerens undertekstmenu til at aktivere indlejrede spor eller indlæse en separat `.srt`. Afspilleres automatiske indlæsning varierer. Programmet opfinder ikke manglende undertekster og brænder ikke tekst ind i billedet.

### Filstatus og netværksdrev

Filstatuskolonnen undersøger den valgte destinationsmappe. **Hentet · tidligere verificeret** betyder, at filens identitet, størrelse og registrerede sidefiler matcher den tidligere verifikation. Det er ikke en frisk hash- eller dekodningskontrol; ændringer med uændret størrelse kan overses. Download-/skip-forløbet udfører den fulde kontrol.

Mappevælgeren viser allerede monterede netværksdrev. Tilslut nye delinger gennem filhåndteringen eller operativsystemet først. Programmet monterer ikke drev og indsamler ikke netværkskodeord. Drevets rettigheder og understøttelse af POSIX-låsning/hardlinks kan begrænse funktionaliteten. Et afmonteret drev med en tilbageværende tom mountmappe kan ikke altid skelnes fra en almindelig tom mappe.

### Hastighed og pauser

Hastighed angives i decimale `kB/s` eller `MB/s`; `0` er ubegrænset. Grænsen gælder medieoverførslen, ikke browseren eller hele maskinens trafik.

Pauser vælges mellem et minimum og maksimum og placeres efter en nyhentet episode før næste autorisation. Ingen pause før første eller efter sidste episode, eller efter et verificeret skip. Computeren og programmet skal forblive tændt; dette er ikke en baggrundsplanlægger.

## Output

```text
downloads/
  catalog.json
  run-report.json
  episodes.m3u8
  Serienavn/
    Season 01/
      Serienavn S01E02 Episodetitel.mp4
      Serienavn S01E02 Episodetitel.srt
      Serienavn S01E02 Episodetitel.metadata.json
      Serienavn S01E02 Episodetitel.verified.json
```

SRT-filer oprettes kun, når tekster tilbydes og separat levering er valgt. Rapporten og afspilningslisten beskriver den seneste kørsel, ikke hele biblioteket. Flyt hele outputmappen samlet for at bevare relative afspilningsstier.

Eksisterende filer kan genfindes via episode-id ved titelændringer. Navnekollisioner afvises. Sikker omdøbning kræver hardlinks; et hårdt processtop under omdøbning kan efterlade dubletnavne, som skal kontrolleres før genforsøg.

## Privatliv og adgang

- Browserens lokale session ligger i `.private/` og skal behandles som en adgangsoplysning. Del den aldrig.
- GUI-præferencer og log ligger i `.gui/`.
- Downloads, sessionsdata, lokale logs, indstillinger og virtuelle miljøer holdes ude af Git.
- Indtast ikke kodeord eller engangskoder i kommandolinjeargumenter eller fejlrapporter.
- Sessionsudløb kræver nyt normalt login. Sletning af den lokale sessionsfil tilbagekalder ikke nødvendigvis sessionen hos udbyderen.

## Begrænsninger

- Programmet har en **tjenestespecifik integration**; det generiske projektnavn betyder ikke, at alle TV-tjenester eller vilkårlige videolinks understøttes.
- Kun video on demand, ikke live-TV.
- DRM og krypterede manifester afvises, inklusive HLS AES-128.
- Ingen omgåelse af login, betalingskrav, geografiske begrænsninger eller licenskontrol.
- Kataloger, hvor den komplette episodeliste ikke kan bekræftes, afvises frem for at blive behandlet som komplette.
- Ukendte eller ikke-konverterbare undertekstformater kan stoppe en episode.
- Dansk lyd foretrækkes; ukendte eller modstridende sprogangivelser kan kræve nærmere undersøgelse.
- Ændringer i tjenestens webafspiller eller API kan kræve opdateringer.
- Genoptagelse er ikke garanteret på byte-niveau, hvis udbyderen ændrer strømmen.

## Tests

Kør fra projektmappen med en komplet FFmpeg/FFprobe i `PATH`:

```bash
.venv/bin/python -m unittest discover -s tests -v
```

GUI-tests kræver en grafisk session eller virtuel skærm. Standardtests bruger lokale syntetiske mediefixtures og et bevaret offentligt katalog; de ændrer ikke eksisterende downloads. Live-adgangstests kræver særskilt tilvalg og egen session.

Tests dækker blandt andet episodevalg, kvalitetsgrænser, genoptagelse, undertekstlevering, filnavne, filstatus, overførselshastighed, processtop og GUI-præferencer. Lokale tests dokumenterer ikke adgang til en bestemt TV-udsendelse og erstatter ikke kontrol af brugerens rettigheder.
