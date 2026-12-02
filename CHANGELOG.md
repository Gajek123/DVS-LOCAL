# Changelog

Wszystkie istotne zmiany w integracji **DVS Local**. Format oparty na [Keep a Changelog](https://keepachangelog.com/pl/1.1.0/), numeracja zgodna z [SemVer](https://semver.org/lang/pl/).

## [0.5.0] - 2026-12-02

### Dodano
- Sterowanie obrotem (PTZ) dla kamer obrotowych: obrót w 4 kierunkach krokami, zoom, pozycja domowa, patrol poziomy i pionowy, zatrzymanie.
- **Prędkość obrotu** (1–63) i **Czas kroku ruchu** (0,1–5 s), pamiętane przez HA.
- Zapisane pozycje 1–16: przejście do pozycji, zapis bieżącej pozycji pod wybranym numerem, usuwanie.
- Rozpoznawanie kamery obrotowej po kodzie modelu oraz opcja **Sterowanie obrotem (PTZ)**: `auto` / `on` / `off`.
- Diagnostyka: wykrycie PTZ i ustawienia silników kamery.

## [0.4.2] - 2026-12-01

### Naprawiono
- Encje ruchu nie powstawały (a stare pozostawały niedostępne), gdy przy starcie HA kamera jeszcze się uruchamiała i nie odpowiedziała na odczyt ustawień ONVIF. Teraz encje powstają, a integracja co 30 s ponawia odczyt, aż ONVIF będzie gotowy. Gdy ONVIF jest wyłączony w kamerze, stan jest sprawdzany co 5 minut.

### Dodano
- Komunikat w **Ustawienia → Naprawy**, gdy usługa ONVIF kamery nie odpowiada dłużej niż 2 minuty, z instrukcją restartu. Znika sam po ponownym połączeniu.
- Ustawienia ONVIF kamery (włączony, port, wymóg logowania) w diagnostyce.
- Ikona i logo integracji (`custom_components/dvs_local/brand/`, wersje jasne i ciemne). Wyświetlane w HA 2026.3 lub nowszym.
- Nowe kody stanu: `onvif_settings_unavailable`, `onvif_disabled`.

## [0.4.1] - 2026-12-01

### Dodano
- Przełącznik **Wykrywanie ruchu**: włącza i wyłącza detekcję ruchu w kamerze (obszar detekcji zachowany).
- **Czułość wykrywania ruchu** (1–100).
- **Rodzaj wykrywania**: każdy ruch, człowiek, człowiek lub pojazd, człowiek lub zwierzę, człowiek/pojazd/zwierzę (inteligentna identyfikacja kamery z wyzwalaniem łączonym).
- Wszystkie zapisy są potwierdzane ponownym odczytem z kamery. Niezmienione ustawienia nie są wysyłane, bo testowana kamera restartuje się po każdej zmianie detekcji.

### Zmieniono
- **Podtrzymanie ruchu** (domyślnie 15 s) jest liczone od ostatniego zgłoszenia: każdy kolejny ruch przedłuża stan `on` o pełny czas podtrzymania.

## [0.4.0] - 2026-12-01

### Naprawiono
- **Encja Ruch nie zmieniała stanu, a usługa ONVIF kamery przestawała działać przy pierwszym ruchu.** Firmware DVS (testowany V30.11.5.16.3-20241105) nie wysyła zdarzeń na adres zwrotny dłuższy niż ok. 50 znaków, a przy ok. 100 znakach zawiesza całą usługę ONVIF. Domyślny identyfikator webhooka HA (64 znaki) dawał adres o długości 102. Integracja używa teraz krótkiego identyfikatora (`dvs` + 8 znaków hex, adres ok. 49 znaków), a dłuższy adres jest odrzucany z kodem `callback_url_too_long`. Potwierdzone na rzeczywistej kamerze i HA 2026.11.
- Gdy kamera obsługuje **ONVIF PullPoint**, ruch jest odbierany tą metodą: HA sam odpytuje kamerę i nie potrzebuje adresu zwrotnego. Kamery, które deklarują PullPoint, ale go nie implementują (jak testowana), automatycznie przechodzą na push bez ponawiania prób PullPoint.
- Kamery, które w `GetEventProperties` ogłaszają tylko temat `VideoSource/MotionAlarm` (pole `State`) bez `IsMotion`, były odrzucane jako „brak tematu ruchu”. Teraz są akceptowane.
- `SetSynchronizationPoint` używa poprawnej akcji SOAP `PullPointSubscription`.
- WS-Security PasswordDigest korzysta z zegara kamery (`GetSystemDateAndTime`), więc różnica czasu między HA a kamerą nie powoduje odrzucenia logowania ONVIF.

### Dodano
- Opcja **Podtrzymanie ruchu** (domyślnie 15 s): encja Ruch pozostaje `on` podczas ciągłego ruchu, zamiast migać przy każdym impulsie `true`/`false` z kamery. Atrybuty `camera_motion` i `hold_seconds`.
- Opcja **Źródło ruchu**: `auto` (PullPoint, a w razie braku obsługi push), `pullpoint`, `push`.
- Obsługa tematu `RuleEngine/MotionRegionDetector/Motion`.
- Atrybut `mode` encji ruchu i pole `mode` w diagnostyce.
- Zawarte zmiany z niewydanej wersji 0.3.1: synchronizacja stanu początkowego, liczniki odebranych i zignorowanych komunikatów, obsługa JPEG z zerowym wypełnieniem.

### Zmieniono
- Webhook HA jest rejestrowany tylko w trybie push.
- Ochrona przed zbyt częstym odpytywaniem kamer, które ignorują czas oczekiwania `PullMessages`.

## [0.3.0] - 2026-11-30
- Encja `camera` (JPEG + RTSP), opcje strumienia i portu ONVIF, kody błędów ruchu. Szczegóły: [UPDATE_0.3.0.md](UPDATE_0.3.0.md).

## [0.2.0] - 2026-11-30
- Czas doświetlania, próg filtra IR, sensory diagnostyczne, odbiór ruchu ONVIF Push. Szczegóły: [UPDATE_0.2.0.md](UPDATE_0.2.0.md).

## [0.1.0] - 2026-11-29
- Pierwsze wydanie: encje `select` dla oświetlenia nocnego i podczerwieni.
