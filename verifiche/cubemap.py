"""Confronta il modello geometrico con le anteprime (.cubemap) calcolate dallo scanner.

Uso:  python verifiche/cubemap.py "<cartella setup>"

Le anteprime contengono, per ogni pixel di ogni faccia, azimut e angolo dello specchio del
campione che lo ha generato: sono un riferimento indipendente. Per ogni faccia stampa
quanto la geometria e' coerente e l'errore angolare del modello senza e con la correzione
di collimazione presa dalla calibrazione del setup.
"""
import re
import sys
from pathlib import Path

import _comune as c
import numpy as np

S = 2 ** 31 / 300
FACCE = "PosY NegY NegX PosX PosZ NegZ".split()


def estrai_facce(cartella, tmp):
    """Salva come .jxr le sei facce dei file cubemap 0..3 (profondita', distanza, azimut, specchio)."""
    file = sorted(cartella.glob("*.cubemap"), key=lambda p: int(p.name.split("-")[0]))[:4]
    for n, f in enumerate(file):
        dati = f.read_bytes()
        pos = [m.start() for m in re.finditer(rb"II\xbc\x01", dati)]
        for i, o in enumerate(pos):
            fine = pos[i + 1] if i + 1 < len(pos) else len(dati)
            lunghezza = int.from_bytes(dati[o - 16:o - 12], "little")    # campo presente nelle facce 0..3
            if 0 < lunghezza <= fine - o:
                fine = o + lunghezza
            (tmp / f"{n}_{i}.jxr").write_bytes(dati[o:fine])


def modello(az, el, coll):
    k = np.cos(el)
    k = np.where(np.abs(k) < 0.1, np.copysign(0.1, k), k)
    a = az + coll / k
    return np.stack([np.cos(el) * np.sin(a), np.cos(el) * np.cos(a), np.sin(el)], 1)


def errore(dati, coll):
    u, w, az, el = dati
    q = np.stack([u, w, np.ones_like(u)], 1)
    q /= np.linalg.norm(q, axis=1)[:, None]
    p = modello(az, el, coll)
    ok = np.abs(np.cos(el)) > 0.35
    for _ in range(4):
        U, _, Vt = np.linalg.svd(p[ok].T @ q[ok])
        M = U @ Vt
        e = np.linalg.norm(p - q @ M.T, axis=1)
        ok = (np.abs(np.cos(el)) > 0.35) & (e < max(3 * np.median(e[np.abs(np.cos(el)) > 0.35]), 0.003))
    return np.median(e[np.abs(np.cos(el)) > 0.35]), M


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    cartella = Path(sys.argv[1])
    coll = c.rtc.collimation(c.rtc.ET.parse(cartella / "VGFibGVPZkNvbnRlbnQ=").getroot())
    with c.cartella_temporanea() as t:
        tmp = Path(t)
        estrai_facce(cartella, tmp)
        c.decodifica_cartella(tmp)
        print(f"collimazione dalla calibrazione: {coll * 1000:.2f} mrad\n")
        print(f"{'faccia':7s} {'valida':>8s} {'coerenza':>9s} {'errore senza':>13s} {'errore con':>11s}  rotazione = permutazione di assi")
        for i, nome in enumerate(FACCE):
            try:
                f = [np.fromfile(tmp / f"{n}_{i}.jxr.raw", "<i4").reshape(1024, 1024)[3::7, 3::7] for n in range(4)]
            except FileNotFoundError:
                print(f"{nome:7s} faccia non decodificata")
                continue
            yy, xx = np.mgrid[0:1024, 0:1024][:, 3::7, 3::7]
            u, w = (xx + .5) / 512 - 1, (yy + .5) / 512 - 1
            prof, dist, az, el = [(a.astype(np.float64) + 2 ** 29) / S for a in f]
            ok = (dist > 0.5) & (dist < 60) & (prof > 0.3) & (az >= 0) & (az < 6.3) & (el >= 0) & (el < 6.3)
            coerente = np.abs(dist[ok] / prof[ok] / np.sqrt(1 + u[ok] ** 2 + w[ok] ** 2) - 1) < 0.003
            sel = (u[ok][coerente], w[ok][coerente], az[ok][coerente], el[ok][coerente])
            e0, M = errore(sel, 0.0)
            e1, M = errore(sel, coll)
            perm = bool(np.allclose(np.abs(M).max(1), 1, atol=0.01) and abs(np.linalg.det(M) - 1) < 0.01)
            print(f"{nome:7s} {ok.sum():8d} {coerente.mean():9.1%} {e0 * 1000:10.2f} mrad {e1 * 1000:8.2f} mrad  {'si' if perm else 'NO'}")
        print("\nL'errore con la collimazione dovrebbe essere piu' basso e, per le facce laterali,"
              " vicino alla risoluzione del pixel (circa 0.5 mrad).")


if __name__ == "__main__":
    main()
