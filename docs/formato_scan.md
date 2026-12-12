# Formato dei setup Leica RTC360 (note di analisi)

Ricavato per analisi dei file; non è una specifica ufficiale.

## Struttura delle cartelle

- `<cartella rilievo>/SetupPositions`: XML con la posa di ogni setup (matrice 3x3 e traslazione).
- `<cartella rilievo>/*.tag`: XML con i collegamenti tra setup (`<id>_<id>_Offset`, matrice 4x4 per righe).
- `<setup>/VGFibGVPZkNvbnRlbnQ=` (Base64 di "TableOfContent"): XML con nome, elenco delle fette
  `.scan`, risoluzione, parametri cinematici di calibrazione, sensori (tilt, GNSS).
- `<setup>/*.scan`: fette di 500 colonne (l'ultima ha il resto).
- `<setup>/*.cubemap`: anteprime, sei facce da 1024x1024.

## File `.scan`

Little endian.

1. Intestazione di 28 byte: `"SCV8"`, `u32 8`, colonne della fetta, lunghezza dell'immagine
   delle distanze, righe (8333, oppure 4166 a risoluzione dimezzata), colonne, `u32 0x200001`.
2. Immagine delle **distanze**: JPEG XR a 32 bit, `colonne x righe`.
3. Intestazione di 16 byte (righe, colonne, 0, lunghezza) e immagine di **intensità**:
   JPEG a 8 bit in scala di grigi.
4. Un record per colonna: `u32 40`, indice colonna, righe, quattro `double`
   (azimut, angolo dello specchio alla riga 0, passo di azimut per riga, passo dello specchio),
   `u32` lunghezza della maschera, maschera di `ceil(righe/8)` byte, poi altri dati
   (conteggio dei bit a 1 e relativi byte) **non decifrati**.

## Valori dei pixel

I pixel JPEG XR sono interi a 32 bit con scala lineare fissa:

```
valore = (v + 2^29) * 300 / 2^31
```

Vale per le distanze in metri e, nelle anteprime, per gli angoli in radianti. L'intervallo
rappresentato è [-225, 375]; il valore 0 indica "nessun dato". I valori fuori da 0.4–150 m
sono rumore.

## Geometria

Con `el = el0 + passo_specchio * riga` e `a = az0 + passo_az * riga + c / cos(el)`,
dove `c = 90° - Mu` (parametro `Mu` della calibrazione):

```
x = d * cos(el) * sin(a)
y = d * cos(el) * cos(a)
z = d * sin(el)
```

L'azimut è orario a partire da +Y. L'angolo dello specchio supera 90° oltre lo zenit
(seconda faccia dello specchio).

## Anteprime `.cubemap`

Facce in ordine `PosY, NegY, NegX, PosX, PosZ, NegZ`. I file 0–3 contengono, nell'ordine,
profondità lungo l'asse della faccia, distanza, azimut e angolo dello specchio del campione
che ha generato il pixel; il file 4 l'intensità in virgola mobile. Sono stati usati come
riferimento per validare la geometria: gli angoli coincidono con il modello entro 0.3–0.6 mrad.

## Verifiche fatte

- Distanza delle due facce dello specchio nella zona di sovrapposizione: circa 1 mm.
- Sovrapposizione di due setup collegati con le pose salvate: massima a scala 1.000.
- Non applicati: gli altri parametri di calibrazione (`Lambda1/2`, `Epsilon`, `Soy`, `Vertex`, ...).
