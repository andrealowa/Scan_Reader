"""Controlla scala e posizione di due setup collegati.

Uso:  python verifiche/registrazione.py "<cartella rilievo>" 001 002

Porta i punti dei due setup nel sistema del rilievo con le pose salvate e misura quanta parte
della seconda nuvola cade su celle occupate dalla prima. La sovrapposizione e' massima quando
la scala delle distanze e' giusta: con scala 1.000 il metodo e' corretto.
"""
import sys

import _comune as c
import numpy as np


def campione(cartella):
    s = c.carica(cartella)
    cols, rows = np.nonzero(c.rtc.valid_points(s["r"]))
    cols, rows = cols[::7], rows[::7]
    p = c.rtc.to_xyz(s["r"], s["ang"], s["coll"], cols, rows)
    return p[np.linalg.norm(p, axis=1) < 20], s["pose"]


def chiavi(p, v):
    q = np.floor(p / v).astype(np.int64) + 100_000
    return (q[:, 0] << 40) | (q[:, 1] << 20) | q[:, 2]


def main():
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    p1, (r1, t1) = campione(c.trova_setup(sys.argv[1], sys.argv[2]))
    p2, (r2, t2) = campione(c.trova_setup(sys.argv[1], sys.argv[3]))

    def sovrapposizione(scala, voxel):
        a = (p1 * scala) @ r1.T + t1
        b = (p2[::4] * scala) @ r2.T + t2
        return np.isin(chiavi(b, voxel), np.unique(chiavi(a, voxel))).mean()

    scale = np.round(np.arange(0.96, 1.0401, 0.01), 2)
    for voxel in (0.10, 0.03):
        valori = [sovrapposizione(s, voxel) for s in scale]
        print(f"celle da {voxel * 100:.0f} cm:")
        for s, v in zip(scale, valori):
            print(f"   scala {s:.2f}  sovrapposizione {v:6.1%}" + ("   <-- massima" if v == max(valori) else ""))


if __name__ == "__main__":
    main()
