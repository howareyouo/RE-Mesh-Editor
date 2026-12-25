import os
import bpy
from ..blender_utils import createRECollection,setAssetPathFromFilePath,SFUR_COLLECTION_TYPE,SFUR_ENTRY_TYPE
from ..game_versions import sfurVersionDict
from ..naming import parseMDFObjectNameMaterialName,formatREMaterialObjectName
from .file_re_sfur import readSFur,writeSFur,SFurFile,SFurEntry

def createSFurCollection(collectionName,parentCollection = None):
	collection = createRECollection(
		collectionName, parentCollection,
		color_tag="COLOR_08", customProps={"~TYPE": SFUR_COLLECTION_TYPE})
	bpy.context.scene.re_mdf_toolpanel.sFurCollection = collection
	return collection

def createCurveEmpty(name,propertyList,parent = None,collection = None):
	CURVE_DATA_NAME = "emptyCurve"#Share the data for all empty curves since it's not needed and it prevents unnecessary duplicates
	curveData = bpy.data.curves.get(CURVE_DATA_NAME)
	if curveData is None:
		curveData = bpy.data.curves.new(CURVE_DATA_NAME, 'CURVE')
		curveData.use_path = False

	obj = bpy.data.objects.new(name, curveData)
	obj.parent = parent
	for key, value in propertyList:
		obj[key] = value
	if collection == None:
		collection = bpy.context.scene.collection

	collection.objects.link(obj)
	return obj

def reindexEntries(sFurCollection):
	if sFurCollection is None:
		return
	currentIndex = 0
	for obj in sorted(sFurCollection.all_objects,key = lambda item: item.name):
		if obj.get("~TYPE",None) != SFUR_ENTRY_TYPE:
			continue
		#Change the material name in the sfur entry settings to the one in the object name
		#This allows for the user to set the material name by either method of renaming the object or setting it in the entry settings
		if "Shell Fur" in obj.name:
			objMaterialName = parseMDFObjectNameMaterialName(obj.name)
			if objMaterialName != None and objMaterialName != obj.re_sfur_data.materialName:
				obj.re_sfur_data.materialName = objMaterialName
		obj.name = formatREMaterialObjectName("Shell Fur", currentIndex, obj.re_sfur_data.materialName)
		currentIndex += 1

def findSFurPathFromMeshPath(meshPath,gameName = None):
	split = meshPath.rsplit(".mesh", 1)
	fileRoot = split[0]
	meshVersion = split[1]
	sFurVersion = sfurVersionDict.get(meshVersion,None)
	if sFurVersion is None:
		return None
	#RE4, check directory above current one
	parentDir = os.path.dirname(os.path.split(meshPath)[0])
	baseName = os.path.split(fileRoot)[1]
	candidates = (
		f"{fileRoot}.sfur{sFurVersion}",
		f"{os.path.join(parentDir,baseName)}.sfur{sFurVersion}",
		f"{os.path.join(os.path.dirname(parentDir),baseName)}.sfur{sFurVersion}",
	)
	return next((p for p in candidates if os.path.isfile(p)), None)

#Maps re_sfur_data property names to SFurEntry field names, with converters for the
#directions whose types differ (entry values -> property strings -> entry ints).
SFUR_FIELD_MAPPING = (
	("shellCount","shellCount",None,None),
	("shellThinType","shellThinType",str,int),
	("groomingTexCoordType","groomingTexCoordType",str,int),
	("shellHeight","shellHeight",None,None),
	("bendRate","bendRate",None,None),
	("bendRootRate","bendRootRate",None,None),
	("normalTransformRate","normalTransformRate",None,None),
	("stiffness","stiffness",None,None),
	("stiffnessDistribution","stiffnessDistribution",None,None),
	("springCoefficient","springCoefficient",None,None),
	("damping","damping",None,None),
	("gravityForceScale","gravityForceScale",None,None),
	("directWindForceScale","directWindForceScale",None,None),
	("isForceTwoSide","isForceTwoSide",None,None),
	("isForceAlphaTest","isForceAlphaTest",None,None),
	("unknownFlag","padding",None,None),
	("materialName","materialName",None,None),
	("groomingTexturePath","groomingTexturePath",None,None),
	)

#SFUR IMPORT

def importSFurFile(filePath,parentCollection = None):
	
	sFurFile = readSFur(filePath)
	sFurVersion = sFurFile.header.version
	bpy.context.scene["REMeshLastImportedSFurVersion"] = sFurVersion
	fileName = os.path.splitext(os.path.split(filePath)[1])[0]
	sFurCollection = createSFurCollection(fileName,parentCollection)
	
	for index, entry in enumerate(sFurFile.furEntryList):
		name = formatREMaterialObjectName("Shell Fur", index, entry.materialName)
		furObj = createCurveEmpty(name,[("~TYPE",SFUR_ENTRY_TYPE)],None,sFurCollection)

		for propName,entryField,entryToProp,_ in SFUR_FIELD_MAPPING:
			value = getattr(entry,entryField)
			setattr(furObj.re_sfur_data,propName,entryToProp(value) if entryToProp != None else value)
	
		#TODO Find each submesh using material and add a shell fur geonode modifier to this object for it
	
	setAssetPathFromFilePath(filePath, sFurCollection)
	
	
	
	return True


#SFUR EXPORT


def exportSFurFile(filepath,targetCollection):
	collection = bpy.data.collections.get(targetCollection,None)
	if collection is None:
		return False
	sFurFile = SFurFile()
	#writeSFur resolves the file version (defaulting to 5) and stamps it on the header
	reindexEntries(collection)
	for furObj in collection.all_objects:
		if furObj.get("~TYPE") == SFUR_ENTRY_TYPE:
			entry = SFurEntry()
			for propName,entryField,_,propToEntry in SFUR_FIELD_MAPPING:
				value = getattr(furObj.re_sfur_data,propName)
				setattr(entry,entryField,propToEntry(value) if propToEntry != None else value)

			sFurFile.furEntryList.append(entry)

	writeSFur(sFurFile, filepath)
	return True