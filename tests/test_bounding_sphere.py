# Blender background test: the export bounding sphere fit (modules/mesh/blender_re_mesh_utils.py
# imports bpy). Run with: blender --background --factory-startup --python tests/test_bounding_sphere.py
import math
import os
import sys

import numpy as np

ADDON_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ADDON_ROOT)

from modules.mesh.blender_re_mesh_utils import bounding_sphere_ritter


def checkCloud(label, points, expectedRadius):
    center, radius = bounding_sphere_ritter(points)
    center = np.asarray(center)
    maxDistance = np.sqrt(((points - center) ** 2).sum(axis=1)).max()

    assert maxDistance <= radius + 1e-6 * max(1.0, radius), (
        f"{label}: sphere center {center} radius {radius} does not cover a vertex at {maxDistance}")

    # The fit must also stay tight: a batched distance update read stale centres and
    # blew the radius up by orders of magnitude, which is what overflowed the float32
    # sphere field in the exported mesh header.
    assert radius <= expectedRadius * 1.05, (
        f"{label}: radius {radius} is far above the {expectedRadius} the cloud allows")
    print(f"TEST B1 PASSED: {label} radius {radius:.6f} covers {len(points)} points")


def main():
    # Points on a sphere shell of radius 40: the tightest sphere is that same radius
    u = np.linspace(0.0, 2.0 * math.pi, 180, endpoint=False)
    v = np.linspace(0.0, math.pi, 90)
    uu, vv = np.meshgrid(u, v)
    shell = np.column_stack([(40.0 * np.sin(vv) * np.cos(uu)).ravel(),
                             (40.0 * np.sin(vv) * np.sin(uu)).ravel(),
                             (40.0 * np.cos(vv)).ravel()])
    checkCloud("sphere shell", shell, 40.0)

    # Flat 120x6 grid: the tightest sphere is centred on it with the half diagonal
    gridX, gridY = np.meshgrid(np.linspace(-60.0, 60.0, 300), np.linspace(-3.0, 3.0, 200))
    grid = np.column_stack([gridX.ravel(), gridY.ravel(), np.zeros(gridX.size)])
    checkCloud("flat grid", grid, 0.5 * math.sqrt(120.0 ** 2 + 6.0 ** 2))

    # Uniform random directions on the unit sphere: the old batched update returned
    # 1.86e78 here, which is the failure that overflowed the mesh header's float32.
    rng = np.random.default_rng(18)
    directions = rng.normal(size=(8000, 3))
    directions /= np.linalg.norm(directions, axis=1, keepdims=True)
    checkCloud("random sphere sample", directions, 1.0)

    print("\nALL BOUNDING SPHERE TESTS PASSED")


if __name__ == "__main__":
    main()
