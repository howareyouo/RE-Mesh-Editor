#Author: NSA Cloud
#Shared shader-node construction helpers for the MDF material builders
#(blender_nodes_re_mdf.py and blender_re_mesh_mdf.py). They collapse the
#create-then-configure boilerplate (node type, operation, location, name) that
#repeats across the per-shader recipes; wiring that is specific to one recipe
#stays in that recipe.


def addSeparateColor(nodes, links, sourceSocket = None, location = None, name = None):
	"""Add a Separate Color node, optionally positioned, named and fed by sourceSocket.

	Returns the node so the caller can read its "Red"/"Green"/"Blue" outputs."""
	node = nodes.new("ShaderNodeSeparateColor")
	if location is not None:
		node.location = location
	if name is not None:
		node.name = name
	if sourceSocket is not None:
		links.new(sourceSocket, node.inputs["Color"])
	return node


def addMathNode(nodes, operation, location = None, name = None, label = None, clamp = False):
	"""Add a Math node with the given operation; returns the node.

	clamp enables use_clamp, which most RE recipes want on ADD/SUBTRACT chains."""
	node = nodes.new("ShaderNodeMath")
	node.operation = operation
	if clamp:
		node.use_clamp = True
	if location is not None:
		node.location = location
	if name is not None:
		node.name = name
	if label is not None:
		node.label = label
	return node

# ShaderNodeMix sockets in RGBA mode. The node stores its Float, Vector and Color
# sockets in one list, so the color ones sit behind the float/vector variants.
MIX_FACTOR_INPUT = 0
MIX_A_INPUT = 6
MIX_B_INPUT = 7
MIX_RESULT_OUTPUT = 2


def addMixColorNode(nodes, blendType = "MIX", location = None, name = None, label = None):
	"""Add an RGBA Mix node, replacing the deprecated ShaderNodeMixRGB.

	Sockets use the MIX_* indices above (Factor, A, B and Result)."""
	node = nodes.new("ShaderNodeMix")
	node.data_type = "RGBA"
	node.blend_type = blendType
	node.clamp_factor = False #MixRGB never clamped its factor
	if location is not None:
		node.location = location
	if name is not None:
		node.name = name
	if label is not None:
		node.label = label
	return node


def applyPropValueToNode(node, dataType, values):
	"""Apply a getPropValue() value list to a property node's sockets by dataType.

	"COLOR" sets inputs["Color"] to values and inputs["Alpha"] to values[3] when the
	node has an Alpha socket; "VEC4" sets inputs[0..3] to values[0..3]; "FLOAT" and
	"BOOL" set outputs["Value"] to values[0]; any other dataType writes 0.0 to
	outputs["Value"]."""
	if dataType == "COLOR":
		node.inputs["Color"].default_value = values
		if "Alpha" in node.inputs:
			node.inputs["Alpha"].default_value = values[3]
	elif dataType == "VEC4":
		for i in range(4):
			node.inputs[i].default_value = values[i]
	elif dataType in ("FLOAT", "BOOL"):
		node.outputs["Value"].default_value = values[0]
	else:
		node.outputs["Value"].default_value = 0.0


#Texture types referenced via matInfo["textureNodeDict"] - statically maintained
#(previously scanned from this file at import time via getUsedTextureNodes).
#Keep in sync when adding new texture node wiring.
usedTextureSet = set([
	"BaseDielectricMap_B","BaseDielectricMap_G","BaseDielectricMap_R",
	"BaseDielectricMapBase","BaseDielectricMap1","BaseDielectricMap2",
	"NormalRoughnessMap_B","NormalRoughnessMap_G","NormalRoughnessMap_R",
	"NormalRoughnessCavityMapBase","NormalRoughnessCavityMap1","NormalRoughnessCavityMap2",
	"DetailMap","DetailMaskMap","DirtWearMap","HairOverMap","LayerMaskOcclusionMap",
	"MaskMap","OcclusionCavityTranslucentDetailMap","SecondaryBaseColorMap","SkinMap",
	"Tex2D_0","Tex_Dirty","Tex_Effect","Tex_Normal","tex_lineMusk","tex_noise",
	"FrostMask",
])

#Detail maps that use regular normal maps
legacyDetailMapGames = set(["RE2","RE2RT","RE3","RE3RT","RE7RT","DMC5","PRAG"])

alphaBlendShaderTypes = set([1,2,3,4,5,8,10,12,13])#Decal,DecalWithMetallic,DecalNRMR,Transparent,Distortion,Water,GUI,GUIMeshTransparent,ExpensiveTransparent

#MMTRs that use the alpha channel of ATOS or ALBA as a mask and not alpha
#It might be able to be checked in the flags instead as AlphaMaskUsed, but flags are messed up in SF6 onwards and aren't reliable indicators
maskAlphaMMTRSet = set([
	"env_1layer_common_dirt.mmtr",#RE4
	"env_2layer_common_dirt.mmtr",#RE4
	"env_3layer_common_dirt.mmtr",#RE4
	#"env_default.mmtr",#RE4
	#"character_default.mmtr",#DMC5
	"record_fur.mmtr",#RE2
	])
#Material Load Levels
albedoTypeSet = set([
	"ALBD",
	"ALBDmap",
	"BackMap",
	"BaseMap",
	"BackMap_1",
	"BaseAlphaMap",
	"BaseMetalMap",
	"BaseMetalMapArray",
	"BaseShiftMap",
	"BaseAnisoShiftMap",
	#"BaseDielectricMapBase",
	"BaseDielectricMap",
	"BaseDielectricMap1",
	"BaseDielectricMap2",
	"BaseDielectricMapArray",
	"BaseDielectricMapBase",
	#Vertex Color
	#"BaseDielectricMap_B",
	#"BaseDielectricMap_G",
	#"BaseDielectricMap_R",
	#"CloudMap",
	"CloudMap_1",
	"FaceBaseMap",
	"Face_BaseDielectricMap",
	"Fur_DepthColorMap",
	"Moon_Tex",
	"Sky_Top_Tex",
	"RTReflectionBaseMap",
	"BaseColor",
	"BaseColorAlphaMap",
	"BaseColorMap",
	"BaseColorTexture",
	"ColorMap",
	"DetailAlbedoMap",
	"DetailAlbedoMap2",
	"FlowMap_ColorMap",
	"FoamColorMap",
	"PatternColorMap",
	"PupilColorMap",
	"Rec_Mucus_BaseColor",
	"SecondaryAlbedoMap",
	"Tex_BaseColor",
	"WaterColorMap",
	"WaveColorMap",
	"UniqueAlbedoOcclusionMap",
	#"IrisBaseMap"
	])
normalTypeSet = set([
	"Drop_NormalMap",
	"NRMR_NRRTMap",
	"NRMR_NRRTmap",
	"NRMmap",
	"NRRTMap",
	"NormalRoughnessMapArray",
	"NormalRoughnessOcclusionMap",
	"NormalRoughnessTranslucentMap",
	"NormalMap",
	"NormalRoughnessMap",
	"SnowNormalRoughnessMap",
	"snowNRMmap",
	"NormalReflactionMap",
	#"NormalRoughnessMap_R",
	"NormalRoughnessCavityMap",
	#"NormalRoughnessCavityMapBase",
	"NormalRoughnessTranslucencyMap",
	"NormalRoughnessAlphaMap",
	"NormalRoughnessHeightMap",
	"Tex_Normal",
	"IrisNormalMap",
	"NormalOcclusionCavityMap",
	"NormalOcclusionFilmMap",
	])

alphaTypeSet = set([
	"AdditionalAlphaMap",
	"Alpha",
	"AlphaMap",
	"AlphaMaskMap",
	"AlphaMaskTex",
	"AlphaTex",
	])
occlusionTypeSet = set([
	"OcclusionMap",
	])

cmmTypeSet = set([
	"UserColorchangeMap",
	"ColormaskMap",
	"ColorLayer_MaskMap"
	])
cmaskTypeSet = set([
	"CustomizeColor_Mask",
	"CustomizeColor_Mask2"
	])
emissionTypeSet = set([
	"EmissiveMap"
	])
albedoVertexColorTypeSet = set([
	"BaseDielectricMap_B",
	"BaseDielectricMap_G",
	"BaseDielectricMap_R",
	"MSK3",
	])
normalVertexColorTypeSet = set([
	"NormalRoughnessMap_B",
	"NormalRoughnessMap_G",
	"NormalRoughnessMap_R",
	])
NRRTTypes = set([
	"NormalRoughnessCavityMap",
	#"NormalRoughnessCavityMapBase",
	"NormalRoughnessOcclusionMap",
	"NormalRoughnessTranslucencyMap",
	"NormalRoughnessTranslucentMap",
	"NormalRoughnessAlphaMap",
	"NormalRoughnessHeightMap",
	"NormalOcclusionCavityMap",
	"NormalOcclusionFilmMap",
	"NRRTMap",
	])
ATOSTypes = set([
	"AlphaTranslucentOcclusionCavityMap",
	"AlphaTranslucentOcclusionSSSMap",
	"ATOCorASOC",
	"AlphaCavityOcclusionTranslucentMap",
	])
NAMTypes = set([
	"Stitch_NAM",
	"StitchMap",
	])
OCTDTypes = set([
	"OcclusionCavityTranslucentDetailMap",
	"OcclusionCavitySSSDetailMap",
	"OcclusionCavityMaskAnisoMap",
	])
SCOTTypes = set([
	"SSSCavityOcclusionTranslucentMap",
	])
MiscMapTypes = set([
	"SkinMap",
	"HairOverMap",
	#MHWILDS Minimap
	"Tex_Dirty",
	"tex_noise",
	"Tex_Effect",
	"Tex_Normal",
	"tex_lineMusk",
	"Tex2D_0",
	"FakeSpecular",
	"SecondaryBaseColorMap",
	#"Detail_ALBD_R",
	#"Detail_ALBD_G",
	#"Detail_ALBD_B",
	#"Detail_ALBD_A",

	#"Detail_NRRH_R",
	#"Detail_NRRH_G",
	#"Detail_NRRH_B",
	#"Detail_NRRH_A",
	])

# RE9 leather detail routing is not wired up yet; kept for reference.
re9LeatherDetailTypeSet = set([
	"DetailMapArray",
	"DetailMask_Leather",
])

sf6DetailMaskTypeSet = set([
	"Body_DetailBlendMask",
	"Cloth_DetailMask",
	"BodyMuscle_Mask",
	"Face_DetailMapBlendMask",
])

sf6DetailNormalTypeSet = set([
	"Body_UniqueDetail_NRRC",
	"Body_DetailMapA",
	"Body_DetailMapB",
	"Body_DetailMapC",
	"Body_DetailMapD",
	"Face_DetailMapA",
	"Face_DetailMapB",
	"Face_DetailMapC",
	"Face_DetailMapD",
	"BodyMuscle_NormalA",
	"BodyMuscle_NormalB",
	"BodyMuscle_NormalC",
	"BodyMuscle_NormalD",
	"Cloth_DetailMapA",
	"Cloth_DetailMapB",
	"Cloth_DetailMapC",
	"Cloth_DetailMapD",
	"WrinkledMap",
])

sf6DetailRouting = {
	"Cloth_DetailMask": "SF6DETAIL",
	"Body_DetailBlendMask": "SF6BODYDETAIL",
	"Face_DetailMapBlendMask": "SF6FACEDETAIL",
	"BodyMuscle_Mask": "UNKN",
	"Cloth_DetailMapA": "SF6DETAIL",
	"Cloth_DetailMapB": "SF6DETAIL",
	"Cloth_DetailMapC": "SF6DETAIL",
	"Cloth_DetailMapD": "SF6DETAIL",
	"Body_UniqueDetail_NRRC": "SF6BODYDETAIL",
	"Body_DetailMapA": "SF6BODYDETAIL",
	"Body_DetailMapB": "SF6BODYDETAIL",
	"Body_DetailMapC": "SF6BODYDETAIL",
	"Body_DetailMapD": "SF6BODYDETAIL",
	"Face_DetailMapA": "SF6FACEDETAIL",
	"Face_DetailMapB": "SF6FACEDETAIL",
	"Face_DetailMapC": "SF6FACEDETAIL",
	"Face_DetailMapD": "SF6FACEDETAIL",
	"BodyMuscle_NormalA": "UNKN",
	"BodyMuscle_NormalB": "UNKN",
	"BodyMuscle_NormalC": "UNKN",
	"BodyMuscle_NormalD": "UNKN",
	"WrinkledMap": "UNKN",
}

sf6FurTypeSet = set([
	"Fur_Map",
	"Fur_FlowMap",
])

sf6FacialWrinkleTypeSet = set([
	"FacialWrinkleMap",
])

usedTextureSet.update(albedoVertexColorTypeSet)
usedTextureSet.update(normalVertexColorTypeSet)
usedTextureSet.update(albedoTypeSet)
usedTextureSet.update(cmmTypeSet)
usedTextureSet.update(cmaskTypeSet)
usedTextureSet.update(emissionTypeSet)
usedTextureSet.update(normalTypeSet)
usedTextureSet.update(alphaTypeSet)
usedTextureSet.update(ATOSTypes)
usedTextureSet.update(OCTDTypes)
usedTextureSet.update(SCOTTypes)
usedTextureSet.update(NAMTypes)
usedTextureSet.update(MiscMapTypes)
usedTextureSet.update(occlusionTypeSet)
usedTextureSet.update(sf6DetailMaskTypeSet)
usedTextureSet.update(sf6DetailNormalTypeSet)
usedTextureSet.update(sf6FurTypeSet)


def textureNodeType(textureType, baseTexturePath, gameName, mPropDict, autoDetectedAlbedo):
	"""Pure mapping from an MDF texture binding to its node recipe code (keys nodeDict).

	detectedAlbedo latching stays in loadMaterialTextures; this function only maps
	the given inputs to a node type string and never mutates its arguments."""
	if textureType in albedoTypeSet:
		if gameName == "PRAG" and textureType == "UniqueAlbedoOcclusionMap":
			return "PRAGHAIR"
		elif textureType in ("BaseDielectricMap", "BaseDielectricMap1", "BaseDielectricMap2", "BaseDielectricMapArray", "BaseDielectricMapBase", "SecondaryAlbedoMap"):
			return "ALBD"
		elif textureType == "BaseMetalMap" or textureType == "BaseMetalMapArray":
			return "ALBM"
		elif gameName == "RE9" and textureType == "SecondaryBaseColorMap":
			useSecondaryProp = (mPropDict or {}).get("UseSecondaryBaseColorMap")
			if useSecondaryProp is not None and useSecondaryProp.propValue[0] <= 0.0:
				return "UNKN"
			else:
				return "ALB"
		elif textureType == "DetailAlbedoMap":
			useDetailAlbedoProperty = (mPropDict or {}).get("Use_DetailAlbedoMap")
			if useDetailAlbedoProperty is not None and useDetailAlbedoProperty.propValue[0] == 0.0:
				return "UNKN"
			else:
				return "ALBA"
		elif textureType in ("BaseAlphaMap", "BaseColorAlphaMap", "PupilColorMap", "Tex_BaseColor"):
			return "ALBA"
		else:
			return "ALB"
	elif textureType in normalTypeSet:
		if textureType == "NormalRoughnessMap":
			return "NRMR"
		elif textureType in NRRTTypes:
			return "NRRT"
		elif textureType == "NRMR_NRRTMap":
			if "_nrrt" in baseTexturePath.lower():
				return "NRRT"
			else:
				return "NRMR"
		elif textureType == "NormalMap":
			return "NRM"
		else:
			return "NRMR"
	elif textureType in alphaTypeSet:
		return "ALP"
	elif textureType in occlusionTypeSet:
		return "UNKN"
	elif textureType in cmmTypeSet:
		return "CMM"
	elif textureType in cmaskTypeSet:
		return "CMASK"
	elif textureType in emissionTypeSet:
		return "EMI"
	elif textureType in NAMTypes:
		return "NAM"
	elif textureType in ATOSTypes:
		return "ATOS"
	elif textureType in OCTDTypes:
		return "OCTD"
	elif textureType in SCOTTypes:
		return "SCOT"
	elif gameName == "SF6" and textureType in sf6FacialWrinkleTypeSet:
		return "SF6WRINKLE"
	elif gameName == "SF6" and textureType in sf6DetailRouting:
		return sf6DetailRouting[textureType]
	elif gameName == "SF6" and textureType in sf6FurTypeSet:
		return "SF6FUR"
	elif autoDetectedAlbedo:
		return "ALB"
	elif textureType == "MaskMap" and gameName == "ONI2" and "srm_msk3" in baseTexturePath.lower():
		return "SRM"
	else:
		return "UNKN"
