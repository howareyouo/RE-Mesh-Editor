#Author: NSA Cloud
import bpy
import os
from..gen_functions import raiseWarning,wildCardFileSearchList
from .re_tex_utils import convertTexFileToDDS
BLENDER_MAX_IMAGE_ARRAY_SIZE = 16#Blender can't handle much more mix nodes than this


def _removeTempDDS(ddsPath):
	try:
		os.remove(ddsPath)
	except:
		raiseWarning(f"Could not delete temporary dds file: {ddsPath}")


def loadTex(texPath,outputPath,texConv,reloadCachedTextures,useDDS):
	ddsPath = os.path.splitext(outputPath)[0]+".dds"
	if useDDS:
		outputPath = ddsPath
	blenderImageList = None
	if not reloadCachedTextures and os.path.isfile(outputPath):
		blenderImageList = [bpy.data.images.load(outputPath,check_existing = True)]


	if blenderImageList == None:
		blenderImageList = []
		#Check if there's an array texture extracted
		foundArrayTexture = False
		if not reloadCachedTextures:
			resultList = wildCardFileSearchList(os.path.splitext(outputPath)[0]+ " #ARRAY_*")
			for result in sorted(resultList):
				if result.endswith(".dds" if useDDS else ".png"):
					foundArrayTexture = True
					blenderImageList.append(bpy.data.images.load(result,check_existing = True))


		if not foundArrayTexture:#Convert array tex
			texInfo = convertTexFileToDDS(texPath, ddsPath)
			if texInfo["arrayNum"] > BLENDER_MAX_IMAGE_ARRAY_SIZE:
				arrayMaxExceeded = True
				print(f"Array size of {os.path.split(texPath)[1]} exceeds the max limit of {str(BLENDER_MAX_IMAGE_ARRAY_SIZE)} images, importing only the first array image.")
			else:
				arrayMaxExceeded = False
			digitCount = max((2,len(str(texInfo["arrayNum"]))))
			if texInfo["isArray"] and not arrayMaxExceeded:
				newDDSPathRoot = os.path.splitext(ddsPath)[0]+ " #ARRAY_"
				print(f"Converting array texture: {texPath}")
				for i in range(texInfo["arrayNum"]):
					newDDSPath = f"{newDDSPathRoot}{str(i).zfill(digitCount)}.dds"
					newOutputPath = f"{newDDSPathRoot}{str(i).zfill(digitCount)}.png"

					if not useDDS:
						texConv.convert_to_png(newDDSPath,out = os.path.dirname(newOutputPath),verbose=False)
					else:
						newOutputPath = newDDSPath

					if os.path.isfile(newOutputPath):
						blenderImageList.append(bpy.data.images.load(newOutputPath,check_existing = not reloadCachedTextures))
					if not useDDS:
						_removeTempDDS(newDDSPath)
			else:#Convert single image tex
				if arrayMaxExceeded:
					ddsPath = f"{os.path.splitext(ddsPath)[0]} #ARRAY_{str(0).zfill(digitCount)}.dds"
					outputPath = os.path.splitext(ddsPath)[0] + (".dds" if useDDS else ".png")
				if not useDDS:
					texConv.convert_to_png(ddsPath,out = os.path.dirname(outputPath),verbose=False)
				if os.path.isfile(outputPath):
					blenderImageList = [bpy.data.images.load(outputPath,check_existing = not reloadCachedTextures)]
				if not useDDS:
					_removeTempDDS(ddsPath)
	return blenderImageList
