# GoForViews

Interaktywna mapa widokowych dróg i szlaków dla biegaczy, rowerzystów i pieszych. Kolor pokazuje, jak zmienia się widok wzdłuż drogi. Obecna mapa obejmuje całe województwo małopolskie i część Podkarpacia. Kolejne obszary można dodawać na podstawie współrzędnych. Poza Polską dostępność modeli wysokości i znaczenie klas dróg mogą się różnić.

**Szybki podgląd gotowej mapy** wymaga tylko Pythona. W katalogu projektu uruchom poniższe polecenie i otwórz [mapę w przeglądarce](http://127.0.0.1:8080/).

```powershell
python -m http.server 8080 --bind 127.0.0.1 --directory pages
```

Gałąź `main` zawiera kod, testy i katalog `pages/` z gotową mapą. Gałąź `gh-pages` zawiera samą stronę. Lokalne dane źródłowe, środowisko Pythona i archiwa ZIP pozostają poza Git.

## Uzupełnienie województwa małopolskiego

Granica pochodzi z [Państwowego Rejestru Granic GUGiK](https://mapy.geoportal.gov.pl/wss/service/PZGIK/PRG/WFS/AdministrativeBoundaries?service=WFS&version=1.0.0&request=GetFeature&typeName=ms:A01_Granice_wojewodztw&bbox=19.92,50.04,19.96,50.07,EPSG:4326) (TERYT 12, EPSG:2180). Sieć i przeszkody pochodzą z [OpenStreetMap](https://www.openstreetmap.org/copyright) przez Overpass i [Geofabrik](https://download.geofabrik.de/europe/poland.html). Model wysokości to NASA SRTMGL1 z [repozytorium ESA](https://step.esa.int/auxdata/dem/SRTMGL1/).

Dodatkowe bloki atlasu powstają na komputerze z dotychczasowymi analizami SRTM i lokalnymi danymi w `.scenic-web/import/`. To rozszerzenie wspólnej mapy. Pojedyncze bloki nie pojawiają się w historii jako osobne analizy HTML. Do oglądania strony z katalogu `pages` wystarczą pliki z repozytorium.

- `malopolska.py` odejmuje zapisane obszary pełnej sieci od wielokąta z `malopolska.gml` i sprawdza braki. Siatka ma 10 × 10 km. Bufor obejmuje także sąsiednie województwa i Słowację.
- `import_region.py` czyta wycinki Geofabrik z 28.12.2026 w formacie `nazwa-261228.osm.pbf` z granicami `nazwa.poly` dla malopolskie, slaskie, swietokrzyskie, podkarpackie i slovakia. Łączy części komórek granicznych według identyfikatorów OSM. Model wysokości i dane z wcześniejszych pobrań pozostają w katalogu źródeł.
- `region_atlas.py` przelicza brakujące fragmenty. Po przerwaniu można go uruchomić ponownie. Zapisuje osobno pełne składowe widoczności i dane do wyświetlania. Indeks całego województwa powstaje po sprawdzeniu ciągłości pokrycia. `province_map.py labels` odczytuje miejscowości z wycinka Małopolski, a `province_map.py` tworzy lokalny podkład awaryjny.
- Po zakończeniu uruchom `Generuj-Pages.cmd`. Eksport nadal stosuje opisane poniżej ograniczenia. Pełną sieć dostępną w lokalnym podglądzie pokazuje przycisk **Cała sieć**.

## Eksport do GitHub Pages

Uruchom `Generuj-Pages.cmd` po zmianie danych. Skrypt tworzy z zapisanej wspólnej mapy katalog `pages`, paczkę `widoki-pages.zip` i dwa samodzielne pliki HTML. Nie publikuje plików. Lokalny podgląd eksportu po uruchomieniu `Podglad.cmd` jest dostępny pod [adresem /pages/](http://127.0.0.1:8766/pages/). Jeśli eksport powstał pierwszy raz podczas pracy serwera, uruchom ponownie podgląd.

**Lekka mapa do udostępnienia.** Otwórz `GoForViews.html` dwuklikiem w aktualnym Edge, Chrome lub Firefox. Wystarczy skopiować ten jeden plik. Kolorowe odcinki pokazują domyślne kategorie dróg na otwartym terenie od 15 pkt. Przy nakładaniu się odcinków na jeden piksel wygrywa najwyższa ocena. Podkład z lokalnych danych OSM i drogi są zapisane jako kafle WebP do poziomu 13. Ostatnie zbliżenie powiększa obraz. Nazwy miejscowości pozostają tekstem. Możesz przesuwać mapę, zmieniać skalę i wybrać miejscowość. Kliknij lewym lub prawym przyciskiem albo dotknij mapy, żeby skopiować współrzędne wskazanego miejsca, sprawdzić Street View lub dodać punkt do trasy. Punkt odpowiada miejscu kliknięcia i może leżeć poza drogą.

**Mapa turystyczna.** W lewym dolnym rogu włączysz lub wyłączysz cieniowanie terenu, poziomice co 100 m i nazwy szczytów. Poziomice i szczyty pojawiają się od powiększenia 12. Cienkie brązowe linie przy zbliżeniu pokazują m.in. ścieżki i drogi polne z OSM. Nie oznaczają znakowanych szlaków. Generator korzysta z lokalnych danych wysokościowych NASA SRTMGL1 oraz szczytów w zapisanych plikach OSM PBF i podkładach. Zakres szczegółów zależy od danych na dysku.

**Planowanie w Mapy.com.** Włącz „Trasa” i wskaż celownikiem kolejne punkty. Pierwszy to start, ostatni to meta. Strzałka przesuwa punkt w górę listy, a × go usuwa. „Wróć do startu” dodaje start jako metę. Możesz wybrać profil pieszy lub rowerowy. „Zwiń” kończy dodawanie i zachowuje punkty do odświeżenia strony. Po wybraniu co najmniej dwóch punktów kliknij „Otwórz trasę w Mapy.com”. Dopiero wtedy Mapy.com otrzyma współrzędne i wyznaczy trasę po drogach. Limit wynosi 15 punktów pośrednich.

**Wersja z filtrami.** `GoForViews-Interaktywny.html` zawiera te same regiony i filtry co Pages oraz uproszczony podkład wektorowy z lokalnie zapisanych danych OSM. Obie wersje działają bez Pythona i internetu. Otwarcie Mapy.com lub Street View wymaga połączenia. Generator zastępuje oba pliki przy każdym uruchomieniu. Pozostają poza ZIP-em i repozytorium.

Po wygenerowaniu kolejnej wersji zapisz zmiany na `main` i odśwież lokalną gałąź strony. Poniższe polecenia nie wysyłają danych do sieci.

```powershell
git add -- pages
git diff --cached --stat
git commit -m "Aktualizacja mapy GoForViews"
git subtree split --prefix=pages -b gh-pages
```

Jeśli chcesz udostępnić wyłącznie stronę, wyślij tylko gałąź `gh-pages`. W ustawieniach GitHub Pages wybierz katalog główny tej gałęzi. Alternatywnie możesz umieścić w osobnym repozytorium rozpakowaną zawartość ZIP, zachowując `.nojekyll`. Do przeglądania rozpakowanego katalogu Pages potrzebny jest serwer HTTP lub HTTPS.

Eksport obejmuje teren otwarty od 15 pkt, bez autostrad, dróg ekspresowych i schodów. Drogi polne i leśne oraz ścieżki piesze są zapisane osobno. Ich kafle są pobierane po zaznaczeniu tych kategorii lub włączeniu rankingu całej warstwy. Przeglądarka pobiera skompresowane kafle przecinające widok. Początkowa mapa całości pobiera kafle domyślnych kategorii. Mapa wykorzystuje standardowy podkład internetowy OpenStreetMap. Nie zawiera lokalnego podkładu ani cieniowania terenu z serwera Python. Wymaga współczesnej przeglądarki z DecompressionStream. Test lokalny po wygenerowaniu paczki uruchom poleceniem `.venv\Scripts\python.exe smoke_pages.py`.

## Mapa zapisanych regionów

Uruchom dwuklikiem [Podglad.cmd](Podglad.cmd) albo wpisz w PowerShell ` .\widoki.cmd podglad`. Adres aplikacji to [http://127.0.0.1:8766/](http://127.0.0.1:8766/). Ponowne uruchomienie otwiera już działający podgląd. Przycisk **Zatrzymaj serwer** na dole panelu kończy jego pracę. W konsoli działa też Ctrl+C.

Domyślnie widzisz jedną mapę. Lista miejscowości przybliża wybrany obszar. Przycisk **Pokaż całość** przywraca pełny zasięg. Po dodaniu nowej analizy odśwież stronę. Mapa łączy wyniki zgodne z profilem największej sieci pod względem modelu, wag, kroku i parametrów widoczności. Długość odcinków wspólnych jest liczona raz według identyfikatora OSM, wersji geometrii i zakresu wzdłuż drogi. Inne analizy można otworzyć osobno przez `widoki.cmd podglad ID`.

Domyślnie mapa pokazuje teren otwarty od 15 pkt, niezależnie od nawierzchni. Uwzględnia drogi krajowe, dojazdowe i rowerowe. Domyślnie ukrywa autostrady, ekspresowe, polne, leśne, ścieżki piesze i schody. Polne i leśne oraz ścieżki piesze możesz włączyć tuż nad listą kategorii. W panelu po lewej rozwiń **Jak liczymy widokowość?**, aby poznać sposób oceny. Grubość wynosi 2,5 px. Ustawienia przywraca przycisk **Domyślne**. W sekcji **Rodzaje dróg** można łączyć kategorie. Filtry dotyczą wyników, podkład zachowuje wszystkie drogi. Klasyfikacja wykorzystuje `highway:category:pl`, numery `ref` i `unsigned_ref` oraz typ OSM. Szacowane kategorie administracyjne są oznaczone w szczegółach odcinka. Brak danych o nawierzchni wyklucza drogę z filtra asfaltu.

Podgląd korzysta z wyników SQLite. Nie wymaga plików HTML. Pierwsze otwarcie nowej analizy tworzy indeks do wyświetlania na dysku. Możesz przygotować indeksy z wyprzedzeniem poleceniem `.venv\Scripts\python.exe atlas.py`. Przy oddaleniu kolor uproszczonego odcinka odpowiada najwyższej ocenie w grupie widocznych próbek. Od poziomu 14 widać pojedyncze odcinki. Statystyki obejmują oryginalne próbki przecinające widok. Zmiany filtrów nie przeliczają widoczności.

Podkład turystyczny łączy kafle OpenStreetMap z cieniowaniem SRTM i poziomicami z lokalnego DEM tam, gdzie jest dostępny. Od zbliżenia 12 odstęp wynosi 50 m, od 14 wynosi 20 m. Wybierz **Standardowy OSM** i odznacz **Koloruj drogi według widoczności**, aby zobaczyć sam oryginalny podkład. Wariant **Lokalny OSM** wykorzystuje uproszczone dane zapisane dla danego regionu. Aby od startu wyłączyć żądania do serwera kafli, uruchom `.\widoki.cmd podglad --offline`.

## Generowanie mapy z PowerShell

W katalogu projektu uruchom jedno z poleceń.

```powershell
.\Generuj-Mape.ps1 Tuchow 10
.\Generuj-Mape.ps1 -Miejsce Limanowa -Lat 49.70618 -Lon 20.42168 -Promien 5
.\Generuj-Mape.ps1 Tuchow 10 -Offline -BezOtwierania
```

Tuchów i zapisane obszary można podać po nazwie. Dla nowego miejsca podaj szerokość i długość w stopniach WGS84. Promień oraz opcjonalny parametr `-Zasieg` są w km. Domyślnie skrypt analizuje wszystkie drogi z horyzontem 5 km i modelem SRTM. Opcja `-Model hybrid` wybiera model hybrydowy.

Skrypt korzysta z cache, pobiera braki i otwiera samodzielny HTML. Powtórzenie aktualizuje plik o tej samej nazwie i identyfikatorze analizy. Eksport `widoki.cmd eksport ID plik.html --podklad` tworzy lokalne tło z zapisanych dróg, lasów i budynków. Skrypt PowerShell dodaje też nazwy miejscowości z OSM i zapisuje je w podkładzie. Dla starszej mapy bez nazw powtórz generowanie raz z internetem. W CLI użyj flag `--podklad --miejscowosci`. Opcja `-Offline` korzysta wyłącznie z zapisanych nazw. Warstwa wód wymaga osobnych danych dostępnych dla Tuchowa.

## Punkty trasy

Prawy przycisk na mapie otwiera menu Street View i Mapy.com. W panelu „Trasa w Mapy.com” wybierz profil i włącz szybkie dodawanie lewym przyciskiem. Strzałka przesuwa punkt wcześniej, a × usuwa go z listy. „Wróć do startu” dodaje start jako metę. Punkty są przechowywane do odświeżenia strony. „Otwórz trasę w Mapy.com” przekazuje do planera maksymalnie 17 punktów. Przebieg trasy wyznacza Mapy.com. Linki do obu serwisów wymagają internetu.

Lokalna aplikacja dla jednej osoby. Python 3.12, FastAPI, SQLite, Leaflet i wspólny z CLI silnik Numba. Uruchom polecenia w PowerShell w katalogu projektu. W tym katalogu środowisko i zależności są już zainstalowane.

```powershell
.\.venv\Scripts\python.exe -X utf8 app.py
```

Otwórz [mapę](http://127.0.0.1:8765) lub [dokumentację API](http://127.0.0.1:8765/docs). Zatrzymaj serwer przez Ctrl+C. Używaj pojedynczej instancji serwera z jednym procesem roboczym dla danego katalogu danych.

W Windows możesz też dwukrotnie kliknąć **Uruchom.cmd**. Pozostaw okno konsoli otwarte podczas pracy. Zatrzymaj serwer skrótem **Ctrl+C**. Ponowny start przy zajętym porcie kończy się przed otwarciem kolejki.

### Model NASA SRTM

Wybierz **NASA SRTM · 30 m (ESA)**, jeśli serwery Copernicus lub Geoportalu nie odpowiadają. Ten osobny profil korzysta z [NASA SRTMGL1 udostępnionego przez ESA](https://step.esa.int/auxdata/dem/SRTMGL1/) i przeszkód OSM do 2 km. Ma niższą rozdzielczość niż profil hybrydowy. Aplikacja sprawdza długość i CRC pliku HGT, odrzuca brakujące wysokości i zapisuje GeoTIFF w osobnym cache. Można także umieścić archiwum np. `N49E021.SRTMGL1.hgt.zip` w katalogu `.scenic-web/import/`.

### Model hybrydowy

W aplikacji webowej wybierz **Parametry analizy → Model wysokości → Hybrydowy**. Do pierwszej próby wybierz małe koło wewnątrz Polski i zasięg 5 km. Następnie sprawdź pokrycie, pobierz braki i wybierz **Przelicz**. Domyślny profil klasyczny i CLI pozostają dostępne. Zapisane warstwy nie są nadpisywane przez zmianę modelu.

| Odległość od próbki | Dane i działanie profilu hybrid-pl-v1 |
|---|---|
| Do 500 m | NMT i NMPT GUGiK w siatce 2 m. Obserwator stoi na gruncie. Promień uwzględnia wyższą z wartości gruntu i pokrycia, bez ponownego dodawania obiektów OSM. |
| Ponad 500 m do 5 km | NMT 5 m. Do 2 km dodatkowo przeszkody OSM według wysokości z formularza. |
| Ponad 5 km | Copernicus GLO-30, przy błędzie pobrania [Mapzen Skadi](https://www.mapzen.com/blog/elevation/) z agregowanych źródeł, w tym SRTM. Odległość między pomiarami na promieniu rośnie do 100 m. |

Przy zasięgu 5 km model hybrydowy nie wymaga danych globalnych. [Geoportal WCS](https://www.geoportal.gov.pl/pl/usluga/uslugi-pobierania-wcs/) musi pokryć całe potrzebne kafle. Aplikacja odrzuca braki, także przy granicy Polski. W takim przypadku użyj profilu klasycznego. Wysokości lokalne są w PL-EVRF2007-NH, globalne mogą mieć inne odniesienie wysokościowe. Na styku źródeł są możliwe różnice wysokości. Zweryfikowano syntetyczne rastry, mechanizm awaryjny i przebieg w Edge. Rzeczywiste rastry GUGiK i Skadi wymagają jeszcze testu sieciowego.

Lokalne pliki zastępcze umieść w `.scenic-web/import/`. Nazwa GeoTIFF to ID z planu z rozszerzeniem `.tif`, np. `pl1-nmt2-301-102.tif`. Plik musi mieć 1000 × 1000 pikseli w EPSG:2180, na siatce 2 m dla nmt2 i nmpt2 lub 5 m dla nmt5. Dwa indeksy oznaczają współrzędne lewego dolnego narożnika podzielone przez rozmiar boku kafla w metrach. Dla źródła awaryjnego akceptowane są pliki Skadi, np. `N49E020.hgt.gz`.

Kod profilu i źródeł jest w `hybrid.py`, `catalog.py`, `engine.py` i `worker.py`. API i formularz znajdują się w `app.py`, `web/index.html` i `web/map.js`. Testy profilu są w `test_hybrid.py` i `smoke.py`.

### Mapa wszystkich dróg wokół Tuchowa

Po wygenerowaniu własnej analizy otwórz wyeksportowany plik HTML albo uruchom `.\widoki.cmd podglad ID` z identyfikatorem wyniku. Wyniki dotyczą koła 10 km, horyzontu 5 km i modelu SRTM. Suwak **Minimalna ocena** i przyciski progów działają bez przeliczania horyzontu. Wybierz **Pokaż punkty zamiast odcinków**, aby zaznaczyć pojedyncze próbki. Grubsze linie z obwódką pokazują asfalt potwierdzony przez `surface=asphalt`. Przyciski **Cała sieć** i **Tylko asfalt** przywracają wszystkie oceny i kasują poprzednie filtry. Wyszukiwarka obejmuje nazwy ulic, numery dróg i szlaki. Filtry obejmują typ dróg, panoramę i położenie względem lasu.

Samodzielny HTML nie wysyła żądań do serwera kafli OpenStreetMap. Dla obu plików z Tuchowa przygotowano lokalny podkład z geometrii OSM w pamięci podręcznej oraz miejscowości i cieków wodnych z Overpass. Skrypt `local_map.py` pozwala przygotować taki podkład z danych lokalnych. Użyj ID obszaru i parametru `--output .scenic-web/<pełne-ID-analizy>.background.json`, następnie wyeksportuj HTML. Nie pobiera kafli serwera OSM.

### Generowanie z konsoli i przez asystenta

W katalogu projektu działa `widoki.cmd`. Nie trzeba uruchamiać aplikacji webowej. Konsola używa tego samego katalogu danych, silnika i historii. W PowerShell można wykonać kolejno

```powershell
.\widoki.cmd plan Tuchow --promien 10 --drogi wszystkie
.\widoki.cmd generuj Tuchow --promien 10 --drogi wszystkie
.\widoki.cmd podglad
```

- **plan** sprawdza pliki i sumy kontrolne bez pobierania. **pobierz** uzupełnia braki bez liczenia widoczności. **generuj** kolejno sprawdza zapisane wyniki i źródła, pobiera braki i oblicza brakujące oceny. Identyczny wynik może zostać otwarty również po usunięciu źródeł. Przerwanie przez Ctrl+C zachowuje gotowe pliki i partie. Aby kontynuować, powtórz polecenie.
- **lista** pokazuje zapisane obszary i analizy. **podglad** otwiera wspólną mapę lub tę o podanym ID. Można też kliknąć `Podglad.cmd`. Serwer działa w bieżącym oknie na 127.0.0.1:8766, bez kolejki obliczeń i edycji. Ctrl+C kończy pracę. Domyślny podkład turystyczny łączy standardowe kafle OSM z lokalnym cieniowaniem terenu i poziomicami. Opcja `--offline` wyłącza sieciowe kafle także dla pozostałych analiz. **eksport** zapisuje nowy HTML lub GPX, bez nadpisywania plików.
- Do automatyzacji dodaj `--json` na końcu komendy (poza podglądem). Sukces zwraca kod 0 i obiekt na stdout. Postęp trafia na stderr. Informacje o wyniku obejmują `id`, `cached`, `downloads` i `new`. Aby nie dopuścić do pobierania, podaj `--offline`. Niepowodzenie zwraca kod różny od zera. Sam asystent dobiera argumenty z Twojego opisu, lokalny program nie wymaga klucza API.
- Tuchów ma zapisany środek na Rynku. Dla innego miejsca podaj nazwę lub ID zapisanego obszaru albo etykietę i współrzędne `--lat 49.70618 --lon 20.42168 --promien 1`. Konsola nie odpytuje geokodera. Promień obszaru i zasięg widoku są w kilometrach. W konsoli domyślnie obowiązują wszystkie drogi i ścieżki, NASA SRTM, horyzont 5 km, próbki co 10 m i 72 kierunki. Inny profil lub horyzont ustaw przez `--model hybrid` lub `--zasieg 100`. Wszystkie parametry pokaże `.\widoki.cmd generuj --help`.
- `--drogi wszystkie` pobiera liniowe obiekty OSM highway, także drogi główne i rowerowe. Wyklucza m.in. budowę, projekty, perony i obszary. Pełna sieć pozwala później wybierać jej podzbiory lokalnie. Pojedyncze kategorie można łączyć np. `--drogi boczne sciezki szlaki`. Nie oznacza to prawa wstępu. Duże sieci zwiększają koszt pobierania, obliczeń i pamięci.

Przykładowy powrót do zapisanej analizy

```powershell
.\widoki.cmd lista --json
.\widoki.cmd generuj Tuchow --promien 8 --drogi szlaki --offline --json
.\widoki.cmd podglad 35742edc8e1e --offline
.\widoki.cmd eksport 35742edc8e1e panoramy.gpx
```

Testy konsoli znajdują się w `test_cli.py`. Test `smoke_viewer.py` używa Edge i najnowszej zapisanej analizy, sprawdza filtry, brak ruchu zewnętrznego oraz niezmienioną kolejkę.

### Instalacja od zera

```powershell
uv venv --python 3.12
uv pip install -r requirements.txt
npm ci --ignore-scripts
```

### Pierwsza analiza

1. Kliknij **Koło**, następnie środek i punkt na obwodzie. Prostokąt wyznacz dwoma przeciwległymi narożnikami. Przesuń znacznik ✥ lub wybierz **Przerysuj**, aby zmienić rozmiar. Esc kończy rysowanie. Zaznacz pola przy wszystkich potrzebnych obszarach.
2. Wybierz sieć. Kategorie sumują się. Opcja asfaltu dodatkowo wymaga `surface=asphalt`. Dane o dostępności trzeba sprawdzić osobno. Na małą próbę ustaw zasięg 5 km i krok 10 m.
3. **Sprawdź pokrycie** pokazuje braki, pliki, koszt samych rastrów i przy pełnych danych liczbę zgodnych próbek. **Pobierz braki** zapisuje dane bez liczenia horyzontu. Poczekaj na zakończenie zadania. Anulowanie działa między pobraniami i partiami. Po przerwaniu serwera wznów zadanie ręcznie.
4. **Przelicz** uruchamia analizę. Po zakończeniu wybierz **Pokaż na mapie**. W zakładce **Wyniki** możesz ponownie otworzyć warstwę, włączyć kilka naraz lub pobrać HTML albo GPX. Eksport GPX obejmuje 20 najwyżej ocenionych punktów z odstępem 1400 m bez filtrów. Podkład online wymaga internetu. Bez sieci pozostają siatka, wyniki i eksport.
5. Pliki trafiają do `.scenic-web` lub katalogu wskazanego przez zmienną środowiskową `WIDOKI_DATA`. Skasowanie obszaru zachowuje źródła i wyniki. Usunięcie warstwy zachowuje próbki oraz ich oceny. Usuwanie źródeł zostawia pliki importu.

Jeśli S3 jest niedostępne, można wstawić oryginalny GeoTIFF Copernicus GLO-30 do `.scenic-web/import/` i wybrać **Pobierz braki**. Dla próby 1 km w Limanowej z horyzontem 5 km potrzebny jest `Copernicus_DSM_COG_10_N49_00_E020_00_DEM.tif`. Przy pierwszym pobieraniu aplikacja sprawdza też plik CLI `.scenic-cache/N49_00_E020.tif`. Plik importu ma pierwszeństwo również przy ręcznym odświeżaniu.

### CLI i testy

```powershell
uv run --python 3.12 szlaki.py --radius 1 --range-km 5 --gpx -o Limanowa.html
.\.venv\Scripts\python.exe -X utf8 -m unittest -v
uv pip install playwright
.\.venv\Scripts\python.exe -X utf8 smoke.py
```

Ostatni test wymaga Edge. Uruchamia tymczasowy serwer na porcie 18765. CLI zachowuje oryginalny tryb Overpass dla szlaków. Dla danych PBF można dodać np. `--pbf malopolskie.osm.pbf --kinds trail side asphalt`. Aplikacja webowa korzysta z Overpass.

### Etapy i zakres weryfikacji

| Etap | Pliki                                           | Weryfikacja i ograniczenia                                                                                                                                                                                                                                                                                                                                       |
| ---- | ----------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| P0   | engine.py, szlaki.py, test_reference.py         | Oryginalny profil 72 kierunków, płaszczyzna, szczyt, dolina, grzbiet, polana, wspólne szlaki i dwukrotny eksport CLI. Web stosuje EPSG:2180 oraz inne położenie próbek niż CLI.                                                                                                                                                                           |
| P1   | network.py, catalog.py, test_app.py             | Siatka 10 km, SHA-256, bufor DEM z zapasem 150 m, sąsiednie pola OSM dla przeszkód do 2 km. Testy offline obejmują braki, pusty wynik, uszkodzenie, dodanie kategorii, zmianę DEM oraz nakładanie obszarów. Unieważnianie działa na poziomie pól. Na brzegach zaznaczeń środek skróconego fragmentu może wymagać nowej oceny.                      |
| P2   | app.py, worker.py, requirements.txt             | Kolejka, rzeczywiste przerwanie procesu po partii, wznowienie, dostępność poprzedniego wyniku i ponowne ważenie. Profil web-2180-v2 przechowuje sześć składowych, łuk ciągły i osiem sektorów. Brak automatycznego restartu procesu roboczego po awarii.                                                                                              |
| P3   | web/, package.json, package-lock.json, smoke.py | Edge z syntetycznym DEM i OSM, dwa obszary, odświeżenie, ranking, filtr, HTML offline. Frontend pobiera wycinek widoku, API udostępnia też MVT. Kafle MVT są zapisywane w SQLite na żądanie. Przy oddaleniu sąsiednie odcinki są upraszczane, heatmapa sumuje długości w siatce. Porównanie warstw może zliczyć wspólną długość wielokrotnie. |

W próbie rzeczywistej Limanowa 1 km pobrano OSM i wyznaczono 446 próbek na ok. 4,02 km. Serwer DEM przerwał połączenie TLS. Pełne przebiegi 1 km, 15 km i 40 km oraz pomiary czasu, RAM i dysku pozostają niezweryfikowane. Duże analizy i eksport wczytują próbki do RAM. Model GLO-30 może już zawierać korony drzew i zabudowę. Krok 10 m nie zwiększa rozdzielczości DEM.

Dane © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright), ODbL. Wysokości Copernicus DEM GLO-30, 2021.
