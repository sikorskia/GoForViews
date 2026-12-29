# Widokowość dróg i szlaków

## Cel projektu

Zbuduj webaplikację, która pomaga wybierać widokowe odcinki na wędrówki, bieganie i rower. Użytkownik zaznacza na mapie jeden lub kilka obszarów, wybiera rodzaje dróg, pobiera brakujące dane na dysk, ustawia parametry i uruchamia analizę. Po zakończeniu włącza gotową warstwę wyników. Powrót do zapisanej analizy ma być natychmiastowy i nie wymagać dostępu do źródeł danych.

Wysoko oceniaj miejsca z szeroką panoramą w wielu kierunkach oraz miejsca wyraźnie wyniesione ponad otoczenie, nawet przy krótszym zasięgu widoku. Uwzględniaj przesłanianie przez teren, las i zabudowę. Koloruj poszczególne odcinki, bo jedna droga może prowadzić zarówno przez las, jak i otwartą grań.

## Punkt wyjścia dla agenta

- Zacznij od przeczytania `szlaki.py`. Jeśli nie ma go w repozytorium, poproś o ten plik przed refaktoryzacją. Nie zakładaj istnienia pozostałych plików z wcześniejszych eksperymentów.
- Zachowaj działające CLI, samodzielny eksport HTML i opcjonalny GPX. Zarówno CLI, jak i backend mają korzystać z jednego silnika obliczeniowego w Pythonie. Nie dodawaj własnego kodu C++. NumPy, Numba i biblioteki GIS z natywnymi zależnościami są dopuszczalne.
- Najpierw utrwal zachowanie prototypu w testach. Oddziel zmiany algorytmu od zmian interfejsu i architektury. Każdą zmianę punktacji oznacz nową wersją.
- Pracuj etapami. Po każdym etapie podaj zmienione pliki, sposób uruchomienia, wyniki testów i znane ograniczenia. Nie deklaruj obsługi pełnego obszaru na podstawie małej próby.

## Stan obecny

`szlaki.py` to skrypt CLI zawierający pobieranie, obliczenia oraz szablon HTML z JavaScriptem. Domyślne ustawienia to Limanowa, 49.70618 N, 20.42168 E, promień 40 km, próbki co około 10 m, horyzont do 100 km. Przykład uruchomienia z automatyczną instalacją zależności przez uv

```bash
uv run --python 3.12 szlaki.py --lat 49.70618 --lon 20.42168 --radius 40 --step 10 --range-km 100 --threads 8 --spacing 1400 --gpx -o Limanowa.html
```

| Obszar | Co już działa | Co wymaga zmian |
|---|---|---|
| Dane | Overpass, lokalne PBF, opcja Geofabrik, Copernicus GLO-30 | Wybór wielu obszarów i kategorii, niezależne pobieranie, kontrola kompletności |
| Sieć | Odcinki highway należące do relacji route=hiking lub foot, wspólne odcinki z listą relacji | Drogi spoza relacji pieszych, trwałe ID odcinków i próbek |
| Cache | Pliki w `.scenic-cache`, odpowiedzi JSON.GZ, wycinki, TIFF, wyniki NPZ | Indeks pokrycia, wersje źródeł, ponowne użycie części wspólnych, odświeżanie |
| Obliczenia | Python, Numba, analiza kierunkowa, przeszkody, klasy lasu | Parametry przez API, zadania w tle, zapis wyników cząstkowych, anulowanie |
| Prezentacja | Canvas w HTML, suwaki, wyszukiwarka szlaków i szczytów, heatmapa, TOP 20, GPX | Mapa bazowa do zaznaczania obszarów, załadowanie zapisanych warstw na żądanie |

Wcześniejsza mapa Limanowej o promieniu 40 km zawierała około 2465 km odcinków i 246 642 próbki. To skala do testów wydajności. Liczby zależą od wersji OSM. Samodzielny skrypt sprawdzono na rzeczywistych danych w promieniu 1 km. Pełny przebieg 40 km dla tej wersji wymaga weryfikacji.

## Docelowy przebieg pracy użytkownika

1. **Obszary.** Otwórz mapę bazową z drogami lokalnymi, miejscowościami i szczytami. Pozwól dodać kilka niezależnych zaznaczeń, nadać im nazwy, przesunąć, zmienić rozmiar, usunąć lub wybrać ponownie. W pierwszej wersji obsłuż koło i prostokąt. Wielokąt można dodać później. Pokaż promień lub powierzchnię oraz zasięg zapisanych danych.
2. **Sieć.** Pozwól wybrać dowolną kombinację kategorii. Zastosuj wybór przy pobieraniu danych OSM, a najpóźniej przed próbkowaniem dla PBF. Nie obliczaj widoczności na wszystkich drogach, żeby potem ukryć część z nich.
3. **Plan pobrania.** Pokaż, jakie dane są na dysku, których brakuje i które wymagają naprawy. Uwzględnij bufor na widoczność. Podaj szacunkowy rozmiar, jeśli jest dostępny. Samo przesunięcie mapy nie może uruchamiać pobierania danych analitycznych.
4. **Pobierz brakujące.** Zapisuj postęp na dysku. Pokaż etap, postęp, błędy oraz opcje anulowania i wznowienia. Po zakończeniu pokaż długość unikalnych odcinków i szacowaną liczbę próbek. Pozwól zakończyć pracę na tym etapie.
5. **Konfiguracja analizy.** Użytkownik ustawia parametry i widzi przewidywany zakres ponownego użycia wyników. Gdy zwiększenie zasięgu wymaga dodatkowego DEM, wróć do planu brakujących danych. Nie uruchamiaj niepełnej analizy po cichu.
6. **Przelicz.** Uruchom zadanie w tle dopiero na żądanie. Pozwól zamknąć kartę i wrócić do zadania po ID. Zapisuj ukończone części. Udostępnij kompletną wersję po walidacji. W czasie przeliczania poprzednia wersja pozostaje dostępna.
7. **Pokaż na mapie.** Włączaj, ukrywaj i porównuj zapisane wyniki. Zmiana koloru, progu, suwaka lub powiększenia nie uruchamia obliczeń widoczności. Zapewnij powrót do zapisanej analizy po restarcie i eksport HTML oraz GPX.

## Kategorie OSM

Poniższe reguły to proponowany punkt startowy. Trzymaj je w jednej wersjonowanej konfiguracji, wspólnej dla Overpass i PBF. Kategorie mogą się nakładać.

| Kategoria | Reguła początkowa |
|---|---|
| Drogi asfaltowe | Drogi z `surface=asphalt`. `paved` oznacza utwardzenie bez gwarancji asfaltu. Brak wartości oznacz jako nieznany. |
| Drogi boczne | Domyślnie `highway=unclassified/residential/living_street`. Osobne opcje dla `tertiary` i `service`. To przybliżenie klasy drogi, nie pomiar natężenia ruchu. |
| Ścieżki piesze | `highway=path/footway/pedestrian/steps` z uwzględnieniem dostępu pieszego. Mogą być nieoznakowane. |
| Znakowane szlaki piesze | Odcinki `highway` z relacji `type=route`, `route=hiking/foot`. Zachowaj ID, nazwę i kolor każdej relacji. Obecność w OSM nie gwarantuje oznakowania w terenie. |
| Opcjonalnie szuter i drogi leśne | `highway=track`, `tracktype` oraz `surface` jako osobne atrybuty. Sama klasa track nie przesądza o nawierzchni. |

- Domyślnie stosuj sumę zaznaczonych kategorii. Dodaj możliwość zawężenia nawierzchni, np. tylko asfaltowe drogi boczne. Pokazuj użytkownikowi aktualną regułę.
- Zachowaj `access`, `foot`, `bicycle`, `motor_vehicle`, `tunnel`, `bridge` oraz dostępne ograniczenia warunkowe. Oddziel ocenę widoku od dostępności. Nie sugeruj legalności przejazdu na podstawie widokowości.
- Jeden fragment drogi może należeć do kilku kategorii i szlaków. Licz jego długość i próbki raz, również w części wspólnej zaznaczeń. Nie deduplikuj równoległych dróg wyłącznie po bliskości.
- Geometria w API w GeoJSON WGS84, kolejność długość geograficzna, szerokość geograficzna. W UI podpisz pola jednoznacznie. Odległości, bufory i próbkowanie licz w metrach.

## Model widokowości

Zachowaj profil zgodny z `score_points` jako punkt odniesienia. Obecny wynik 0–100 jest średnią ocen w 72 kierunkach co 5°. Składniki mają maksymalnie 30 pkt za zasięg według progów odległości, 25 za wyniesienie względem otoczenia, 15 za spadek do niżej położonego widocznego terenu, 10 za liczbę widocznych przedziałów odległości, 10 za rozpiętość wysokości i 10 za logarytmiczny zasięg. Obserwator znajduje się 1,7 m nad modelem. Algorytm uwzględnia krzywiznę Ziemi i przybliżoną refrakcję.

- Panorama ≥5 km to suma kątów kierunków z widokiem na co najmniej 5 km. Nie jest to jeden ciągły wycinek widoku. Docelowo zapisuj też najdłuższy ciągły łuk z uwzględnieniem przejścia przez północ i rozkład widoku na sektory. Testuj premię dla wielu stron świata niezależnie od pojedynczego dalekiego widoku.
- Las wyznaczaj z `landuse=forest` i `natural=wood`, z zachowaniem otworów, np. polan. Przechowuj osobno informację wewnątrz/poza obrysem oraz klasę otwarte/skraj/głębia. Obecna granica skraju to około 15 m po obu stronach obrysu.
- Oddziel filtr położenia obserwatora od przesłaniania widoku przez pobliskie drzewa. Ukrycie leśnych odcinków nie usuwa drzew z analizy linii widzenia. W prototypie przeszkody OSM działają do 2 km, las ma przybliżoną wysokość 10 m, budynki 8 m.
- Copernicus GLO-30 to model powierzchni. Może zawierać wpływ koron drzew i zabudowy. Dodanie przeszkód bywa podwójnym naliczeniem. Porównaj wyniki z modelem gruntu i znanymi punktami przed zmianą domyślnych wag. Próbkowanie co 10 m nie daje dokładności pionowej ani poziomej modelu 10 m.
- Ranking i heatmapa powinny jawnie wskazywać zakres danych oraz aktywne filtry. Zachowaj możliwość rankingu całego obszaru i dodaj ranking wybranych odcinków. Domyślnie TOP 20 z minimalnym odstępem 1400 m. Przy zmianie kroku porównuj gęstość na podstawie długości odcinków, bo liczba próbek zależy od kroku.

## Parametry i koszt zmian

| Zmiana | Oczekiwane działanie |
|---|---|
| Obszar, typ sieci | Sprawdź pokrycie. Pobierz brakujące dane i policz tylko brakujące odcinki o zgodnej konfiguracji. |
| Krok próbkowania, domyślnie 10 m | Ponownie wyznacz próbki. Wykorzystaj wyniki tylko dla identycznych pozycji i modelu. |
| Zasięg do 100 km, liczba kierunków, wysokość obserwatora, wysokość przeszkód | Sprawdź bufor i przelicz zależne wyniki. Obecnie część wartości jest stała w kodzie. |
| Wagi oceny | Jeżeli zapisano wystarczające składowe, wykonaj tylko ponowne ważenie. W przeciwnym razie oznacz konieczność przeliczenia. |
| Liczba wątków, wielkość partii | Zmień wykonanie bez unieważniania poprawnych wyników. |
| Liczba TOP, odstęp, promień heatmapy | Przelicz agregaty z gotowych próbek bez analizy horyzontu. |
| Próg wyniku, kolory, krycie, grubość, filtr lasu, nazwa szlaku, minimalna panorama | Wyłącznie filtruj lub zmieniaj styl gotowej warstwy. |

## Proponowana architektura pierwszej wersji

Przyjmij lokalną aplikację dla jednego użytkownika jako wariant początkowy. Python na backendzie jest wymagany. Pozostałe technologie poniżej są propozycją, którą można dostosować do istniejącego repozytorium.

- **Frontend** — TypeScript, React, MapLibre GL JS z narzędziem do rysowania. Panel obszarów, typów dróg, danych, parametrów, zadań i zapisanych analiz. Interfejs po polsku. Kliknięcie odcinka pokazuje współrzędne, wynik, panoramę, las, nawierzchnię i przypisane szlaki.
- **Backend** — Python 3.12, FastAPI i walidacja modeli wejściowych. Rozdziel pobieranie danych, katalog plików, geometrię, silnik widoczności, agregacje i eksport. Nie wywołuj powłoki z parametrami przesłanymi przez przeglądarkę.
- **Zadania** — oddzielny proces roboczy i trwała kolejka w SQLite. Na początek jedno ciężkie zadanie CPU naraz z kontrolą wątków Numba i pamięci. API ma odpowiadać podczas obliczeń. Postęp przez odpytywanie API lub SSE.
- **Dysk** — katalog danych na komputerze uruchamiającym backend. SQLite z indeksem przestrzennym dla metadanych i pokrycia, pliki źródłowe i wyniki poza bazą. Rozważ GeoParquet dla odcinków i wyników, GeoTIFF dla DEM, MVT dla warstw. Nie wymagaj infrastruktury chmurowej do lokalnego startu.
- **Mapa** — oddziel podkład od wyników. Do przeglądarki wysyłaj tylko dane potrzebne dla aktualnego widoku i powiększenia. Upraszczaj geometrię przy oddaleniu, zachowaj pełną dokładność przy zbliżeniu. Nie przesyłaj całej analizy jako ogromnego JSON przy każdym otwarciu.
- **Tryb offline** — zapisane wyniki i eksport mają działać bez pobierania źródeł. Podkład internetowy może osobno wymagać sieci. Zapewnij lokalne tło awaryjne. Do pełnego podkładu offline użyj danych dopuszczających lokalne przechowywanie. Nie pobieraj masowo publicznych kafli standardowego serwera OSM. Zachowaj atrybucję OSM i Copernicus.

### Minimalny kontrakt API do uzgodnienia z frontendem

| Operacja | Odpowiedzialność |
|---|---|
| GET /areas, POST /areas, PATCH /areas/{id}, DELETE /areas/{id} | Zapis nazw i geometrii. Usunięcie zaznaczenia nie usuwa współdzielonych źródeł. |
| POST /coverage/plan | Lista obszarów, selektory sieci i zasięg. Zwróć pokrycie, braki, bufory i przewidywane koszty bez uruchamiania pobierania. |
| POST /downloads | Uruchom pobieranie braków na podstawie planu. Zwróć ID zadania lub informację o pełnym pokryciu. |
| POST /analyses | Przyjmij obszary, wersje danych i parametry. Zwróć istniejący wynik, ID zadania albo listę braków. |
| GET /jobs/{id}, POST /jobs/{id}/cancel, POST /jobs/{id}/resume | Stan, etap, przetworzone jednostki, liczba wszystkich jednostek, komunikat błędu i wznowienie. |
| GET /analyses, GET /analyses/{id} | Historia, metadane, konfiguracja, zasięg i statystyki. |
| GET /analyses/{id}/tiles/{z}/{x}/{y}.mvt | Warstwa odcinków z atrybutami do filtrowania. |
| GET /analyses/{id}/export | Eksport HTML lub GPX. |

Zadania mają stany queued, running, completed, failed, cancelled i interrupted. Po restarcie oznacz przerwane zadania i umożliwiaj wznowienie. Powtórzenie identycznego żądania nie powinno uruchomić równoległej kopii pracy. Backend lokalny domyślnie nasłuchuje na localhost. Klient przekazuje ID zasobów zamiast dowolnych ścieżek dyskowych i adresów źródeł.

## Cache na dysku — wymagania krytyczne

1. Prowadź niezależne warstwy dla źródeł, znormalizowanej sieci i przeszkód, próbek, wyników widoczności, agregatów oraz kafli prezentacji. Pliki nie mogą być jedyną informacją o pokryciu.
2. Podziel przestrzeń na stałe jednostki niezależne od środka aktualnej mapy. Dla każdej zapisuj zasięg, typ i kompletność danych, wersję selektora, źródło, datę, sumę kontrolną oraz ścieżkę. Rozróżniaj potwierdzony pusty wynik od błędu pobierania. Cache samych zapytań po ich tekście jest niewystarczający.
3. Dla DEM pokryj obszar próbek powiększony o maksymalny zasięg promieni i zapas interpolacji. Dla lasów i zabudowy dodaj bufor przeszkód. Dla sieci zachowaj ciągłość geometrii i członkostwo w relacjach na granicach jednostek. Granica Polski nie kończy widoczności.
4. Zapisuj stabilne ID drogi, wersję geometrii i pozycję wzdłuż drogi. Kotwicz próbki względem geometrii źródłowej przed przycięciem do zaznaczenia. Zapewnij spójny układ obliczeniowy dla ponownego użycia. Obecne lokalne współrzędne zależne od środka koła nie wystarczą.
5. Klucz wyniku obejmuje pozycję próbki, wersję algorytmu, parametry fizyczne oraz wersje wszystkich zależnych danych DEM i przeszkód. Zmiana stylu nie wpływa na ten klucz. Zmiana jednego pliku unieważnia wyłącznie zależne wyniki. Sam hash współrzędnych nie wystarcza.
6. Przy pełnym pokryciu nie wykonuj nawet zapytań kontrolnych do serwerów źródłowych. Odświeżaj na wyraźne polecenie. Przy częściowym pokryciu pobierz różnicę w granicach jednostek źródłowych. Zablokuj wielokrotne równoczesne pobranie tego samego zasobu.
7. Pisz do pliku tymczasowego, waliduj, przenoś atomowo i dopiero potem oznacz jako gotowy. Nie uznawaj niepełnego wyniku Overpass, błędu 429/5xx ani brakującego DEM za poprawny pusty obszar. Stosuj ograniczoną liczbę ponowień, opóźnienie i obsługę Retry-After.
8. Pokaż rozmiar cache, datę i źródło danych. Oddziel usuwanie wyników od usuwania źródeł. Przed czyszczeniem pokaż listę zależnych analiz. Nie kasuj współdzielonych plików przy usunięciu jednego obszaru.

## Kolejność prac i kryteria odbioru

### P0 — testy i oddzielenie silnika

- Utrwal mały zestaw testowy OSM i DEM, który działa bez sieci. Sprawdź płaski teren, szczyt, dolinę, grzbiet zasłaniający widok, polanę i dwa szlaki na wspólnej drodze.
- Wydziel kod z `local`, `sample`, `compute`, `score_points`, `classify`, `layers` i `main`. Porównaj wyniki z prototypem dla identycznych parametrów. Zachowaj samodzielny eksport.
- Usuń zależności silnika od konkretnego miejsca i szablonu HTML. Sprawdź wszystkie stałe zależne od 72 kierunków, kroku 5°, promienia 40 km i bufora 2 km przed udostępnieniem parametrów.

### P1 — pobieranie, cache i typy dróg

- Wprowadź wieloobszarowy plan pokrycia, kategorie oraz trwały katalog. Przetestuj wybór tylko szlaków, tylko asfaltu, połączenie kategorii i dodanie kolejnej kategorii do gotowego obszaru.
- Pobierz A, uruchom ponownie z odłączoną siecią, następnie dodaj częściowo nakładający się B. Potwierdź liczbę żądań do źródeł i liczbę ponownie policzonych próbek. Powtórzenie A ma dać zero pobrań i zero nowych obliczeń.
- Sprawdź przerwany zapis, uszkodzony plik, poprawną pustą odpowiedź, zmianę wersji DEM oraz obszar przy granicy państwa.

### P2 — backend i zadania

- Zaimplementuj API, kolejkę i możliwość anulowania. Test integracyjny ma obejmować restart procesu, wznowienie oraz odczyt starego wyniku podczas pracy nad nowym.
- Dodaj parametry modelu z walidacją i prognozą zużycia zasobów. Sprawdź, że zmiana zakresu analizy o brakujący bufor zgłasza brak danych przed startem.

### P3 — frontend i prezentacja

- Dostarcz pełny przebieg od zaznaczenia dwóch obszarów przez pobranie i analizę do wyświetlenia warstwy. Przetestuj odświeżenie przeglądarki, zmianę stylu, filtry, szczegóły odcinka i eksport.
- Wykonaj test najpierw na 1 km wokół Limanowej, potem 15 km wokół Krościenka nad Dunajcem i 40 km wokół Limanowej dla samych szlaków. Raportuj osobno czas pobierania, obliczeń i wyświetlania, szczytowe zużycie RAM, zajętość dysku oraz wyniki powtórnego uruchomienia. Dla pełnej sieci dróg zacznij od mniejszego obszaru.

## Poza pierwszą wersją

Planowanie tras od punktu do punktu, konta wielu użytkowników, synchronizacja w chmurze, automatyczne odświeżanie źródeł, LiDAR i sezonowe modelowanie koron drzew zostaw na później. Priorytetem jest lokalna, powtarzalna analiza wybranych odcinków bez zbędnych pobrań i obliczeń.
