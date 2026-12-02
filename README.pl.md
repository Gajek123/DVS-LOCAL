# DVS Local

**Kamery DVS w Home Assistant, w pełni lokalnie.**

![version](https://img.shields.io/badge/version-0.5.0-blue) ![HA](https://img.shields.io/badge/Home%20Assistant-2025.1%2B-41BDF5) ![HACS](https://img.shields.io/badge/HACS-custom-orange) ![IoT class](https://img.shields.io/badge/IoT-local-green)

🇬🇧 [English version](README.md)

Integracja niestandardowa Home Assistant dla kamer IP **DVS** (i pokrewnych OEM z firmware Hi3510). Steruje oświetleniem i podczerwienią, pokazuje obraz, odbiera **ruch w czasie rzeczywistym** i pozwala ustawiać detekcję ruchu kamery bezpośrednio z HA. Bez chmury, aplikacji producenta, MQTT ani wtyczek przeglądarki.

## Co potrafi

### 💡 Oświetlenie i podczerwień
- **Oświetlenie nocne**: Normalne, Pełen kolor, Inteligentne.
- **Podczerwień**: automatyczna, włączona, wyłączona (w trybie Normalne, tak jak w panelu kamery).
- **Czas doświetlania** (5–300 s) i **próg przełączania filtra IR**.
- Każda zmiana jest potwierdzana ponownym odczytem z kamery. Integracja nie pokaże sukcesu, jeśli kamera zmiany nie zapisze.

### 🏃 Wykrywanie ruchu
- Encja **Ruch** zasilana zdarzeniami ONVIF wysyłanymi przez kamerę (push), z reakcją w ciągu ok. sekundy.
- **Podtrzymanie ruchu** (domyślnie 15 s): encja pozostaje `on` podczas ciągłego ruchu, a każde zgłoszenie przedłuża stan.
- **Sterowanie detekcją w kamerze z poziomu HA**:
  - **Wykrywanie ruchu**: włącz/wyłącz,
  - **Czułość wykrywania ruchu**: 1–100,
  - **Rodzaj wykrywania**: każdy ruch, człowiek, człowiek lub pojazd, człowiek lub zwierzę, człowiek/pojazd/zwierzę (rozpoznawanie obiektów w kamerze, np. ruch drzew nie zapala encji).
- ONVIF PullPoint dla kamer, które go obsługują, z automatycznym przejściem na push.
- Obejście znanego błędu firmware DVS: krótki adres zwrotny, który nie zawiesza usługi ONVIF kamery.
- Samodzielne wznawianie po restarcie kamery lub HA oraz komunikat w **Ustawienia → Naprawy**, gdy usługa ONVIF kamery przestanie odpowiadać.

### 🎯 Obrót (PTZ), tylko kamery obrotowe
- Przyciski krokowe: góra, dół, lewo, prawo, przybliż/oddal, pozycja domowa, patrol poziomy i pionowy, zatrzymanie.
- **Prędkość obrotu** (1–63) i **czas kroku ruchu** (0,1–5 s).
- **Zapisane pozycje 1–16**: przejście do pozycji, zapis bieżącego widoku pod numerem, usuwanie. Numeracja jak w panelu WWW kamery.
- Kamery stałe (tubowe) nie dostają tych encji; rozpoznanie po kodzie modelu, z możliwością zmiany w opcjach.

### 📷 Obraz
- Encja **Podgląd**: zdjęcie JPEG oraz strumień RTSP (pomocniczy lub główny) albo tryb tylko zdjęć.

### 🩺 Diagnostyka
- Sensory: model, firmware, wersja sprzętu, stan karty SD.
- Połączenie z kamerą i połączenie zdarzeń ruchu z czytelnymi kodami przyczyn (`connection_refused`, `authentication_failed`, `callback_url_too_long` i inne).
- Pobieranie diagnostyki bez haseł, adresów IP i adresu webhooka.

### 🔍 Dopasowanie do modelu
Integracja nie korzysta z listy modeli. Przy starcie sprawdza, które funkcje kamera faktycznie obsługuje, i tworzy tylko te encje. Każdą kamerę dodaje się osobno, z własnym adresem i danymi logowania, a każda ma niezależne połączenie.

## Encje

| Encja | Typ | Wartości |
|---|---|---|
| Oświetlenie nocne | `select` | `normal`, `full_color`, `smart` |
| Podczerwień | `select` | `auto`, `on`, `off` |
| Rodzaj wykrywania | `select` | `all`, `human`, `human_vehicle`, `human_pet`, `human_vehicle_pet` |
| Czas doświetlania | `number` | 5–300 s |
| Próg przełączenia filtra IR | `number` | 1–1024 |
| Czułość wykrywania ruchu | `number` | 1–100 |
| Wykrywanie ruchu | `switch` | włączone / wyłączone |
| Ruch | `binary_sensor` | `on` / `off` |
| Połączenie z kamerą, Połączenie zdarzeń ruchu | `binary_sensor` | diagnostyka |
| Model, Firmware, Wersja sprzętu, Stan karty SD | `sensor` | diagnostyka |
| Podgląd | `camera` | JPEG / RTSP |
| Obrót w górę/dół/lewo/prawo, Przybliż/Oddal, Pozycja domowa, Patrol poziomy/pionowy, Zatrzymaj ruch, Zapisz/Usuń pozycję | `button` | tylko kamery obrotowe |
| Prędkość obrotu, Czas kroku ruchu, Numer pozycji do zapisu | `number` | tylko kamery obrotowe |
| Przejdź do pozycji | `select` | `1`–`16`, tylko kamery obrotowe |

## Instalacja

### HACS (repozytorium niestandardowe)
1. HACS → **Integracje** → ⋮ → **Niestandardowe repozytoria** → dodaj adres tego repozytorium, kategoria **Integracja**.
2. Zainstaluj **DVS Local** i uruchom ponownie Home Assistant.

### Ręcznie
1. Skopiuj `custom_components/dvs_local` do `config/custom_components/dvs_local`.
2. Uruchom ponownie Home Assistant.

### Konfiguracja
1. **Ustawienia → Urządzenia i usługi → Dodaj integrację → DVS Local**.
2. Wpisz IP lub nazwę hosta (bez `http://`), port HTTP (domyślnie 80), użytkownika i hasło.
3. Do odbioru ruchu w kamerze musi być włączony ONVIF. Port i wymóg logowania integracja odczyta sama.
4. Opcje (**Konfiguruj**): odbiór ruchu, źródło ruchu (`auto` / `pullpoint` / `push`), podtrzymanie ruchu, sterowanie obrotem (`auto` / `on` / `off`), lokalny adres HA dla push, port ONVIF, rodzaj podglądu.

## Przykład automatyzacji

```yaml
triggers:
  - trigger: state
    entity_id: binary_sensor.kamera_ruch
    to: "on"
actions:
  - action: select.select_option
    target:
      entity_id: select.kamera_oswietlenie_nocne
    data:
      option: full_color
```

## Przetestowane kamery

| | Kamera tubowa | Kamera obrotowa |
|---|---|---|
| Model | `C6F0SoZ3N0PoL2` | `C6F0SgZ0N0PmL2` |
| Firmware | `V30.11.5.16.3-20241105` | `V21.11.71.11.1-20230718` |

Home Assistant 2026.11. Inne kamery z API `/web/cgi-bin/hi3510/param.cgi` powinny działać, ale marka DVS nie gwarantuje zgodności każdego modelu.

## Dobrze wiedzieć

- **Nie łącz z wbudowaną integracją ONVIF.** Używa ona adresu zwrotnego dłuższego niż 100 znaków, co zawiesza usługę ONVIF kamer DVS przy pierwszym ruchu (do restartu kamery).
- Kamera po zmianie ustawień detekcji sama uruchamia się ponownie (ok. 30 s). Integracja wysyła tylko faktycznie zmienione ustawienia i sama wznawia połączenie.
- Kamera wysyła bezpośrednio do HA wyłącznie zdarzenia ruchu w sieci lokalnej. Webhook przyjmuje je tylko z adresu IP tej kamery.
- Obsługiwane jest HTTP Basic (CGI) i WS-Security (ONVIF). HTTPS i HTTP Digest nie są obsługiwane.
- Strumień H.265 nie odtwarza się w każdej przeglądarce; wtedy wybierz podgląd `snapshot`.

## Rozwiązywanie problemów

| Objaw | Co zrobić |
|---|---|
| **Ruch** niedostępny, `connection_refused` | Usługa ONVIF kamery przestała działać. Zrestartuj kamerę i sprawdź, czy nie jest podłączona wbudowana integracja ONVIF |
| `callback_url_too_long` | W opcjach podaj krótszy lokalny adres HA (np. IP zamiast nazwy hosta) |
| `authentication_failed` | Sprawdź dane logowania (menu integracji → **Zmień konfigurację**) |
| **Ruch** `unknown` | Połączenie działa, kamera nie zgłosiła jeszcze ruchu |

Szczegóły kodów i historia zmian: [CHANGELOG.md](CHANGELOG.md), [UPDATE_0.5.0.md](UPDATE_0.5.0.md), [UPDATE_0.4.2.md](UPDATE_0.4.2.md), [UPDATE_0.4.1.md](UPDATE_0.4.1.md), [UPDATE_0.4.0.md](UPDATE_0.4.0.md).

## Rozwój

```sh
python -m pip install -r requirements-test.txt
python -m pytest tests -q
```

91 testów działa na lokalnych serwerach symulujących CGI i ONVIF kamery, bez instalacji Home Assistant.
