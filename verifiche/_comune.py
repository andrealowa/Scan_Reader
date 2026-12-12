"""Funzioni condivise dalle verifiche."""
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np                      # noqa: E402

import rtc360_to_e57 as rtc             # noqa: E402,F401

# come lo script del convertitore, ma un file illeggibile non ferma gli altri
WIC_TOLLERANTE = r"""
param([string]$dir)
Add-Type -AssemblyName PresentationCore
foreach($in in Get-ChildItem $dir | Where-Object { $_.Extension -in '.jxr','.jpg' }){
  try {
    $s = [IO.File]::OpenRead($in.FullName)
    $d = [Windows.Media.Imaging.BitmapDecoder]::Create($s,'PreservePixelFormat','OnLoad')
    $f = $d.Frames[0]
    $stride = [int][math]::Floor(($f.PixelWidth * $f.Format.BitsPerPixel + 7) / 8)
    $buf = New-Object byte[] ($stride * $f.PixelHeight)
    $f.CopyPixels($buf, $stride, 0)
    [IO.File]::WriteAllBytes($in.FullName + '.raw', $buf)
    $s.Close()
  } catch { Write-Warning ("non decodificato: " + $in.Name) }
}
"""


def decodifica_cartella(cartella):
    """Decodifica con i codec di Windows tutti i .jxr e .jpg della cartella (scrive .raw)."""
    script = Path(cartella) / "wic.ps1"
    script.write_text(WIC_TOLLERANTE, encoding="utf-8")
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                    "-File", str(script), str(cartella)], check=True)
    script.unlink()


def cartella_temporanea():
    return tempfile.TemporaryDirectory()


def trova_setup(rilievo, numero):
    """Cartella del setup il cui nome finisce con il numero dato (es. '014')."""
    for p in sorted(Path(rilievo).iterdir()):
        if p.is_dir() and p.name.split("-")[0].split()[-1] == numero:
            return p
    raise SystemExit(f"Setup {numero} non trovato in {rilievo}")


def carica(cartella_setup):
    """Setup completo: distanze, intensita', angoli, collimazione, posa."""
    toc, r, inten, ang = rtc.read_setup(Path(cartella_setup))
    return dict(toc=toc, r=r, i=inten, ang=ang, coll=rtc.collimation(toc),
                pose=rtc.read_pose(Path(cartella_setup), toc.get("Id")))
