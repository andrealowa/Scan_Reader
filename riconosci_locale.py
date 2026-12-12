"""Riconosce pareti e porte di un locale a pianta rettangolare da un rilievo RTC360.

Uso:  python riconosci_locale.py "<cartella rilievo>" locale.json

1. divide le stazioni in interne ed esterne (superficie continua sopra la testa);
2. ricava l'orientamento dagli elementi verticali visti dall'interno;
3. prende l'ingombro del soffitto e aggancia ogni lato alla parete piu' estesa vicina;
4. cerca la porta dove un collegamento tra stazione esterna e interna attraversa
   una parete: stipiti e architrave attorno a quel punto.

Limiti: un solo locale, rettangolare.
"""
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np

import rtc360_to_e57 as rtc
from separa_vetri import INDOOR_THRESHOLD, overhead_continuity


def load_survey(survey):
    """Campione di punti (coordinate rilievo) per ogni stazione, piu' i collegamenti."""
    stations = {}
    for folder in sorted(p for p in survey.iterdir() if p.is_dir()):
        toc, r, _, angles = rtc.read_setup(folder)
        rot, tr = rtc.read_pose(folder, toc.get("Id"))
        cols, rows = np.nonzero(rtc.valid_points(r))
        step = max(1, len(cols) // 7_000_000)
        local = rtc.to_xyz(r, angles, rtc.collimation(toc), cols[::step], rows[::step])
        stations[toc.get("Id")] = dict(name=toc.get("Name"), p=(local @ rot.T + tr).astype(np.float32), o=tr)
        print("letta", toc.get("Name"), flush=True)
    return stations, read_links(survey)


def read_links(survey):
    links = set()
    for tag in survey.glob("*.tag"):
        for e in ET.parse(tag).getroot().iter("entry"):
            m = re.match(r"([0-9a-f-]{36})_([0-9a-f-]{36})_Offset$", e.get("key"))
            if m:
                links.add((m[1], m[2]))
    return sorted(links)


def cells(xy, size):
    """Indici interi delle celle quadrate occupate."""
    return np.floor(xy / size).astype(np.int64)


def tall_structures(pts, floor):
    """Centri delle celle di 5 cm che contengono elementi verticali alti almeno 1,5 m."""
    q = pts[(pts[:, 2] > floor + 0.4) & (pts[:, 2] < floor + 3.4)]
    c = cells(q[:, :2], 0.05) + 100_000
    h = ((q[:, 2] - floor - 0.4) / 0.25).astype(np.int64)
    key = (c[:, 0] * 1_000_000 + c[:, 1]) * 16 + h
    u = np.unique(key) // 16
    cell, n = np.unique(u, return_counts=True)
    cell = cell[n >= 6]
    xy = np.stack([cell // 1_000_000, cell % 1_000_000], 1) - 100_000
    return (xy + 0.5) * 0.05


def orientation(xy):
    """Angolo (0..90 gradi) per cui le pareti risultano allineate agli assi."""
    def sharpness(a):
        c, s = np.cos(a), np.sin(a)
        total = 0.0
        for axis in ((c, s), (-s, c)):
            h = np.bincount(((xy @ axis) / 0.05).astype(np.int64) + 20_000)
            total += float((h.astype(float) ** 2).sum())
        return total

    coarse = max(np.radians(np.arange(0, 90, 0.5)), key=sharpness)
    return max(coarse + np.radians(np.arange(-0.5, 0.5, 0.05)), key=sharpness)


def connected_cells(uv, seeds, size=0.5, minimum=20):
    """Celle occupate e collegate tra loro a partire dalle posizioni delle stazioni."""
    c, n = np.unique(cells(uv, size), axis=0, return_counts=True)
    occupied = set(map(tuple, c[n >= minimum]))
    todo = []
    for seed in seeds:
        here = cells(seed, size)
        todo += [cell for cell in occupied if abs(cell[0] - here[0]) <= 3 and abs(cell[1] - here[1]) <= 3]
    seen = set(todo)
    while todo:
        x, y = todo.pop()
        for nb in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if nb in occupied and nb not in seen:
                seen.add(nb)
                todo.append(nb)
    return (np.array(sorted(seen)) + 0.5) * size


def find_walls(indoor, floor):
    pts = np.vstack([s["p"] for s in indoor])
    tall = tall_structures(pts, floor)
    a = orientation(tall)
    axes = np.array([[np.cos(a), np.sin(a)], [-np.sin(a), np.cos(a)]])
    tall_uv = tall @ axes.T

    # ingombro del soffitto. L'altezza massima si misura sopra le stazioni (oltre 75
    # gradi): cosi' le chiome e le case viste attraverso i vetri non contano.
    zenith, high = [], []
    for st in indoor:
        v = st["p"] - st["o"]
        flat = np.hypot(v[:, 0], v[:, 1])
        zenith.append(st["p"][v[:, 2] > 3.7 * flat, 2])
    ceiling = float(np.percentile(np.concatenate(zenith), 95)) + 0.8
    for st in indoor:
        v = st["p"] - st["o"]
        steep = v[:, 2] > 0.36 * np.hypot(v[:, 0], v[:, 1])
        z = st["p"][:, 2]
        high.append(st["p"][steep & (z > floor + 3.3) & (z < ceiling)])
    region = connected_cells(np.vstack(high)[:, :2] @ axes.T,
                             [st["o"][:2] @ axes.T for st in indoor])
    lo, hi = np.percentile(region, 0.5, axis=0), np.percentile(region, 99.5, axis=0)
    print("ingombro soffitto: %.1f x %.1f m" % tuple(hi - lo))

    sides = []
    for axis, edge, sign in ((0, lo[0], -1), (1, lo[1], -1), (0, hi[0], 1), (1, hi[1], 1)):
        other = 1 - axis
        span = (tall_uv[:, other] > lo[other]) & (tall_uv[:, other] < hi[other])
        v = tall_uv[span]
        # il tetto puo' sporgere oltre la parete: si cerca soprattutto verso l'interno
        candidates = edge - sign * np.arange(-1.0, 4.0, 0.02)
        length = hi[other] - lo[other]
        cover = []
        for x in candidates:
            near = v[np.abs(v[:, axis] - x) < 0.07, other]
            cover.append(len(np.unique((near / 0.25).astype(np.int64))) / (length / 0.25))
        cover = np.array(cover)
        # tra le linee quasi altrettanto estese, la piu' vicina al bordo del soffitto
        good = candidates[cover > 0.85 * cover.max()]
        x = good[np.argmin(np.abs(good - edge))]
        normal = axes[axis] * sign
        sides.append([normal, x * sign, float(cover.max())])

    # rifinitura: retta ai minimi quadrati sui punti vicini a ogni lato
    walls = []
    band = pts[(pts[:, 2] > floor + 0.4) & (pts[:, 2] < floor + 3.4)][:, :2]
    for k, (n, off, cover) in enumerate(sides):
        for tol in (0.15, 0.08, 0.05):
            d = np.array([-n[1], n[0]])
            others = [s for j, s in enumerate(sides) if (j - k) % 2 == 1]
            near = band[np.abs(band @ n - off) < tol]
            for m, moff, _ in others:
                near = near[near @ m - moff < 0.1]
            centre = near.mean(0)
            u = np.linalg.svd(near - centre, full_matrices=False)[2][0]
            new = np.array([-u[1], u[0]])
            if new @ n < 0:
                new = -new
            if new @ n < np.cos(np.radians(1.0)):          # non ruotare oltre 1 grado
                new = n
            n, off = new, float(np.median(near @ new))
        walls.append((n, off, cover))
    return walls, pts


def corners_from(walls):
    def cross(a, b):
        return np.linalg.solve(np.array([a[0], b[0]]), np.array([a[1], b[1]]))
    return [cross(walls[k - 1], walls[k]) for k in range(len(walls))]


def wall_top(walls, corners, pts, floor):
    """Quota piu' alta in cui la parete e' ancora presente su almeno l'80% della lunghezza."""
    tops = []
    for k, (n, off, _) in enumerate(walls):
        a, b = corners[k], corners[(k + 1) % 4]
        length = np.linalg.norm(b - a)
        d = (b - a) / length
        q = pts[np.abs(pts[:, :2] @ n - off) < 0.08]
        s = (q[:, :2] - a) @ d
        inside = (s > 0) & (s < length)
        s, z = s[inside], q[inside, 2]
        found = None
        for level in np.arange(floor + 2.0, floor + 8.0, 0.1):
            m = (z >= level) & (z < level + 0.1)
            if len(np.unique((s[m] / 0.25).astype(np.int64))) > 0.8 * length / 0.25:
                found = level + 0.1
        if found is not None:
            tops.append(found)
    return float(np.median(tops))


def find_door(walls, corners, floor, first, second):
    """Cerca il vano dove il tragitto tra due stazioni attraversa una parete."""
    for k, (n, off, _) in enumerate(walls):
        da, db = n @ first["o"][:2] - off, n @ second["o"][:2] - off
        if da * db >= 0:
            continue
        x = first["o"] + da / (da - db) * (second["o"] - first["o"])
        a, b = corners[k], corners[(k + 1) % 4]
        length = np.linalg.norm(b - a)
        d = (b - a) / length
        s0 = (x[:2] - a) @ d
        if not 0 < s0 < length:
            continue
        pts = np.vstack([first["p"], second["p"]])
        q = pts[np.abs(pts[:, :2] @ n - off) < 0.12]
        s = (q[:, :2] - a) @ d - s0
        h = q[:, 2] - floor
        grid = np.zeros((120, 80), bool)                     # s: -3..3 m, h: 0..4 m, celle 5 cm
        i, j = ((s + 3) / 0.05).astype(int), (h / 0.05).astype(int)
        ok = (np.abs(s) < 2.999) & (h >= 0) & (h < 3.999)
        grid[i[ok], j[ok]] = True
        column = grid[:, 6:36].mean(1)                       # riempimento tra 0,3 e 1,8 m
        left = next((c for c in range(60, -1, -1) if column[c] > 0.6), None)
        right = next((c for c in range(60, 120) if column[c] > 0.6), None)
        if left is None or right is None:
            continue
        width = (right - left - 1) * 0.05
        if not 0.7 <= width <= 3.5:
            continue
        row = grid[left + 1:right].mean(0)
        top = next((r for r in range(34, 80) if row[r] > 0.7), None)
        if top is None:
            continue
        s_from = s0 - 3 + (left + 1) * 0.05
        s_to = s0 - 3 + right * 0.05
        return dict(parete=k,
                    da_a_metri=[round(float(s_from) - 0.05, 2), round(float(s_to) + 0.05, 2)],
                    quota_da_a=[round(floor - 0.1, 2), round(floor + top * 0.05, 2)])
    return None


def recognise(stations, links):
    for s in stations.values():
        s["continuity"] = overhead_continuity(s["p"] - s["o"])
        s["indoor"] = s["continuity"] > INDOOR_THRESHOLD
    indoor = [s for s in stations.values() if s["indoor"]]
    if not indoor:
        raise SystemExit("Nessuna stazione interna riconosciuta.")
    floors = []
    for s in indoor:
        near = s["p"][np.linalg.norm(s["p"][:, :2] - s["o"][:2], axis=1) < 4, 2]
        floors.append(np.percentile(near, 3))
    floor = float(np.median(floors))

    walls, pts = find_walls(indoor, floor)
    corners = corners_from(walls)
    top = wall_top(walls, corners, pts, floor)

    doors = []
    for a, b in links:
        if a in stations and b in stations and stations[a]["indoor"] != stations[b]["indoor"]:
            door = find_door(walls, corners, floor, stations[a], stations[b])
            if door:
                door["collegamento"] = f"{stations[a]['name']} - {stations[b]['name']}"
                doors.append(door)
    if not doors:
        raise SystemExit("Pareti trovate, ma nessun collegamento interno-esterno attraversa una porta.")
    return dict(
        descrizione="Riconosciuto automaticamente. Angoli in metri nel sistema del rilievo.",
        pavimento=round(floor, 2),
        stazioni_interne=sorted(s["name"] for s in indoor),
        estensione_pareti=[round(w[2], 2) for w in walls],
        angoli=[[round(float(v), 3) for v in c] for c in corners],
        quota_sommita_pareti=round(top, 2),
        porta=doors[0],
        altre_porte=doors[1:])


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    stations, links = load_survey(Path(sys.argv[1]))
    room = recognise(stations, links)
    Path(sys.argv[2]).write_text(json.dumps(room, indent=1), encoding="utf-8")
    print(json.dumps(room, indent=1))


if __name__ == "__main__":
    main()
