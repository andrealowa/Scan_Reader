"""Converte una scansione grezza Leica RTC360 (cartella di un setup) in E57.

Uso:  python rtc360_to_e57.py "<cartella setup>" [file_uscita.e57]

Richiede Windows (decodifica JPEG XR / JPEG tramite i codec di sistema) e numpy.
Il formato .scan non e' documentato da Leica: la lettura e' ricavata per analisi
dei file. Della calibrazione dello strumento viene applicata solo la collimazione.
"""
import json
import re
import struct
import subprocess
import sys
import tempfile
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np

ZERO = 2 ** 29                   # pixel JPEG XR: metri = (valore + 2^29) * 300 / 2^31
SCALE = 300 / 2 ** 31
MIN_RANGE, MAX_RANGE = 0.4, 150.0

WIC_SCRIPT = r"""
param([string]$dir)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName PresentationCore
foreach($in in Get-ChildItem $dir | Where-Object { $_.Extension -in '.jxr','.jpg' }){
  $s = [IO.File]::OpenRead($in.FullName)
  $d = [Windows.Media.Imaging.BitmapDecoder]::Create($s,'PreservePixelFormat','OnLoad')
  $f = $d.Frames[0]
  $stride = [int][math]::Floor(($f.PixelWidth * $f.Format.BitsPerPixel + 7) / 8)
  $buf = New-Object byte[] ($stride * $f.PixelHeight)
  $f.CopyPixels($buf, $stride, 0)
  [IO.File]::WriteAllBytes($in.FullName + '.raw', $buf)
  $s.Close()
}
"""


# ---------------------------------------------------------------- lettura .scan

def parse_slice(path):
    """Restituisce (n_colonne, bytes_jxr, bytes_jpg, angoli[n,4], prima_colonna, n_righe)."""
    data = path.read_bytes()
    if data[:4] != b"SCV8":
        raise ValueError(f"{path.name}: intestazione sconosciuta {data[:4]!r}")
    cols = struct.unpack_from("<I", data, 8)[0]
    jxr_len = struct.unpack_from("<I", data, 12)[0]
    rows = struct.unpack_from("<I", data, 16)[0]      # dipende dalla risoluzione scelta
    p = 28 + jxr_len
    jpg_len = struct.unpack_from("<I", data, p + 12)[0]
    jxr = data[28:p]
    jpg = data[p + 16:p + 16 + jpg_len]

    # un record per colonna: 40, indice, righe, az, el, d_az, d_el, len_maschera
    angles, first = [], None
    i = p + 16 + jpg_len
    marker = struct.pack("<I", rows)
    while (i := data.find(marker, i)) >= 0:
        head = i - 8
        if data[head:head + 4] == struct.pack("<I", 40) and \
                struct.unpack_from("<I", data, head + 44)[0] == (rows + 7) // 8:
            col = struct.unpack_from("<I", data, head + 4)[0]
            first = col if first is None else first
            angles.append(struct.unpack_from("<4d", data, head + 12))
        i += 4
    if len(angles) != cols:
        raise ValueError(f"{path.name}: trovate {len(angles)} colonne su {cols}")
    return cols, jxr, jpg, np.array(angles), first, rows


def read_setup(folder):
    toc = ET.parse(folder / "VGFibGVPZkNvbnRlbnQ=").getroot()
    names = [s.get("filename") for s in toc.iter("ScanSlice")]
    parts = [parse_slice(folder / n) for n in names]
    parts.sort(key=lambda s: s[4])

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        for n, (_, jxr, jpg, _, _, _) in enumerate(parts):
            (tmp / f"{n}.jxr").write_bytes(jxr)
            (tmp / f"{n}.jpg").write_bytes(jpg)
        script = tmp / "wic.ps1"
        script.write_text(WIC_SCRIPT, encoding="utf-8")
        subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                        "-File", str(script), str(tmp)], check=True)
        rng, inten = [], []
        for n, part in enumerate(parts):
            shape = (part[0], part[5])
            raw = np.fromfile(tmp / f"{n}.jxr.raw", "<i4").reshape(shape)
            rng.append(((raw.astype(np.float64) + ZERO) * SCALE).astype(np.float32))
            inten.append(np.fromfile(tmp / f"{n}.jpg.raw", np.uint8).reshape(shape))
    return toc, np.vstack(rng), np.vstack(inten), np.vstack([s[3] for s in parts])


def read_pose(folder, setup_id):
    """Posa di registrazione del setup (3x3, traslazione) da SetupPositions."""
    f = folder.parent / "SetupPositions"
    if f.exists():
        for sp in ET.parse(f).getroot().iter("SetupPosition"):
            if sp.get("SetupId") == setup_id:
                pose = json.loads(sp.get("Pose"))
                rows = re.findall(r"\[([^\[\]]+)\]", pose["Linear"][1])
                rot = np.array([[float(v) for v in r.split(",")] for r in rows])
                t = np.array([float(v) for v in pose["Translation"][1].strip("[]").split(",")])
                return rot, t
    return None


# ---------------------------------------------------------------- geometria

def collimation(toc):
    """Errore di collimazione in radianti (90 gradi - Mu) dalla calibrazione del setup."""
    kin = json.loads(toc.findtext("KinematicParameters"))
    return np.radians(90.0 - float(kin["Mu"]["Base"][1].removesuffix("deg")))


def valid_points(r):
    """Scarta il rumore (cielo, nessun ritorno): servono >=3 vicini coerenti su 8."""
    ok = (r > MIN_RANGE) & (r < MAX_RANGE)
    clean = np.where(ok, r, -1e6).astype(np.float32)
    padded = np.pad(clean, 1, constant_values=-1e6)
    tol = 0.02 * clean + 0.02
    count = np.zeros(r.shape, np.uint8)
    for dc in (-1, 0, 1):
        for dr in (-1, 0, 1):
            if dc or dr:
                neigh = padded[1 + dc:1 + dc + r.shape[0], 1 + dr:1 + dr + r.shape[1]]
                count += np.abs(neigh - clean) < tol
    return ok & (count >= 3)


def to_xyz(r, angles, coll, cols, rows):
    """Coordinate nel sistema dello scanner; azimut orario a partire da +Y."""
    az, el0, d_az, d_el = (angles[cols, k] for k in range(4))
    el = el0 + d_el * rows                      # angolo dello specchio (0..180 = sopra)
    cos_el = np.cos(el)
    safe = np.where(np.abs(cos_el) < 0.05, np.copysign(0.05, cos_el), cos_el)
    a = az + d_az * rows + coll / safe
    d = r[cols, rows].astype(np.float64)
    h = d * cos_el
    return np.stack([h * np.sin(a), h * np.cos(a), d * np.sin(el)], 1)


# ---------------------------------------------------------------- scrittura E57

def _crc_table():
    t = np.arange(256, dtype=np.uint32)
    for _ in range(8):
        t = np.where(t & 1, (t >> 1) ^ np.uint32(0x82F63B78), t >> 1)
    return t


CRC = _crc_table()


class PagedFile:
    """Pagine E57 da 1024 byte: 1020 di dati + CRC32C."""

    def __init__(self, path):
        self.f = open(path, "w+b")
        self.pending = bytearray()
        self.logical = 0

    def write(self, b):
        self.pending += b
        self.logical += len(b)
        if len(self.pending) >= 1020 * 8192:
            self._flush(len(self.pending) // 1020)

    def _flush(self, n):
        pages = np.frombuffer(bytes(self.pending[:n * 1020]), np.uint8).reshape(n, 1020)
        del self.pending[:n * 1020]
        crc = np.full(n, 0xFFFFFFFF, np.uint32)
        for k in range(1020):
            crc = CRC[(crc ^ pages[:, k]) & 0xFF] ^ (crc >> 8)
        out = np.empty((n, 1024), np.uint8)
        out[:, :1020] = pages
        out[:, 1020:] = (crc ^ np.uint32(0xFFFFFFFF)).astype(">u4").view(np.uint8).reshape(n, 4)
        self.f.write(out.tobytes())

    def finish(self):
        if self.pending:
            self.pending += bytes(-len(self.pending) % 1020)
            self._flush(len(self.pending) // 1020)

    def patch(self, logical, data):
        """Sovrascrive byte gia' scritti e ricalcola il CRC delle pagine toccate."""
        while data:
            page, off = divmod(logical, 1020)
            n = min(len(data), 1020 - off)
            self.f.seek(page * 1024)
            buf = bytearray(self.f.read(1020))
            buf[off:off + n] = data[:n]
            crc = 0xFFFFFFFF
            for byte in buf:
                crc = int(CRC[(crc ^ byte) & 0xFF]) ^ (crc >> 8)
            self.f.seek(page * 1024)
            self.f.write(bytes(buf) + struct.pack(">I", crc ^ 0xFFFFFFFF))
            logical += n
            data = data[n:]


def physical(logical):
    return logical // 1020 * 1024 + logical % 1020


def quaternion(m):
    k = np.array([
        [m[0, 0] - m[1, 1] - m[2, 2], 0, 0, 0],
        [m[0, 1] + m[1, 0], m[1, 1] - m[0, 0] - m[2, 2], 0, 0],
        [m[0, 2] + m[2, 0], m[1, 2] + m[2, 1], m[2, 2] - m[0, 0] - m[1, 1], 0],
        [m[2, 1] - m[1, 2], m[0, 2] - m[2, 0], m[1, 0] - m[0, 1], np.trace(m)]]) / 3
    w, v = np.linalg.eigh(k)
    x, y, z, qw = v[:, np.argmax(w)]
    q = np.array([qw, x, y, z])
    return q if qw >= 0 else -q


def write_e57(path, name, pose, r, inten, angles, coll, mask):
    cols_all, rows_all = np.nonzero(mask)
    total = len(cols_all)
    out = PagedFile(path)
    out.write(bytes(48))                        # intestazione, compilata alla fine
    section = out.logical
    out.write(bytes(32))                        # intestazione sezione punti

    lo, hi = np.full(3, np.inf), np.full(3, -np.inf)
    step = 3000                                 # punti per pacchetto (< 64 KiB)
    for start in range(0, total, step):
        c, rw = cols_all[start:start + step], rows_all[start:start + step]
        xyz = to_xyz(r, angles, coll, c, rw)
        lo, hi = np.minimum(lo, xyz.min(0)), np.maximum(hi, xyz.max(0))
        streams = [xyz[:, 0].astype("<f4").tobytes(),
                   xyz[:, 1].astype("<f4").tobytes(),
                   xyz[:, 2].astype("<f4").tobytes(),
                   inten[c, rw].tobytes(),
                   rw.astype("<u2").tobytes(),
                   c.astype("<u2").tobytes()]
        body = struct.pack(f"<{len(streams)}H", *map(len, streams)) + b"".join(streams)
        size = 6 + len(body)
        pad = -size % 4
        out.write(struct.pack("<BBHH", 1, 0, size + pad - 1, len(streams)) + body + bytes(pad))
    section_len = out.logical - section

    def flt(tag, v):
        return f'<{tag} type="Float">{float(v):.17g}</{tag}>'

    def integer(tag, mx):
        return f'<{tag} type="Integer" minimum="0" maximum="{mx}"/>'

    pose_xml = ""
    if pose:
        q, t = quaternion(pose[0]), pose[1]
        pose_xml = ('<pose type="Structure"><rotation type="Structure">'
                    + "".join(flt(k, v) for k, v in zip("wxyz", q))
                    + '</rotation><translation type="Structure">'
                    + "".join(flt(k, v) for k, v in zip("xyz", t))
                    + '</translation></pose>')
    bounds = "".join(flt(f"{a}Minimum", lo[i]) + flt(f"{a}Maximum", hi[i])
                     for i, a in enumerate("xyz"))
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<e57Root type="Structure" xmlns="http://www.astm.org/COMMIT/E57/2010-e57-v1.0">
<formatName type="String"><![CDATA[ASTM E57 3D Imaging Data File]]></formatName>
<guid type="String"><![CDATA[{{{uuid.uuid4()}}}]]></guid>
<versionMajor type="Integer">1</versionMajor>
<versionMinor type="Integer">0</versionMinor>
<data3D type="Vector" allowHeterogeneousChildren="1">
<vectorChild type="Structure">
<guid type="String"><![CDATA[{{{uuid.uuid4()}}}]]></guid>
<name type="String"><![CDATA[{name}]]></name>
<sensorVendor type="String"><![CDATA[Leica Geosystems]]></sensorVendor>
<sensorModel type="String"><![CDATA[RTC360]]></sensorModel>
{pose_xml}
<cartesianBounds type="Structure">{bounds}</cartesianBounds>
<intensityLimits type="Structure"><intensityMinimum type="Integer">0</intensityMinimum><intensityMaximum type="Integer">255</intensityMaximum></intensityLimits>
<points type="CompressedVector" fileOffset="{physical(section)}" recordCount="{total}">
<prototype type="Structure">
<cartesianX type="Float" precision="single"/>
<cartesianY type="Float" precision="single"/>
<cartesianZ type="Float" precision="single"/>
{integer("intensity", 255)}
{integer("rowIndex", 65535)}
{integer("columnIndex", 65535)}
</prototype>
<codecs type="Vector" allowHeterogeneousChildren="1"/>
</points>
</vectorChild>
</data3D>
<images2D type="Vector" allowHeterogeneousChildren="1"/>
</e57Root>
""".encode("utf-8")
    xml_start = out.logical
    out.write(xml)
    out.finish()

    out.patch(section, struct.pack("<B7xQQQ", 1, section_len, physical(section + 32), 0))
    out.f.seek(0, 2)
    length = out.f.tell()
    out.patch(0, struct.pack("<8sIIQQQQ", b"ASTM-E57", 1, 0, length,
                             physical(xml_start), len(xml), 1024))
    out.f.close()
    return total, lo, hi


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    folder = Path(sys.argv[1])
    toc, r, inten, angles = read_setup(folder)
    name = toc.get("Name", folder.name)
    dest = Path(sys.argv[2] if len(sys.argv) > 2 else name.replace(" ", "_") + ".e57")
    pose = read_pose(folder, toc.get("Id"))
    mask = valid_points(r)
    print(f"{name}: griglia {r.shape[0]} x {r.shape[1]}, punti validi {mask.sum():,}")
    total, lo, hi = write_e57(dest, name, pose, r, inten, angles, collimation(toc), mask)
    print(f"Scritto {dest} ({dest.stat().st_size / 1e6:.0f} MB, {total:,} punti)")
    print("Posa di registrazione:", "inclusa" if pose else "non trovata")
    print("Ingombro locale (m):", np.round(lo, 2), np.round(hi, 2))


if __name__ == "__main__":
    main()
