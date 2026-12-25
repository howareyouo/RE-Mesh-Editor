# Author: NSA Cloud
import bpy
import bmesh
import os
import numpy as np
from bpy.types import Operator

from bpy.props import EnumProperty
from .blender_re_mesh_export import solveRepeatedUVs
from .re_mesh_propertyGroups import ExporterNodePropertyGroup
from ..gen_functions import splitNativesPath
from ..naming import (parseREMeshGroupID, getREMeshMaterialName, normalizeREMaterialName, formatREMeshObjectName,
                      getMaterialNamePassError)
from ..blender_utils import (showErrorMessageBox, findMDFCollectionForMesh, findMeshCollectionForMDF,
                             resolveSourcePath, getMDFMaterialName, isMDFCollection, isMeshCollection,
                             iterMDFMaterialObjects, MESH_COLLECTION_TYPE, MDF_COLLECTION_TYPE, SFUR_COLLECTION_TYPE)
from .material_name import MaterialRenameRequest, applyMaterialRename
from ..mdf.blender_re_mdf import reindexMaterials


class WM_OT_DeleteLoose(Operator):
	bl_label = "Delete Loose Geometry"
	bl_idname = "re_mesh.delete_loose"
	bl_description = "Deletes loose vertices and edges with no faces on selected meshes"

	def deleteLooseFast(self, me):
		"""Deletes loose verts/edges on a Mesh in OBJECT space without mode switching.

		Fast path: a vertex is loose iff it is not referenced by any polygon loop.
		We detect this with numpy first and skip the heavy bmesh rebuild entirely
		when there is nothing loose. Only vertices/edges actually loose trigger
		a bmesh delete on the Mesh data directly.
		"""
		vertCount = len(me.vertices)
		if vertCount == 0:
			return
		# --- numpy pre-check: is any vertex unreferenced by faces? ---
		loopCount = len(me.loops)
		if loopCount == 0:
			# All vertices are loose -> clear the whole geometry.
			me.clear_geometry()
			# clear_geometry also clears UV/attributes generically in modern Blender.
			return
		loop_vi = np.empty(loopCount, dtype=np.uint32)
		me.loops.foreach_get("vertex_index", loop_vi)
		if np.unique(loop_vi).size == vertCount:
			# Every vertex is referenced by at least one face: nothing to delete.
			return
		# --- slow path only when loose geometry actually exists ---
		bm = bmesh.new()
		bm.from_mesh(me)
		# Loose = not referenced by any face. bmesh.ops.delete_loose is not public,
		# so tag loose verts/edges and remove them with bmesh.ops.delete().
		looseVerts = [v for v in bm.verts if not v.link_faces]
		if looseVerts:
			bmesh.ops.delete(bm, geom=looseVerts, context='VERTS')
		# After loose verts go, also drop any remaining edges that have no face
		# (their two endpoints still belong to other faces).
		looseEdges = [e for e in bm.edges if not e.link_faces]
		if looseEdges:
			bmesh.ops.delete(bm, geom=looseEdges, context='EDGES')
		bm.to_mesh(me)
		bm.free()

	def execute(self, context):
		if context.selected_objects != []:
			selection = context.selected_objects
		else:
			selection = bpy.context.scene.objects
		processed = 0
		for selectedObj in selection:
			if selectedObj.type != "MESH":
				continue
			self.deleteLooseFast(selectedObj.data)
			processed += 1
			print(f"Deleted loose geometry on {selectedObj.name}")
		if processed == 0:
			self.report({"WARNING"}, "No mesh objects found to process")
		elif context.selected_objects == []:
			self.report({"INFO"}, "Deleted loose geometry on all objects")
		else:
			self.report({"INFO"}, "Deleted loose geometry on selected objects")
		return {'FINISHED'}


def getMDFMaterialRenamePlan(renameMap, meshObjects):
	"""Plan renaming the MDF materials to match renamed meshes, writing nothing.

	The RE engine requires the mesh object name's material suffix (the part after
	`__`) to match the MDF material name one-to-one, so every MDF material whose
	name matches a renamed mesh material is renamed to the mesh's new suffix.
	Targets the MDF collections associated with the mesh objects via
	findMDFCollectionForMesh; falls back to every MDF material object in the scene
	when no association can be found. Returns (planList, mdfCollectionList, error),
	where planList holds (mdfCollection, materialObj, oldName, newName) for the
	materials to rename and mdfCollectionList holds every collection to reindex
	afterwards, matched or not. A refused pass returns nothing to apply, so a bulk
	rename can't leave half of the materials renamed.
	"""
	if not renameMap or not meshObjects:
		return [], [], None

	mdfCollections = []
	for obj in meshObjects:
		for collection in obj.users_collection:
			if not isMeshCollection(collection):
				continue
			mdfCollection = findMDFCollectionForMesh(collection)
			if mdfCollection != None and mdfCollection not in mdfCollections:
				mdfCollections.append(mdfCollection)
	if not mdfCollections:
		# No mesh collection -> MDF association, fall back to every MDF in the scene
		mdfCollections = [col for col in bpy.data.collections if isMDFCollection(col)]

	planList = []
	for collection in mdfCollections:
		materialObjList = list(iterMDFMaterialObjects(collection))
		materialNameList = [getMDFMaterialName(materialObj) for materialObj in materialObjList]
		renamePlanList = []
		for index, materialName in enumerate(materialNameList):
			newName = renameMap.get(materialName.strip().lower())
			# A name that normalizes to itself is already in its final form, and a
			# no-op entry would let the plan check count it as vacating its old name
			if newName != None and newName != materialName:
				renamePlanList.append((index, newName))
		error = getMaterialNamePassError(materialNameList, renamePlanList)
		if error != None:
			return [], [], error
		planList.extend((collection, materialObjList[index], materialNameList[index], newName)
		                for index, newName in renamePlanList)
	return planList, mdfCollections, None


def applyMDFMaterialRenamePlan(planList, mdfCollectionList):
	"""Apply a plan from getMDFMaterialRenamePlan, then reindex.

	Each material is renamed with the meshes bound to it (see applyMaterialRename).
	Each affected collection is then run through reindexMaterials (stripSuffix =
	False, the same rule the export paths use, so "_Mat" names on materials the
	renamed meshes don't use are preserved), aligning the result with the "Reindex
	Materials" operator: both buttons converge on the same normalized names and NN
	indices. Returns (renamedMaterialCount, error).
	"""
	renamedCount = 0
	for mdfCollection, _, oldName, newName in planList:
		result = applyMaterialRename(MaterialRenameRequest(findMeshCollectionForMDF(mdfCollection), mdfCollection,
		                                                   oldName, newName))
		if result.error != None:
			return renamedCount, result.error
		renamedCount += result.renamedMDFMaterialCount
	for collection in mdfCollectionList:
		reindexMaterials(collection, stripSuffix = False)
	return renamedCount, None


class WM_OT_RenameMeshToREFormat(Operator):
	bl_label = "Rename Meshes"
	bl_idname = "re_mesh.rename_meshes"
	bl_description = "Renames selected meshes to RE mesh naming scheme (Example: Group_0_Sub_0__Shirts_Mat)"

	def execute(self, context):
		if context.selected_objects != []:
			selection = context.selected_objects
		else:
			selection = bpy.context.scene.objects

		groupDict = dict()
		meshObjects = []
		for selectedObj in selection:
			if selectedObj.type == "MESH":
				groupID = parseREMeshGroupID(selectedObj.name)
				# Raw material name (as stored in the MDF) so the MDF materials
				# can be matched later, before normalization.
				# Prefer the material slot name here (this operator renames arbitrary
				# models whose object name may not carry the "__" marker yet).
				rawMaterialName = getREMeshMaterialName(selectedObj, useBlenderMaterialName = True)
				materialName = normalizeREMaterialName(rawMaterialName)
				if groupID not in groupDict:
					groupDict[groupID] = []
				groupDict[groupID].append((selectedObj, materialName, rawMaterialName))
				meshObjects.append(selectedObj)

		# Level 1 sort: group ID ascending (ignoring the sub_xx part of the name).
		# Level 2 sort: material name within each group.
		# Sub index is then assigned in that order, restarting from 0 for every group.
		renameMap = dict()
		meshRenameList = []
		for groupID in sorted(groupDict):
			objList = groupDict[groupID]
			# Case-insensitive so lowercase names (e.g. "diamond") don't all
			# land after uppercase ones ("Stockings") in the Sub_N order.
			objList.sort(key=lambda x: x[1].lower())
			for subIndex, (obj, materialName, rawMaterialName) in enumerate(objList):
				meshRenameList.append((obj, formatREMeshObjectName(groupID, subIndex, materialName)))
				renameMap[rawMaterialName.lower()] = materialName

		# Keep the MDF material names in sync: the RE engine requires the mesh
		# name suffix (after the Group_/Sub_ prefix) to match the MDF material name.
		# Both sides are planned before either is renamed, so a name that can't be
		# used cancels the pass instead of renaming half of it.
		planList, mdfCollectionList, error = getMDFMaterialRenamePlan(renameMap, meshObjects)
		if error != None:
			self.report({"ERROR"}, error)
			return {'CANCELLED'}
		for obj, objectName in meshRenameList:
			obj.name = objectName
		renamedMDFCount, error = applyMDFMaterialRenamePlan(planList, mdfCollectionList)
		if error != None:
			self.report({"ERROR"}, error)
			return {'CANCELLED'}

		if context.selected_objects == []:
			message = "Renamed all objects to RE Mesh format"
		else:
			message = "Renamed selected objects to RE Mesh format"
		if renamedMDFCount > 0:
			message += f" ({renamedMDFCount} MDF material{'s' if renamedMDFCount != 1 else ''} renamed)"
		self.report({"INFO"}, message)
		return {'FINISHED'}


# Weights

class WM_OT_RemoveZeroWeightVertexGroups(Operator):
	"""Remove all vertex groups that have no weight assigned to them"""
	bl_label = "Remove Empty Vertex Groups"
	bl_idname = "re_mesh.remove_zero_weight_vertex_groups"

	def execute(self, context):
		if context.selected_objects != []:
			selection = context.selected_objects
		else:
			selection = bpy.context.scene.objects
		for obj in selection:
			if obj.type != "MESH" or len(obj.vertex_groups) == 0:
				continue
			# Single pass collect all used group indices (O(V*K) instead of O(G*V*K))
			all_groups_data = []
			for v in obj.data.vertices:
				for g in v.groups:
					all_groups_data.append(g.group)
			# Use numpy vectorized unique + isin to find empty groups
			if all_groups_data:
				used_indices = np.unique(np.array(all_groups_data, dtype=np.int32))
				vg_indices = np.array([vg.index for vg in obj.vertex_groups], dtype=np.int32)
				empty_mask = ~np.isin(vg_indices, used_indices)
				empty_vgs = [obj.vertex_groups[i] for i in np.where(empty_mask)[0]]
			else:
				empty_vgs = list(obj.vertex_groups)
			# Remove in reverse order to maintain index stability
			for vg in reversed(empty_vgs):
				obj.vertex_groups.remove(vg)
		if context.selected_objects == []:
			self.report({"INFO"}, "Removed empty vertex groups on all objects.")
		else:
			self.report({"INFO"}, "Removed empty vertex groups on selected objects.")
		return {'FINISHED'}


class WM_OT_LimitTotalNormalizeAll(Operator):
	"""Limits the amount of bones influences per vertex and normalizes the weights of all vertex groups for all selected meshes"""
	bl_label = "Limit Total and Normalize All"
	bl_idname = "re_mesh.limit_total_normalize"
	maxWeights: EnumProperty(
		name="Weight Limit",
		description="Apply Data to attribute.",
		items=[("4", "4 Weights", "Safest option but potentially lower weight quality"),
		       ("6", "6 Weights (SF6)", "Maximum amount of weights for SF6"),
		       ("8", "8 Weights", "Note that certain materials may not support 8 weights"),
		       ("12", "12 Weights (MH Wilds or Newer)",
		        "This is only supported in MH Wilds (and newer potentially)\nNote that some materials may not support 12 weights"),
		       ],
		default="4"

	)

	def invoke(self, context, event):
		return context.window_manager.invoke_props_dialog(self)

	def execute(self, context):
		weightLimit = int(self.maxWeights)
		if context.selected_objects != []:
			selection = context.selected_objects
		else:
			selection = bpy.context.scene.objects
		for selectedObj in selection:
			if selectedObj.type == "MESH":
				context.view_layer.objects.active = selectedObj
				bpy.ops.object.mode_set(mode='WEIGHT_PAINT')
				try:
					bpy.ops.object.vertex_group_limit_total(limit=weightLimit)
					bpy.ops.object.vertex_group_normalize_all(lock_active=False)
				except:
					pass
				print(f"Limited total weights to {weightLimit} and normalized {selectedObj.name}")
				bpy.ops.object.mode_set(mode='OBJECT')
		if context.selected_objects == []:
			self.report({"INFO"}, f"Limited total weights to {weightLimit} and normalized on all objects")
		else:
			self.report({"INFO"},
			            f"Limited total weights to {weightLimit} and normalized on selected objects")
		return {'FINISHED'}


class WM_OT_CreateMeshCollection(Operator):
	bl_label = "Create Mesh Collection"
	bl_idname = "re_mesh.create_mesh_collection"
	bl_description = "Creates a collection for RE Engine meshes"
	bl_options = {'UNDO'}
	collectionName: bpy.props.StringProperty(
		name="Mesh Name",
		description="The name of the newly created mesh collection",
		default="newMesh"
	)
	lodCount: bpy.props.IntProperty(
		name="LOD Amount",
		description="The amount of lower quality model levels to switch between.\nLeave this at 1 unless you have a set of lower quality models",
		default=1,
		min=1,
		max=8
	)

	def execute(self, context):
		if self.collectionName.strip() != "":
			collection = bpy.data.collections.new(self.collectionName + ".mesh")
			bpy.context.scene["REMeshLastImportedCollection"] = collection.name
			bpy.context.scene.collection.children.link(collection)
			collection.color_tag = "COLOR_01"
			collection["~TYPE"] = MESH_COLLECTION_TYPE
			bpy.context.scene.re_mdf_toolpanel.meshCollection = collection
			if self.lodCount > 1:
				for i in range(self.lodCount):
					lodCollection = bpy.data.collections.new(f"Main Mesh LOD{str(i)} - {collection.name}")
					lodCollection["LOD Distance"] = 0.167932 * (i + 1)
					collection.children.link(lodCollection)
			self.report({"INFO"}, "Created new RE mesh collection.")
			return {'FINISHED'}
		else:
			self.report({"ERROR"}, "Invalid mesh collection name.")
			return {'CANCELLED'}

	def invoke(self, context, event):
		return context.window_manager.invoke_props_dialog(self)


EXPORTER_WINDOW_SIZE = 800
SPLIT_FACTOR = .4


def update_checkAllItems(self, context):
	if self.checkAllItems == True:
		for item in self.itemList_items:
			item.enabled = True
		self.checkAllItems = False


def update_uncheckAllItems(self, context):
	if self.uncheckAllItems == True:
		for item in self.itemList_items:
			item.enabled = False
		self.uncheckAllItems = False


COLLECTION_TYPES = frozenset([
	MESH_COLLECTION_TYPE,
	MDF_COLLECTION_TYPE,
	# Chain and CLSP collection types belong to the sibling RE Chain Editor addons
	"RE_CHAIN_COLLECTION",
	"RE_CLSP_COLLECTION",
	SFUR_COLLECTION_TYPE
])


def checkForChildRECollectionsRecursive(collection):  
	# For checking if a collection should be included in the export list
	if collection.get("~TYPE") in COLLECTION_TYPES:
		return True
	else:
		for child in collection.children:
			if checkForChildRECollectionsRecursive(child):
				return True
	return False


# Scene-key parts per export type: the version key is "{prefix}Last{Exported|Imported}{name}Version".
# The suffix prefers the last exported version and falls back to the last imported one.
_FILE_VERSION_KEY_PARTS = {
	"MESH": ("REMesh", "Mesh"),
	"MDF": ("REMesh", "MDF"),
	"FBXSKEL": ("REMesh", "FBXSkel"),
	"SFUR": ("REMesh", "SFUR"),
	"CHAIN": ("REChain", "Chain"),
	"CHAIN2": ("REChain", "Chain2"),
	"CLSP": ("REChain", "CLSP"),
}

# Batch export entry -> (operator module, operator name, failure label) of the RE
# Chain Editor addons. All three run the same arm; they are only reachable when
# the matching editor addon (they all register OBJECT_PT_chain_object_mode_panel)
# is installed.
_CHAIN_EXPORT_OPS = {
	"CHAIN": ("re_chain", "exportfile", "Chain"),
	"CHAIN2": ("re_chain2", "exportfile", "Chain2"),
	"CLSP": ("re_clsp", "exportfile", "CLSP"),
}

# Batch export entry -> (operator module, operator name, label, target kwarg) of the
# formats exported by this addon.
_LOCAL_EXPORT_OPS = {
	"MESH": ("re_mesh", "exportfile", "Mesh", "targetCollection"),
	"MDF": ("re_mdf", "exportfile", "MDF", "targetCollection"),
	"FBXSKEL": ("re_fbxskel", "exportfile", "FBXSkel", "targetArmature"),
	"SFUR": ("re_sfur", "exportfile", "SFUR", "targetCollection"),
}

# Mesh options passed to re_mesh.exportfile by the batch exporter.
_BATCH_MESH_BOOL_PROPS = (
	"exportAllLODs",
	"autoSolveRepeatedUVs",
	"preserveSharpEdges",
	"weldSeamNormals",
	"rotate90",
	"useBlenderMaterialName",
	"preserveBoneMatrices",
	"exportBoundingBoxes",
)


def getFileVersionSuffix(exportType, scene):
	parts = _FILE_VERSION_KEY_PARTS.get(exportType)
	if parts is None:
		return ""
	for state in ("Exported", "Imported"):
		key = parts[0] + "Last" + state + parts[1] + "Version"
		if key in scene:
			return "." + str(scene[key])
	return ""


# Collection property holding the file's import path, per export type.
SOURCE_PATH_KEYS = {
	"MESH": "~MESHFILEPATH",
	"MDF": "~MDFFILEPATH",
}


def determineSourceExportPath(collection, exportType):
	"""Export path beside the file this collection was imported from.

	Used when there is no natives asset path to rebuild the mod layout from.
	Returns "" when the collection has no import path of its own."""
	sourceKey = SOURCE_PATH_KEYS.get(exportType, "")
	if sourceKey == "":
		return ""
	return resolveSourcePath(collection.get(sourceKey, ""))


def _autoDetermineItemPath(item, datablock, scene, modDirectory, allowSourceFallback=False):
	"""Default item.path from the mod directory layout and the datablock's ~ASSETPATH.

	When allowSourceFallback is set, fall back to the datablock's import folder if no
	natives asset path can be rebuilt."""
	if item.path != "":
		return
	if modDirectory != "":
		try:
			split = splitNativesPath(modDirectory)
			if split != None:
				assetPath = datablock.get("~ASSETPATH", None)
				if assetPath != None:
					item.path = os.path.join(
						split[0],
						assetPath.replace("/", os.sep) + getFileVersionSuffix(item.exportType, scene),
					)
		except Exception as err:
			print(f"Batch Export: Cannot auto determine path for {item.name}: {str(err)}")
	if allowSourceFallback and item.path == "":
		# No mod directory layout to rebuild from, so default to the folder the file was imported from
		item.path = determineSourceExportPath(datablock, item.exportType)


def populateCollectionList(itemList, collection, recursionLevel, parentName):
	item = itemList.add()
	item.name = collection.name
	if collection.color_tag == "NONE":
		item.icon = "OUTLINER_COLLECTION"
	else:
		item.icon = f"COLLECTION_{collection.color_tag}"
	item.hierarchyLevel = recursionLevel
	item.parentName = parentName

	recursionLevel += 1
	if collection.get("~TYPE") not in COLLECTION_TYPES:
		for child in collection.children:
			if checkForChildRECollectionsRecursive(child):
				item.hasChild = True
				populateCollectionList(itemList, child, recursionLevel, parentName=collection.name)
	else:
		item.invalid = True  # Will be set to valid once a usable path is entered
		if "BatchExport_enabled" in collection:
			item.enabled = bool(collection["BatchExport_enabled"])
		if "BatchExport_path" in collection:
			item.path = collection["BatchExport_path"]
		# print(f"Batch Export: Loaded previous values for {item.name}")

		if collection["~TYPE"] == MESH_COLLECTION_TYPE:
			item.exportType = "MESH"

			if "BatchExport_exportAllLODs" in collection:
				try:
					item.exportAllLODs = collection["BatchExport_exportAllLODs"]
					item.preserveSharpEdges = collection["BatchExport_preserveSharpEdges"]
					if "BatchExport_weldSeamNormals" in collection:
						item.weldSeamNormals = collection["BatchExport_weldSeamNormals"]
					item.rotate90 = collection["BatchExport_rotate90"]
					# item.exportBlendShapes = collection["BatchExport_exportBlendShapes"]
					item.useBlenderMaterialName = collection["BatchExport_useBlenderMaterialName"]
					item.preserveBoneMatrices = collection["BatchExport_preserveBoneMatrices"]
					item.exportBoundingBoxes = collection["BatchExport_exportBoundingBoxes"]
				except Exception as err:
					print(f"Failed to load default values for {item.name} - {str(err)}")

		elif collection["~TYPE"] == MDF_COLLECTION_TYPE:
			item.exportType = "MDF"
		elif collection["~TYPE"] == "RE_CHAIN_COLLECTION":
			if ".chain2" in item.name:
				item.exportType = "CHAIN2"
			else:
				item.exportType = "CHAIN"
		elif collection["~TYPE"] == "RE_CLSP_COLLECTION":
			item.exportType = "CLSP"
		elif collection["~TYPE"] == SFUR_COLLECTION_TYPE:
			item.exportType = "SFUR"

		_autoDetermineItemPath(item, collection, bpy.context.scene,
		                       bpy.context.scene.re_mdf_toolpanel.modDirectory, allowSourceFallback=True)


class WM_OT_REBatchExporter(Operator):
	bl_label = "RE Batch Exporter"
	bl_idname = "re_mesh.batch_exporter"
	bl_description = "Export all selected RE Engine files quickly"
	bl_options = {'INTERNAL'}

	itemList_items: bpy.props.CollectionProperty(type=ExporterNodePropertyGroup)
	itemList_index: bpy.props.IntProperty(name="")

	checkAllItems: bpy.props.BoolProperty(
		name="Check All Items",
		description="Select all files to be exported",
		default=False,
		update=update_checkAllItems
	)
	uncheckAllItems: bpy.props.BoolProperty(
		name="Uncheck All Items",
		description="Deselect all files to be exported",
		default=False,
		update=update_uncheckAllItems
	)

	skipPrompt: bpy.props.BoolProperty(  # Not exposed to user
		name="Skip Conversion Prompt",
		description="",
		default=False)

	def execute(self, context):
		print("Batch export started.")

		# Save which files are enabled
		for item in self.itemList_items:
			if item.exportType != "":
				if item.exportType == "FBXSKEL":
					bpy.data.objects[item.name]["BatchExport_enabled"] = item.enabled
				else:
					bpy.data.collections[item.name]["BatchExport_enabled"] = item.enabled

		exportItemList = [item for item in self.itemList_items if
		                  not item.hasChild and item.enabled and item.exportType != ""]
		failCount = 0
		for index, exportItem in enumerate(exportItemList):
			if exportItem.invalid:
				print(
					f"Skipping {exportItem.name} ({index + 1}/{len(exportItemList)}) due to an invalid export path: {exportItem.path}")
				failCount += 1
				continue

			print(f"Exporting File: {exportItem.name} ({index + 1}/{len(exportItemList)})")
			exportType = exportItem.exportType
			if exportType in _LOCAL_EXPORT_OPS:
				opModule, opName, label, targetKey = _LOCAL_EXPORT_OPS[exportType]
			elif exportType in _CHAIN_EXPORT_OPS:
				opModule, opName, label = _CHAIN_EXPORT_OPS[exportType]
				targetKey = "targetCollection"
				if not hasattr(bpy.types, "OBJECT_PT_chain_object_mode_panel"):
					print("RE Chain Editor is not installed. Skipping batch export entry.")
					failCount += 1
					continue
			else:
				print(f"Unsupported File Type ({exportType}), skipping")
				failCount += 1
				continue

			kwargs = {"filepath": exportItem.path, targetKey: exportItem.name}
			if exportType == "MESH":
				for propName in _BATCH_MESH_BOOL_PROPS:
					kwargs[propName] = getattr(exportItem, propName)

			try:
				directory = os.path.dirname(exportItem.path)
				if directory:
					os.makedirs(directory, exist_ok=True)
				ret = getattr(getattr(bpy.ops, opModule), opName)(**kwargs)
				if exportType == "MESH" and "FINISHED" not in ret:
					print(f"{label} Export Failed: {ret}")
					failCount += 1
			except Exception as err:
				print(f"{label} Export Failed: {str(err)}")
				failCount += 1
		if failCount != 0:
			showErrorMessageBox(
				f"{failCount}/{len(exportItemList)} files failed to export.\nSee console for details. (Window > Toggle System Console)")
		else:
			self.report({"INFO"}, "Batch export finished successfully.")
		return {'FINISHED'}

	def invoke(self, context, event):
		region = bpy.context.region
		centerX = region.width // 2
		centerY = region.height

		# currentX = event.mouse_region_X
		# currentY = event.mouse_region_Y

		# Build the parent map in a single pass: every collection starts as a root
		# (None parent), then any collection that is a child of another has its
		# parent recorded. Equivalent to the previous two separate traversals.
		parentDict = {None: None}
		for collection in bpy.data.collections:
			parentDict.setdefault(collection, None)
			for child in collection.children:
				parentDict[child] = collection
		collectionRoots = set()
		for collection in bpy.data.collections:
			if collection.get("~TYPE") in COLLECTION_TYPES:
				parentCol = parentDict[collection]
				# print(f"Found supported collection: {collection.name},Parent:{parentDict[collection]}")

				while parentDict[parentCol] != None:
					parentCol = parentDict[parentCol]
				else:
					# print(f"Root collection:{parentCol.name}")
					if parentCol == None:
						collectionRoots.add(collection)
					else:
						collectionRoots.add(parentCol)

		# Populate list
		self.itemList_items.clear()
		for collection in collectionRoots:
			populateCollectionList(self.itemList_items, collection, recursionLevel=0, parentName="")
		# print(f"Item Count: {len(self.itemList_items)}")
		# Add fbxskel armatures for export
		for armatureObj in [obj for obj in bpy.data.objects if obj.type == "ARMATURE" and (
				".fbxskel" in obj.name.lower() or (".skeleton" in obj.name.lower()))]:
			item = self.itemList_items.add()
			item.name = armatureObj.name
			item.icon = "ARMATURE_DATA"
			item.exportType = "FBXSKEL"
			item.invalid = True
			if "BatchExport_enabled" in armatureObj:
				item.enabled = bool(armatureObj["BatchExport_enabled"])
			if "BatchExport_path" in armatureObj:
				item.path = armatureObj["BatchExport_path"]
			_autoDetermineItemPath(item, armatureObj, bpy.context.scene,
			                       bpy.context.scene.re_mdf_toolpanel.modDirectory)
		if self.skipPrompt:
			return self.execute(context)
		else:
			# Move cursor to center so extract window is at the center of the window
			context.window.cursor_warp(centerX, centerY)

			return context.window_manager.invoke_props_dialog(self, width=EXPORTER_WINDOW_SIZE,
			                                                  confirm_text="Batch Export Files")

	def draw(self, context):
		layout = self.layout
		rowCount = 13
		uifontscale = 9 * context.preferences.view.ui_scale
		row = layout.row().separator()
		split = layout.split(
			factor=SPLIT_FACTOR)  # Indent list slightly to make it more clear it's a part of a sub panel
		col1 = split.column()
		split2 = col1.split()
		col1sub1 = split2.column()
		col1sub1.alignment = "LEFT"
		col1sub1.label(
			text=f"Files ({sum(1 for item in self.itemList_items if (not item.hasChild and item.enabled))} selected)")
		col1sub2 = col1.column()
		row = split2.row()
		row.alignment = "RIGHT"
		row.prop(self, "checkAllItems", icon="CHECKMARK", icon_only=True)
		row.prop(self, "uncheckAllItems", icon="X", icon_only=True)
		col1.template_list(
			listtype_name="MESH_UL_REExporterList",
			list_id="itemList",
			dataptr=self,
			propname="itemList_items",
			active_dataptr=self,
			active_propname="itemList_index",
			rows=rowCount,
			type='DEFAULT'
		)
		col2 = split.column()
		col2.label(text="Export Settings")
		box = col2.box()
		if self.itemList_index != -1:
			item = self.itemList_items[self.itemList_index]
			if not item.hasChild and item.exportType != "":
				box.label(text=f"Type: {item.exportType}")
				box.label(text="Export Path")

				box.prop(item, "path")
				if item.invalid:
					row = box.row()
					row.alert = True
					row.label(text="Path is empty or missing the file version number on the end. ",
					          icon="ERROR")
				if item.exportType == "MESH":
					box.prop(item, "exportAllLODs")
					# box.prop(self, "exportBlendShapes")
					box.prop(item, "autoSolveRepeatedUVs")
					box.prop(item, "preserveSharpEdges")
					box.prop(item, "rotate90")
					box.prop(item, "weldSeamNormals")
					box.prop(item, "useBlenderMaterialName")
					box.prop(item, "preserveBoneMatrices")
					box.prop(item, "exportBoundingBoxes")
			else:
				box.label(text=f"Select a file from the list to configure export settings.")


class WM_OT_SolveRepeatedUVs(Operator):
	bl_label = "Solve Repeated UVs"
	bl_idname = "re_mesh.solve_repeated_uvs"
	bl_description = "Splits connected UV islands"

	def execute(self, context):

		if context.selected_objects != []:
			selection = context.selected_objects
		else:
			selection = bpy.context.scene.objects

		solveRepeatedUVs(selection)

		if context.selected_objects == []:
			self.report({"INFO"}, "Solved repeated UVs on all objects.")
		else:
			self.report({"INFO"}, "Solved repeated UVs on selected objects.")
		return {'FINISHED'}


class WM_OT_QuickBatchExport(Operator):
	bl_label = "Quick Batch Export"
	bl_idname = "re_mesh.quick_batch_export"
	bl_description = "Single click batch export. Works the same as RE Batch Export but there is no prompt to configure settings.\nThe previous settings of RE Batch Export are used."

	def execute(self, context):
		return bpy.ops.re_mesh.batch_exporter("INVOKE_DEFAULT", skipPrompt=True)


# Registration
classes = (
	WM_OT_DeleteLoose,
	WM_OT_RenameMeshToREFormat,
	WM_OT_RemoveZeroWeightVertexGroups,
	WM_OT_LimitTotalNormalizeAll,
	WM_OT_CreateMeshCollection,
	WM_OT_REBatchExporter,
	WM_OT_SolveRepeatedUVs,
	WM_OT_QuickBatchExport,
)
