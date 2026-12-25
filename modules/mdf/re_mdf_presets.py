#Author: NSA Cloud
import json
import os
import re
import bpy

from ..gen_functions import textColors,PRESET_DIR
from ..naming import formatREMaterialObjectName
from ..blender_utils import showErrorMessageBox,createEmpty,MDF_MATERIAL_TYPE,checkNameUsage
from ..game_versions import gameNameForMDFVersion
from .blender_re_mdf_texture_files import setTextureBindingPath

from .mdf_value import getPropValueJSON,setPropValue

PRESET_VERSION = 6#To be changed when there are changes to material variables

#Flag keys saved into presets, shared by saveAsPreset/readPresetJSON so the two
#sides can never drift apart. Each JSON key is its MDFFlagsPropertyGroup property
#name with the first letter capitalised.
PRESET_FLAG_KEYS = ("Ver32Unknown", "Ver32Unknown1", "Ver32Unknown2",
					"FlagIntValue", "FlagIntValueB",
					"ShaderLODNum", "BakeTextureArraySize", "HideMaterialInGame")
#Backwards compatibility only. Preset version 5 and older spelled these keys
#"FlagBitFlag"/"FlagBitFlagB". Preset JSONs are shared between users and mods,
#and without this map an old preset still loads but its flag ints are silently
#reset to 0. If legacy preset support is not needed, delete this map and the
#legacy fallback branch in readPresetJSON.
_LEGACY_FLAG_KEY_ALIASES = {"FlagIntValue":"FlagBitFlag", "FlagIntValueB":"FlagBitFlagB"}

def flagPropName(key):
	return key[0].lower() + key[1:]

def saveAsPreset(activeObj,presetName,gameName):
	if activeObj is None:
		showErrorMessageBox("A material object must be selected when saving a preset.")
		return
	if not re.search(r'^[\w,\s-]+\.[A-Za-z]{3}$',presetName) or ".." in presetName:#Check that the preset name contains no invalid characters for a file name
		showErrorMessageBox("Invalid preset file name. ")
		return
	MDFObjType = activeObj.get("~TYPE",None)
	if MDFObjType != MDF_MATERIAL_TYPE:
		showErrorMessageBox("Selected object can not be made into a preset.")
		return

	folderPath = os.path.join(PRESET_DIR,gameName)
	materialJSONDict = {}
	mat = activeObj.re_mdf_material
	flags = mat.flags
	materialJSONDict["presetType"] = MDF_MATERIAL_TYPE
	materialJSONDict["MDFVersion"] = bpy.context.scene.re_mdf_toolpanel.activeGame
	materialJSONDict["presetVersion"] = PRESET_VERSION

	materialJSONDict["Material Header"] = {
		"Material Name":mat.materialName,
		"Master Material Path":mat.mmtrPath,
		"Material Shader Type":mat.shaderType,
		}

	materialJSONDict["Flags"] = {key:getattr(flags,flagPropName(key)) for key in PRESET_FLAG_KEYS}

	materialJSONDict["Property List"] = []
	for prop in mat.propertyList_items:
		value = getPropValueJSON(prop)
		if value.__class__.__name__ == "IDPropertyArray":
			value = value.to_list()
		propDict = {"Property Name":prop.prop_name,"Data Type":prop.data_type,"Value":value,"Padding":prop.padding,"FrontPadding":prop.frontPadding}
		materialJSONDict["Property List"].append(propDict)

	materialJSONDict["Texture Bindings"] = []
	for binding in mat.textureBindingList_items:
		bindingDict = {"Texture Type":binding.textureType,"Texture Path":binding.path}
		materialJSONDict["Texture Bindings"].append(bindingDict)
	materialJSONDict["MMTRS Data"] = []
	for item in mat.mmtrsData_items:
		materialJSONDict["MMTRS Data"].append(str(item.indexString))

	materialJSONDict["GPBF Data"] = []
	for item in mat.gpbfData_items:
		materialJSONDict["GPBF Data"].append(str(item.gpbfDataString))

	jsonPath = os.path.join(folderPath, presetName + ".json")
	os.makedirs(folderPath, exist_ok=True)
	with open(jsonPath, 'w', encoding='utf-8') as f:
		json.dump(materialJSONDict, f, ensure_ascii=False, indent=4)
		print(textColors.OKGREEN+"Saved preset to " + str(jsonPath) + textColors.ENDC)
		return True


def readPresetJSON(filepath,targetCollection = None):
	materialObj = None
	if targetCollection == None:
		mdfCollection = bpy.context.scene.re_mdf_toolpanel.mdfCollection
	else:
		mdfCollection = targetCollection
	if mdfCollection != None:	
		try:
			with open(filepath) as jsonFile:
				materialJSONDict = json.load(jsonFile)
				if materialJSONDict["presetVersion"] > PRESET_VERSION:
					showErrorMessageBox("Preset was created in a newer version and cannot be used. Update to the latest version of the mesh editor.")
					return False
				
		except Exception as err:
			showErrorMessageBox("Failed to read json file. \n" + str(err))
			return False
		
		if materialJSONDict["presetType"] != MDF_MATERIAL_TYPE:
			showErrorMessageBox("Preset type is not supported")
			return False
		
		print("Adding preset material " + materialJSONDict["Material Header"]["Material Name"])

		currentIndex = 0
		subName = "Material " + str(currentIndex).zfill(2)
		while(checkNameUsage(subName,checkSubString=True,objList = mdfCollection.all_objects)):
			currentIndex +=1
			subName = "Material " + str(currentIndex).zfill(2)
		name = formatREMaterialObjectName("Material", currentIndex, materialJSONDict["Material Header"]["Material Name"])
		materialObj = createEmpty(name,[("~TYPE",MDF_MATERIAL_TYPE)],None,mdfCollection)
		if materialObj is None:
			return False

		if "MDFVersion" in materialJSONDict:
			if str(materialJSONDict["MDFVersion"]).isdigit():#Pre Version 4 Presets
				gameName = gameNameForMDFVersion(int(materialJSONDict["MDFVersion"]))
				if gameName == -1:
					gameName = "Unknown"
			else:
				gameName = str(materialJSONDict["MDFVersion"])
			materialObj.re_mdf_material.gameName = gameName

		materialObj.re_mdf_material.materialName = materialJSONDict["Material Header"]["Material Name"]
		materialObj.re_mdf_material.shaderType = materialJSONDict["Material Header"]["Material Shader Type"]
		materialObj.re_mdf_material.mmtrPath = materialJSONDict["Material Header"]["Master Material Path"]
		presetFlags = materialJSONDict["Flags"]
		for key in PRESET_FLAG_KEYS:
			if key in presetFlags:
				value = presetFlags[key]
			else:
				legacyKey = _LEGACY_FLAG_KEY_ALIASES.get(key)
				if legacyKey is None or legacyKey not in presetFlags:
					continue
				value = presetFlags[legacyKey]
			setattr(materialObj.re_mdf_material.flags, flagPropName(key), value)
		for propEntry in materialJSONDict["Property List"]:
			prop = materialObj.re_mdf_material.propertyList_items.add()
			prop.prop_name = propEntry["Property Name"]
			prop.data_type = propEntry["Data Type"]
			try:
				prop.padding = propEntry["Padding"]
			except:
				pass
			if "FrontPadding" in propEntry:
				try:
					prop.frontPadding = propEntry["FrontPadding"]
				except:
					pass
			setPropValue(prop, prop.data_type, propEntry["Value"])

		for bindingEntry in materialJSONDict["Texture Bindings"]:
			binding = materialObj.re_mdf_material.textureBindingList_items.add()
			binding.textureType = bindingEntry["Texture Type"]
			setTextureBindingPath(binding, bindingEntry["Texture Path"], oldPath = "")

		for jsonKey, itemsAttr, valueAttr in (("MMTRS Data", "mmtrsData_items", "indexString"), ("GPBF Data", "gpbfData_items", "gpbfDataString")):
			if jsonKey in materialJSONDict:
				for entryValue in materialJSONDict[jsonKey]:
					item = getattr(materialObj.re_mdf_material, itemsAttr).add()
					setattr(item, valueAttr, entryValue)
		bpy.context.view_layer.objects.active = materialObj
	else:
		showErrorMessageBox("The active MDF collection must be set.")
	return materialObj
def reloadPresets(folderPath):
	presetList = []
	relPathStart = os.path.join(PRESET_DIR,folderPath)
	#print(relPathStart)
	if os.path.exists(relPathStart):
		for entry in os.scandir(relPathStart):
			if entry.name.endswith(".json") and entry.is_file():
				presetList.append((os.path.relpath(os.path.join(relPathStart,entry),start = PRESET_DIR),os.path.splitext(entry.name)[0],""))
	#print("Loading " + folderPath + " presets...")
	#print("DEBUG:" + str(presetList)+"\n")#debug
	return presetList