# GoForViews

**GoForViews to eksperymentalny projekt dotyczący widokowych dróg i szlaków w Małopolsce.** Mapa pomaga znaleźć odcinki z rozległą panoramą podczas planowania biegu, wycieczki rowerowej lub spaceru.

**[Otwórz demo](https://sikorskia.github.io/GoForViews/)** · [Mapa z filtrami](https://sikorskia.github.io/GoForViews/filters.html)

Demo działa w przeglądarce bez instalacji. Wybierz na mapie punkty trasy i otwórz je w Mapy.com. Widok z wybranego miejsca możesz też sprawdzić w Google Street View, jeśli są dostępne zdjęcia.

## Jak czytać mapę

Im bliżej czerwieni, tym rozleglejszy widok przewiduje model. Każdy odcinek ma własną ocenę. Demo pokazuje wybrane drogi na otwartym terenie od 15 punktów. Od 35 punktów kolor pozostaje czerwony.

Co około 10 metrów algorytm sprawdza widoczność w 72 kierunkach do 5 km. Uwzględnia ukształtowanie terenu, lasy i zabudowę. Ocenę uśrednia ze wszystkich kierunków, więc otwarty grzbiet może wypaść lepiej niż pojedynczy daleki prześwit.

Wyniki są orientacyjne. Przed wycieczką sprawdź dostępność i stan drogi.

## Uruchomienie lokalne

Pobierz projekt przez **Code → Download ZIP**, rozpakuj go i otwórz terminal w katalogu z plikiem `README.md`.

Do przeglądania gotowej mapy wystarczy Python 3.12. Uruchom serwer i otwórz [mapę lokalną](http://127.0.0.1:8080/).

```powershell
python -m http.server 8080 --bind 127.0.0.1 --directory pages
```

Do własnych analiz w Windows zainstaluj także Node.js z npm. W PowerShell wykonaj kolejno

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm ci --ignore-scripts
.\Uruchom.cmd
```

Otwórz [aplikację](http://127.0.0.1:8765/), zaznacz obszar i wybierz rodzaje dróg. Kliknij **Sprawdź pokrycie**, **Pobierz braki**, a po pobraniu danych **Przelicz**. Przy kolejnych uruchomieniach wystarczy `Uruchom.cmd`. Serwer zatrzymasz skrótem `Ctrl+C`.

## Dane

Drogi i przeszkody © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright), ODbL. Gotowa mapa korzysta z modelu wysokości [NASA SRTMGL1](https://step.esa.int/auxdata/dem/SRTMGL1/) i granic administracyjnych GUGiK.
