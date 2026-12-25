# RE Engine naming conventions: parsing and formatting of the structured object names
# used by mesh, MDF and SFur handling ("Group_N_Sub_N__material", "Material NN (name)")
# and material-name canonicalization. Split out of gen_functions.py, which keeps the
# binary IO and file/path utilities.

import re

# --- RE mesh object name parsing ---
# RE mesh objects follow the naming convention:
#   [LOD_N_]Group_{groupID}_Sub_{subIndex}__{materialName}
# These helpers extract the numeric IDs, returning 0 on failure so that
# malformed names degrade gracefully instead of crashing export/import.

def parseREMeshGroupID(name):
	"""Extract the Group_N number from an RE mesh object name.
	Returns 0 if the name doesn't contain a valid Group_ token."""
	try:
		return int(name.split("Group_", 2)[1].split("_", 1)[0])
	except (IndexError, ValueError):
		return 0


def stripBlenderUserSuffix(name):
	"""Remove Blender's auto-appended usersuffix ("Body.001" -> "Body").

	Only a trailing ".NNN" that Blender adds to duplicated data-blocks is removed, so
	legitimately dotted names like "Char.v2" or "Shirts_Mat.v001" are preserved. This is
	the same rule parseMDFObjectNameMaterialName applies to MDF material objects."""
	return re.sub(r"\.\d{3}$", "", name)


def materialNamesByStrippedName(materialNames):
	"""Group original material names by stripBlenderUserSuffix(name), preserving input order."""
	grouped = {}
	for name in materialNames:
		grouped.setdefault(stripBlenderUserSuffix(name), []).append(name)
	return grouped


def parseREMeshObjectMaterialName(objectName):
	"""Extract the RE material name from the "__" suffix of a mesh object name.

	"LOD_0_Group_0_Sub_0__Shirts_Mat.001" -> "Shirts_Mat" (material names never
	contain "__"). Returns "" when the name has no "__" material suffix."""
	_, sep, materialName = objectName.partition("__")
	if not sep:
		return ""
	return stripBlenderUserSuffix(materialName).strip()


def resolveREMeshMaterialName(objectName, blenderMaterialName, useBlenderMaterialName = False, fallback = "NO_MATERIAL"):
	"""Resolve the RE material name from a mesh object name and a material-slot name.

	Single, pure source for the mesh exporter's name-priority rules, split out of
	getREMeshMaterialName so the exporter can resolve a name from an object name plus an
	EXTERNAL slot name (e.g. the depsgraph-evaluated clone), instead of always reading the
	original object's mesh. By default the "__" suffix of the object name wins, or the
	material slot when useBlenderMaterialName is set; each source falls back to the other
	when empty. Returns `fallback` when neither is available."""
	objectMaterialName = parseREMeshObjectMaterialName(objectName)
	if useBlenderMaterialName:
		materialName = blenderMaterialName or objectMaterialName
	else:
		materialName = objectMaterialName or blenderMaterialName
	return materialName if materialName != "" else fallback


def getREMeshMaterialName(obj, useBlenderMaterialName = False, fallback = "NO_MATERIAL"):
	"""Get the RE material name for a Blender mesh object (see resolveREMeshMaterialName)."""
	blenderMaterialName = ""
	if obj.data is not None and len(obj.data.materials) > 0:
		blenderMaterialName = stripBlenderUserSuffix(obj.data.materials[0].name).strip()
	return resolveREMeshMaterialName(obj.name, blenderMaterialName, useBlenderMaterialName, fallback)


def formatREMeshObjectName(groupID, subIndex, materialName, lodPrefix = ""):
	"""Build an RE mesh object name: "[LOD_N_]Group_<G>_Sub_<S>__<materialName>"."""
	return f"{lodPrefix}Group_{groupID}_Sub_{subIndex}__{materialName}"


def replaceREMeshMaterialSuffix(objectName, materialName):
	"""Swap the material name in an RE mesh object name.

	Only the part after the first "__" is replaced, so the "[LOD_N_]Group_<G>_Sub_<S>"
	prefix is kept byte-for-byte, including hand-edited numbering or LOD/shadow
	variants. Returns the name unchanged when it carries no material suffix."""
	prefix, sep, _ = objectName.partition("__")
	if not sep:
		return objectName
	return prefix + "__" + materialName


def formatREMaterialObjectName(base, index, materialName):
	"""Build the indexed material entry object name used by MDF/SFur collections.

	Example: formatREMaterialObjectName("Material", 7, "Body") -> "Material 07 (Body)".
	The parenthesised part is parsed back by parseMDFObjectNameMaterialName."""
	return f"{base} {str(index).zfill(2)} ({materialName})"


def stripREMatSuffix(name):
	"""Remove a trailing "_Mat" material suffix (case-insensitive)."""
	return re.sub(r"_mat$", "", name, flags=re.IGNORECASE)


def parseMDFObjectNameMaterialName(objectName):
	"""Extract the material name from an RE indexed material object name.

	MDF material objects follow the naming convention "Material NN (name)"
	(SFur entries use "Shell Fur NN (name)"), where the material name is the
	text between the FIRST "(" and the LAST ")", so names that themselves
	contain parentheses (e.g. "material 00 (Body)") round-trip correctly.
	A trailing Blender usersuffix (.001) from duplicated objects is ignored.
	Returns None when the name doesn't follow the convention or the
	parenthesised part is empty."""
	match = re.match(r"^[^(]*\((.*)\)(?:\.\d{3})?$", objectName)
	if match == None or match.group(1) == "":
		return None
	return match.group(1)


def capitalizeREMaterialName(name):
	"""Capitalize the first letter of every word in a material name.

	Words are delimited by the start of the string and any non-letter
	character (e.g. "_" or a space); letters after those get uppercased
	while the rest of the name is left untouched, so camelCase and
	already-capitalized names pass through unchanged.
	"""
	return re.sub(r"(^|[^A-Za-z])([a-z])", lambda match: match.group(1) + match.group(2).upper(), name)


def normalizeREMaterialName(name, stripSuffix = True):
	"""Canonicalize a material name for RE mesh/MDF naming.

	Optionally strips a trailing "_Mat" suffix (case-insensitive) and then
	capitalizes the first letter of every word. The single source for the name
	rule shared by the Rename Meshes operator and reindexMaterials, so both
	buttons converge on the same name; idempotent, so already-normalized names
	pass through unchanged."""
	if stripSuffix:
		name = stripREMatSuffix(name)
	return capitalizeREMaterialName(name)


# --- material name rules ---
# A material name lives in two places that have to match exactly: the "__" suffix of every
# mesh object name and the MDF material entries. These are the rules a rename of it follows,
# kept free of bpy so the mesh side, the MDF side and the tests share one definition.

def _materialNameTokenIssue(strippedName):
	"""Classify an already-stripped material name: "empty", "sep" (contains "__"), or None."""
	if strippedName == "":
		return "empty"
	if "__" in strippedName:
		return "sep"
	return None


def getMaterialNameRenameError(materialNameList, oldMaterialName, newMaterialName):
	"""Return a reason a material can't be renamed to newMaterialName, else None.

	materialNameList holds the names the new name has to be unique against - the MDF entries,
	since an MDF holds every material name once and the meshes bind to it by name. A name
	equal to the old one is not a conflict: that is the material being renamed to a different
	case. Callers leave out the objects whose rename is the source of this one, which already
	carry the new name and can't count as their own conflict."""
	newName = newMaterialName.strip()
	issue = _materialNameTokenIssue(newName)
	if issue == "empty":
		return "Material name can't be empty."
	if issue == "sep":
		return "\"__\" can't be part of a material name, it separates the mesh name from the material name."
	targetKey = newName.lower()
	oldKey = oldMaterialName.strip().lower()
	for materialName in materialNameList:
		materialKey = materialName.strip().lower()
		if materialKey == targetKey and materialKey != oldKey:
			return f"\"{newName}\" is already used by another material in the MDF collection."
	return None


def getMaterialNamePassError(materialNameList, renamePlanList):
	"""Return a reason a planned bulk rename is refused as a whole, else None.

	materialNameList holds the current names and renamePlanList holds (index, newName) for the
	entries the pass renames, so the names the pass vacates are no clashes. Nothing is renamed
	here, so a pass can be refused before anything is written - a bulk rename that produces a
	duplicate would otherwise leave half of the materials renamed."""
	#Keyed by the lower-cased new name, which is how material names are compared, so the error
	#messages can still spell the names the way the user typed them.
	plannedKeyDict = {}
	plannedIndexSet = set()
	for index, newName in renamePlanList:
		oldName = materialNameList[index]
		newName = newName.strip()
		issue = _materialNameTokenIssue(newName)
		if issue == "empty":
			return f"\"{oldName}\" would become an empty material name."
		if issue == "sep":
			return f"\"{newName}\" can't contain \"__\", it separates the mesh name from the material name."
		newNameKey = newName.lower()
		if newNameKey in plannedKeyDict:
			return f"\"{newName}\" would be the name of two materials: \"{plannedKeyDict[newNameKey][0]}\" and \"{oldName}\"."
		plannedKeyDict[newNameKey] = (oldName, newName)
		plannedIndexSet.add(index)
	untouchedKeySet = set(materialNameList[index].strip().lower()
	                      for index in range(len(materialNameList)) if index not in plannedIndexSet)
	clashKeyList = sorted(set(plannedKeyDict) & untouchedKeySet)
	if clashKeyList:
		return f"\"{plannedKeyDict[clashKeyList[0]][1]}\" is already used by another material in the MDF collection."
	return None


def planMaterialNameReplacement(materialNameList, findValue, replaceValue):
	"""Plan replacing text in a list of material names.

	Nothing is changed here, so a bulk rename can be refused as a whole instead of leaving
	half of the materials renamed. Returns (planList, errorMessage), where planList holds
	(index, oldName, newName) for the names the replacement changes, indexed into the list
	passed in: every entry is resolved against the names as they are now, so a replacement
	that contains the text it replaces can't catch an entry renamed earlier in the pass."""
	if findValue == "":
		return [], "Find text can't be empty."
	renamePlanList = [(index, oldName.replace(findValue, replaceValue).strip())
	                  for index, oldName in enumerate(materialNameList) if findValue in oldName]
	error = getMaterialNamePassError(materialNameList, renamePlanList)
	if error != None:
		return [], error
	return [(index, materialNameList[index], newName) for index, newName in renamePlanList], None


# --- bone symmetry rules ---
# Mirrors _SYM_RULES in blender_re_mesh_utils.py (kept bpy-free here so it can be tested
# and shared without importing Blender). Note each rule checks startswith OR endswith
# and builds the candidate with its maker, returning on the FIRST matching rule even
# when that partner does not exist.
_SYM_RULES = (
	("L_",  lambda n: "R" + n[1:]),
	("R_",  lambda n: "L" + n[1:]),
	("_L",  lambda n: n[:-1] + "R"),
	("_R",  lambda n: n[:-1] + "L"),
)


def symmetricBoneName(boneName):
	"""Return the symmetric partner name from the first matching rule, or None if no rule matches.

	Note None means "no symmetry rule matched", not "partner missing": callers that need
	the fallback bone index must distinguish the two (see resolveSymmetricBoneIndex)."""
	for prefix, maker in _SYM_RULES:
		if boneName.startswith(prefix) or boneName.endswith(prefix):
			return maker(boneName)
	return None


def resolveSymmetricBoneIndex(boneName, boneIndexDict, allBoneNames):
	"""Return the bone index of the symmetric partner, or -1 if none exists."""
	symName = symmetricBoneName(boneName)
	if symName is None:
		return boneIndexDict.get(boneName, -1)
	if symName in allBoneNames:
		return boneIndexDict.get(symName, -1)
	return -1
