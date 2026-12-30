# TV Stream Backup – AppImage (Linux x86_64)

AppImage-filen indeholder Python 3.14, programmets Python-pakker, Playwrights Chromium og headless shell samt FFmpeg/FFprobe. Der skal ikke installeres Python-pakker, en browser eller FFmpeg separat. Den kræver stadig et moderne Linux-skrivebord med glibc og de almindelige X11/GTK/NSS/lydbiblioteker, som Chromium bruger. Andre distributioner end byggeværten er ikke valideret. Ingen container er nødvendig.

## Start

```sh
chmod +x "TV-Stream-Backup-x86_64.AppImage"
./TV-Stream-Backup-x86_64.AppImage
```

Hvis FUSE ikke er tilgængelig, bruges runtime-udpakning eksplicit:

```sh
./TV-Stream-Backup-x86_64.AppImage --appimage-extract-and-run
```

Første start kopierer runtime til en permanent, versionsbestemt cache. Det kan tage lidt tid og kræver ekstra diskplads. Midlertidig udpakning uden FUSE kan kræve endnu en runtime-kopi under opstart. Pakken indeholder ikke login, cookies, downloads, logs, abonnementer eller anden privat tilstand fra byggemaskinen. Log ind normalt i programmets loginfunktion.

## Data, cache og baggrundsservice

- Data: `${XDG_DATA_HOME:-$HOME/.local/share}/tv-stream-backup`.
- Standard-downloadmappe: `downloads` under datamappen; den oprettes ved start.
- Alternativ datamappe: `TV_BACKUP_WORKSPACE="/sti med mellemrum/data" ./TV-Stream-Backup-x86_64.AppImage`.
- Runtime-cache: `${XDG_CACHE_HOME:-$HOME/.cache}/tv-stream-backup/runtime/<build-hash>`.
- Login gemmes i datamappens `.private`; GUI-tilstand og abonnementsdatabase ligger i `.gui`. Del ikke disse mapper.
- Program og service kører fra den permanente cache, ikke en midlertidig AppImage-mount. Serviceprocessen kan derfor fortsætte efter GUI-lukning.
- Slet **ikke** runtime-cachen, mens en tilhørende GUI, download eller abonnementsservice kører. Gamle builds kan slettes, når alle deres processer er stoppet. Cachen opdateres ikke automatisk.
- Værtsmaskinens `/usr/bin/python3` bruges kun til GUI, hvis den har Tkinter; ellers bruges medfølgende Python/Tk. `TV_BACKUP_BUNDLED_TK=1` tvinger fallback. Værtens skrifter foretrækkes; Liberation Sans medfølger som fallback. Bundlet Tk kan have anderledes skriftgengivelse.

Kun lovlig backup af materiale, som du har tilladelse til at gemme. Login, geografiske adgangskrav og DRM omgås ikke.

## Offline-kontrol og service-CLI

```sh
./TV-Stream-Backup-x86_64.AppImage --version
./TV-Stream-Backup-x86_64.AppImage --help
./TV-Stream-Backup-x86_64.AppImage --self-test
./TV-Stream-Backup-x86_64.AppImage --service --help
./TV-Stream-Backup-x86_64.AppImage --gui-smoke-test
```

`--self-test` kontrollerer imports, browserfilens placering og FFmpeg/FFprobe-versioner uden at starte browseren eller hente medier. Den udskriver JSON med runtime-, backend-, workspace- og browserstier. `--gui-smoke-test` åbner en rigtig GUI i et nyt, midlertidigt workspace uden abonnementer og lukker efter 30 sekunder; den udskriver Tk-/skriftoplysninger. Det er ikke en login-, browser- eller downloadtest.

`--service` videresender argumenter til abonnements-CLI'en og vælger som standard datamappens database. `--service --db /anden/database list` overstyrer dette. `--service serve` starter den rigtige service i forgrunden; det er ikke en offline-smoketest.

## Byg igen

Byg fra projektroden med projektets Python-miljø:

```sh
.venv/bin/python packaging/build_appimage.py
```

Builderens `--help` viser overstyringer til Python-runtime, FFmpeg, browsercache og appimagetool. Den kopierer **kun** otte eksplicit tilladte applikationsmoduler, requirements og pakkens egne launchere. Fra Python-miljøet kopieres kun distributionerne `yt-dlp==2026.12.12.235104.dev0`, `playwright==1.66.0` og `greenlet==3.5.6`, inklusive deres metadata/licenser. Projektets øvrige miljø kopieres ikke.

Browserrevisionerne læses fra den installerede Playwright-pakkes `browsers.json`. Python- og FFmpeg-runtime kopieres fra de eksplicit valgte mapper. `packaging/tools/appimagetool-x86_64.AppImage` hentes fra det officielle AppImage/appimagetool continuous-release; den anvendte SHA256 er fastlåst i builderen. Den statiske type-2-runtime udledes fra dette samme værktøj, så der ikke kræves et separat runtime-download. Nye værktøjsversioner kræver en bevidst opdatering af checksum.

`SOURCE_DATE_EPOCH` styrer normaliserede tidsstempler. `MANIFEST.json` indeholder SHA256 for payloadfilerne, og build-identiteten afhænger af deres indhold samt bootstrap og launchere. `BUILD.json` dokumenterer versioner og kilde-allowlist. Dette giver indholdsbestemt cache-invalidering og sporbare genbygninger; bit-identiske genbygninger på andre værter er ikke garanteret. Resultater og checksum gemmes i `dist/`.

## Tredjepart og licenser

Licensfiler og notices, som følger med de valgte distributioner/runtimes, bevares i deres respektive mapper:

| Komponent | Licens / reference |
|---|---|
| CPython og standardbibliotek | PSF License og inkluderede tredjepartsnotices; `python/lib/python3.14/LICENSE.txt` |
| Tcl/Tk | Tcl/Tk BSD-lignende licenser; runtime-bibliotekernes notices |
| yt-dlp | Unlicense for hovedprojektet, øvrige notices i pakkens metadata |
| Playwright | Apache-2.0; driver og dependencies har egne notices |
| greenlet | MIT/PSF; metadata bevares |
| Chromium / Chrome for Testing | BSD-lignende Chromium-licens og mange tredjepartslicenser; browserens medfølgende notices |
| FFmpeg/FFprobe | Den medfølgende builds `ffmpeg/LICENSE.txt` (GPLv3); buildkonfiguration fås med `ffmpeg -version` |
| Liberation Sans | SIL Open Font License 1.1; `fonts/licenses/LICENSE` |
| AppImage type-2-runtime | Runtime-licens samt musl/libfuse/squashfuse/zstd/zlib; `--appimage-help` angiver upstream-licenser og kildekodelinks |

Upstream: [Python](https://www.python.org/), [python-build-standalone](https://github.com/astral-sh/python-build-standalone), [Playwright](https://github.com/microsoft/playwright), [Chromium](https://chromium.googlesource.com/chromium/src/), [yt-dlp](https://github.com/yt-dlp/yt-dlp), [FFmpeg](https://ffmpeg.org/), [AppImage runtime](https://github.com/AppImage/type2-runtime).

Dette er en lokal build. Offentlig redistribution kræver også gennemgang af alle tredjepartsbetingelser, herunder den konkrete FFmpeg-builds GPL-krav om tilsvarende kildekode. Denne pakke vedlægger ikke et fuldt tilsvarende FFmpeg-kildetræ og udgør ikke i sig selv et skriftligt kildetilbud.
