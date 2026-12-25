#Author: NSA Cloud
import bpy
from math import radians
from mathutils import Matrix
import textwrap

from .gen_functions import textColors, splitNativesPath, raiseWarning
from .naming import formatREMaterialObjectName, getREMeshMaterialName, parseMDFObjectNameMaterialName
import os

# Shared rotation matrices (X-axis ±90°) for RE Engine import/export
rotate90Matrix = Matrix.Rotation(radians(90.0), 4, 'X')
rotateNeg90Matrix = Matrix.Rotation(radians(-90.0), 4, 'X')

def getAddonPreferences():
	"""Return this addon's preferences. Uses the actual loaded module name so the
	addon keeps working when its folder is renamed (previously callers scanned
	every installed addon with a substring match on "RE-Mesh-Editor")."""
	return bpy.context.preferences.addons[__package__.split(".")[0]].preferences

def getPreferenceFlag(name, default = True):
	"""Read a boolean addon preference, returning default when the preferences can't be
	resolved (the addon isn't registered, e.g. when its modules are imported by the tests)."""
	try:
		return bool(getattr(getAddonPreferences(), name))
	except Exception:
		return default

def getChunkPathList(gameName):
	"""Return the absolute chunk paths saved for gameName in addon preferences."""
	return [bpy.path.abspath(item.path) for item in getAddonPreferences().chunkPathList_items if item.gameName == gameName]

def addChunkPath(chunkPath, gameName):
	"""Append a chunk path for gameName to addon preferences."""
	item = getAddonPreferences().chunkPathList_items.add()
	item.gameName = gameName
	item.path = chunkPath
	print(f"Saved chunk path for {gameName}: {chunkPath}")

def abspathIfRelative(path):
	"""Convert a Blender // relative path to a real absolute path, returning path unchanged otherwise."""
	try:
		if "//" in path:
			return os.path.realpath(bpy.path.abspath(path))
	except Exception:
		pass
	return path

def applyArmatureRotate90(armatureObj, body=None):
	"""Rotate an armature object 90 degrees around X, apply rotation, and restore prior selection.

	body runs while the armature is selected and after transform_apply (used to apply pose scales)."""
	prevSelection = bpy.context.selected_objects
	for obj in prevSelection:
		obj.select_set(False)
	armatureObj.matrix_world = armatureObj.matrix_world @ rotate90Matrix
	armatureObj.select_set(True)
	bpy.ops.object.transform_apply(location=False, rotation=True, scale=False)
	try:
		if body is not None:
			body()
	finally:
		armatureObj.select_set(False)
		for obj in prevSelection:
			obj.select_set(True)

# Image color spaces by Color Interop Forum ID (Blender 5.3+) so material and texture
# setup keeps working when a project uses a non-default OpenColorIO configuration
# (e.g. ACES), where the color space names differ. Older Blender falls back to names.
IMAGE_COLORSPACE_INTEROP_IDS = {
	"sRGB": "srgb_rec709_display",
	"Non-Color": "data",
}

def setImageColorSpace(image, colorSpaceName):
	"""Set an image's color space by name, using the interop ID on Blender 5.3+."""
	settings = image.colorspace_settings
	interopId = IMAGE_COLORSPACE_INTEROP_IDS.get(colorSpaceName)
	if interopId is not None and hasattr(settings, "interop_id"):
		try:
			settings.interop_id = interopId
			return
		except (TypeError, ValueError):
			pass
	settings.name = colorSpaceName

def addMultilineLabel(layout, text, wrapWidth = None):
	"""Add a wrapping text block and return how many UI rows it occupies.

	Uses label_multiline on Blender 5.3+; older versions get manually wrapped labels."""
	if hasattr(layout, "label_multiline"):
		layout.label_multiline(text = text)
	else:
		for line in text.splitlines():
			for chunk in textwrap.wrap(line.strip(), width = wrapWidth):
				layout.label(text = chunk)
	if wrapWidth is None:
		return max(1, len(text.splitlines()))
	return sum(max(1, len(textwrap.wrap(line.strip(), width = wrapWidth))) for line in text.splitlines())

def showMessageBox(message = "", title = "Message Box", icon = 'INFO'):
	def draw(self, context):
		self.layout.label(text = message)

	bpy.context.window_manager.popup_menu(draw, title = title, icon = icon)
	
def showErrorMessageBox(message):
	print(textColors.FAIL + "ERROR: " + message + textColors.ENDC)
	showMessageBox(message,title = "Error", icon = "ERROR")

def createRECollection(collectionName, parentCollection=None, color_tag=None, customProps=None):
	"""创建并链接一个 RE 标记集合 (MDF/SFur/Mesh 共用).
	返回新建的 collection; 自定义属性(如 ~TYPE)通过 customProps 传入."""
	collection = bpy.data.collections.new(collectionName)
	if color_tag:
		collection.color_tag = color_tag
	if customProps:
		for key, value in customProps.items():
			collection[key] = value
	if parentCollection is not None:
		parentCollection.children.link(collection)
	else:
		bpy.context.scene.collection.children.link(collection)
	return collection

def getCollection(collectionName, parentCollection=None, makeNew=False):
	"""Return the named collection, creating and linking it when missing or makeNew is set."""
	if makeNew or not bpy.data.collections.get(collectionName):
		collection = bpy.data.collections.new(collectionName)
		collectionName = collection.name
		if parentCollection != None:
			parentCollection.children.link(collection)
		else:
			bpy.context.scene.collection.children.link(collection)
	return bpy.data.collections[collectionName]

def getBlenderSafeBoneName(boneName):
	"""Return a Blender-safe bone name, hashing if it exceeds the 63-char limit.
	
	Returns:
		tuple: (safeName, isHashed)
	"""
	if len(boneName) > 63:
		from ..hashing.mmh3.pymmh3 import hashUTF8
		safeName = f"#HASHED_{str(hashUTF8(boneName))}"
		raiseWarning(
			f"Bone name length exceeds Blender's limit of 63 characters, hashing bone name: {boneName}")
		return safeName, True
	return boneName, False

def setAssetPathFromFilePath(filePath, collection):
	"""Parse the natives asset path from filePath and store it on the collection.
	
	Sets collection["~ASSETPATH"] if the file is inside a natives folder.
	"""
	try:
		split = splitNativesPath(filePath)
		if split != None:
			assetPath = os.path.splitext(split[1])[0].replace(os.sep, "/")
			collection["~ASSETPATH"] = assetPath
	except:
		print("Failed to set asset path from file path, file is likely not in a natives folder.")

def resolveSourcePath(storedPath, checkDirectory = True):
	"""Normalise a source file path stored on a collection.

	Returns "" when nothing was stored, or when the folder it points at no longer
	exists, so callers can fall back to another default. checkDirectory = False
	returns the path regardless, for callers that only read the file name."""
	if not storedPath:
		return ""
	sourcePath = os.path.abspath(bpy.path.abspath(str(storedPath)))
	if checkDirectory and not os.path.isdir(os.path.dirname(sourcePath)):
		return ""
	return sourcePath

def sourceMDFVersion(collection):
	"""The MDF version an MDF collection was imported and prepared at, or None when it never
	recorded one. The import stores the version the file's layout actually uses, so this is
	the layout the materials have to be written back as.

	Lives here rather than in io_operators so the mdf writer (which io_operators imports)
	can read the same convention without an import cycle."""
	version = collection.get("MDFVersion") if collection != None else None
	return version if isinstance(version, int) and version > 0 else None

# ---------------------------------------------------------------- RE collection helpers
# Mesh/MDF/SFur collections are identified by a "~TYPE" custom property (set on
# import) and/or by their name suffix (.mesh / .mdf2 / .sfur). These helpers are the
# single source of truth for that convention; importers, exporters and operators all
# route through them so the rules can't drift apart.
MDF_COLLECTION_TYPE = "RE_MDF_COLLECTION"
MESH_COLLECTION_TYPE = "RE_MESH_COLLECTION"
SFUR_COLLECTION_TYPE = "RE_SFUR_COLLECTION"
MDF_MATERIAL_TYPE = "RE_MDF_MATERIAL"
SFUR_ENTRY_TYPE = "RE_SFUR_ENTRY"

def isMDFCollection(collection):
	"""True if the collection is an RE MDF collection (by ~TYPE or .mdf2 name)."""
	return collection != None and (collection.get("~TYPE") == MDF_COLLECTION_TYPE or ".mdf2" in collection.name)

def isMeshCollection(collection):
	"""True if the collection is an RE mesh collection (by ~TYPE or .mesh name)."""
	return collection != None and (collection.get("~TYPE") == MESH_COLLECTION_TYPE or ".mesh" in collection.name)

def isSFurCollection(collection):
	"""True if the collection is an RE SFur collection (by ~TYPE or .sfur name)."""
	return collection != None and (collection.get("~TYPE") == SFUR_COLLECTION_TYPE or ".sfur" in collection.name)

def getMeshCollectionNameFromMDFName(mdfCollectionName):
	"""Derive the mesh collection name from a MDF collection name.

	"<name>.mdf2" -> "<name>.mesh", dropping the optional _v00 / _Mat modifiers
	used by some games' MDF files."""
	return mdfCollectionName.replace(".mdf2", ".mesh", 1).replace("_v00", "", 1).replace("_Mat", "", 1)

def iterMDFMaterialObjects(collection):
	"""Yield the RE_MDF_MATERIAL objects inside a collection (empty if collection is None)."""
	if collection == None:
		return
	for obj in collection.all_objects:
		if obj.get("~TYPE", None) == MDF_MATERIAL_TYPE:
			yield obj

def iterAllMDFMaterialObjects():
	"""Yield every RE_MDF_MATERIAL object in the open file, whatever collection holds it.

	The file-wide counterpart of iterMDFMaterialObjects, for the passes that have to see
	every material of every imported MDF (texture path bookkeeping, rename detection)."""
	for obj in bpy.data.objects:
		if obj.get("~TYPE", None) == MDF_MATERIAL_TYPE:
			yield obj

def getMDFMaterialName(materialObj):
	"""Resolve the material name of an RE_MDF_MATERIAL object.

	The "Material NN (name)" object name wins over the materialName property, the
	way the MDF writer resolves it (see syncMDFMaterialNameFromObject), so a rename
	made in the outliner is honoured even before the property is synced."""
	if "Material" in materialObj.name:
		objectMaterialName = parseMDFObjectNameMaterialName(materialObj.name)
		if objectMaterialName != None:
			return objectMaterialName
	return materialObj.re_mdf_material.materialName

def getMDFMaterialNames(mdfCollection):
	"""Return the set of material names held by an MDF collection, read live from the
	scene (so it reflects any renames made after import). Uses the same
	object-name-wins resolution as the MDF writer, so it agrees with the exported file."""
	return set(getMDFMaterialName(obj) for obj in iterMDFMaterialObjects(mdfCollection))

def setMDFMaterialName(materialObj, newName):
	"""Set an MDF material's materialName, skipping no-op writes.

	The property's update callback rewrites the "Material NN (name)" object name,
	so this is the single write path for programmatic renames (Rename Meshes,
	Reindex Materials). Returns True when the name actually changed."""
	if newName == materialObj.re_mdf_material.materialName:
		return False
	materialObj.re_mdf_material.materialName = newName
	return True

def setMDFMaterialObjectName(materialObj, materialName):
	"""Rewrite an MDF material object's name to "Material NN (name)".

	The NN index already in the name is kept, so renumbering stays the job of
	reindexMaterials. A name that doesn't follow the convention has no index to keep
	and gets the first one. Returns the name the object ends up with."""
	prefix, separator, _ = materialObj.name.partition("(")
	newName = f"{prefix}({materialName})" if separator else formatREMaterialObjectName("Material", 0, materialName)
	if newName != materialObj.name:
		materialObj.name = newName
	return newName

def iterMeshLODCollections(meshCollection, exportAllLODs = True):
	"""Return the collections the mesh exporter processes, in export order.

	Mirrors exportREMeshFile: the "Main Mesh LOD" child collections sorted by name,
	falling back to the mesh collection itself, truncated to LOD 0 when exportAllLODs
	is off. Kept here so the exporter and the exclude-unused material filter always
	agree on which meshes are exported. Empty for a None collection."""
	if meshCollection == None:
		return []
	lodCollectionList = []
	for childCollection in meshCollection.children:
		if "Main Mesh LOD" in childCollection.name:
			lodCollectionList.append(childCollection)
	if lodCollectionList == []:
		lodCollectionList = [meshCollection]
	lodCollectionList.sort(key = lambda collection: collection.name)
	if not exportAllLODs:
		lodCollectionList = lodCollectionList[:1]
	return lodCollectionList

def iterCollectionMeshObjects(collection, selectedOnly = False, includeExcluded = False):
	"""Yield the mesh objects the exporter writes from one collection.

	Skips non-mesh objects, objects flagged with MeshExportExclude and, when
	selectedOnly is set, unselected ones. Only the collection's own objects are
	considered (no recursion), matching the exporter's per-LOD loop. includeExcluded
	keeps the export-excluded meshes, which name-based operations still have to see."""
	selectedObjectList = bpy.context.selected_objects if selectedOnly else None
	for obj in collection.objects:
		if obj.type != "MESH" or (not includeExcluded and obj.get("MeshExportExclude")):
			continue
		if selectedOnly and obj not in selectedObjectList:
			continue
		yield obj

def iterExportableMeshObjects(meshCollection, selectedOnly = False, exportAllLODs = True, includeExcluded = False):
	"""Yield the mesh objects the mesh exporter writes, in export order.

	Single definition of "the export contains this object": the LOD collections the
	exporter iterates (see iterMeshLODCollections), filtered by iterCollectionMeshObjects."""
	for lodCollection in iterMeshLODCollections(meshCollection, exportAllLODs):
		for obj in iterCollectionMeshObjects(lodCollection, selectedOnly, includeExcluded):
			yield obj

def getMeshMaterialNames(meshCollection, useBlenderMaterialName = False, selectedOnly = False, exportAllLODs = True):
	"""Return the set of material names used by the meshes that will be exported.

	Walks the same objects as exportREMeshFile (see iterExportableMeshObjects) and
	shares getREMeshMaterialName with it, so the result matches the materials in the
	exported file: the name after "__" in the object name, or the object's first
	Blender material when useBlenderMaterialName is set (each falling back to the
	other)."""
	meshMaterialNameSet = set()
	for obj in iterExportableMeshObjects(meshCollection, selectedOnly, exportAllLODs):
		materialName = getREMeshMaterialName(obj, useBlenderMaterialName = useBlenderMaterialName, fallback = "")
		if materialName != "":
			meshMaterialNameSet.add(materialName)
	return meshMaterialNameSet

def findMDFCollectionForMaterialObject(materialObj):
	"""Return the MDF collection a material object is linked from, or None.

	Materials are linked into their MDF collection directly, so the first RE MDF
	collection of the object is the one that owns it (see isMDFCollection)."""
	if materialObj == None:
		return None
	return next((collection for collection in materialObj.users_collection if isMDFCollection(collection)), None)

def findMDFCollectionForMesh(meshCollection):
	"""Find the MDF collection associated with a mesh collection.

	Resolution order:
	1. Naming convention: <base>.mdf2 / <base>_Mat.mdf2 / <base>_v00.mdf2
	2. A sibling MDF collection under the same parent collection
	3. The MDF collection currently selected in the MDF tool panel
	Returns None if no MDF collection is found."""
	if meshCollection == None:
		return None
	# 1. Naming convention
	baseName = meshCollection.name
	if baseName.endswith(".mesh"):
		baseName = baseName[:-len(".mesh")]
	for candidate in (f"{baseName}.mdf2", f"{baseName}_Mat.mdf2", f"{baseName}_v00.mdf2"):
		collection = bpy.data.collections.get(candidate)
		if collection != None:
			return collection
	# 2. Sibling MDF collection under the same parent collection
	for parent in iterParentCollections(meshCollection):
		for child in parent.children:
			if isMDFCollection(child):
				return child
	# 3. MDF collection selected in the MDF tool panel
	panel = getattr(bpy.context.scene, "re_mdf_toolpanel", None)
	if panel != None and panel.mdfCollection != None and panel.meshCollection == meshCollection:
		return panel.mdfCollection
	return None

def iterParentCollections(collection):
	"""Yield the collections that contain the given collection.

	Collections have no parent pointer in Blender, so this scans every collection."""
	if collection == None:
		return
	for candidate in bpy.data.collections:
		if collection.name in candidate.children:
			yield candidate

def findMeshCollectionForMDF(mdfCollection):
	"""Find the mesh collection that belongs to an MDF collection.

	The reverse of findMDFCollectionForMesh, resolved from the same sources in the
	same order: the naming convention, a sibling mesh collection under the same
	parent (accepted only when it maps back to mdfCollection) and the mesh collection
	picked in the MDF tool panel. Returns None when there is no association."""
	if mdfCollection == None:
		return None
	collection = bpy.data.collections.get(getMeshCollectionNameFromMDFName(mdfCollection.name))
	if isMeshCollection(collection):
		return collection
	for parent in iterParentCollections(mdfCollection):
		for child in parent.children:
			if isMeshCollection(child) and findMDFCollectionForMesh(child) == mdfCollection:
				return child
	panel = getattr(bpy.context.scene, "re_mdf_toolpanel", None)
	if panel != None and panel.mdfCollection == mdfCollection:
		return panel.meshCollection
	return None


def createEmpty(name, propertyList, parent=None, collection=None):
	"""Create a Blender Empty object with display type PLAIN_AXES, custom
	properties, and link to a collection."""
	obj = bpy.data.objects.new(name, None)
	obj.empty_display_size = .10
	obj.empty_display_type = 'PLAIN_AXES'
	obj.parent = parent
	for property in propertyList:
		obj[property[0]] = property[1]
	if collection == None:
		collection = bpy.context.scene.collection
	collection.objects.link(obj)
	return obj

def printEditorHeader(bl_info):
	"""Print the RE Mesh Editor version header to console."""
	editorVersion = str(bl_info["version"][0])+"."+str(bl_info["version"][1])
	print(f"\n{textColors.BOLD}RE Mesh Editor V{editorVersion}{textColors.ENDC}")
	print(f"Blender Version {bpy.app.version[0]}.{bpy.app.version[1]}.{bpy.app.version[2]}")
	print("https://github.com/NSACloud/RE-Mesh-Editor")

def checkNameUsage(baseName, checkSubString=True, objList=None):
	if objList is None:
		objList = bpy.data.objects
	if checkSubString:
		return any(baseName in obj.name for obj in objList)  #Generator: no full name list materialized
	else:
		return any(obj.name == baseName for obj in objList)

def tag_redraw(context, space_type="PROPERTIES", region_type="WINDOW"):
	for window in context.window_manager.windows:
		for area in window.screen.areas:
			if area.spaces[0].type == space_type:
				for region in area.regions:
					if region.type == region_type:
						region.tag_redraw()
	
#--------------------------------
#Node arrange by JuhaW
#https://github.com/blender/blender-addons/blob/main/node_arrange.py
class values():
	average_y = 0
	x_last = 0
	margin_x = 100
	mat_name = ""
	margin_y = 20

def outputnode_search(ntree):
	outputnodes = [n for n in ntree.nodes if not n.outputs and any(i.is_linked for i in n.inputs)]
	if not outputnodes:
		print("No output node found")
		return None
	return outputnodes

def nodes_odd(ntree, nodelist):

	nodes = ntree.nodes
	for i in nodes:
		i.select = False

	a = [x for x in nodes if x not in nodelist]
	for i in a:
		i.select = True

def nodes_arrange(nodelist, level, ntree):

	parents = []
	for node in nodelist:
		parents.append(node.parent)
		node.parent = None
	ntree.nodes.update()

	widthmax = max([x.dimensions.x for x in nodelist])
	xpos = values.x_last - (widthmax + values.margin_x) if level != 0 else 0
	values.x_last = xpos

	# node y positions
	x = 0
	y = 0

	for node in nodelist:
		if node.hide:
			hidey = (node.dimensions.y / 2) - 8
			y = y - hidey
		else:
			hidey = 0

		node.location.y = y
		y = y - values.margin_y - node.dimensions.y + hidey
		node.location.x = xpos

	y = y + values.margin_y
	center = (0 + y) / 2
	values.average_y = center - values.average_y

	for i, node in enumerate(nodelist):
		node.parent = parents[i]

def nodes_iterate(ntree, arrange=True):
	nodeoutput = outputnode_search(ntree)
	if nodeoutput is None:
		return None
	seen = set(i.as_pointer() for i in nodeoutput)
	a = [list(nodeoutput)]

	level = 0
	while a[level]:
		a.append([])
		for node in a[level]:
			for input in node.inputs:
				if not input.is_linked:
					continue
				for nlinks in input.links:
					node1 = nlinks.from_node
					if node1.as_pointer() in seen:
						continue
					seen.add(node1.as_pointer())
					a[level + 1].append(node1)

		level += 1

	del a[level]
	level -= 1

	if not arrange:
		nodelist = [j for i in a for j in i]
		nodes_odd(ntree, nodelist=nodelist)
		return None

	levelmax = level + 1
	level = 0
	values.x_last = 0

	while level < levelmax:
		values.average_y = 0
		nodes = [x for x in a[level]]
		nodes_arrange(nodes, level, ntree)
		level = level + 1

	return None

def nodes_center(ntree):
	bboxminx = []
	bboxmaxx = []
	bboxmaxy = []
	bboxminy = []
	for node in ntree.nodes:
		if not node.parent:
			bboxminx.append(node.location.x)
			bboxmaxx.append(node.location.x + node.dimensions.x)
			bboxmaxy.append(node.location.y)
			bboxminy.append(node.location.y - node.dimensions.y)

	bboxminx = min(bboxminx)
	bboxmaxx = max(bboxmaxx)
	bboxminy = min(bboxminy)
	bboxmaxy = max(bboxmaxy)
	center_x = (bboxminx + bboxmaxx) / 2
	center_y = (bboxminy + bboxmaxy) / 2

	for node in ntree.nodes:

		if not node.parent:
			node.location.x -= center_x
			node.location.y += -center_y

_arrangedGroupTreeSet = set()

def arrangeNodeTree(ntree,margin_x = 100,margin_y = 20,centerNodes = True):
	#TODO Fix, blender doesn't initialize node dimensions unless the shader editor is open

	values.margin_x = margin_x
	values.margin_y = margin_y

	ntree.nodes.update()
	#first arrange nodegroups
	n_groups = [n for n in ntree.nodes if n.type == 'GROUP']

	while n_groups:
		groupTree = n_groups.pop().node_tree
		if groupTree.as_pointer() in _arrangedGroupTreeSet:
			continue
		_arrangedGroupTreeSet.add(groupTree.as_pointer())
		nodes_iterate(groupTree)
		n_groups.extend(i for i in groupTree.nodes if i.type == 'GROUP')

	nodes_iterate(ntree)

	# arrange nodes + this center nodes together
	if centerNodes:
		nodes_center(ntree)
#--------------------------------