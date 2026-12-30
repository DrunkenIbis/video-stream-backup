# TV-backup-abonnementer i en container

Containeren er et valgfrit alternativ til desktop-tjenesten. Den kører den samme
`subscriptions.py`-motor og de samme katalog-, download- og verifikationsmoduler;
den indeholder ikke GUI'en og starter hverken Tk eller en webserver. Ingen porte
skal åbnes. Tjenesten kan fortsætte, når desktop-vinduet er lukket, så længe
container-runtime og computeren kører.

## Data, login og rettigheder

- `./container-data` → `/config`: SQLite-database og lokale proceslåse. Placér
  denne mappe på et **lokalt filsystem**, ikke SMB/NFS.
- `./downloads` → `/downloads`: permanente mediefiler. Netværksdestinationer skal
  være monteret og understøtte backendens filoperationer inden start.
- `./.private` → `/auth`, **skrivebeskyttet**: eksisterende browsertilstand fra et
  normalt, legitimt desktop-login. Eksemplerne bruger `browser-state.json`;
  brug det faktiske filnavn fra dit login. Containeren opretter ikke login eller
  legitimationsoplysninger. Ved udløb: log ind igen på desktop og erstat tilstanden.

Bevar auth-mappen privat (0700) og tilstandsfilen privat (0600). Filen skal kunne
læses af containerens bruger; gør den ikke verdenslæsbar. Image og build-context
har en eksplicit kildekode-allowlist: ingen `.private`, `.gui`, videoer eller logs.

Containerens standardbruger er **1000:1000**, aldrig root. Opret de to datamapper
selv med korrekt ejer, så runtime ikke opretter root-ejede mapper:

```sh
mkdir -p container-data downloads
export BACKUP_UID="$(id -u)" BACKUP_GID="$(id -g)"
```

Compose bruger disse UID/GID-værdier. Med rootless Podman skal du også bevare
værtsbrugerens ID-mapping (`--userns=keep-id`, se nedenfor); en anden `--user`
alene løser ikke rootless bind-mount-rettigheder. Ingen privilegeret container,
Docker-socket eller ekstra Linux-capabilities er nødvendig.

**SELinux:** Compose bruger `:Z` til de to private datamapper og `:ro,z` til den
delte auth-mappe. `z` ændrer SELinux-labels på værtsfilerne, selv med `ro`.
Gennemgå dette inden opstart; relabel ikke en eksisterende loginmappe uden at
acceptere konsekvensen. Brug eventuelt en separat privat eksportmappe med en kopi
af browsertilstanden og tilpas bind-mountet. `Z` må ikke bruges på auth, som skal
deles med andre containere. Del heller ikke en `:Z`-datamappe med en anden
container. Mount hele auth-mappen, så atomisk udskiftning af tilstandsfilen ses.

Containeren har sin egen konfiguration og andre stier end desktop. **Del ikke
desktop-databasen med containeren**, før alle gemte output-, auth- og FFmpeg-stier
har samme betydning begge steder. Del aldrig SQLite-databasen over et netværksdrev.

## Docker Compose

Fra projektmappen, efter normalt desktop-login og kontrol af ovenstående mounts:

```sh
docker compose build
docker compose up -d
```

`compose exec` kører ikke image-entrypointet automatisk, så brug det fulde
servicekald. En tom liste er normal inden første abonnement. Erstat `URL` med
den ønskede serie- eller sæsonadresse:

```sh
docker compose exec subscriptions python subscription_service.py --db /config/subscriptions.sqlite3 list
docker compose exec subscriptions python subscription_service.py --db /config/subscriptions.sqlite3 add 'URL' --output /downloads --interval-minutes 60 --state /auth/browser-state.json --ffmpeg-location /usr/bin --subtitle-mode both --max-height 0 --rate-limit 0 --pause-min 0 --pause-max 0
```

Administrér samme database uden en ekstra scheduler:

```sh
docker compose exec subscriptions python subscription_service.py --db /config/subscriptions.sqlite3 pause ID
docker compose exec subscriptions python subscription_service.py --db /config/subscriptions.sqlite3 resume ID
docker compose exec subscriptions python subscription_service.py --db /config/subscriptions.sqlite3 check ID
docker compose exec subscriptions python subscription_service.py --db /config/subscriptions.sqlite3 remove ID
docker compose logs --tail 100 subscriptions
docker compose stop
```

Erstat `ID` med et ID fra `list`. `check` anmoder om et nyt tjek; det er ikke bevis
på en gennemført download. `restart: unless-stopped` gælder, når Docker-tjenesten
kører; aktivér runtime ved maskinstart efter din platforms normale procedure.

## Rootless Podman uden Compose

Byg og start som din normale bruger, ikke med sudo:

```sh
podman build -t localhost/tv-backup-subscriptions:local .
podman run -d --name tv-backup-subscriptions \
  --userns=keep-id --user "$(id -u):$(id -g)" \
  --init --restart=unless-stopped --stop-timeout 20 --shm-size=1g \
  --cap-drop=ALL --security-opt=no-new-privileges \
  -v "$PWD/container-data:/config:Z" \
  -v "$PWD/downloads:/downloads:Z" \
  -v "$PWD/.private:/auth:ro,z" \
  localhost/tv-backup-subscriptions:local serve --poll-seconds 10
podman exec tv-backup-subscriptions python subscription_service.py --db /config/subscriptions.sqlite3 list
podman exec tv-backup-subscriptions python subscription_service.py --db /config/subscriptions.sqlite3 add 'URL' --output /downloads --interval-minutes 60 --state /auth/browser-state.json --ffmpeg-location /usr/bin --subtitle-mode both --max-height 0 --rate-limit 0 --pause-min 0 --pause-max 0
podman logs --tail 100 tv-backup-subscriptions
podman stop --time 20 tv-backup-subscriptions
```

Brug samme fulde servicekald med `pause ID`, `resume ID`, `check ID` og `remove ID`.
Rootless Podmans restart-policy alene er ikke en garanti for start efter reboot
eller logout. Konfigurér en bruger-systemd/Quadlet-tjeneste og eventuelt linger
via systemets normale administratorprocedure, hvis dette er nødvendigt.

## Drift og begrænsninger

- Image installerer de præcise Python-afhængigheder fra `requirements.txt`,
  Playwrights matchende Chromium samt distributionens FFmpeg/FFprobe. Build kræver
  adgang til pakke- og browserarkiver; der anvendes ingen uofficielle erstatninger.
- Schedulerens standardpoll er 10 sekunder. Abonnementsintervallet er uafhængigt
  af poll-intervallet. Se `list` og logs for faktisk status og fejl.
- Stop får 20 sekunders frist. Bevar database, downloads og delvise filer mellem
  kørsler; eksisterende backend håndterer genoptagelse og verifikation.
- Login, geografiske rettigheder, DRM og udløbet indhold omgås ikke. Headless
  Chromium, codecs og imports kan testes offline uden at hente medier; disse
  tests beviser ikke, at en bestemt udsendelse kan downloades.
- Backup af databasen bør ske med tjenesten stoppet eller via SQLite-backup,
  ikke ved at kopiere en aktiv databasefil alene (WAL kan indeholde ændringer).
