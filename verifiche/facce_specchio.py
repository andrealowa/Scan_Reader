"""Confronta le due facce dello specchio nella zona vista due volte.

Uso:  python verifiche/facce_specchio.py "<cartella setup>"

Lo scanner copre circa 183 gradi di azimut: le ultime colonne con una faccia dello specchio
rivedono la zona delle prime colonne con l'altra faccia. Se la geometria e' giusta, le
distanze coincidono e le intensita' sono correlate. Si confronta il modello senza e con la
correzione di collimazione.
"""
import sys

import _comune as c
import numpy as np

RISOLUZIONE = 0.0007            # rad, cella di confronto


def punti(s, colonne, righe, coll):
    ang = s["ang"]
    p = c.rtc.to_xyz(s["r"], ang, coll, np.repeat(colonne, len(righe)), np.tile(righe, len(colonne)))
    d = s["r"][np.repeat(colonne, len(righe)), np.tile(righe, len(colonne))]
    inten = s["i"][np.repeat(colonne, len(righe)), np.tile(righe, len(colonne))]
    ok = (d > 0.5) & (d < 30) & (inten > 8)
    p, d, inten = p[ok], d[ok], inten[ok]
    return np.arctan2(p[:, 1], p[:, 0]), np.arcsin(p[:, 2] / d), d, inten


def chiavi(t, e):
    return (np.round(t / RISOLUZIONE).astype(np.int64) << 20) + np.round(e / RISOLUZIONE).astype(np.int64)


def confronta(s, coll):
    n_col, n_righe = s["r"].shape
    k = lambda x: int(round(x * n_righe / 8333))
    ultime = np.arange(n_col - 234, n_col)
    prime = np.arange(0, 234)
    a = punti(s, ultime, np.arange(k(200), k(3200)), coll)                   # faccia 1 (sopra lo zenit)
    b = punti(s, prime, np.arange(n_righe - k(3200), n_righe - k(200)), coll)  # faccia 2
    ka, kb = chiavi(a[0], a[1]), chiavi(b[0], b[1])
    ua, ia = np.unique(ka, return_index=True)
    ub, ib = np.unique(kb, return_index=True)
    _, x, y = np.intersect1d(ua, ub, return_indices=True)
    ia, ib = ia[x], ib[y]
    diff = np.abs(a[2][ia] - b[2][ib])
    return len(ia), np.median(diff) * 1000, np.corrcoef(a[3][ia], b[3][ib])[0, 1]


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    s = c.carica(sys.argv[1])
    print(f"collimazione dalla calibrazione: {s['coll'] * 1000:.2f} mrad")
    for nome, coll in (("senza correzione", 0.0), ("con correzione  ", s["coll"])):
        n, mediana, corr = confronta(s, coll)
        print(f"{nome}: {n:7d} coppie | scarto mediano di distanza {mediana:6.2f} mm | correlazione intensita' {corr:.3f}")
    print("\nCon la correzione la correlazione deve salire (circa 0.95) e lo scarto restare di pochi mm.")


if __name__ == "__main__":
    main()
