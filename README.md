# Scan_Reader

Strumenti per leggere i rilievi grezzi **Leica RTC360** (cartelle di setup con file `.scan`),
esportarli in **E57** e togliere i punti visti attraverso le pareti vetrate di un locale.

Il formato `.scan` non è documentato da Leica: la lettura è stata ricavata analizzando i file
e verificata contro le anteprime calcolate dallo scanner stesso. Dettagli in
[docs/formato_scan.md](docs/formato_scan.md).

## Requisiti

- Windows (JPEG XR e JPEG sono decodificati con i codec di sistema, via PowerShell)
- Python 3.10+ con `numpy`

## Strumenti

### `rtc360_to_e57.py` — da setup grezzo a E57

```powershell
python rtc360_to_e57.py "C:\rilievo\Est 001-XXXX" Est_001.e57
```

Scrive un E57 con coordinate, intensità, indici di riga e colonna e la posa di registrazione
presa da `SetupPositions`. Scarta il rumore (cielo, assenza di ritorno) con un filtro di
coerenza tra punti vicini. Legge anche le scansioni a risoluzione dimezzata.

### `riconosci_locale.py` — pareti e porta, in automatico

```powershell
python riconosci_locale.py "C:\rilievo" locale.json
```

Per un locale rettangolare:

1. distingue le stazioni interne da quelle esterne dalla superficie continua sopra la testa;
2. ricava l'orientamento dagli elementi verticali e l'ingombro dal soffitto;
3. aggancia ogni lato alla parete più estesa lì vicino;
4. trova la porta dove un collegamento tra stazione esterna e interna attraversa una parete.

### `separa_vetri.py` — toglie i punti oltre il vetro

```powershell
python separa_vetri.py "C:\rilievo" locale.json cartella_uscita
```

Scarta i punti il cui raggio attraversa una parete, tranne quelli visti dalla porta aperta
(lo stato aperto/chiuso è rilevato per ogni stazione). Per ogni stazione scrive
`*_pulita.e57` e `*_oltre_vetro.e57` (i punti scartati, per controllarli).

Formato di `locale.json`: `angoli` (quattro punti `[x, y]` in metri nel sistema del rilievo),
`quota_sommita_pareti`, `porta` (`parete`, `da_a_metri`, `quota_da_a`).

## Limiti

- Della calibrazione dello strumento viene applicata solo la collimazione (da `Mu`); gli altri
  parametri sono ignorati. Non è un sostituto di Cyclone per misure certificate.
- Un solo locale, rettangolare. La porta richiede un collegamento interno-esterno che la attraversi.
- Le soglie sono state messe a punto su un solo rilievo.

## Dati

Il repository non contiene rilievi, nuvole di punti o piante: sono dati di lavoro.
