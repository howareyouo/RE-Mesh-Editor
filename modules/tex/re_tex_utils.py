# Author: NSA Cloud & AsteriskAmpersand
# Credit to Asterisk Ampersand, code borrowed from Tex Chopper
from ..dds.file_dds import DDS, DX10_Header, DDSFile, getDDSHeader

from .file_re_tex import RE_TexFile, MipData, CompressedImageHeader,GDEFLATE_VERSIONS
from ..gen_functions import raiseWarning
from ..game_versions import texVersionForGame
from ..gdeflate.gdeflate import GDeflate, GDeflateCompressionLevel, GDeflateError
from ..ddsconv.directx.texconv import Texconv
from .enums import tex_format_enum as texenum
from .enums import dxgi_format_enum as dxgienum
from .enums.dds_bpps import ddsBpps
from . import tex_math as tmath
from . import format_ops
import os
import threading
import concurrent.futures
import numpy as np

# One GDeflate instance per thread so concurrent texture packing (from the
# parallel DDSToTex conversion path) never shares ctypes wrapper state.
_gdeflateThreadLocal = threading.local()

# Default GDeflate level when a caller doesn't pass one. The old hardcoded
# BEST_RATIO (12) compresses 1.7-2.1x slower than DEFAULT (9) while only
# saving 0.1-1.2% file size (measured on 4K BC7 textures); FASTEST (1) is
# another ~4x faster at the cost of 3-10% larger files. The game's decoder
# is level-agnostic, so the level is purely an export time/size tradeoff.
DEFAULT_GDEFLATE_LEVEL = GDeflateCompressionLevel.DEFAULT

# Identifier -> level mapping for the addon preference's enum items.
GDEFLATE_LEVELS = {
    "FASTEST": GDeflateCompressionLevel.FASTEST,
    "DEFAULT": GDeflateCompressionLevel.DEFAULT,
    "BEST_RATIO": GDeflateCompressionLevel.BEST_RATIO,
}

def gdeflateLevelForPreference(preferenceKey):
    return GDEFLATE_LEVELS.get(preferenceKey, DEFAULT_GDEFLATE_LEVEL)


def defaultDDSCompressionType(fileName):
    lowerName = fileName.lower()
    if "_alb" in lowerName or "_emi." in lowerName:
        return "BC7_UNORM_SRGB"
    return "BC7_UNORM"


def _getGDeflateCompressor():
    compressor = getattr(_gdeflateThreadLocal, 'compressor', None)
    if compressor is None:
        compressor = GDeflate()
        _gdeflateThreadLocal.compressor = compressor
    return compressor

def TexToDDS(tex, imageIndex):
    """ Generates a DDS file from the 'imageIndex'th image in the tex file"""
    dds = DDS()
    dds.header.dwSize = 124
    # DDSD_CAPS | DDSD_HEIGHT | DDSD_WIDTH | DDSD_PIXELFORMAT | DDSD_MIPMAPCOUNT | DDSD_LINEARSIZE
    dds.header.dwFlags = 0x00000001 | 0x00000002 | 0x00000004 | 0x00001000 | 0x00020000 | 0x00080000
    dds.header.dwHeight = tex.header.height
    dds.header.dwWidth = tex.header.width
    bpps = ddsBpps[texenum.texFormatToDXGIStringDict[tex.header.format]]
    dds.header.dwPitchOrLinearSize = (
        dds.header.dwWidth * dds.header.dwHeight * bpps) // 8
    dds.header.dwDepth = tex.header.depth
    dds.header.dwMipMapCount = tex.header.mipCount
    dds.header.ddpfPixelFormat.dwSize = 32
    dds.header.ddpfPixelFormat.dwFlags = 0x4  # DDPF_FOURCC
    dds.header.ddpfPixelFormat.dwFourCC = 808540228  # DX10
    dds.header.ddpfPixelFormat.dwRGBBitCount = 0
    dds.header.ddpfPixelFormat.dwRBitMask = 0
    dds.header.ddpfPixelFormat.dwGBitMask = 0
    dds.header.ddpfPixelFormat.dwBBitMask = 0
    dds.header.ddpfPixelFormat.dwABitMask = 0
    dds.header.ddsCaps1 = 0x00001000 | 0x00400000  # DDSCAPS_TEXTURE | DDSCAPS_MIPMAP
    if tex.header.cubemapMarker != 0:
        dds.header.ddsCaps1 = dds.header.ddsCaps1 | 0x00000008  # DDSCAPS_COMPLEX
        # DDSCAPS2_CUBEMAP | DDSCAPS2_CUBEMAP_POSITIVEX | DDSCAPS2_CUBEMAP_NEGATIVEX | DDSCAPS2_CUBEMAP_POSITIVEY | DDSCAPS2_CUBEMAP_NEGATIVEY | DDSCAPS2_CUBEMAP_POSITIVEZ | DDSCAPS2_CUBEMAP_NEGATIVEZ
        dds.header.ddsCaps2 = 0x00000200 | 0x00000400 | 0x00000800 | 0x00001000 | 0x00002000 | 0x00004000 | 0x00008000
    else:
        dds.header.ddsCaps2 = 0
    dds.header.ddsCaps3 = 0
    dds.header.ddsCaps4 = 0
    dds.header.dwReserved2 = 0

    dds.header.dx10Header = DX10_Header()
    dds.header.dx10Header.dxgiFormat = dxgienum.formatStringToDXGIDict[
        texenum.texFormatToDXGIStringDict[tex.header.format]]
    # D3D10_RESOURCE_DIMENSION_TEXTURE2D
    dds.header.dx10Header.resourceDimension = 3
    # Image arrays are exported as multiple files, each with arraySize 1.
    dds.header.dx10Header.arraySize = 1
    dds.header.dx10Header.miscFlags2 = 0
    dds.data = tex.GetTextureData(imageIndex)
    return dds


def convertTexFileToDDS(texPath, outputPath):
    texFile = RE_TexFile()
    texFile.read(texPath)

    texInfo = {"isArray": texFile.tex.header.imageCount >
               1, "arrayNum": texFile.tex.header.imageCount,"outDDSList":[]}
    if texFile.tex.header.imageCount == 1:
        ddsFile = DDSFile()
        ddsFile.dds = TexToDDS(texFile.tex, 0)
        ddsFile.write(outputPath)
        texInfo["outDDSList"].append(outputPath)
    else:
        digitCount = max((2,len(str(texFile.tex.header.imageCount))))
        newOutPathRoot = os.path.splitext(outputPath)[0] + " #ARRAY_"
        for i in range(texFile.tex.header.imageCount):
            newOutputPath = f"{newOutPathRoot}{str(i).zfill(digitCount)}.dds"
            ddsFile = DDSFile()
            ddsFile.dds = TexToDDS(texFile.tex, i)
            ddsFile.write(newOutputPath)
            texInfo["outDDSList"].append(newOutputPath)
    return texInfo


def makeTexHeader(texVersion, ddsHeader, imageCount, mipStart=0, mipEnd=None):
    newTexFile = RE_TexFile()
    texHeader = newTexFile.tex.header
    if mipEnd == None:
        mipEnd = ddsHeader.dwMipMapCount
    mipCount = mipEnd - mipStart
    texHeader.version = texVersion
    texHeader.width = ddsHeader.dwWidth
    texHeader.height = ddsHeader.dwHeight
    texHeader.depth = ddsHeader.dwDepth
    texHeader.imageCount = imageCount
    texHeader.mipCount = mipCount  # For DMC5/RE2
    texHeader.imageMipHeaderSize = mipCount << 4
    if mipStart > 0:  # Header dimensions must match the largest mip actually contained in the file
        texHeader.width = max(ddsHeader.dwWidth >> mipStart, 1)
        texHeader.height = max(ddsHeader.dwHeight >> mipStart, 1)
    texHeader.formatString = format_ops.buildFormatString(ddsHeader)
    texHeader.format = texenum.formatStringToTexFormatDict[texHeader.formatString]
    cubemap = (ddsHeader.ddsCaps2 & 0x00000200 != 0)*1  # DDSCAPS2_CUBEMAP
    texHeader.cubemapMarker = cubemap * 4
    return newTexFile


def padding(image, ddsSl, capSl, linecount):
    # Each scanline contributes ddsSl data bytes followed by (capSl - ddsSl)
    # zero-padding bytes. Extract the data rows as a 2D view and concatenate the
    # padding column in one vectorized step (equivalent to the per-line loop).
    # Fall back to the loop if the data is shorter than the nominal mip size,
    # which the per-line slicing tolerated.
    if ddsSl <= 0 or len(image) != linecount * ddsSl:
        result = b''
        for ix in range(linecount):
            imgData = image[ix*ddsSl:(ix+1)*ddsSl]
            pad = b'\x00'*(capSl-ddsSl)
            result += imgData + pad
        return result
    arr = np.frombuffer(image, dtype=np.uint8).reshape(linecount, ddsSl)
    if capSl > ddsSl:
        pad = np.zeros((linecount, capSl - ddsSl), dtype=np.uint8)
        out = np.concatenate((arr, pad), axis=1)
    else:
        out = arr
    return out.tobytes()


def packageTextures(ddsHeader, ddsList, formatData, mipStart=0, mipEnd=None, compressionLevel=None, compress=False):
    """Pads and compresses textures aas needed, stores information relative to their size for header generation"""
    compressor = None
    if compressionLevel is None:
        compressionLevel = DEFAULT_GDEFLATE_LEVEL
    if mipEnd == None:
        mipEnd = ddsHeader.dwMipMapCount

    def mipDimensions(mip):
        x, y = tmath.ruD(ddsHeader.dwWidth, 2 **
                         mip), tmath.ruD(ddsHeader.dwHeight, 2**mip)
        z = tmath.ruD(ddsHeader.dwDepth, 2**mip)
        xcount, ycount = tmath.ruD(
            x, formatData.tx), tmath.ruD(y, formatData.ty)
        mpacketSize = tmath.ruD(format_ops.packetSize, round(
            tmath.product(tmath.dotDivide(formatData.pixelPerPacket, formatData.texelSize))))
        # texelSize = packetTexelPacking and mTexelSize = tx,ty
        bytelen = xcount*ycount*z*mpacketSize
        return xcount, ycount, z, mpacketSize, bytelen

    # Prefix byte offsets of each mip so any mipStart slice starts at the exact byte
    mipByteOffsets = [0]
    for mip in range(max(mipEnd, mipStart)):
        mipByteOffsets.append(mipByteOffsets[-1] + mipDimensions(mip)[4])

    miptex = []
    for dds in ddsList:
        offset = mipByteOffsets[mipStart]
        mips = []
        minima = formatData.scanlineMinima
        for mip in range(mipStart, mipEnd):
            xcount, ycount, z, mpacketSize, bytelen = mipDimensions(mip)
            x = tmath.ruD(ddsHeader.dwWidth, 2**mip)
            y = tmath.ruD(ddsHeader.dwHeight, 2**mip)
            mipmap = dds.data[offset:offset+bytelen]
            capcomScanline = tmath.ruNX(xcount*mpacketSize, minima)
            ddsScanline = mpacketSize * xcount
            paddedMipmap = padding(mipmap, ddsScanline,
                                   capcomScanline, ycount*z)
            uncompressedSize = capcomScanline * ycount
            if x * y >= 64 and compress:
                # Lazy: only load the GDeflate DLL when a mip is actually compressed
                if compressor is None:
                    compressor = _getGDeflateCompressor()
                try:
                    compressedPaddedMipmap = compressor.compress(
                        paddedMipmap, compressionLevel)
                    s = compressor.get_uncompressed_size(compressedPaddedMipmap)
                    if len(compressedPaddedMipmap) > s:
                        compressedPaddedMipmap = paddedMipmap
                except GDeflateError:
                    compressedPaddedMipmap = paddedMipmap
            else:
                compressedPaddedMipmap = paddedMipmap
            mipData = compressedPaddedMipmap, uncompressedSize, len(
                compressedPaddedMipmap), capcomScanline
            parsel = (mipData, (xcount, ycount))
            mips.append(parsel)
            offset += bytelen
        miptex.append(mips)
    return miptex


def storeTextures(ddsHeader, texFile, miptex):
    texHeader = texFile.tex.header
    texVersion = texHeader.version
    compress = texVersion in GDEFLATE_VERSIONS
    imageCount = len(miptex)
    # Use the mip count actually stored in this file, the mip chain may have been split for streaming
    mipCount = len(miptex[0]) if miptex else 0
    mipstride = 0x10
    baseHeader = (8 if texVersion >= 28 and texVersion != 190820018 else 0) + 0x20
    mipbase = baseHeader + mipstride*imageCount*mipCount
    offset = 0x0
    mipoffset = 0x0
    for texture in miptex:
        mipHeaders = []
        for mip, (mipData, texelCount) in enumerate(texture):
            mipmap, uncompressedSize, compressedSize, scanlineSize = mipData
            mipEntry = MipData()
            mipEntry.mipOffset = mipbase+mipoffset
            mipEntry.uncompressedSize = uncompressedSize
            mipEntry.scanlineLength = scanlineSize
            mipEntry.textureData = mipmap
            mipHeaders.append(mipEntry)
            if compress:
                imageHeader = CompressedImageHeader()
                imageHeader.imageOffset = offset
                imageHeader.imageSize = compressedSize
                texFile.tex.imageHeaderList.append(imageHeader)
            offset += compressedSize
            mipoffset += uncompressedSize
        texFile.tex.imageMipDataList.append(mipHeaders)
    return texFile


def getTexFileFromDDS(ddsList, texVersion, mipStart=0, mipEnd=None, compressionLevel=None):
    ddsHeader = ddsList[0].header
    isGDeflate = texVersion in GDEFLATE_VERSIONS
    newTexFile = makeTexHeader(texVersion, ddsHeader, len(ddsList), mipStart, mipEnd)
    formatData = format_ops.packetSizeData(newTexFile.tex.header.formatString)
    miptex = packageTextures(ddsHeader, ddsList, formatData, mipStart, mipEnd, compressionLevel, compress=isGDeflate)
    return storeTextures(ddsHeader, newTexFile, miptex)


# Mips with both dimensions at or above this size are written into the streaming tex file
STREAMING_MIP_MIN_SIZE = 128


def getStreamingMipCount(ddsHeader):
    """Returns the amount of top mips that belong in the streaming tex file.

    RE Engine streams the high resolution mips from a companion tex file inside
    the streaming folder, the main tex file only holds the low resolution tail
    of the mip chain."""
    count = 0
    for mip in range(ddsHeader.dwMipMapCount):
        mipWidth = max(ddsHeader.dwWidth >> mip, 1)
        mipHeight = max(ddsHeader.dwHeight >> mip, 1)
        if mipWidth >= STREAMING_MIP_MIN_SIZE and mipHeight >= STREAMING_MIP_MIN_SIZE:
            count += 1
        else:
            break  # Mip chain is strictly decreasing
    return min(count, ddsHeader.dwMipMapCount - 1)  # The main tex file always keeps at least one mip


def writeStreamingTexFiles(ddsList, texVersion, mainOutPath, streamingOutPath, streamingMipCount, compressionLevel=None):
    """Writes a tex file pair. The streaming tex keeps the full resolution header
    and holds the high resolution mips, the main tex holds the remaining low
    resolution mips with its header sized to the largest mip it contains."""
    mipCount = ddsList[0].header.dwMipMapCount
    streamingTexFile = getTexFileFromDDS(ddsList, texVersion, mipStart=0, mipEnd=streamingMipCount, compressionLevel=compressionLevel)
    streamingTexFile.write(streamingOutPath)
    mainTexFile = getTexFileFromDDS(ddsList, texVersion, mipStart=streamingMipCount, mipEnd=mipCount, compressionLevel=compressionLevel)
    mainTexFile.write(mainOutPath)


def DDSToTex(ddsPathList, texVersion, outPath, streamingFlag=False, streamingOutPath=None, compressionLevel=None):
    # The first file's header is read at most once and shared by the streaming
    # mip count and the array base header. It is read lazily so the common
    # single-file, non-streaming path stays free of the extra file access.
    firstHeader = None
    streamingMipCount = 0
    if streamingFlag and streamingOutPath != None:
        firstHeader = getDDSHeader(ddsPathList[0])
        streamingMipCount = getStreamingMipCount(firstHeader)

    def writeTexFiles(ddsList):
        if streamingMipCount > 0:
            writeStreamingTexFiles(ddsList, texVersion, outPath, streamingOutPath, streamingMipCount, compressionLevel)
        else:
            texFile = getTexFileFromDDS(ddsList, texVersion, compressionLevel=compressionLevel)
            texFile.write(outPath)

    if len(ddsPathList) == 1:
        ddsFile = DDSFile()
        ddsFile.read(ddsPathList[0])
        writeTexFiles([ddsFile.dds])
    else:  # Array texture
        baseHeader = firstHeader if firstHeader != None else getDDSHeader(ddsPathList[0])
        # Preparse dds files to make sure they have the same height,width,format and mip count as the first
        valid = True
        fixDDSMipList = []  # Force mip counts to match first dds in array
        for ddsPath in ddsPathList:

            currentHeader = getDDSHeader(ddsPath)
            if currentHeader.dwWidth != baseHeader.dwWidth:
                raiseWarning(
                    f"{os.path.split(ddsPath)[1]} - Width does not match first array texture.")
                valid = False
            if currentHeader.dwHeight != baseHeader.dwHeight:
                raiseWarning(
                    f"{os.path.split(ddsPath)[1]} - Height does not match first array texture.")
                valid = False
            if currentHeader.dwMipMapCount != baseHeader.dwMipMapCount:
                raiseWarning(
                    f"{os.path.split(ddsPath)[1]} - Mipmap count does not match first array texture.")
                fixDDSMipList.append(ddsPath)
                #valid = False
            if currentHeader.dx10Header == None:
                raiseWarning(
                    f"{os.path.split(ddsPath)[1]} - DX10 header is missing, save the DDS file using Photoshop with the Intel DDS plugin.")
                valid = False
            else:
                if baseHeader.dx10Header != None:
                    if currentHeader.dx10Header.dxgiFormat != baseHeader.dx10Header.dxgiFormat:
                        raiseWarning(
                            f"{os.path.split(ddsPath)[1]} - DDS format ({dxgienum.DXGIToFormatStringDict.get(currentHeader.dx10Header.dxgiFormat)}) does not match first array texture ({dxgienum.DXGIToFormatStringDict.get(baseHeader.dx10Header.dxgiFormat)}).")
                        valid = False

        if valid:
            if fixDDSMipList != []:
                texConv = Texconv()
                for fixPath in fixDDSMipList:
                    print(f"Fixing mip count on {os.path.split(fixPath)[1]}")
                    texConv.fix_mip_count(fixPath, os.path.split(
                        fixPath)[0], baseHeader.dwMipMapCount)

            ddsList = []
            for ddsPath in ddsPathList:
                ddsFile = DDSFile()
                ddsFile.read(ddsPath)
                ddsList.append(ddsFile.dds)

            writeTexFiles(ddsList)

def ImageListToDDS(imageConvertList,outDir,generateMipMaps):
    # PARALLEL texconv.dll CONVERSION - safety notes (2026-09 audit, DLL v0.6.0 era)
    # -------------------------------------------------------------------------
    # Why this is considered safe (source audit of TexconvDLL/texconv.cpp + GitHub
    # issues #10/#20; bundled DLL verified: exports init_com/uninit_com, no s_tryonce):
    #   - the historic cross-call GPU state bug (static bool s_tryonce, issue #20)
    #     was fixed in v0.5.0; remaining mutable statics are two idempotent lazy
    #     function pointers (harmless) and GetErrorDesc's 1024-byte buffer (worst
    #     case: garbled error TEXT when two threads fail simultaneously, no crash)
    #   - WIC factory singleton is created under InitOnceExecuteOnce (thread-safe)
    #   - D3D11 GPU device is created and destroyed per call (no shared GPU state)
    #
    # Rules obeyed below (required for correctness):
    #   1. init_com=True  -> each worker thread initializes MTA COM on ITSELF
    #      (COM is per-thread; WIC needs it; DLL tolerates RPC_E_CHANGED_MODE)
    #   2. --single-proc  -> disables the DLL's internal OpenMP BC compression so
    #      N workers == N busy cores instead of N x cpu_count oversubscription
    #   3. verbose=False  -> avoids interleaved stdout from concurrent calls
    #      (errors still surface: each call has its own err_buf, raised as
    #      RuntimeError with the file path in the message below)
    #   4. every call builds its own argv/err_buf (thread-local by construction)
    #
    # IF THIS EVER MISBEHAVES (crash/garbled output):
    #   - quick rollback without reverting code: set maxWorkers to 1 below
    #   - full rollback: replace the ThreadPoolExecutor block with the old loop:
    #         for inPath, ddsFormat in imageConvertList:
    #             try: texConv.convert_to_dds(file=inPath, dds_fmt=ddsFormat,
    #                  out=outDir, no_mip=not generateMipMaps, verbose=True)
    #             except Exception as err: print(f"Failed to convert {inPath} - {err}")
    #   - single file diagnosis: run the same convert_to_dds call with
    #     init_com=False/single_proc=False/verbose=True on the main thread
    # -------------------------------------------------------------------------
    if not imageConvertList:
        return
    texConv = Texconv()
    maxWorkers = min(8, os.cpu_count() or 1)  # set to 1 to serialize (quick rollback)

    def _convertOne(inPath, ddsFormat):
        texConv.convert_to_dds(
            file = inPath,
            dds_fmt = ddsFormat,
            out = outDir,
            no_mip = not generateMipMaps,
            verbose = False,
            init_com = True,
            single_proc = True,
        )

    with concurrent.futures.ThreadPoolExecutor(max_workers = maxWorkers) as executor:
        futureToPath = {executor.submit(_convertOne, inPath, ddsFormat): inPath
                        for inPath, ddsFormat in imageConvertList}
        for future in concurrent.futures.as_completed(futureToPath):
            inPath = futureToPath[future]
            try:
                future.result()
            except Exception as err:
                print(f"Failed to convert {inPath} - {err}")
    #DLL stays loaded for the next conversion batch (Texconv() is cheap via the module cache)


def _convertSingleDDSToTex(ddsPath, texVersion, outDir, createStreamingTex, compressionLevel):
    """Convert a single DDS file to .tex inside a worker thread (GDeflate-heavy path)."""
    baseName = os.path.splitext(os.path.split(ddsPath)[1])[0]
    texPath = os.path.join(outDir, baseName) + f".tex.{str(texVersion)}"
    print(str(texPath))
    # The streaming tex holds the high resolution mips, the copy operator
    # recognizes it by the #STREAMING marker and places it in the streaming folder
    streamingOutPath = os.path.join(outDir, baseName + " #STREAMING") + f".tex.{str(texVersion)}" if createStreamingTex else None
    DDSToTex([ddsPath], texVersion, texPath, streamingFlag=createStreamingTex, streamingOutPath=streamingOutPath, compressionLevel=compressionLevel)


def convertTexDDSList(fileNameList, inDir, outDir, gameName, createStreamingTex=False, texToPNG=False, compressionLevel=DEFAULT_GDEFLATE_LEVEL):
    ddsConversionList = []
    ddsArrayConversionDict = {}
    texConversionList = []
    texVersion = texVersionForGame(gameName, default=28)

    conversionCount = 0
    failCount = 0

    for fileName in fileNameList:
        fullPath = os.path.join(inDir, fileName)
        if not os.path.isfile(fullPath):
            continue
        lowerName = fileName.lower()
        if lowerName.endswith(".dds"):
            if " #ARRAY_" in fileName:
                key = fileName.split(" #ARRAY_", 1)[0]
                ddsArrayConversionDict.setdefault(key, []).append(fullPath)
            else:
                ddsConversionList.append(fullPath)
                print(str(fullPath))
        elif ".tex." in lowerName:
            texConversionList.append(fullPath)

    if ddsConversionList or ddsArrayConversionDict:
        os.makedirs(outDir, exist_ok=True)

        #Single Texture Conversion
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, os.cpu_count() or 1)) as executor:
            futureToPath = {executor.submit(_convertSingleDDSToTex, ddsPath, texVersion, outDir, createStreamingTex, compressionLevel): ddsPath for ddsPath in ddsConversionList}
            for future in concurrent.futures.as_completed(futureToPath):
                try:
                    future.result()
                    conversionCount += 1
                except Exception as err:
                    print(f"Failed to convert {futureToPath[future]} - {err}")
                    failCount += 1

        #Array Texture Conversion
        for key in ddsArrayConversionDict:
            ddsPathList = sorted(ddsArrayConversionDict[key])
            texPath = os.path.join(outDir, key + f".tex.{str(texVersion)}")
            streamingOutPath = os.path.join(outDir, key + " #STREAMING" + f".tex.{str(texVersion)}") if createStreamingTex else None
            DDSToTex(ddsPathList, texVersion, texPath, streamingFlag=createStreamingTex, streamingOutPath=streamingOutPath, compressionLevel=compressionLevel)
            conversionCount += 1

    ddsToPNGConversionList = []
    if texConversionList:
        os.makedirs(outDir, exist_ok=True)
        for texPath in texConversionList:
            try:
                texInfo = convertTexFileToDDS(texPath, texPath.split(".tex.")[0] + ".dds")
                if texToPNG:
                    ddsToPNGConversionList.extend(texInfo["outDDSList"])
                conversionCount += 1
            except Exception as err:
                print(f"Failed to convert {texPath} - {str(err)}")
                failCount += 1
    if ddsToPNGConversionList:
        texConv = Texconv()

        for ddsPath in ddsToPNGConversionList:
            try:
                texConv.convert_to_png(ddsPath, out=outDir, verbose=False)
            except Exception as err:
                print(f"Failed to convert {ddsPath} - {err}")
            try:
                if os.path.isfile(ddsPath):
                    os.remove(ddsPath)
            except:
                pass
    return (conversionCount, failCount)