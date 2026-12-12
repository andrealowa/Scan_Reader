"""Prova di affinamento ICP (punto-piano) tra due setup, partendo dalle pose salvate.

Uso:  python verifiche/icp.py "<cartella rilievo>" 009 014

Non modifica nulla: stampa lo scarto prima e dopo, la correzione trovata e, per verificare
la stabilita', di quanto cambia il risultato ripartendo da posizioni leggermente sbagliate.
Richiede open3d. Il primo setup e' il riferimento, il secondo viene spostato.
"""
import sys

import _comune as c
import numpy as np
import open3d as o3d

reg = o3d.pipelines.registration
FASI = [(0.08, 0.30, 0.08), (0.04, 0.12, 0.03), (0.02, 0.05, 0.012), (0.02, 0.025, 0.006)]


def nuvola(cartella, voxel):
    s = c.carica(cartella)
    cols, rows = np.nonzero(c.rtc.valid_points(s["r"]))
    cols, rows = cols[::4], rows[::4]
    p = c.rtc.to_xyz(s["r"], s["ang"], s["coll"], cols, rows)
    p = p[np.linalg.norm(p, axis=1) < 30]
    nv = o3d.geometry.PointCloud(o3d.utility.Vector3dVector(p)).voxel_down_sample(voxel)
    nv.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=max(4 * voxel, 0.08), max_nn=30))
    nv.orient_normals_towards_camera_location(np.zeros(3))
    r, t = s["pose"]
    T = np.eye(4)
    T[:3, :3], T[:3, 3] = r, t
    return nv, T


def affina(a, b, T):
    for voxel, distanza, k in FASI:
        A, B = a[voxel], b[voxel]
        T = reg.registration_icp(B, A, distanza, T, reg.TransformationEstimationPointToPlane(reg.TukeyLoss(k=k)),
                                 reg.ICPConvergenceCriteria(max_iteration=60)).transformation
    return T


def qualita(A, B, T):
    r = reg.evaluate_registration(B, A, 0.05, T)
    corr = np.asarray(r.correspondence_set)
    P = np.asarray(B.points) @ T[:3, :3].T + T[:3, 3]
    d = np.abs(((P[corr[:, 0]] - np.asarray(A.points)[corr[:, 1]]) * np.asarray(A.normals)[corr[:, 1]]).sum(1))
    return len(corr) / len(P), np.median(d) * 1000


def main():
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    ca, cb = c.trova_setup(sys.argv[1], sys.argv[2]), c.trova_setup(sys.argv[1], sys.argv[3])
    a, b = {}, {}
    for voxel in {f[0] for f in FASI}:
        a[voxel], Ta = nuvola(ca, voxel)
        b[voxel], Tb = nuvola(cb, voxel)
    T0 = np.linalg.inv(Ta) @ Tb
    T = affina(a, b, T0)
    f0, m0 = qualita(a[0.02], b[0.02], T0)
    f1, m1 = qualita(a[0.02], b[0.02], T)
    D = np.linalg.inv(T0) @ T
    angolo = np.degrees(np.arccos(np.clip((np.trace(D[:3, :3]) - 1) / 2, -1, 1)))
    print(f"distanza tra le stazioni: {np.linalg.norm(T0[:3, 3]):.1f} m")
    print(f"prima: sovrapposizione {f0:.0%}, scarto mediano {m0:.1f} mm")
    print(f"dopo : sovrapposizione {f1:.0%}, scarto mediano {m1:.1f} mm")
    print(f"correzione: {np.linalg.norm((T - T0)[:3, 3]) * 1000:.1f} mm, {angolo:.3f} gradi")
    rng = np.random.default_rng(1)
    massimo = 0.0
    for _ in range(3):
        P = np.eye(4)
        P[:3, :3] = o3d.geometry.get_rotation_matrix_from_axis_angle(rng.normal(0, np.radians(0.5), 3))
        P[:3, 3] = rng.normal(0, 0.05, 3)
        massimo = max(massimo, np.linalg.norm((affina(a, b, T @ P) - T)[:3, 3]) * 1000)
    print(f"stabilita': ripartendo da errori di 5 cm / 0.5 gradi il risultato cambia al massimo di {massimo:.1f} mm")


if __name__ == "__main__":
    main()
