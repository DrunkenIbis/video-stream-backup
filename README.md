# TV Stream Backup

Linux-program med grafisk brugerflade til privat offlinebackup af legitimt tilgængeligt, DRM-frit TV-indhold. Vælg episoder, kvalitet og undertekster, og gem verificerede MP4-filer lokalt eller på et allerede monteret netværksdrev.

> Brug kun programmet til indhold, du har ret til at kopiere. Login, geografiske begrænsninger, DRM og andre adgangsbegrænsninger omgås ikke. Projektet er uofficielt og ikke tilknyttet nogen TV-udbyder.

## Funktioner

- **Episodevalg:** hent kun de markerede episoder. Downloadknappen viser antal valgte.
- **Direkte episodelinks:** et link til en enkelt episode viser og henter kun den episode, også ved numeriske links uden titel.
- **Program- og filmlinks:** enkeltstående titler på `/program/` vises som ét program uden opdigtede sæson-/episodenumre og gemmes som `<titel>/<titel>.mp4`.
- **Cover og baggrund:** tilbudte katalogbilleder gemmes som JPEG-sidefiler ved siden af videoen.
- **Kvalitetsstyring:** bedste tilgængelige eller højst 1080p, 720p eller 480p.
- **Ingen opskalering eller videogenkodning:** video og lyd kopieres fra den valgte kilde.
- **Alle lydsprog som standard:** tilbudte lydsprog gemmes som separate, valgbare spor, også når sproget er ukendt. Dansk er ikke et krav.
- **Undertekster:** indlejret i MP4, separate UTF-8 SRT-filer eller begge dele. Ingen burn-in.
- **Læsbare filnavne:** `Serienavn S01E02 Episodetitel.mp4`, med danske tegn bevaret.
- **Verificering:** lyd/video, varighed, fuld dekodning og SHA-256 kontrolleres før en download meldes færdig.
- **Genoptagelse og kontrolleret skip:** delvise downloads bevares, og eksisterende filer kontrolleres før de springes over.
- **Filstatus:** se om episoder findes i den aktuelt valgte mappe.
- **Lokale mapper og netværksdrev:** vælg allerede monterede delinger og undermapper.
- **Hastighed og pauser:** begræns overførselshastigheden og vælg tilfældige pauser mellem episoder.
- **Mørkt eller lyst tema:** kompakte knapper, systemskrifter og gemte præferencer.
- **Abonnementer:** overvåg TV-links med individuelle intervaller og hent nye episoder automatisk, også efter GUI'en lukkes.
- **Docker eller desktop:** samme abonnementsmotor, downloadkode og filverifikation; ingen separat downloader i containeren.

Det mørke Tkinter-tema bruger neutrale mørkegrå flader, diskrete kanter og blå primærknapper inspireret af en kompakt desktop-afspiller. Tastaturfokus og deaktiverede knapper har særskilte tilstande. Temaet kræver ikke Qt og kan fortsat skiftes til lyst med **Mørkt tema**-kontakten.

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
3. Indsæt et understøttet TV-link til en serie, sæson, episode eller et program, og klik **Vis episoder**. Et episode-/programlink giver kun den ene titel i listen.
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

### Lyd og undertekster

Lydspor hentes som standard på alle tilbudte sprog. Vælg lydspor i afspillerens lydmenu. Sprogmarkeringer kommer fra kilden; ukendt eller udenlandsk lyd ommærkes ikke til dansk. Der oprettes ikke dubletter af samme spor alene for forskellige bitrater. Manglende ekstra lydspor i en ældre backup kræver en ny kontrolleret download; den eksisterende video bevares, indtil erstatningen er verificeret.

| Valg | Resultat |
|---|---|
| Indlejret | Valgbare `mov_text`-spor i MP4 |
| Separat | UTF-8 SRT ved siden af videoen |
| Begge dele | Indlejrede spor og separate SRT-filer; standard |

Kun tilbudte undertekster kan hentes. Formatering kan forenkles ved konvertering til SRT eller `mov_text`. Ekstra spor får sprogsuffiks. JSON-filer indeholder metadata og verifikation — **ikke undertekster**.

Brug afspillerens undertekstmenu til at aktivere indlejrede spor eller indlæse en separat `.srt`. Afspilleres automatiske indlæsning varierer. Programmet opfinder ikke manglende undertekster og brænder ikke tekst ind i billedet.

### Cover og baggrund

Efter en verificeret download eller et verificeret skip hentes de billeder, der tilbydes i kataloget. De gemmes som `<videonavn>-poster.jpg` og `<videonavn>-fanart.jpg` i samme mappe som MP4-filen. Billederne indlejres ikke i videoen, og automatisk visning afhænger af din afspiller eller medieserver.

Manglende billeder opfindes ikke. Tjenesten kan bruge samme motiv til cover og baggrund eller kun tilbyde et fælles seriebillede. Eksisterende billedfiler bevares, også dine egne. Billedfejl logges særskilt og gør ikke en allerede verificeret video ugyldig. Billedhentning ændrer ikke kravene til login, geografi eller DRM-fri video.

### Filstatus og netværksdrev

Filstatuskolonnen undersøger den valgte destinationsmappe. **Hentet · tidligere verificeret** betyder, at filens identitet, størrelse og registrerede sidefiler matcher den tidligere verifikation. Det er ikke en frisk hash- eller dekodningskontrol; ændringer med uændret størrelse kan overses. Download-/skip-forløbet udfører den fulde kontrol.

Mappevælgeren viser allerede monterede netværksdrev. Tilslut nye delinger gennem filhåndteringen eller operativsystemet først. Programmet monterer ikke drev og indsamler ikke netværkskodeord. Drevets rettigheder og understøttelse af POSIX-låsning/hardlinks kan begrænse funktionaliteten. Et afmonteret drev med en tilbageværende tom mountmappe kan ikke altid skelnes fra en almindelig tom mappe.

### Hastighed og pauser

Hastighed angives i decimale `kB/s` eller `MB/s`; `0` er ubegrænset. Grænsen gælder medieoverførslen, ikke browseren eller hele maskinens trafik.

Pauser vælges mellem et minimum og maksimum og placeres efter en nyhentet episode før næste autorisation. Ingen pause før første eller efter sidste episode, eller efter et verificeret skip. Computeren skal forblive tændt. Manuelle jobs stopper ved lukning; abonnementer kører i den separate baggrundsservice.

## Abonnementer og automatisk download

1. Vælg et **eksisterende** gemmested og ønsket kvalitet/undertekster/hastighed i hovedvinduet.
2. Åbn **Abonnementer…**, indsæt TV-linket og vælg tjekinterval i minutter (1–10080).
3. Klik **Tilføj abonnement**. Indstillingerne kopieres til abonnementet; senere ændringer i hovedvinduet ændrer ikke allerede oprettede abonnementers downloadindstillinger.
4. Første **vellykkede** katalogtjek gemmer startlisten uden at hente gamle episoder. Hvis tilmeldingen sker uden netværk, er det altså først ved det første vellykkede tjek, at denne startliste fastlægges.
5. Efterfølgende tjek behandler kun episode-id'er, der ikke var på startlisten. Et mislykket download forbliver kvalificeret til næste forsøg.

**Tjek nu** fremrykker næste tjek. **Gem interval for valgt** ændrer intervallet. **Pause / genoptag** pauser eller genoptager abonnementet; et aktivt baggrundstjek afbrydes også ved pause. **Fjern abonnement** stopper overvågningen uden at slette videoer. Hovedvinduets Stop-knap gælder fortsat kun manuelle jobs.

Der køres én automatisk kontrol ad gangen pr. database. Langvarige downloads kan derfor forsinke andre abonnementers tjek; der oprettes ikke parallelle jobs for hvert overskredet interval. Eksisterende nye episoder går gennem den fælles downloadmotors fulde verifikation og springes over, når de matcher. Dette kan kræve autorisation, manifestopslag og lokal dekodning ved senere tjek, men ikke genhentning af en allerede verificeret mediestrøm. En slettet eller beskadiget fil kan blive hentet igen. Episoder fra startlisten bliver fortsat ikke hentet automatisk, selv hvis de mangler lokalt.

Gemmestedet skal eksistere og være tilgængeligt. Et ændret filsystem/device eller manglende mappe stopper tjekket frem for at oprette en erstatningsmappe på den lokale disk. En remount kan kræve nærmere kontrol; der er ikke en universel netværksdrev-identifikation.

### Desktop-baggrundsservice

GUI'en starter automatisk en separat service ved tilmelding/genoptagelse og ved åbning med aktive abonnementer. Den fortsætter, når alle programvinduer lukkes. Status vises i abonnementsvinduet; detaljer logges i `.gui/subscriptions.log` med logrotation. SQLite-databasen ligger i `.gui/subscriptions.sqlite3` og skal blive på en lokal disk, ikke et netværksdrev.

Denne mekanisme installerer **ikke** autostart ved boot eller login. Efter genstart åbnes desktopappen igen, eller den samme service startes fra terminalen:

```bash
.venv/bin/python subscription_service.py serve
```

Serviceforløbet kræver en tændt, vågen computer, tilgængeligt netværk og en gyldig, normalt oprettet login-session. Logout kan afslutte brugerens processer afhængigt af systemet. Et udløbet login giver fejlstatus; log ind igen gennem desktopappen. Der er ingen omgåelse af adgangskontrol.

### Docker / NAS

Se [CONTAINER.md](CONTAINER.md) for image, mounts, login-session og administrationskommandoer. Containeren bruger samme `subscriptions.py`, `subscription_service.py` og downloadmotor som desktopappen, men ingen Tkinter eller desktop-session. Den har ingen webgrænseflade og administreres gennem CLI. Containeropsætningen har sin egen abonnementsdatabase og containerstier; den er ikke automatisk synkroniseret med desktopappens liste. Del kun en database mellem processer, hvis stier og filsystemlåse faktisk er identiske; kør ikke to uafhængige databaser mod samme bibliotek uden omtanke.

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
      Serienavn S01E02 Episodetitel-poster.jpg
      Serienavn S01E02 Episodetitel-fanart.jpg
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

### Diagnose ved afspilningsfejl

Hent episodelisten, markér den berørte episode, og vælg **Diagnose af valgte…** ved videokvaliteten. Rapporten skelner mellem udtrykkeligt angivet DRM, manglende/ukendte DRM-oplysninger, ukendte formater, tomme videosvar og adgangsfejl. Den normale browser anvendes til afspilningsopslaget, men downloadmotoren startes ikke. Browseren kan foretage almindelige afspilningsanmodninger under opslaget.

Rapporten vises i et vindue og gemmes i `.gui/playback-diagnostic.json`. Den indeholder ikke streamadresser, headers, cookies eller tokens. En positiv DRM-fri markering er kun tjenestens metadata — ikke en garanti for, at hele videoen kan downloades. Funktionen ændrer ikke DRM-kontrollen og omgår ingen adgangsbegrænsninger.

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
