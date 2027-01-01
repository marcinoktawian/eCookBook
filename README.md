# eCookBook

Kuchenny zeszyt z przepisami na ekranie e-ink. Czytnik [Seeed reTerminal E1001](https://wiki.seeedstudio.com/getting_started_with_reterminal_e1001/)
stoi na blacie, działa na baterii i trzyma przepisy na karcie microSD. Przepisy dodaje się
i edytuje w aplikacji WWW na serwerze domowym, a czytnik pobiera je jednym przyciskiem.

```
 telefon / laptop ──▶ aplikacja WWW ──▶ pi-nas: folder recipes/*.md ──▶ E1001 (karta SD)
                      (przeglądanie,       (jedyne źródło prawdy)        (przytrzymaj prawy
                       edycja, lista                                      = synchronizacja)
                       zakupów)
```

## Co potrafi

**Czytnik E1001**
- Przeglądanie przepisów po tagach: tagi → lista przepisów → przepis, w polskiej kolejności
  alfabetycznej, z polskimi znakami.
- Przepis: składniki w jednej kolumnie, a gdy się nie mieszczą, w dwóch, potem przygotowanie na stronach. Zielony przycisk przeskakuje do składników i wraca na stronę,
  z której przyszedłeś.
- Synchronizacja z serwerem przez Wi-Fi: pobiera tylko nowe i zmienione przepisy, każdy
  sprawdzany skrótem SHA-256.
- Wyszukiwanie głosowe: na ekranie tagów trzymasz lewy przycisk i mówisz (do 5 s),
  np. „coś z cukinią”. Mowę rozpoznaje serwer (faster-whisper, model small, ok. 7 s),
  a czytnik pokazuje pasujące przepisy.
- Głęboki sen po 3 minutach bez naciśnięcia. Ekran dalej pokazuje stronę, z księżycem
  w rogu, a urządzenie budzi się na tej samej stronie.
- Tapeta: losowe zdjęcie z karty, pokazywane po przytrzymaniu zielonego, potem sen.
- Poziom baterii w nagłówku listy tagów.

**Aplikacja WWW** (`http://ecookbook.pi-nas.lan`, sieć domowa i Tailscale)
- Lista przepisów z filtrem tagów i wyszukiwarką w tytułach, tagach i składnikach.
- Dodawanie i edycja przez formularz, bez znajomości Markdowna. Usunięte przepisy trafiają
  do kosza na serwerze.
- Lista zakupów: zbiera składniki wybranych przepisów w jedną listę. Możesz dopisać własne
  pozycje, przeciągać je, żeby zmienić kolejność, przytrzymać wpis, żeby go zmienić, a to, co już masz, odznaczasz.
  Listę można skopiować albo pobrać jako `.txt`.

**Aplikacja na Androida** (`android/`)
- Ta sama strona w osobnej aplikacji: własna ikona, pełny ekran, bez paska adresu.
- Przytrzymanie ikony daje skrót „Lista zakupów” (można go położyć na ekranie).
- „Udostępnij” na liście zakupów otwiera systemowe menu udostępniania.
- Bez połączenia z serwerem pokazuje ostatnio wczytane przepisy i listę zakupów.
- Sama się aktualizuje: przy starcie sprawdza na domowym serwerze, czy jest nowsza wersja,
  i proponuje ją zainstalować. Za pierwszym razem Android prosi o zgodę na instalowanie
  aplikacji przez eCookBook.

## Obsługa czytnika

| | Krótko lewy | Krótko prawy | Krótko zielony | Długo lewy | Długo prawy | Długo zielony |
|---|---|---|---|---|---|---|
| **Tagi** | w górę | w dół | otwórz | szukaj głosem (trzymaj i mów) | synchronizacja | tapeta i sen |
| **Lista przepisów** | w górę | w dół | otwórz | wstecz | następna strona listy | tapeta i sen |
| **Przepis** | poprzednia strona | następna strona | składniki ⇄ przygotowanie | wstecz | — | tapeta i sen |

Krótko zawsze porusza po ekranie, długo lewy zawsze cofa (na ekranie głównym: mówisz),
długo zielony zawsze pokazuje tapetę i usypia.

Listy zawijają się (z ostatniej pozycji na pierwszą), a strony przepisu zatrzymują się na
końcach. Każdy przycisk budzi uśpione urządzenie.

## Karta microSD (FAT32)

```
/config.txt        Wi-Fi i adres serwera (wzór: firmware/config.example.txt)
/recipes/*.md      przepisy; wypełnia je synchronizacja
/wallpaper/*.jpg   zdjęcia na ekran uśpienia (opcjonalnie, prosto z telefonu)
```

`config.txt` to linie `klucz=wartość`, **bez cudzysłowów**. Znaki specjalne w haśle wpisuje
się zwyczajnie. Czytnik łączy się tylko z Wi-Fi 2,4 GHz.

## Format przepisu

Każdy przepis to plik Markdown z nagłówkiem. Aplikacja WWW zapisuje go w tym formacie sama,
a ręcznie można go edytować np. przez SMB.

```markdown
---
title: Żurek z białą kiełbasą
tags: [zupy, mięso, polskie]
---

## Składniki

- 500 ml zakwasu na żurek
- 300 g białej kiełbasy

## Przygotowanie

1. Podsmaż boczek z cebulą.

2. Wlej bulion i gotuj 20 minut.
```

Przykłady są w [recipes/](recipes/).

## Struktura repozytorium

```
firmware/              czytnik E1001 (PlatformIO, Arduino)
  src/main.cpp           ekrany, przyciski, karta SD, Wi-Fi, sen
  lib/recipe/            logika bez sprzętu: parser, strony, katalog, synchronizacja,
                         bateria, tapeta (testowana na komputerze)
  include/button.h       krótkie i długie naciśnięcia
  test/                  testy Unity uruchamiane na komputerze
server/                serwer i aplikacja WWW (Python, sama biblioteka standardowa)
  serve.py               API przepisów, indeks do synchronizacji, strona
  web/index.html         aplikacja WWW (bez frameworka)
  compose.yml            wdrożenie na pi-nas (OMV Compose za Caddy)
android/               aplikacja na Androida: strona w pełnoekranowym WebView (Kotlin)
docs/vision.md         opis docelowego efektu i decyzji projektowych
recipes/               przykładowe przepisy
```

## Budowanie i testy

**Firmware** (wymaga [PlatformIO](https://platformio.org/)). E1001 podłączasz kablem USB-C
z transmisją danych i budzisz dowolnym przyciskiem.

```bash
cd firmware
pio run -t upload        # zbuduj i wgraj
pio device monitor       # log: bateria, Wi-Fi, synchronizacja, sen
pio test -e native       # testy logiki na komputerze
```

**Serwer** (wdrożenie na pi-nas opisuje [server/README.md](server/README.md)):

```bash
python3 server/serve.py --dir recipes --port 8082   # lokalnie: http://localhost:8082
python3 -m unittest discover server                 # testy
```

**Aplikacja na Androida** buduje się w GitHub Actions przy każdym pushu zmian w `android/`
(workflow „Android APK”); plik APK jest w sekcji „Artifacts” przebiegu. Żeby kolejne wersje
instalowały się jako aktualizacja, a nie osobna aplikacja, repozytorium potrzebuje sekretów
`ECOOKBOOK_KEYSTORE_BASE64` i `ECOOKBOOK_KEYSTORE_PASSWORD` z kluczem podpisu.
Gotową wersję wystawia się telefonom poleceniem `android/publish.sh` (najnowszy build z `main`,
albo `android/publish.sh <id przebiegu>`): kopiuje APK i numer wersji na serwer do `web/app/`.

## Stan

Etapy 0–5 z [docs/vision.md](docs/vision.md) są zrobione. Zostało dopracowanie wyglądu
(etap 6), czyli wybór lepszej czcionki na czytniku.

Wiadome ograniczenia:
- Na tapecie obrót zapisany w EXIF jest ignorowany, a JPG progresywne nie są obsługiwane.
- „Udostępnij” na liście zakupów pojawi się dopiero po włączeniu HTTPS. Do tego czasu
  działają „Kopiuj” i „Pobierz .txt”.
- Czas pracy na baterii nie jest jeszcze zmierzony.
