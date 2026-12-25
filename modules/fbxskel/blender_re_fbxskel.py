import os
import bpy
from mathutils import Vector,Quaternion,Matrix
from ..blender_utils import setAssetPathFromFilePath, rotate90Matrix, rotateNeg90Matrix, applyArmatureRotate90
from ..gen_functions import parseFileVersion
from .file_re_fbxskel import readFBXSkel,writeFBXSkel,FBXSkelFile,BoneEntry

#FBXSKEL IMPORT
def importFBXSkelFile(filePath):
	
	fbxSkelFile = readFBXSkel(filePath)
	fbxSkelVersion = parseFileVersion(filePath, None)
	if fbxSkelVersion is None:
		print("Unable to parse fbxskel version number in file path.")
		fbxSkelVersion = 7
	bpy.context.scene["REMeshLastImportedFBXSkelVersion"] = fbxSkelVersion
	fileName = os.path.splitext(os.path.split(filePath)[1])[0]
	armatureData = bpy.data.armatures.new(fileName)	
	armatureObj = bpy.data.objects.new(fileName, armatureData)
	
	setAssetPathFromFilePath(filePath, armatureObj)
	
	armatureObj.show_in_front = True
	#armatureObj.display_type = "WIRE" # Change display type to make it visually different from a mesh armature
	armatureData.display_type = "STICK"
	bpy.context.scene.collection.objects.link(armatureObj)
	bpy.context.view_layer.objects.active = armatureObj
	bpy.ops.object.mode_set(mode='EDIT')
	boneNameIndexDict = {index: bone.boneName for index, bone in enumerate(fbxSkelFile.boneEntryList)}
	boneParentList = []
	
	for bone in fbxSkelFile.boneEntryList:
		boneName = bone.boneName
		editBone = armatureData.edit_bones.new(boneName)
		editBone.head = (0.0, 0.0, 0.0)
		editBone.tail = (0.0, 0.1, 0.0)
		editBone.length = .03
		
		pos = Vector(bone.translation)
		rot = Quaternion((bone.rotation[3],bone.rotation[0],bone.rotation[1],bone.rotation[2]))
		scale = Vector(bone.scale)
		
		editBone.matrix = editBone.matrix @ Matrix.LocRotScale(pos,rot,scale)
		
		if bone.parentIndex != -1:
			boneParentName = boneNameIndexDict[bone.parentIndex]
			boneParentList.append((editBone,boneParentName))#Set bone parents after all bones have been imported
		
	#Assign bone parents
	for editBone,parentBoneName in boneParentList:
		editBone.parent = armatureData.edit_bones[parentBoneName]
		editBone.matrix = editBone.parent.matrix @ editBone.matrix
	
	#armatureData.transform(armatureObj.matrix_world @ rotate90Matrix)
	bpy.ops.object.mode_set(mode='OBJECT')
	#Set color
	for bone in armatureData.bones:
		bone.color.palette = "THEME01"#Change bone color to make it visually different from a mesh armature
	applyArmatureRotate90(armatureObj, lambda: _applyPoseScales(armatureObj, fbxSkelFile.boneEntryList))
	bpy.context.view_layer.objects.active = armatureObj
	return armatureObj

def _applyPoseScales(armatureObj, boneEntryList):
	for bone in boneEntryList:#Apply scale to pose bones since scale can't be applied to edit bones
		armaturePoseBone = armatureObj.pose.bones[bone.boneName]
		armaturePoseBone.scale = bone.scale
		armaturePoseBone["useSegmentScaling"] = bone.segmentScaling


#FBXSKEL EXPORT
def _mirrorBoneName(name):
	if name.startswith("L_"):
		return "R"+name[1:]
	if name.startswith("R_"):
		return "L"+name[1:]
	if name.endswith("_L"):
		return name[:-1]+"R"
	if name.endswith("_R"):
		return name[:-1]+"L"
	return name

def exportFBXSkelFile(filepath,targetArmature,usePose=True):
	armatureObj = bpy.data.objects.get(targetArmature,None)
	if armatureObj is None or armatureObj.type != "ARMATURE":
		return False
	fbxSkelFile = FBXSkelFile()
	print(f"Armature: {armatureObj.name}")
	exportArmatureData = armatureObj.data.copy()
	try:
		exportArmatureData.transform(rotateNeg90Matrix @ armatureObj.matrix_world)
		boneIndexDict = {bone.name: index for index, bone in enumerate(armatureObj.data.bones)}
		for bone in exportArmatureData.bones:
			parsedBone = BoneEntry()
			#Get hierarchy
			parsedBone.boneName = bone.name
			parsedBone.boneIndex = boneIndexDict[bone.name]

			mirrorName = _mirrorBoneName(bone.name)
			if mirrorName in armatureObj.data.bones:
				parsedBone.boneIndex = boneIndexDict[mirrorName]

			parsedBone.parentIndex = boneIndexDict[bone.parent.name] if bone.parent else -1

			poseBone = armatureObj.pose.bones[bone.name]
			if poseBone.get("useSegmentScaling",None):
				parsedBone.segmentScaling = poseBone.get("useSegmentScaling")
			#Get matrices

			if bone.parent != None:
				mat = exportArmatureData.bones[bone.parent.name].matrix_local.inverted() @ exportArmatureData.bones[bone.name].matrix_local
			else:
				mat = armatureObj.matrix_world @ exportArmatureData.bones[bone.name].matrix_local
			if usePose:
				mat = mat @ poseBone.matrix_basis
			transform,rotation,scale = mat.decompose()
			parsedBone.translation = transform
			parsedBone.rotation = (rotation[1],rotation[2],rotation[3],rotation[0])
			parsedBone.scale = scale
			fbxSkelFile.boneEntryList.append(parsedBone)
		writeFBXSkel(fbxSkelFile, filepath)
	finally:
		bpy.data.armatures.remove(exportArmatureData)
	return True