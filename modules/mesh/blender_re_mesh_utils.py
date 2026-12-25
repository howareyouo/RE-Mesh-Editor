import base64
import bpy
import bmesh
import json
import time
import numpy as np
from .file_re_mesh import (PRAG_COL_EXTRA, PRAG_COL_VESIZE, PRAG_COL_UNKN1,
                           PRAG_COL_NVERTS, PRAG_COL_BLEND_HDR,
                           assemblePragmataBlendAuxInfo)
from ..gen_functions import raiseWarning

# Vertex group / shape key name prefix used to tag imported blend shapes.
SHAPEKEY_PREFIX = "SHAPEKEY_"


def triangulateMesh(mesh):
	#Bulk-read loop counts instead of a per-polygon Python generator (same pattern as _gatherSubMesh)
	if len(mesh.polygons) == 0:
		return
	loop_total = np.zeros(len(mesh.polygons), dtype=np.int32)
	mesh.polygons.foreach_get("loop_total", loop_total)
	if np.all(loop_total == 3):
		return
	bm = bmesh.new()
	bm.from_mesh(mesh)
	bmesh.ops.triangulate(bm, faces=bm.faces[:])
	bm.to_mesh(mesh)
	bm.free()


def joinObjects(objList):
	with bpy.context.temp_override(active_object=objList[0], selected_editable_objects=objList):
		bpy.ops.object.join()
	return bpy.context.active_object


def createMaterialDict(materialNameList):
	materialDict = {}
	for materialName in materialNameList:
		material = bpy.data.materials.new(materialName)
		#Deprecated no-op on Blender 5.0+, still required on 4.x
		if bpy.app.version < (5, 0, 0):
			material.use_nodes = True
		materialDict[materialName] = material
	return materialDict


def findArmatureObjFromData(armatureData):
	armatureObj = None
	for obj in bpy.context.scene.objects:
		if obj.type == "ARMATURE" and obj.data == armatureData:
			armatureObj = obj
			break
	return armatureObj




_IMPORT_PHASES = {}
_IMPORT_PHASE_CUR = None
_IMPORT_PHASE_T0 = None


def _phase_switch(name):
	global _IMPORT_PHASE_CUR, _IMPORT_PHASE_T0
	now = time.perf_counter()
	if _IMPORT_PHASE_CUR is not None:
		_IMPORT_PHASES[_IMPORT_PHASE_CUR] = _IMPORT_PHASES.get(_IMPORT_PHASE_CUR, 0.0) + (
					now - _IMPORT_PHASE_T0)
	_IMPORT_PHASE_CUR = name
	_IMPORT_PHASE_T0 = now


def _phase_reset():
	global _IMPORT_PHASE_CUR, _IMPORT_PHASE_T0
	_IMPORT_PHASES.clear()
	_IMPORT_PHASE_CUR = None
	_IMPORT_PHASE_T0 = None


# ---------------------------------------------------------------------------
# Pragmata retail streams that Blender cannot represent as vertex groups /
# shape keys. Stored on the .blend so export does not need the unpacked game
# dump. See docs/PRAGMATA.md.
# Per-vert INT attrs: src_index, wt_0..3 (type 4), ew_0..3 (type 7),
# ax_0..3 (aux), map. Collection: pragmata_aux_extra (b64), pragmata_veSize,
# pragmata_unkn1, pragmata_nverts, pragmata_blend_header (JSON snapshot of
# typing-2 BlendTarget grouping).
PRAG_ATTR_SRC = "pragmata_src_index"
PRAG_ATTR_MAP = "pragmata_map"


def _prag_set_int_attr(mesh, name, values):
	attr = mesh.attributes.get(name)
	if attr is None:
		attr = mesh.attributes.new(name, "INT", "POINT")
	attr.data.foreach_set("value", np.ascontiguousarray(values, dtype=np.int32))


def _prag_get_int_attr(mesh, name, nverts):
	attr = mesh.attributes.get(name)
	if attr is None or len(mesh.vertices) != nverts:
		return None
	buf = np.empty(nverts, dtype=np.int32)
	attr.data.foreach_get("value", buf)
	return buf


def _prag_set_i4_record(mesh, prefix, raw16, nverts):
	if raw16 is None or len(raw16) != nverts * 16:
		raiseWarning(
			f"Pragmata stream {prefix!r} length mismatch: expected {nverts * 16} bytes, "
			f"got {len(raw16) if raw16 is not None else 0}"
		)
		return
	arr = np.frombuffer(raw16, dtype="<i4").reshape(nverts, 4)
	for c in range(4):
		_prag_set_int_attr(mesh, f"{prefix}{c}", arr[:, c])


def _prag_get_i4_record(mesh, prefix, nverts):
	cols = []
	for c in range(4):
		col = _prag_get_int_attr(mesh, f"{prefix}{c}", nverts)
		if col is None:
			return None
		cols.append(col)
	return np.stack(cols, axis=1).astype("<i4").tobytes()


def writePragmataVertAttrs(meshObj, parsedMesh, srcStart, nverts):
	"""Copy parsed pragmataBlendAux slices onto a newly imported submesh."""
	info = getattr(parsedMesh, "pragmataBlendAux", None)
	if not info or nverts <= 0:
		return
	mesh = meshObj.data
	src = np.arange(srcStart, srcStart + nverts, dtype=np.int32)
	_prag_set_int_attr(mesh, PRAG_ATTR_SRC, src)
	sl = slice(srcStart, srcStart + nverts)
	wt = info.get("weight")
	ew = info.get("extraW")
	ax = info.get("aux")
	mp = info.get("map")
	if wt and len(wt) >= sl.stop * 16:
		_prag_set_i4_record(mesh, "pragmata_wt_", wt[sl.start * 16 : sl.stop * 16], nverts)
	else:
		raiseWarning(f"Pragmata stream too short for submesh: expected {sl.stop * 16} bytes, got {len(wt) if wt else 0}")
	if ew and len(ew) >= sl.stop * 16:
		_prag_set_i4_record(mesh, "pragmata_ew_", ew[sl.start * 16 : sl.stop * 16], nverts)
	else:
		raiseWarning(f"Pragmata stream too short for submesh: expected {sl.stop * 16} bytes, got {len(ew) if ew else 0}")
	if ax and len(ax) >= sl.stop * 16:
		_prag_set_i4_record(mesh, "pragmata_ax_", ax[sl.start * 16 : sl.stop * 16], nverts)
	else:
		raiseWarning(f"Pragmata stream too short for submesh: expected {sl.stop * 16} bytes, got {len(ax) if ax else 0}")
	if mp and len(mp) >= sl.stop * 4:
		_prag_set_int_attr(
			mesh,
			PRAG_ATTR_MAP,
			np.frombuffer(mp[sl.start * 4 : sl.stop * 4], dtype="<i4"),
		)
	else:
		raiseWarning(f"Pragmata stream too short for submesh: expected {sl.stop * 4} bytes, got {len(mp) if mp else 0}")


def writePragmataCollectionProps(collection, parsedMesh):
	info = getattr(parsedMesh, "pragmataBlendAux", None)
	if not info or collection is None:
		return
	extra = info.get("auxExtra")
	if extra:
		collection[PRAG_COL_EXTRA] = base64.b64encode(extra).decode("ascii")
	if info.get("veSize") is not None:
		collection[PRAG_COL_VESIZE] = int(info["veSize"])
	if info.get("unkn1") is not None:
		collection[PRAG_COL_UNKN1] = int(info["unkn1"])
	if info.get("nverts") is not None:
		collection[PRAG_COL_NVERTS] = int(info["nverts"])
	hdr = info.get("blendHeader")
	if hdr:
		collection[PRAG_COL_BLEND_HDR] = json.dumps(hdr, separators=(",", ":"))


def _find_pragmata_collection(col):
	if col is None:
		return None
	if PRAG_COL_NVERTS in col or PRAG_COL_EXTRA in col or PRAG_COL_BLEND_HDR in col:
		return col
	for child in getattr(col, "children", []):
		found = _find_pragmata_collection(child)
		if found is not None:
			return found
	return None



def _permute_parsed_submesh(parsedSubMesh, perm):
	n = len(perm)

	def take(arr):
		if arr is None:
			return arr
		a = np.asarray(arr)
		if a.size == 0 or a.shape[0] != n:
			return arr
		return a[perm]

	parsedSubMesh.vertexPosList = take(parsedSubMesh.vertexPosList)
	parsedSubMesh.normalList = take(parsedSubMesh.normalList)
	parsedSubMesh.tangentList = take(parsedSubMesh.tangentList)
	parsedSubMesh.uvList = take(parsedSubMesh.uvList)
	parsedSubMesh.uv2List = take(parsedSubMesh.uv2List)
	parsedSubMesh.colorList = take(parsedSubMesh.colorList)
	parsedSubMesh.weightList = take(parsedSubMesh.weightList)
	parsedSubMesh.weightIndicesList = take(parsedSubMesh.weightIndicesList)
	parsedSubMesh.extraWeightList = take(parsedSubMesh.extraWeightList)
	parsedSubMesh.extraWeightIndicesList = take(parsedSubMesh.extraWeightIndicesList)
	parsedSubMesh.secondaryWeightList = take(parsedSubMesh.secondaryWeightList)
	parsedSubMesh.secondaryWeightIndicesList = take(
		parsedSubMesh.secondaryWeightIndicesList
	)
	rank = np.empty(n, dtype=np.int32)
	rank[perm] = np.arange(n, dtype=np.int32)
	try:
		faces = np.asarray(parsedSubMesh.faceList, dtype=np.int64)
		if faces.ndim == 2 and faces.shape[1] == 3:
			parsedSubMesh.faceList = [tuple(r) for r in rank[faces].tolist()]
		else:
			raise ValueError
	except (ValueError, TypeError):
		parsedSubMesh.faceList = [
			tuple(int(rank[v]) for v in face) for face in parsedSubMesh.faceList
		]
	for bs in parsedSubMesh.blendShapeList:
		d = np.asarray(bs.deltas)
		if d.shape[0] == n:
			bs.deltas = d[perm]


def applyPragmataExportOrderAndStreams(rawsubmesh, parsedSubMesh, nverts):
	"""Restore retail vertex order from pragmata_src_index and collect raw streams.

	Returns (weight16, extra16, aux16, map4, src) in exported vertex order.
	"""
	mesh = rawsubmesh.data
	if len(mesh.vertices) != nverts:
		return None, None, None, None, None

	src = _prag_get_int_attr(mesh, PRAG_ATTR_SRC, nverts)
	perm = None
	if src is not None:
		mn = int(src.min())
		parsedSubMesh.pragmataSrcStart = mn
		expected = np.arange(mn, mn + nverts, dtype=np.int32)
		perm = np.argsort(src, kind="stable")
		if np.array_equal(src[perm], expected):
			_permute_parsed_submesh(parsedSubMesh, perm)
		else:
			perm = None
			print(
				f"Pragmata: src_index on {rawsubmesh.name} is not a complete "
				f"{nverts}-vert range; keeping Blender vertex order"
			)
	order = perm if perm is not None else np.arange(nverts)
	wt = _prag_get_i4_record(mesh, "pragmata_wt_", nverts)
	ew = _prag_get_i4_record(mesh, "pragmata_ew_", nverts)
	ax = _prag_get_i4_record(mesh, "pragmata_ax_", nverts)
	mp = _prag_get_int_attr(mesh, PRAG_ATTR_MAP, nverts)
	if wt:
		warr = np.frombuffer(wt, dtype=np.uint8).reshape(nverts, 16)
		wt = bytes(warr[order].reshape(-1))
	if ew:
		earr = np.frombuffer(ew, dtype=np.uint8).reshape(nverts, 16)
		ew = bytes(earr[order].reshape(-1))
	if ax:
		aarr = np.frombuffer(ax, dtype=np.uint8).reshape(nverts, 16)
		ax = bytes(aarr[order].reshape(-1))
	if mp is not None:
		mp = np.ascontiguousarray(mp[order], dtype="<i4").tobytes()
	return wt, ew, ax, mp, src


def assemblePragmataBlendAux(targetCollection, parsedMesh, streamChunks):
	"""Build pragmataBlendAux from .blend attributes. No unpacked-game fallback."""
	if not streamChunks:
		return None
	col = _find_pragmata_collection(targetCollection)
	return assemblePragmataBlendAuxInfo(col, parsedMesh, streamChunks)

