import os
import json
TEX_RES_X = 1024
TEX_RES_Y = 1024
OVERRIDE_RES = False

def analyzeMaterial(material,presetList,gameName,meshCollectionName = "newModel.mesh"):#Determine the best preset to use for material conversion,returns dict containing material settings to apply
	presetNameDict = {}
	presetNameList = []
	for entry in presetList:
		presetName = os.path.splitext(os.path.split(entry)[1])[0]
		presetNameDict[presetName] = {"path":entry,"score":0}
		presetNameList.append(presetName)
	
	matInfoDict = dict()
	imageXRes = 0
	imageYRes = 0
	maxTotalRes = 0
	
	lowPriorityKeywords = set()
	midPriorityKeywords = set()
	highPriorityKeywords = set()
	imageNameList = []
	
	
	for node in material.node_tree.nodes:
		#Get highest quality image res used in the material
		if node.type == "TEX_IMAGE":
		
			if node.image and not OVERRIDE_RES:
				imageNameList.append(node.image.name.lower())
				if (node.image.size[0] * node.image.size[1]) > maxTotalRes:
					imageXRes = node.image.size[0]
					imageYRes = node.image.size[1]
					maxTotalRes = node.image.size[0] * node.image.size[1]
					
	if imageXRes == 0:
		imageXRes = TEX_RES_X
		imageYRes = TEX_RES_Y
		
	#Check texture names for info that could determine preset type
	#Match presets based on keywords, the more keywords matched, the higher the score of the preset.
	#Highest score preset gets picked
	#TODO add more criteria
	
	lowerMeshCollectionName = meshCollectionName.lower()
	prefixCategory = {
		"wp": "weapon", "it": "weapon",
		"ch": "character", "pl": "character", "em": "character",
		"sm": "stage", "st": "stage", "gm": "stage",
	}.get(lowerMeshCollectionName[:2])
	if prefixCategory is not None:
		lowPriorityKeywords.add(prefixCategory)

	nameList = [material.name.lower()] + imageNameList

	highPriorityRules = (
		(("body", "skin"), "skin"),
		(("lens",), "eye lens"),
		(("eyebrow", "eyelash", "fur", "hair"), "hair"),
		(("head", "face"), "face"),
		(("decal", "blend", "shadow", "tearline"), "decal"),
	)
	midPriorityRules = (
		(("_emi", "emit"), "emissive"),
	)
	eyeIgnoreKeywords = ("eyebrow","eyelash","eyeshadow","eyeblend","lens")
	for name in nameList:
		for needles, category in highPriorityRules:
			if any(needle in name for needle in needles):
				highPriorityKeywords.add(category)
		if "eye" in name and not any(string in name for string in eyeIgnoreKeywords):
			highPriorityKeywords.add("eye")
		if name.endswith("dec"):
			highPriorityKeywords.add("decal")
		for needles, category in midPriorityRules:
			if any(needle in name for needle in needles):
				midPriorityKeywords.add(category)

	#Decide preset based on which keywords it matches; keep presetNameList iteration so
	#duplicate preset basenames accumulate score identically to the original loop.
	weightedKeywords = ((3, highPriorityKeywords), (2, midPriorityKeywords), (1, lowPriorityKeywords))
	for presetName in presetNameList:
		lowerPresetName = presetName.lower()
		presetNameDict[presetName]["score"] += sum(
			weight for weight, keywords in weightedKeywords
			for keyword in keywords if keyword in lowerPresetName)

	priorityList = [(presetName, presetNameDict[presetName]["score"]) for presetName in presetNameDict]
	matInfoDict["imageXRes"] = imageXRes
	matInfoDict["imageYRes"] = imageYRes
	matInfoDict["uv2AOBake"] = False#TODO Enable for hair in games like dmc 5
	if not priorityList:
		print(f"No preset matched for material {material.name}, skipping preset selection.")
		matInfoDict["materialPreset"] = None
		return matInfoDict

	highestScore = max(score for _, score in priorityList)
	#Equal top scores are decided by the less specific preset name (ex: Weapon before Weapon Emissive);
	#min() keeps original preset insertion order for equal-length ties like stable sort did.
	candidates = [name for name, score in priorityList if score == highestScore]
	shortestName = min(candidates, key=len)
	matInfoDict["materialPreset"] = presetNameDict[shortestName]["path"]
	return matInfoDict

def analyzePreset(presetPath):#Determine the best preset to use for material conversion,returns dict containing material settings to apply
	texInfoDict = dict()
	#The two helper JSONs are static addon data - load once per session, not once per material
	global _texTypeWhitelist, _texBindingTypeDict
	if _texTypeWhitelist is None:
		whitelistPath = os.path.join(os.path.dirname(os.path.abspath(__file__)),"tex_bindings_whitelist.json")
		try:
			with open(whitelistPath,"r", encoding ="utf-8") as file:
				_texTypeWhitelist = set(json.load(file))
				#print(f"Loaded {whitelistPath}")
		except Exception as err:
			print(f"Failed to load {whitelistPath} - {err}")
			_texTypeWhitelist = set()
	if _texBindingTypeDict is None:
		texBindingTypePath = os.path.join(os.path.dirname(os.path.abspath(__file__)),"tex_binding_types.json")
		try:
			with open(texBindingTypePath,"r", encoding ="utf-8") as file:
				_texBindingTypeDict = json.load(file)
				#print(f"Loaded {texBindingTypePath}")
		except Exception as err:
			print(f"Failed to load {texBindingTypePath} - {err}")
			_texBindingTypeDict = dict()
	texTypeWhitelist = _texTypeWhitelist
	texBindingTypeDict = _texBindingTypeDict

	#Preset files don't change mid-conversion - cache parsed results per path
	presetDict = _presetDictCache.get(presetPath)
	if presetDict is None:
		try:
			with open(presetPath,"r", encoding ="utf-8") as file:
				presetDict = json.load(file)
				_presetDictCache[presetPath] = presetDict
				print(f"Loaded {presetPath}")
		except Exception as err:
			print(f"Failed to load {presetPath} - {err}")
			presetDict = {"Texture Bindings": []}
			_presetDictCache[presetPath] = presetDict

	for entry in presetDict["Texture Bindings"]:
		texType = entry["Texture Type"]
		if texType in texTypeWhitelist and texType in texBindingTypeDict:
			texInfoDict[texType] = texBindingTypeDict[texType]
			print("Binding: " + texType + ": " + texBindingTypeDict[texType])
	return texInfoDict

_texTypeWhitelist = None
_texBindingTypeDict = None
_presetDictCache = {}