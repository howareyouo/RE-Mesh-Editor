#Author: NSA Cloud
import os
import struct

from ..gen_functions import raiseWarning,openFileRead,openFileWrite,StringTableBuilder,parseFileVersion,read_uint,read_int,read_uint64,read_unicode_string,write_uint,write_int,write_uint64,debugprint,readUTF16String,DEBUG_MODE
from ..hashing.mmh3.pymmh3 import hashUTF8,hashUTF16
from ..binary_struct import BinaryStruct,u32,u16,u64,i32,skip
import ctypes

class SIZEDATA():
	def __init__(self,version):
		self.HEADER_SIZE = 16
		self.MATERIAL_ENTRY_SIZE = 80
		self.TEXTURE_ENTRY_SIZE = 32
		self.PROPERTY_ENTRY_SIZE = 24
		self.PROPERTY_VALUE_SIZE = 4
		self.GPBF_ENTRY_SIZE = 16
		
		if version < 13:
			self.TEXTURE_ENTRY_SIZE = 24
		if version < 19:
			self.MATERIAL_ENTRY_SIZE = 64
		if version >= 31:
			self.MATERIAL_ENTRY_SIZE = 100
		if version >= 51:
			self.MATERIAL_ENTRY_SIZE = 108
c_int32 = ctypes.c_int32

#Versions that write distinct material entry sizes, smallest first. A file whose name
#disagrees with its layout is matched against these (see detectMaterialEntryVersion).
VERSION_ENTRY_SIZE_CANDIDATES = (10, 19, 31, 51)

#A real material has a few dozen textures and properties; anything larger is a misread entry
MAX_MATERIAL_ENTRY_COUNT = 10000


class MDFFlags_bits(ctypes.LittleEndianStructure):
	_fields_ = 	[
					("BaseTwoSideEnable",c_int32,1),
					("BaseAlphaTestEnable",c_int32,1),
					("ShadowCastDisable",c_int32,1),
					("VertexShaderUsed",c_int32,1),
					("EmissiveUsed",c_int32,1),
					("TessellationEnable",c_int32,1),
					("EnableIgnoreDepth",c_int32,1),
					("AlphaMaskUsed",c_int32,1),
					("ForcedTwoSideEnable",c_int32,1),
					("TwoSideEnable",c_int32,1),
					("TransparentZPostPassEnable",c_int32,1),#New
					("TessFactor",c_int32,5),
					("PhongFactor",c_int32,8),
					("RoughTransparentEnable",c_int32,1),
					("ForcedAlphaTestEnable",c_int32,1),
					("AlphaTestEnable",c_int32,1),
					("SSSProfileUsed",c_int32,1),
					("EnableStencilPriority",c_int32,1),
					("RequireDualQuaternion",c_int32,1),
					("PixelDepthOffsetUsed",c_int32,1),
					("NoRayTracing",c_int32,1),
		
				]
	
class MDFFlags(ctypes.Union):
	
	_anonymous_ = ("flagValues",)
	_fields_ =	[
					("flagValues",    MDFFlags_bits ),
					("asInt32", c_int32)
				]

class MDFFlagsB_bits(ctypes.LittleEndianStructure):
	_fields_ = 	[
					#New
					("TransparentDistortionEnable",c_int32,1),
					("AlphaUsed",c_int32,1),
					("BakeTextureUseSecondaryUV",c_int32,1),
					("ForwardPrepassEnabled",c_int32,1),
					("ForcedAlphaTestEnableShadow",c_int32,1),
					("TessellationZPrepassDisable",c_int32,1),
					("DitheredLodTransitionEnable",c_int32,1),
					("reserved0",c_int32,1),
					("TransparentPriorityBias",c_int32,8),
					("reserved1",c_int32,8),
					("reserved2",c_int32,8),
		
				]
	
class MDFFlagsB(ctypes.Union):

	_anonymous_ = ("flagValues",)
	_fields_ =	[
					("flagValues",    MDFFlagsB_bits ),
					("asInt32", c_int32)
				]

def flagPropertiesFromInts(flagIntValue, flagIntValueB):
	"""Return {field_name: value} for all MDF flag bitfields from two 32-bit flag ints."""
	flags = MDFFlags()
	flagsB = MDFFlagsB()
	flags.asInt32 = ctypes.c_int32(flagIntValue & 0xFFFFFFFF).value
	flagsB.asInt32 = ctypes.c_int32(flagIntValueB & 0xFFFFFFFF).value
	values = {}
	for union in (flags, flagsB):
		for field_name, field_type, bit_width in union.flagValues._fields_:
			if bit_width == 1:
				values[field_name] = 1 if getattr(union.flagValues, field_name) else 0
			else:
				values[field_name] = getattr(union.flagValues, field_name) & ((1 << bit_width) - 1)
	return values

def flagIntsFromProperties(valueMapping):
	"""Return (flagIntValue, flagIntValueB) as signed 32-bit ints from a flag field mapping."""
	flags = MDFFlags()
	flagsB = MDFFlagsB()
	flags.asInt32 = 0
	flagsB.asInt32 = 0
	for union in (flags, flagsB):
		for field_name, field_type, bit_width in union.flagValues._fields_:
			if field_name in valueMapping:
				setattr(union.flagValues, field_name, int(valueMapping[field_name]))
	return flags.asInt32, flagsB.asInt32

class MDFHeader(BinaryStruct):
	_fields_ = [
		u32("magic"),u16("version"),u16("materialCount"),u64("materialFlags"),
	]
	def __init__(self):
		self.magic = 4605005
		self.version  = 1
		self.materialCount = 0
		self.materialFlags = 0
	def post_read(self,file,version):
		if self.magic != 4605005:
			raise Exception("File is not an MDF file.")
	def __str__(self):
		return str(self.__class__) + ": " + str(self.__dict__)

class Property(BinaryStruct):
	_fields_ = [
		u64("propNameOffset"),u32("unicodeMMH3Hash"),u32("asciiMMH3Hash"),
		i32("propDataOffset",cond=lambda v: v >= 13),i32("paramCount",cond=lambda v: v >= 13),
		i32("paramCount",cond=lambda v: v < 13),i32("propDataOffset",cond=lambda v: v < 13),
	]
	def __init__(self):
		self.propNameOffset = 0
		self.unicodeMMH3Hash = 0
		self.asciiMMH3Hash = 0
		self.paramCount = 0
		self.propDataOffset = 0
		self.propName = "MDFProp"
		self.propValue = []
		
		self.padding = 0#To account for SF6's weird spacing between mmtrs properties
		self.frontPadding = 0
		self.matPropertyDataOffset = 0#Internal: base offset set by Material.read before read()
	def post_read(self,file,version):
		currentPos = file.tell()
		file.seek(self.propNameOffset)
		self.propName = read_unicode_string(file)
		file.seek(self.matPropertyDataOffset+self.propDataOffset)
		#Batch-unpack the float block instead of one read+unpack per value
		self.propValue = list(struct.unpack(f'<{self.paramCount}f', file.read(self.paramCount*4)))
		file.seek(currentPos)
		debugprint(self)
	def __str__(self):
		return str(self.__class__) + ": " + str(self.__dict__)

class TextureBinding(BinaryStruct):
	_fields_ = [
		u64("textureTypeOffset"),u32("unicodeMMH3Hash"),u32("asciiMMH3Hash"),
		u64("texturePathOffset"),skip(8,cond=lambda v: v >= 13),
	]
	def __init__(self):
		self.textureTypeOffset = 0
		self.unicodeMMH3Hash = 0
		self.asciiMMH3Hash = 0
		self.texturePathOffset = 0
		self.textureType = ""
		self.texturePath = ""

	def post_read(self,file,version):
		currentPos = file.tell()
		file.seek(self.textureTypeOffset)
		self.textureType = read_unicode_string(file)
		file.seek(self.texturePathOffset)
		self.texturePath = read_unicode_string(file)
		file.seek(currentPos)
		debugprint(self)
	def __str__(self):
		return str(self.__class__) + ": " + str(self.__dict__)

class MMTRSData():
	def __init__(self):
		self.offsetList = []
		self.indexDataList = []

	def read(self,file):
		#Amount of offsets always seems to be 8, nothing indicates count
		currentPos = file.tell()
		file.seek(0,os.SEEK_END)
		fileSize = file.tell()
		file.seek(currentPos)
		for i in range(0,8):
			self.offsetList.append(read_uint64(file))
		for offset in self.offsetList:
			if offset == 0:
				self.indexDataList.append([])
				continue
			if offset < 0 or offset + 4 > fileSize:
				raiseWarning(f"MMTRS index table offset {offset} is outside the file, skipping it.")
				self.indexDataList.append([])
				continue
			file.seek(offset)
			indexCount = read_uint(file)
			indexList = []
			for i in range(0,indexCount):
				indexList.append(read_uint(file))
			self.indexDataList.append(indexList)
		debugprint(self)
	def write(self,file):
		headerPos = file.tell()
		for offset in self.offsetList:
			write_uint64(file, offset)
		#Each index table sits at its own offsetList entry, so write it there rather than
		#sequentially: the two layouts only agree when the tables are written back to back.
		for offset, indexList in zip(self.offsetList, self.indexDataList):
			file.seek(offset)
			write_uint(file,len(indexList))
			for index in indexList:
				write_uint(file,index)
		file.seek(headerPos + 8 * 8)
	def __str__(self):
		return str(self.__class__) + ": " + str(self.__dict__)

class GPBFEntry(BinaryStruct):
	_fields_ = [
		u64("nameOffset"),u32("nameUTF16Hash"),u32("nameUTF8Hash"),
	]
	def __init__(self):
		self.nameOffset = 0
		self.nameUTF16Hash = 0
		self.nameUTF8Hash = 0
		self.name = ""

	def post_read(self,file,version):
		currentPos = file.tell()
		file.seek(self.nameOffset)
		self.name = read_unicode_string(file)
		file.seek(currentPos)
		debugprint(self)
	def __str__(self):
		return str(self.__class__) + ": " + str(self.__dict__)

class Material():
	def __init__(self):
		self.hideInGame = False#For skipping hash calculation
		self.matNameOffset = 0
		self.matNameHash = 0
		self.propBlockSize = 0
		self.propertyCount = 0
		self.textureCount = 0
		self.GPBFBufferNameCount = 0
		self.GPBFBufferPathCount = 0
		self.bakeTextureArraySize = 0#SF6 and newer
		self.shaderType = 0
		self.ver32Unkn0 = -1#Unused, kept for legacy support
		self.flags = MDFFlags()
		self.flagsB = MDFFlagsB()#SF6 and newer
		self.shaderLODNum = 0#SF6 and newer
		self.ver32Unkn1 = -1#Unused, kept for legacy support
		self.ver32Unkn2 = -1#Unused, kept for legacy support
		self.ver51UnknOffset = 0#Pragmata demo, unkn struct pointer
		self.propHeadersOffset = 0
		self.texHeadersOffset = 0
		self.GPUBufferOffset = 0
		self.propDataOffset = 0
		self.mmtrPathOffset = 0
		self.mmtrsDataOffset = 0#SF6 and newer
		self.ver32Unkn4 = -1#Unused, kept for legacy support
		self.materialName = ""
		self.mmtrPath = ""
		self.textureList = []
		self.propertyList = []
		self.mmtrsData = None
		self.gpbfBufferNameList = []
		self.gpbfBufferPathList = []
		
	def getPropertyDict(self):
		if not hasattr(self, '_propertyDict') or self._propertyDict is None:
			self._propertyDict = {prop.propName: prop for prop in self.propertyList}
		return self._propertyDict
	def readEntryFields(self,file,version):
		"""Read just the fixed material entry block, without following its offsets."""
		self.matNameOffset = read_uint64(file)
		debugprint("matNameOffset:"+str(self.matNameOffset))
		self.matNameHash = read_uint(file)
		#Hide-in-game is encoded as a zeroed hash (see recalculateHashesAndOffsets),
		#so recover it here to keep the state through an import/export round trip
		self.hideInGame = self.matNameHash == 0
		debugprint("matNameHash:"+str(self.matNameHash))
		self.propBlockSize = read_int(file)
		self.propertyCount = read_int(file)
		self.textureCount = read_int(file)
		if version >= 19:
			self.GPBFBufferNameCount = read_int(file)
			self.GPBFBufferPathCount = read_int(file)
		if version >= 31:
			self.bakeTextureArraySize = read_int(file)
		self.shaderType = read_int(file)
		debugprint("shaderType:"+str(self.shaderType))
		if version >= 31:
			self.flags.asInt32 = read_int(file)
			self.flagsB.asInt32 = read_int(file)
			self.shaderLODNum = read_int(file)
		else:
			self.flags.asInt32 = read_int(file)
		#debugprint("flags:"+str(self.flags.asInt32))
		
		if version >= 51:
			self.ver51UnknOffset = read_uint64(file)
		self.propHeadersOffset = read_uint64(file)
		self.texHeadersOffset = read_uint64(file)
		if version >= 19:
			self.GPUBufferOffset = read_uint64(file)
		self.propDataOffset = read_uint64(file)
		self.mmtrPathOffset = read_uint64(file)
		if version >= 31:
			self.mmtrsDataOffset = read_uint64(file)
	def read(self,file,version):
		self.readEntryFields(file,version)
		currentPos = file.tell()
		if self.mmtrsDataOffset != 0:
			file.seek(self.mmtrsDataOffset)
			self.mmtrsData = MMTRSData()
			self.mmtrsData.read(file)
		file.seek(self.matNameOffset)
		self.materialName = read_unicode_string(file)
		file.seek(self.mmtrPathOffset)
		self.mmtrPath = read_unicode_string(file)
		debugprint(self)
		
		if self.GPBFBufferNameCount > 0:
			file.seek(self.GPUBufferOffset)
			self.gpbfBufferNameList.clear()
			self.gpbfBufferPathList.clear()
			for i in range(0,self.GPBFBufferNameCount):
				
				gpbfBufferNameEntry = GPBFEntry()
				gpbfBufferNameEntry.read(file)
				self.gpbfBufferNameList.append(gpbfBufferNameEntry)
				gpbfBufferPathEntry = GPBFEntry()
				gpbfBufferPathEntry.read(file)
				self.gpbfBufferPathList.append(gpbfBufferPathEntry)
		
		file.seek(self.texHeadersOffset)
		self.textureList = []
		for i in range(0,self.textureCount):
			textureEntry = TextureBinding()
			textureEntry.read(file,version)
			debugprint(textureEntry)
			self.textureList.append(textureEntry)
		file.seek(self.propHeadersOffset)
		self.propertyList = []
		self._propertyDict = None
		#Get padding size of properties for SF6
		for i in range(0,self.propertyCount):
			propertyEntry = Property()
			propertyEntry.matPropertyDataOffset = self.propDataOffset
			propertyEntry.read(file,version)
			#debugprint(propertyEntry)
			self.propertyList.append(propertyEntry)
		#print(self.materialName)
		for i in range(0,self.propertyCount):#Loop through properties again to determine padding amount for each property
			
			propertyEntry = self.propertyList[i]
			if i == 0:
				if propertyEntry.propDataOffset != 0:
					propertyEntry.frontPadding = propertyEntry.propDataOffset
			if i + 1 < self.propertyCount:
				propertyEntry.padding = self.propertyList[i+1].propDataOffset - (propertyEntry.propDataOffset+(propertyEntry.paramCount*4))
			else:#Last property, get padding amount from block size
				propertyEntry.padding = self.propBlockSize - (propertyEntry.propDataOffset+(propertyEntry.paramCount*4))
			#print(f"\tProperty {i} padding amount: {propertyEntry.padding}")
		file.seek(currentPos)
		debugprint(self)
	def write(self,file,version):
		write_uint64(file, self.matNameOffset)
		write_uint(file, self.matNameHash)
		write_int(file, self.propBlockSize)
		write_int(file, self.propertyCount)
		write_int(file, self.textureCount)
		if version >= 19:
			write_int(file,self.GPBFBufferNameCount)
			write_int(file,self.GPBFBufferPathCount)
		if version >= 31:
			write_int(file, self.bakeTextureArraySize)
		write_int(file, self.shaderType)
		
		
		
		if version >= 31:
			write_int(file,self.flags.asInt32)
			write_int(file,self.flagsB.asInt32)
			write_int(file, self.shaderLODNum)
		else:
			write_int(file,self.flags.asInt32)
		if version >= 51:
			write_uint64(file, self.ver51UnknOffset)
		write_uint64(file, self.propHeadersOffset)
		write_uint64(file, self.texHeadersOffset)
		if version >= 19:
			write_uint64(file, self.GPUBufferOffset)
		write_uint64(file, self.propDataOffset)
		write_uint64(file, self.mmtrPathOffset)
		if version >= 31:
			write_uint64(file, self.mmtrsDataOffset)#Write mmtrs data later
	def __str__(self):
		return str(self.__class__) + ": " + str(self.__dict__)
		
class MDFFile():
	def __init__(self):
		self.fileVersion = 0#Internal
		self.sizeData = None
		self.Header = MDFHeader()
		self.materialList = []
		self._stringTable = None#Built by recalculateHashesAndOffsets during writing
		self._stringTableOffset = 0#Absolute offset of the string table, set by recalculateHashesAndOffsets
	def read(self,file,version):
		self.Header.read(file)
		debugprint(self.Header)
		for i in range(0,self.Header.materialCount):
			materialEntry = Material()
			materialEntry.read(file,version)
			debugprint(materialEntry)
			self.materialList.append(materialEntry)
	
	def getMaterialDict(self):
		return {material.materialName: material for material in self.materialList}
	
	def recalculateHashesAndOffsets(self,version):
		self.Header.materialCount = len(self.materialList)
		self.sizeData = SIZEDATA(version)
		materialEntriesSize = self.sizeData.MATERIAL_ENTRY_SIZE * len(self.materialList)
		textureEntriesSize = 0
		propertyEntriesSize = 0
		gpbfEntriesSize = 0
		
		propDataBlockOffsetList = []
		propHeaderOffsetList = []
		texHeaderOffsetList = []
		gpbfOffsetList = []
		currentPropDataBlockOffset = 0
		currentPropHeaderOffset = 0
		currentTexHeaderOffset = 0
		currentMMTRSOffset = 0
		
		for material in self.materialList:
			textureEntriesSize += len(material.textureList) * self.sizeData.TEXTURE_ENTRY_SIZE
			propertyEntriesSize += len(material.propertyList) * self.sizeData.PROPERTY_ENTRY_SIZE
			gpbfEntriesSize += len(material.gpbfBufferNameList) * 2 * self.sizeData.GPBF_ENTRY_SIZE
			if material.hideInGame:
				material.matNameHash = 0
			else:
				material.matNameHash = hashUTF16(material.materialName)
			
			material.propBlockSize = 0
			material.textureCount = len(material.textureList)
			material.propertyCount = len(material.propertyList)
			currentPropOffset = 0
			if len(material.propertyList) >= 1:
				currentPropOffset += material.propertyList[0].frontPadding
				
			propHeaderOffsetList.append(currentPropHeaderOffset)
			currentPropHeaderOffset += material.propertyCount * self.sizeData.PROPERTY_ENTRY_SIZE
			
			texHeaderOffsetList.append(currentTexHeaderOffset)
			currentTexHeaderOffset += material.textureCount * self.sizeData.TEXTURE_ENTRY_SIZE
			for prop in material.propertyList:
				prop.paramCount = len(list(prop.propValue))
				currentPropSize = prop.paramCount*self.sizeData.PROPERTY_VALUE_SIZE
				prop.propDataOffset = currentPropOffset
				currentPropOffset += currentPropSize + prop.padding
				
				prop.asciiMMH3Hash = hashUTF8(prop.propName)
				prop.unicodeMMH3Hash = hashUTF16(prop.propName)
			material.propBlockSize = currentPropOffset
			propDataBlockOffsetList.append(currentPropDataBlockOffset)
			currentPropDataBlockOffset += material.propBlockSize
			for texture in material.textureList:
				texture.asciiMMH3Hash = hashUTF8(texture.textureType)
				texture.unicodeMMH3Hash = hashUTF16(texture.textureType)
		
		materialEntryStartOffset = self.sizeData.HEADER_SIZE
		textureEntryStartOffset = materialEntryStartOffset + materialEntriesSize
		propertyEntryStartOffset = textureEntryStartOffset + textureEntriesSize
		
		currentGPBFOffset = propertyEntryStartOffset + propertyEntriesSize
		stringTableStartOffset = propertyEntryStartOffset + propertyEntriesSize + gpbfEntriesSize
		
		#Get string offsets
		#Vanilla layout: entries reference the FIRST occurrence of a shared string,
		#but duplicates are still serialized and occupy table space.
		#StringTableBuilder.add_shared_alloc captures that exactly; material names
		#always get a fresh slot (add_always).
		#This makes exports larger than tools that dedupe the table (e.g. REE-Content-
		#Editor) - intentional, keeps output byte-identical to vanilla. See docs/MDF2.md.
		stringTable = StringTableBuilder(write_duplicates=True)
		#Get all material names and mmtr paths first
		for material in self.materialList:
			material.matNameOffset = stringTableStartOffset + stringTable.add_always(material.materialName)
			material.mmtrPathOffset = stringTableStartOffset + stringTable.add_shared_alloc(material.mmtrPath)
		#Get texture types and paths next
		for material in self.materialList:
			for texture in material.textureList:
				texture.textureTypeOffset = stringTableStartOffset + stringTable.add_shared_alloc(texture.textureType)
				texture.texturePathOffset = stringTableStartOffset + stringTable.add_shared_alloc(texture.texturePath)
		#Lastly get property names
		for material in self.materialList:
			for prop in material.propertyList:
				prop.propNameOffset = stringTableStartOffset + stringTable.add_shared_alloc(prop.propName)
		for material in self.materialList:
			material.GPBFBufferNameCount = len(material.gpbfBufferNameList)
			material.GPBFBufferPathCount = len(material.gpbfBufferPathList)
			material.GPUBufferOffset = currentGPBFOffset
			currentGPBFOffset += ((material.GPBFBufferNameCount*2) * self.sizeData.GPBF_ENTRY_SIZE)
			for index, entry in enumerate(material.gpbfBufferNameList):
				entry.nameUTF16Hash = hashUTF16(entry.name)
				entry.nameUTF8Hash = hashUTF8(entry.name)
				entry.nameOffset = stringTableStartOffset + stringTable.add_shared_alloc(entry.name)

				pathEntry = material.gpbfBufferPathList[index]

				pathEntry.nameOffset = stringTableStartOffset + stringTable.add_shared_alloc(pathEntry.name)

		self._stringTable = stringTable
		self._stringTableOffset = stringTableStartOffset
		#stringTableSize = list(stringOffsetDict.items())[-1][1] + len(list(stringOffsetDict.items())[-1][0])*2 +2
		#stringTableSize = stringTableSize + getPaddingAmount(stringTableStartOffset+stringTableSize, 16)
		
		propDataStartOffset = stringTableStartOffset + stringTable.size# + getPaddingAmount(currentStringOffset, 16)
		#Not padded

		#Loop through materials again now that the offsets have been gathered
		for index, material in enumerate(self.materialList):
			#print(propDataBlockOffsetList[index])
			material.propHeadersOffset = propertyEntryStartOffset + propHeaderOffsetList[index]
			material.texHeadersOffset = textureEntryStartOffset + texHeaderOffsetList[index]
			#GPUBufferOffset was already set per material to its own GPBF block start above
			material.propDataOffset = propDataStartOffset + propDataBlockOffsetList[index]
			
		currentMMTRSOffset = currentPropDataBlockOffset + propDataStartOffset
		for material in self.materialList:
			if material.mmtrsData != None:
				material.mmtrsDataOffset = currentMMTRSOffset
				currentMMTRIndexListOffset =  currentMMTRSOffset + 8 * 8
				material.mmtrsData.offsetList.clear()
				#The format always stores 8 offsets, so pad short index lists with empty tables
				while len(material.mmtrsData.indexDataList) < 8:
					material.mmtrsData.indexDataList.append([])
				for i in range(0,8):
					material.mmtrsData.offsetList.append(currentMMTRIndexListOffset)
					currentMMTRIndexListOffset +=  4 + 4 * len(material.mmtrsData.indexDataList[i])
				currentMMTRSOffset = currentMMTRIndexListOffset
	def write(self,file,version):
		
		
		self.recalculateHashesAndOffsets(version)
		self.Header.write(file)
		#It would be more faster and more efficient to write everything to buffers instead of looping again for each entry type but this is fast enough so ¯\_(ツ)_/¯
		#Loop to write material entries
		print("Writing Material Entries")
		for material in self.materialList:
			#print(material)
			material.write(file,version)
		#Loop to write texture entries
		print("Writing Texture Headers")
		for material in self.materialList:
			file.seek(material.texHeadersOffset)
			for texture in material.textureList:
				texture.write(file,version)
		#Loop to write property headers
		print("Writing Property Headers")
		for material in self.materialList:
			file.seek(material.propHeadersOffset)
			for prop in material.propertyList:
				prop.write(file,version)
		#Loop to write GPBF
		for material in self.materialList:
			if material.GPBFBufferNameCount <= 0:
				continue
			file.seek(material.GPUBufferOffset)
			for i in range(0,material.GPBFBufferNameCount):
				material.gpbfBufferNameList[i].write(file)
				material.gpbfBufferPathList[i].write(file)
		#Write string table
		print("Writing Strings")
		file.seek(self._stringTableOffset)
		self._stringTable.write(file)
		#Loop over materials one last time to write property values
		
		print("Writing Property Values")
		for material in self.materialList:
			for prop in material.propertyList:
				file.seek(material.propDataOffset + prop.propDataOffset)
				#Batch-pack the float block instead of one pack+write per value
				file.write(struct.pack(f'<{len(prop.propValue)}f', *prop.propValue))
				file.write(b'\x00'*prop.padding)
					
		
		for material in self.materialList:
			if material.mmtrsData != None:
				file.seek(material.mmtrsDataOffset)
				#print(material.mmtrsData)
				material.mmtrsData.write(file)
def materialEntryFits(filepath,version):
	"""Whether the file's material entries parse coherently at this version's entry size.

	A file written for one version and renamed to another decodes as garbage from its
	second material on, because the entries are a different size. Every entry has to name
	its own material string, texture header block and property header block inside the
	file, and those offsets only line up under the version that wrote them."""
	sizeData = SIZEDATA(version)
	with openFileRead(filepath) as file:
		header = MDFHeader()
		header.read(file)
		if header.materialCount == 0:
			return True
		file.seek(0,os.SEEK_END)
		fileSize = file.tell()
		if sizeData.HEADER_SIZE + header.materialCount * sizeData.MATERIAL_ENTRY_SIZE > fileSize:
			return False
		for i in range(header.materialCount):
			file.seek(sizeData.HEADER_SIZE + i * sizeData.MATERIAL_ENTRY_SIZE)
			material = Material()
			try:
				material.readEntryFields(file,version)
			except struct.error:
				return False
			if not materialEntryOffsetsAreCoherent(material,fileSize):
				return False
	return True


def materialEntryOffsetsAreCoherent(material,fileSize):
	"""Whether one material entry's offsets all point inside the file, at a readable string
	and at entry blocks of a plausible size. Used only to tell two candidate versions apart."""
	if not 0 < material.matNameOffset < fileSize:
		return False
	if not 0 < material.mmtrPathOffset < fileSize:
		return False
	if not 0 < material.propHeadersOffset < fileSize and material.propertyCount > 0:
		return False
	if not 0 < material.texHeadersOffset < fileSize and material.textureCount > 0:
		return False
	if not 0 < material.propDataOffset < fileSize and material.propertyCount > 0:
		return False
	if material.mmtrsDataOffset < 0 or material.mmtrsDataOffset >= fileSize:
		return False
	#Counts are signed ints, so garbage decodes as huge or negative values
	if not 0 <= material.propertyCount <= MAX_MATERIAL_ENTRY_COUNT:
		return False
	if not 0 <= material.textureCount <= MAX_MATERIAL_ENTRY_COUNT:
		return False
	if not 0 <= material.GPBFBufferNameCount <= MAX_MATERIAL_ENTRY_COUNT:
		return False
	if not 0 <= material.propBlockSize <= fileSize:
		return False
	return True


def detectMaterialEntryVersion(filepath):
	"""The version whose material entry size the file actually uses, or None when no single
	version fits. Only the entry size is recoverable from the layout: everything after the
	entries was written by that same version, so this is enough to read the file back."""
	for candidate in VERSION_ENTRY_SIZE_CANDIDATES:
		if materialEntryFits(filepath,candidate):
			return candidate
	return None


def readMDF(filepath):
	print("Opening " + filepath)
	version = parseFileVersion(filepath, 23)
	if version == 23 and not os.path.splitext(filepath)[1][1:].isdigit():
		print("No number extension found on mdf file, defaulting to version 23")
	elif not materialEntryFits(filepath,version):
		detected = detectMaterialEntryVersion(filepath)
		if detected == None:
			raise Exception(f"{os.path.basename(filepath)} does not match the material entry size of version "
				f"{version}, and no known version fits it. The file is either corrupt or not an MDF.")
		raiseWarning(f"{os.path.basename(filepath)} is named for MDF version {version} but its material "
			f"entries are the size version {detected} writes. Reading it as version {detected}.\n"
			f"Re-export it from the MDF export dialog with the correct MDF Version selected.")
		version = detected
	with openFileRead(filepath) as file:
		mdfFile = MDFFile()
		mdfFile.fileVersion = version
		mdfFile.read(file,version)
	return mdfFile
def writeMDF(mdfFile,filepath):
	print("Opening " + filepath)
	version = parseFileVersion(filepath, 23)
	if version == 23 and not os.path.splitext(filepath)[1][1:].isdigit():
		version = mdfFile.fileVersion or 23
		raiseWarning(f"No number extension found on mdf file, defaulting to version {version}")
	elif mdfFile.fileVersion not in (None, 0, version):
		#The entries are sized by the version chosen here, so writing one game's layout under
		#another game's extension produces a file that cannot be read back.
		raiseWarning(f"MDF was prepared as version {mdfFile.fileVersion} but {os.path.basename(filepath)} "
			f"names version {version}.\nWriting the version {version} layout, which may not match the game.")
	with openFileWrite(filepath) as file:
		mdfFile.write(file,version)


SF6_CMD_TYPES = (
	0xF3356698, # BlendRate
	0x982FBF08, # Roughness
	0x2C5538DD, # Metalness
	0xAC2691C9, # ColorOption
	0x123A0E06, # CustomizeColorData
)

def sf6CMDLookupPaths(meshPath, cmdIndex=1, costumeIndex=None):
	if meshPath is None or ".mesh" not in meshPath:
		return None

	meshRoot = meshPath.split(".mesh", 1)[0]
	meshDir = os.path.dirname(meshRoot)
	meshCostumeDir = os.path.dirname(meshDir)
	characterDir = os.path.dirname(meshCostumeDir)
	characterName = os.path.basename(characterDir)
	meshCostumeName = os.path.basename(meshCostumeDir)

	if meshCostumeName == "000" and costumeIndex is not None:
		costumeName = str(costumeIndex).zfill(3)
	else:
		costumeName = meshCostumeName

	cmdSuffix = f"_cmd_{str(cmdIndex).zfill(3)}.user.2"
	cmdDir = os.path.join(characterDir, costumeName)

	# Standard SF6 character CMD layout
	cmdBaseName = f"{characterName}_{costumeName}{cmdSuffix}"
	cmdPath = os.path.join(cmdDir, cmdBaseName)
	return cmdPath, cmdDir, cmdSuffix

def findSF6CMDUserPath(meshPath, cmdIndex=1, costumeIndex=None):
	paths = sf6CMDLookupPaths(meshPath, cmdIndex, costumeIndex)
	if paths is None:
		return None
	cmdPath, cmdDir, cmdSuffix = paths

	if os.path.isfile(cmdPath):
		return cmdPath

	# Allow alternative filenames, remain inside selected costume
	suffixLower = cmdSuffix.lower()
	try:
		matches = sorted(entry.path for entry in os.scandir(cmdDir) if entry.is_file() and entry.name.lower().endswith(suffixLower))
	except OSError:
		matches = []

	if matches:
		return matches[0]

	return None

def parseSF6CMDMaterialMap(data):
	materialMap = {}

	rszBase = data.find(b"RSZ\x00")
	if data[:4] != b"USR\x00" or rszBase == -1:
		return materialMap

	u32 = lambda offset: struct.unpack_from("<I", data, offset)[0]
	u64 = lambda offset: struct.unpack_from("<Q", data, offset)[0]
	f32 = lambda offset: struct.unpack_from("<f", data, offset)[0]

	instanceCount = u32(rszBase + 0x0C)
	instanceInfoOffset = rszBase + u64(rszBase + 0x18)
	dataOffset = rszBase + u64(rszBase + 0x20)

	instanceTypes = [
		u32(instanceInfoOffset + index * 8)
		for index in range(instanceCount)
	]

	colorRecords = {}

	# Scan for the 5 consecutive type instances that make up one customize color entry
	for offset in range(dataOffset, len(data) - 47, 4):
		blendRef = u32(offset + 24)
		roughRef = u32(offset + 28)
		metalRef = u32(offset + 32)
		optionRef = u32(offset + 44)
		colorRef = optionRef + 1

		refs = (blendRef, roughRef, metalRef, optionRef, colorRef)
		if not all(0 < ref < instanceCount for ref in refs):
			continue
		if refs != tuple(range(blendRef, blendRef + 5)):
			continue
		if tuple(instanceTypes[ref] for ref in refs) != SF6_CMD_TYPES:
			continue

		enableFlags = (u32(offset), u32(offset + 8), u32(offset + 16), u32(offset + 36))
		if not all(flag in (0, 1) for flag in enableFlags):
			continue

		colorRecords[colorRef] = {
			"offset": offset,
			"colorEnabled": enableFlags[3],
			"color": tuple(data[offset + 40:offset + 44]),
			"blendRate": (enableFlags[0], f32(offset + 4)),
			"roughness": (enableFlags[1], f32(offset + 12)),
			"metalness": (enableFlags[2], f32(offset + 20)),
		}

	# Then match material names to their color record arrays
	for lengthOffset in range(dataOffset, len(data) - 12, 4):
		charCount = u32(lengthOffset)
		if not 1 < charCount < 256:
			continue

		nameOffset = lengthOffset + 4
		stringEnd = nameOffset + charCount * 2
		arrayOffset = (stringEnd + 3) & ~3

		if arrayOffset + 4 > len(data):
			continue
		if data[stringEnd - 2:stringEnd] != b"\x00\x00":
			continue

		colorCount = u32(arrayOffset)

		if not 1 <= colorCount <= 8:
			continue
		if arrayOffset + 4 + colorCount * 4 > len(data):
			continue

		try:
			materialName = readUTF16String(data, nameOffset, "SF6 CMD material name")[0]
		except ValueError:
			continue

		if not materialName or not all(32 <= ord(char) <= 126 for char in materialName):
			continue

		colorRefs = [u32(arrayOffset + 4 + index * 4) for index in range(colorCount)]
		if all(ref in colorRecords for ref in colorRefs):
			materialMap[materialName] = [colorRecords[ref] for ref in colorRefs]

	if DEBUG_MODE:
		print(
			f"[SF6 CMD] Parsed {len(materialMap)} material clusters, "
			f"{len(colorRecords)} customize colors."
		)

	return materialMap

def getSF6CMDMaterialMap(cmdPath):
	if cmdPath is None or not os.path.isfile(cmdPath):
		return {}

	with open(cmdPath, "rb") as file:
		data = file.read()

	return parseSF6CMDMaterialMap(data)

def sf6RGBToLinear(value):
	value = value / 255.0
	if value <= 0.04045:
		return value / 12.92
	return ((value + 0.055) / 1.055) ** 2.4

def applySF6CMDMaterial(materialName, materialMap, propDict, meshPath=None, caseInsensitiveMap=None, meshPathParts=None):
	colorIndexMap = (0, 1, 2, 3, 4, 5, 6, 7)

	cmdMaterialName = materialName
	matchType = "exact"

	if cmdMaterialName not in materialMap:
		caseInsensitiveMaterialMap = caseInsensitiveMap if caseInsensitiveMap is not None else {
			name.casefold(): name for name in materialMap
		}

		caseMatchedName = caseInsensitiveMaterialMap.get(
			materialName.casefold()
		)

		if caseMatchedName is not None:
			cmdMaterialName = caseMatchedName
			matchType = "case-insensitive"

	records = materialMap.get(cmdMaterialName, [])

	# C. Viper's scalp is Head00 slot 4, but its intended tint comes from hair slot 0.
	#Keep this hardcoded patch isolated so it can be reverted when real data says otherwise.
	meshPathParts = meshPathParts if meshPathParts is not None else {
		part.casefold()
		for part in os.path.normpath(meshPath).split(os.sep)
	} if meshPath else set()
	if (
		"esf030" in meshPathParts
		and materialName.casefold() == "esf_head00"
		and len(records) > 4
	):
		hairRecords = materialMap.get("esf_hair", [])
		if hairRecords:
			records = [record.copy() for record in records]
			records[4] = records[4].copy()
			records[4]["color"] = hairRecords[0]["color"]
			if DEBUG_MODE:
				print("[SF6 CMD] scalp: esf_Head00 slot 4 <- esf_hair slot 0")

	if records and DEBUG_MODE:
		print(f"[SF6 CMD] {matchType}: {materialName} -> {cmdMaterialName}")
	elif any(name.startswith("CustomizeColor_") for name in propDict) and DEBUG_MODE:
		print(f"[SF6 CMD] no override, using MDF defaults: {materialName}")

	for recordIndex, record in enumerate(records):
		colorIndex = colorIndexMap[recordIndex]
		colorProp = f"CustomizeColor_{colorIndex}"

		if colorProp in propDict:
			r, g, b, a = record["color"]
			propDict[colorProp].propValue = [
				sf6RGBToLinear(r),
				sf6RGBToLinear(g),
				sf6RGBToLinear(b),
				a / 255.0,
			]

		optionProps = (
			("blendRate", f"CustomizeColor_{colorIndex}_BlendRate"),
			("roughness", f"CustomizeRoughness_{colorIndex}"),
			("metalness", f"CustomizeMetal_{colorIndex}"),
		)

		for recordKey, propName in optionProps:
			enabled, value = record[recordKey]
			if enabled and propName in propDict:
				propDict[propName].propValue = [value]
