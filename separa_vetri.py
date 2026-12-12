"""Toglie dalle scansioni i punti visti attraverso le pareti vetrate di un locale.

Uso:  python separa_vetri.py "<cartella rilievo>" locale.json <cartella uscita> [stazioni...]

Per ogni stazione:
  * capisce da sola se e' interna o esterna (continuita' della superficie sopra la testa);
  * capisce se dalla sua posizione la porta d'ingresso risulta aperta;
  * scarta i punti il cui raggio attraversa una parete vetrata, tranne quelli
    passati dalla porta aperta;
  * scrive <nome>_pulita.e57 e <nome>_oltre_vetro.e57 (i punti scartati).

Le pareti (rettangolo del locale) e la porta sono descritte nel file JSON:
non vengono ancora riconosciute automaticamente.
"""
import json
import sys
from pathlib import Path

import numpy as np

import rtc360_to_e57 as rtc

MARGIN = 0.30          # m: telai, tende e vetro stesso restano
INDOOR_THRESHOLD = 0.65


class Room:
    def __init__(self, cfg):
        c = np.array(cfg["angoli"], float)                  # angoli in senso antiorario o orario
        centre = c.mean(0)
        self.walls = []
        for k in range(len(c)):
            a, b = c[k], c[(k + 1) % len(c)]
            d = (b - a) / np.linalg.norm(b - a)
            n = np.array([-d[1], d[0]])
            if n @ (a - centre) < 0:
                n = -n                                       # normale verso l'esterno
            self.walls.append((n, n @ a))
        self.top = cfg["quota_sommita_pareti"]
        door = cfg["porta"]
        k = door["parete"]
        a, b = c[k], c[(k + 1) % len(c)]
        self.door_wall = k
        self.door_origin = a
        self.door_dir = (b - a) / np.linalg.norm(b - a)
        self.door_s = door["da_a_metri"]
        self.door_z = door["quota_da_a"]

    def signed(self, p):
        """Distanza da ogni parete, positiva verso l'esterno."""
        return np.stack([p[..., :2] @ n - off for n, off in self.walls], -1)

    def door_is_open(self, pts):
        """Porta aperta se si vedono gli stipiti e il vano e' vuoto."""
        n, off = self.walls[self.door_wall]
        q = pts[np.abs(pts[:, :2] @ n - off) < 0.15]
        s = (q[:, :2] - self.door_origin) @ self.door_dir
        (s0, s1), (z0, z1) = self.door_s, self.door_z
        h = (q[:, 2] > z0 + 0.35) & (q[:, 2] < z1 - 0.3)
        hole = (h & (s > s0 + 0.35) & (s < s1 - 0.35)).sum()
        jambs = (h & ((np.abs(s - s0 + 0.05) < 0.15) | (np.abs(s - s1 - 0.05) < 0.15))).sum()
        return bool(jambs > 300 and hole < 0.03 * jambs)

    def through_glass(self, origin, pts, door_open):
        """True per i punti raggiunti attraversando una parete vetrata."""
        so = self.signed(origin)
        sp = self.signed(pts)
        diff = sp - so
        with np.errstate(divide="ignore", invalid="ignore"):
            t = -so / diff
        inside_station = so.max() < 0
        bad = np.zeros(len(pts), bool)
        if inside_station:
            # primo attraversamento verso l'esterno
            te = np.where(sp > 0, t, np.inf)
            wall = te.argmin(1)
            tc = te[np.arange(len(pts)), wall]
            crossed = (sp.max(1) > MARGIN) & np.isfinite(tc)
        else:
            # intersezione del raggio con il locale (convesso)
            t_in = np.where(diff < 0, t, -np.inf)
            t_out = np.where(diff > 0, t, np.inf)
            t_out = np.where((diff == 0) & (so > 0), -np.inf, t_out)
            wall = t_in.argmax(1)
            tc = t_in.max(1)
            leave = np.minimum(t_out.min(1), 1.0)
            length = np.linalg.norm(pts - origin, axis=1)
            deep = sp.max(1) < -MARGIN                       # punto dentro il locale
            across = (sp.max(1) > MARGIN) & ((leave - tc) * length > 2 * MARGIN)
            crossed = (tc > 0) & (tc < leave) & (deep | across)
        idx = np.nonzero(crossed)[0]
        x = origin + tc[idx, None] * (pts[idx] - origin)     # punto di attraversamento
        hit = x[:, 2] < self.top                             # sopra la parete non c'e' vetro
        if door_open:
            s = (x[:, :2] - self.door_origin) @ self.door_dir
            by_door = ((wall[idx] == self.door_wall)
                       & (s > self.door_s[0]) & (s < self.door_s[1])
                       & (x[:, 2] < self.door_z[1]))
            if not inside_station:
                # dalla porta si tiene cio' che sta nel locale, non cio' che esce dall'altro lato
                by_door &= self.signed(pts[idx]).max(1) < MARGIN
            hit &= ~by_door
        bad[idx[hit]] = True
        return bad


def overhead_continuity(local):
    """Quota del cielo (sopra 30 gradi) occupata da una superficie continua."""
    d = np.linalg.norm(local, axis=1)
    el = np.degrees(np.arcsin(np.clip(local[:, 2] / d, -1, 1)))
    m = el > 30
    az = np.degrees(np.arctan2(local[m, 1], local[m, 0])) % 360
    d, el = d[m], el[m]
    cell = az.astype(np.int64) * 1000 + (el - 30).astype(np.int64)
    order = np.lexsort((d, cell))
    cell, d = cell[order], d[order]
    u, start, cnt = np.unique(cell, return_index=True, return_counts=True)
    k = cnt >= 8
    u, start, cnt = u[k], start[k], cnt[k]
    spread = (d[start + 3 * cnt // 4] - d[start + cnt // 4]) / d[start + cnt // 2]
    weight = np.cos(np.radians(30.5 + u % 1000))
    total = 360 * np.cos(np.radians(30.5 + np.arange(60))).sum()
    return float((weight * (spread < 0.03)).sum() / total)


def process(folder, room, out_dir, write=True):
    toc, r, inten, angles = rtc.read_setup(folder)
    name = toc.get("Name", folder.name)
    pose = rtc.read_pose(folder, toc.get("Id"))
    if pose is None:
        raise ValueError(f"{name}: posizione di registrazione assente")
    rot, tr = pose
    coll = rtc.collimation(toc)
    mask = rtc.valid_points(r)
    cols, rows = np.nonzero(mask)

    # campione per le decisioni sulla stazione (circa 7 milioni di punti)
    step = max(1, len(cols) // 7_000_000)
    local = rtc.to_xyz(r, angles, coll, cols[::step], rows[::step])
    sample = local @ rot.T + tr
    continuity = overhead_continuity(local)
    indoor = continuity > INDOOR_THRESHOLD
    door_open = room.door_is_open(sample)
    inside_room = bool(room.signed(tr).max() < 0)

    bad = np.zeros(len(cols), bool)
    for s in range(0, len(cols), 2_000_000):
        e = s + 2_000_000
        p = rtc.to_xyz(r, angles, coll, cols[s:e], rows[s:e]) @ rot.T + tr
        bad[s:e] = room.through_glass(tr, p, door_open)

    info = dict(stazione=name, interna=bool(indoor), continuita_sopra=round(continuity, 2),
                dentro_il_locale=inside_room, porta_aperta=door_open,
                punti=int(len(cols)), oltre_vetro=int(bad.sum()))
    if write and bad.sum() > 1000:
        stem = name.replace("  ", " ").replace(" ", "_")
        for suffix, sel in (("pulita", ~bad), ("oltre_vetro", bad)):
            m = np.zeros_like(mask)
            m[cols[sel], rows[sel]] = True
            rtc.write_e57(out_dir / f"{stem}_{suffix}.e57", f"{name} {suffix}",
                          pose, r, inten, angles, coll, m)
    return info


def main():
    if len(sys.argv) < 4:
        sys.exit(__doc__)
    survey, cfg, out_dir = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    room = Room(json.loads(cfg.read_text(encoding="utf-8")))
    out_dir.mkdir(parents=True, exist_ok=True)
    wanted = sys.argv[4:]
    results = []
    for folder in sorted(p for p in survey.iterdir() if p.is_dir()):
        number = folder.name.split("-")[0].split()[-1]
        if wanted and number not in wanted:
            continue
        info = process(folder, room, out_dir)
        results.append(info)
        print(f"{info['stazione']:9s} {'interna' if info['interna'] else 'esterna'} "
              f"(sopra {info['continuita_sopra']:.0%}) porta {'aperta' if info['porta_aperta'] else '  -   '} "
              f"scartati {info['oltre_vetro']:>10,} su {info['punti']:>10,} "
              f"({info['oltre_vetro'] / info['punti']:.1%})", flush=True)
    (out_dir / "riepilogo.json").write_text(json.dumps(results, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
