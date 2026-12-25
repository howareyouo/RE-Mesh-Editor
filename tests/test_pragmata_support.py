import ast
import importlib
import inspect
import os
import py_compile
import sys
import tempfile
import unittest
import struct
from pathlib import Path
from unittest import mock

import numpy as np

from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules import game_versions
from modules.game_versions import (
    MDF_FILE_VERSIONS,
    TEX_VERSION_UNCONFIRMED_MDF,
    gameNameForMDFVersion,
    mdfVersionForGame,
    texVersionDict,
    texVersionExtension,
    texVersionForGame,
)
from modules.mesh.game_profile import ALL_PROFILES, profilesByFileVersion
from modules.tex import format_ops, re_tex_utils
from modules.tex.re_tex_utils import (
    DEFAULT_GDEFLATE_LEVEL,
    GDEFLATE_LEVELS,
    convertTexDDSList,
    defaultDDSCompressionType,
    gdeflateLevelForPreference,
    getTexFileFromDDS,
    packageTextures,
    storeTextures,
)
from modules.gdeflate.gdeflate import GDeflateCompressionLevel
from modules.mesh.file_re_mesh import (
    AABB,
    SIX_WEIGHT_GAMES,
    VERSION_PRAG,
    internalVersionToMeshFileVersionDict,
    meshFileVersionToGameNameDict,
    meshFileVersionToInternalVersionDict,
    meshFileVersionToNewVersionDict
)
from modules.mesh.re_mesh_parse import _decodePragBlendShapes
from modules.game_versions import gameNameToTexVersionDict

def make_pragmata_blend_mesh(payload, padding, target, aabbs=None, names=None):
    names = names or []

    return SimpleNamespace(
        blendShapeHeader=SimpleNamespace(
            blendShapeList=[
                SimpleNamespace(
                    padding1=padding,
                    blendTargetList=[target],
                    aabbList=aabbs or [],
                )
            ]
        ),
        meshBufferHeader=SimpleNamespace(
            vertexBuffer=payload,
            sunbreakSecondUnknown=0,
        ),
        blendShapeNameRemapList=list(range(len(names))),
        rawNameList=names,
        wildsBlendMeta=None,
    )

class PragmataSupportTests(unittest.TestCase):
    def test_retail_mesh_mappings(self):
        self.assertEqual(meshFileVersionToNewVersionDict[251121828], VERSION_PRAG)
        self.assertEqual(meshFileVersionToInternalVersionDict[251121828], 250707828)
        self.assertEqual(internalVersionToMeshFileVersionDict[250707828], 251121828)
        self.assertEqual(meshFileVersionToGameNameDict[251121828], "PRAG")
        self.assertIn(VERSION_PRAG, SIX_WEIGHT_GAMES)

    def test_retail_mdf_mapping(self):
        self.assertEqual(mdfVersionForGame("PRAG"), 51)
        self.assertEqual(mdfVersionForGame("RE9"), 51)

    def test_pragmata_and_re9_use_distinct_texture_versions(self):
        self.assertEqual(gameNameToTexVersionDict["PRAG"], 251111100)
        self.assertEqual(gameNameToTexVersionDict["RE9"], 250813143)

    def test_float16_blend_shape_decoding(self):
        payload = np.array(
            [
                [
                    [0.25, -0.5, 1.5, 99.0],
                    [1.0, 2.0, 3.0, -7.0],
                ]
            ],
            dtype="<f2"
        ).tobytes()

        target = SimpleNamespace(
            subMeshEntryList=[],
            vertCount=2,
            subMeshVertexStartIndex=12,
            blendShapeNum=1,
            blendSSIndex=0,
        )

        result = _decodePragBlendShapes(
            make_pragmata_blend_mesh(
                payload,
                padding=1,
                target=target,
                names=["Smile"],
            )
        )

        entry = result[0][12][0]

        self.assertEqual(entry.blendShapeName, "Smile")
        np.testing.assert_allclose(
            entry.deltas,
            [
                [0.25, -0.5, 1.5],
                [1.0, 2.0, 3.0],
            ],
            rtol=0,
            atol=1e-3,
        )

    def test_packed_blend_shape_decoding(self):
        x_value = 2047
        y_value = 0
        z_value = 1024

        packed_value = (
            x_value
            | (y_value << 11)
            | (z_value << 21)
        )
        payload = struct.pack("<I", packed_value)

        target = SimpleNamespace(
            subMeshEntryList=[],
            vertCount=1,
            subMeshVertexStartIndex=4,
            blendShapeNum=1,
            blendSSIndex=0,
        )

        aabb = AABB()
        aabb.min.x = -2.0
        aabb.min.y = -4.0
        aabb.min.z = -6.0
        aabb.max.x = 2.0
        aabb.max.y = 4.0
        aabb.max.z = 6.0

        result = _decodePragBlendShapes(
            make_pragmata_blend_mesh(
                payload,
                padding=0,
                target=target,
                aabbs=[aabb],
                names=["Blink"]
            )
        )

        entry = result[0][4][0]
        expected_z = 6.0 * ((2.0 * z_value / 2047.0) - 1.0)

        self.assertEqual(entry.blendShapeName, "Blink")
        np.testing.assert_allclose(
            entry.deltas[0],
            [2.0, -4.0, expected_z],
            rtol=0,
            atol=1e-6,
        )

def make_bc7_dds(width, height):
    from modules.dds.file_dds import DDS, DX10_Header

    dds = DDS()
    dds.header.dwSize = 124
    dds.header.dwFlags = 0x00000001 | 0x00000002 | 0x00000004 | 0x00001000 | 0x00020000 | 0x00080000
    dds.header.dwHeight = height
    dds.header.dwWidth = width
    dds.header.dwPitchOrLinearSize = (width * height * 8) // 8
    dds.header.dwDepth = 1
    dataSize = 0
    mip = 0
    while True:
        mipW = max(width >> mip, 1)
        mipH = max(height >> mip, 1)
        dataSize += ((mipW + 3) // 4) * ((mipH + 3) // 4) * 16
        if mipW == 1 and mipH == 1:
            break
        mip += 1
    dds.header.dwMipMapCount = mip + 1
    dds.header.ddpfPixelFormat.dwSize = 32
    dds.header.ddpfPixelFormat.dwFlags = 0x4
    dds.header.ddpfPixelFormat.dwFourCC = 808540228  # DX10
    dds.header.dx10Header = DX10_Header()
    dds.header.dx10Header.dxgiFormat = 98  # BC7_UNORM
    dds.header.dx10Header.resourceDimension = 3
    dds.header.dx10Header.arraySize = 1
    dds.header.dx10Header.miscFlags2 = 0
    dds.data = bytes((i * 37 + 11) & 0xFF for i in range(dataSize))
    return dds


class VersionAndTexSeamTests(unittest.TestCase):
    def test_mdf_version_lookups_and_mdf_file_versions(self):
        for profile in ALL_PROFILES:
            if profile.mdfAlias:
                self.assertEqual(mdfVersionForGame(profile.name), profile.mdfVersion)

        expectedVersions = tuple(dict.fromkeys(
            profile.mdfVersion for profile in profilesByFileVersion.values()
            if profile.mdfAliasWinner))
        for version in expectedVersions:
            self.assertIsInstance(gameNameForMDFVersion(version), str)
        self.assertEqual(MDF_FILE_VERSIONS, expectedVersions)

        self.assertEqual(mdfVersionForGame("NO_SUCH_GAME"), -1)
        self.assertEqual(gameNameForMDFVersion(99999999), -1)
        self.assertIsNone(mdfVersionForGame("NO_SUCH_GAME", default=None))
        self.assertIsNone(gameNameForMDFVersion(99999999, default=None))

        self.assertIsInstance(MDF_FILE_VERSIONS, tuple)
        self.assertEqual(len(MDF_FILE_VERSIONS), len(set(MDF_FILE_VERSIONS)))
        self.assertTrue(all(isinstance(v, int) for v in MDF_FILE_VERSIONS))

    def test_alias_winner_vs_mdf_alias(self):
        # Winner vs alias rows: numeric lookups resolve only to mdfAliasWinner,
        # name lookups include every mdfAlias row (excluding non-mdfAlias builds).
        self.assertEqual(gameNameForMDFVersion(51), "RE9")
        self.assertEqual(mdfVersionForGame("PRAG"), 51)
        self.assertEqual(gameNameForMDFVersion(10), "RE2")
        self.assertEqual(mdfVersionForGame("DMC5"), 10)
        self.assertEqual(gameNameForMDFVersion(21), "RE2RT")
        self.assertEqual(mdfVersionForGame("RE7RT"), 21)
        self.assertEqual(mdfVersionForGame("RE3RT"), 21)
        self.assertEqual(gameNameForMDFVersion(40), "DD2")
        self.assertEqual(mdfVersionForGame("KG"), 40)
        self.assertEqual(mdfVersionForGame("DR"), 40)

        self.assertEqual(mdfVersionForGame("DD2NEW"), -1)
        self.assertEqual(mdfVersionForGame("MHWILDSBETA"), -1)
        self.assertEqual(mdfVersionForGame("MHS3"), -1)  # mdfAlias=False
        self.assertEqual(gameNameForMDFVersion(49, default=None), None)

        # RE Verse's mesh-file alias row is an mdfAliasWinner in profilesByFileVersion
        # (mdf2.20 -> RE8), without being a separate game-name entry.
        self.assertEqual(gameNameForMDFVersion(20), "RE8")
        self.assertEqual(mdfVersionForGame("RE8"), 19)

        for profile in ALL_PROFILES:
            if profile.mdfAlias and profile.mdfAliasWinner:
                self.assertEqual(
                    gameNameForMDFVersion(mdfVersionForGame(profile.name)),
                    profile.name,
                )

    def test_tex_version_lookups_and_extensions(self):
        self.assertEqual(texVersionForGame("PRAG"), 251111100)
        self.assertEqual(texVersionForGame("RE9"), 250813143)
        self.assertEqual(texVersionForGame("MHR"), 28)
        self.assertEqual(texVersionForGame("DD2NEW"), -1)
        self.assertEqual(texVersionForGame("MHWILDSBETA"), -1)
        self.assertEqual(texVersionForGame("NO_SUCH_GAME"), -1)
        self.assertIsNone(texVersionForGame("NO_SUCH_GAME", default=None))
        self.assertEqual(texVersionForGame("NO_SUCH_GAME", default=28), 28)
        self.assertEqual(texVersionForGame("PRAG"), gameNameToTexVersionDict["PRAG"])

        self.assertEqual(texVersionExtension(6), ".8")
        self.assertEqual(texVersionExtension(99999999), "")
        self.assertEqual(texVersionExtension(51, "PRAG"), ".251111100")
        self.assertEqual(texVersionExtension(51, "RE9"), ".250813143")
        self.assertEqual(texVersionExtension(10, "DMC5"), ".11")
        self.assertEqual(texVersionExtension(10, "RE2"), ".10")

        # Mismatched game's MDF version falls back to the mdfVersion suffix.
        self.assertEqual(texVersionExtension(51, "RE4"), texVersionDict[51])
        self.assertEqual(texVersionExtension(20, "RE8"), texVersionDict[20])
        self.assertEqual(texVersionExtension(51, None), texVersionDict[51])

        # Unconfirmed MDF versions never override with a game's tex version.
        for mdfVersion, gameName in (
            (21, "RE2RT"),
            (21, "RE7RT"),
            (40, "DD2"),
            (40, "KG"),
            (46, "ONI2"),
            (49, "MHS3"),
            (49, None),
        ):
            self.assertIn(mdfVersion, TEX_VERSION_UNCONFIRMED_MDF)
            self.assertEqual(texVersionExtension(mdfVersion, gameName), "")
            self.assertEqual(
                texVersionExtension(mdfVersion, gameName),
                texVersionDict.get(mdfVersion, ""),
            )

        # gameTexVersion must be > 0 even when the game's MDF version matches.
        self.assertEqual(texVersionExtension(32, "RE4"), ".143221013")
        with mock.patch.dict(game_versions.gameNameToTexVersionDict, {"RE4": 12345}):
            self.assertEqual(texVersionExtension(32, "RE4"), ".12345")
        for badTexVersion in (0, -1):
            with mock.patch.dict(game_versions.gameNameToTexVersionDict, {"RE4": badTexVersion}):
                self.assertEqual(texVersionExtension(32, "RE4"), texVersionDict[32])

    def test_gdeflate_level_for_preference(self):
        self.assertEqual(gdeflateLevelForPreference("FASTEST"), GDEFLATE_LEVELS["FASTEST"])
        self.assertEqual(gdeflateLevelForPreference("DEFAULT"), GDEFLATE_LEVELS["DEFAULT"])
        self.assertEqual(gdeflateLevelForPreference("BEST_RATIO"), GDEFLATE_LEVELS["BEST_RATIO"])
        self.assertEqual(GDEFLATE_LEVELS["FASTEST"], GDeflateCompressionLevel.FASTEST)
        self.assertEqual(GDEFLATE_LEVELS["DEFAULT"], GDeflateCompressionLevel.DEFAULT)
        self.assertEqual(GDEFLATE_LEVELS["BEST_RATIO"], GDeflateCompressionLevel.BEST_RATIO)
        self.assertEqual(gdeflateLevelForPreference("INVALID"), DEFAULT_GDEFLATE_LEVEL)
        self.assertEqual(gdeflateLevelForPreference(None), DEFAULT_GDEFLATE_LEVEL)
        self.assertEqual(gdeflateLevelForPreference(""), DEFAULT_GDEFLATE_LEVEL)

    def test_default_dds_compression_type(self):
        for name in ("char_alb.dds", "CHAR_ALB.DDS", "char_albedo.dds", "glow_emi.dds", "GLOW_EMI.DDS", "glow_emi.tga"):
            self.assertEqual(defaultDDSCompressionType(name), "BC7_UNORM_SRGB", name)
        for name in (
            "glow_emi2.dds",
            "glow_emi_02.dds",
            "glow_emissive.dds",
            "emi.dds",
            "char_nrm.dds",
            "char_bmf.dds",
        ):
            self.assertEqual(defaultDDSCompressionType(name), "BC7_UNORM", name)

    def test_package_textures_lazy_gdeflate_and_offsets(self):
        formatData = format_ops.packetSizeData("BC7_UNORM")
        largeDDS = make_bc7_dds(64, 32)  # top mips have x*y >= 64
        tinyDDS = make_bc7_dds(4, 4)  # all mips have x*y < 64

        def forbiddenCompressor():
            raise AssertionError("_getGDeflateCompressor must not be called")

        with mock.patch.object(re_tex_utils, "_getGDeflateCompressor", side_effect=forbiddenCompressor):
            # Large mips with compress=False must not touch the compressor.
            uncompressed = packageTextures(
                largeDDS.header, [largeDDS], formatData, compress=False)
            self.assertEqual(len(uncompressed), 1)
            self.assertEqual(len(uncompressed[0]), largeDDS.header.dwMipMapCount)

            # Tiny mips never compress even when compress=True.
            tinyPacked = packageTextures(
                tinyDDS.header, [tinyDDS], formatData, compress=True)
            self.assertEqual(len(tinyPacked[0]), tinyDDS.header.dwMipMapCount)

            # Precomputed mipByteOffsets match full-chain mip data for subranges.
            mipStart, mipEnd = 2, 5
            sliced = packageTextures(
                largeDDS.header, [largeDDS], formatData,
                mipStart=mipStart, mipEnd=mipEnd, compress=False)
            self.assertEqual(len(sliced[0]), mipEnd - mipStart)
            for index in range(mipEnd - mipStart):
                self.assertEqual(sliced[0][index], uncompressed[0][mipStart + index])

            # storeTextures derives compress from texVersion; getTexFileFromDDS
            # uses the new signatures end-to-end without loading GDeflate for v28.
            texFile = getTexFileFromDDS([largeDDS], 28)
            self.assertEqual(texFile.tex.header.version, 28)
            self.assertEqual(texFile.tex.imageHeaderList, [])
            self.assertEqual(len(texFile.tex.imageMipDataList), 1)
            self.assertEqual(len(texFile.tex.imageMipDataList[0]), largeDDS.header.dwMipMapCount)
            for mipIndex, mipEntry in enumerate(texFile.tex.imageMipDataList[0]):
                self.assertEqual(mipEntry.textureData, uncompressed[0][mipIndex][0][0])

    def test_tex_function_signatures_and_ast_compile(self):
        self.assertEqual(
            list(inspect.signature(packageTextures).parameters),
            ["ddsHeader", "ddsList", "formatData", "mipStart", "mipEnd", "compressionLevel", "compress"],
        )
        self.assertIs(inspect.signature(packageTextures).parameters["compress"].default, False)
        self.assertEqual(
            list(inspect.signature(storeTextures).parameters),
            ["ddsHeader", "texFile", "miptex"],
        )
        self.assertEqual(
            inspect.signature(convertTexDDSList).parameters["compressionLevel"].default,
            DEFAULT_GDEFLATE_LEVEL,
        )

        sourcePath = Path(re_tex_utils.__file__)
        with tempfile.TemporaryDirectory() as tmpDir:
            py_compile.compile(
                str(sourcePath),
                cfile=str(Path(tmpDir) / "re_tex_utils.pyc"),
                doraise=True,
            )
        tree = ast.parse(sourcePath.read_text(encoding="utf-8"))
        funcs = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
        self.assertIn("getTexFileFromDDS", funcs)
        calls = {
            call.func.id: call
            for call in ast.walk(funcs["getTexFileFromDDS"])
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
            and call.func.id in ("packageTextures", "storeTextures")
        }
        self.assertEqual(set(calls), {"packageTextures", "storeTextures"})
        packageKeywords = {kw.arg: kw.value for kw in calls["packageTextures"].keywords if kw.arg}
        self.assertEqual(set(packageKeywords), {"compress"})
        self.assertIsInstance(packageKeywords["compress"], ast.Name)
        self.assertEqual(packageKeywords["compress"].id, "isGDeflate")
        self.assertEqual(len(calls["packageTextures"].args), 6)
        self.assertEqual(len(calls["storeTextures"].args), 3)
        self.assertEqual(len(calls["storeTextures"].keywords), 0)

    def test_convert_tex_dds_list_pure_flow(self):
        with tempfile.TemporaryDirectory() as tmpDir:
            inDir = os.path.join(tmpDir, "in")
            outDir = os.path.join(tmpDir, "out")
            os.makedirs(inDir)
            for name in ("single.DDS", "arr #ARRAY_01.dds", "arr #ARRAY_00.dds", "conv.tex.251111100", "broken.tex.28"):
                with open(os.path.join(inDir, name), "wb") as f:
                    f.write(b"placeholder")
            # Non-file entry with a .dds name must be skipped, not converted.
            os.makedirs(os.path.join(inDir, "folder.dds"))

            events = []

            class FakeTexConv:
                def convert_to_png(self, ddsPath, out=None, verbose=False):
                    events.append(("png", ddsPath))

            def fakeDDSToTex(ddsPathList, texVersion, outPath, streamingFlag=False, streamingOutPath=None, compressionLevel=None):
                events.append(("dds", list(ddsPathList), texVersion, outPath, streamingFlag, streamingOutPath, compressionLevel))

            def fakeConvertTexFileToDDS(texPath, outDDSPath):
                events.append(("tex", texPath, outDDSPath))
                if texPath.endswith("broken.tex.28"):
                    raise ValueError("corrupt tex")
                return {"isArray": False, "arrayNum": 1, "outDDSList": [outDDSPath]}

            fileNames = [
                "single.DDS",
                "arr #ARRAY_01.dds",
                "arr #ARRAY_00.dds",
                "conv.tex.251111100",
                "broken.tex.28",
                "missing.dds",
                "folder.dds",
            ]
            with mock.patch.object(re_tex_utils, "DDSToTex", side_effect=fakeDDSToTex), \
                    mock.patch.object(re_tex_utils, "convertTexFileToDDS", side_effect=fakeConvertTexFileToDDS), \
                    mock.patch.object(re_tex_utils, "Texconv", return_value=FakeTexConv()):
                counts = convertTexDDSList(
                    fileNames, inDir, outDir, "PRAG",
                    createStreamingTex=True, texToPNG=True,
                    compressionLevel=GDEFLATE_LEVELS["FASTEST"],
                )

            # 1 single DDS + 1 array + 2 tex attempts (1 fails) -> success 3, fail 1.
            self.assertEqual(counts, (3, 1))

            kinds = [entry[0] for entry in events]
            self.assertEqual(kinds.count("dds"), 2)
            self.assertEqual(kinds.count("tex"), 2)
            self.assertEqual(kinds.count("png"), 1)
            # DDS conversions (singles + arrays) precede tex conversions, which precede PNG conversions.
            self.assertEqual(kinds[-3:], ["tex", "tex", "png"])

            ddsEvents = [entry for entry in events if entry[0] == "dds"]
            singleEvents = [entry for entry in ddsEvents if entry[1] == [os.path.join(inDir, "single.DDS")]]
            self.assertEqual(len(singleEvents), 1)
            _, _, texVersion, _, streamingFlag, streamingOutPath, compressionLevel = singleEvents[0]
            self.assertEqual(texVersion, 251111100)
            self.assertTrue(streamingFlag)
            self.assertEqual(streamingOutPath, os.path.join(outDir, "single #STREAMING") + ".tex.251111100")
            self.assertEqual(compressionLevel, GDEFLATE_LEVELS["FASTEST"])

            arrayEvents = [entry for entry in ddsEvents if entry[1] != [os.path.join(inDir, "single.DDS")]]
            self.assertEqual(len(arrayEvents), 1)
            self.assertEqual(arrayEvents[0][1], [
                os.path.join(inDir, "arr #ARRAY_00.dds"),
                os.path.join(inDir, "arr #ARRAY_01.dds"),
            ])
            self.assertEqual(arrayEvents[0][3], os.path.join(outDir, "arr.tex.251111100"))
            self.assertEqual(arrayEvents[0][5], os.path.join(outDir, "arr #STREAMING.tex.251111100"))
            self.assertEqual(arrayEvents[0][6], GDEFLATE_LEVELS["FASTEST"])

            # Unknown game name falls back to tex version 28.
            with mock.patch.object(re_tex_utils, "DDSToTex", side_effect=fakeDDSToTex) as ddsMock:
                convertTexDDSList(["single.DDS"], inDir, outDir, -1)
            self.assertEqual(ddsMock.call_args[0][1], 28)

    def test_load_tex_oversized_array_uses_array_zero_output(self):
        fakeBpy = SimpleNamespace(
            data=SimpleNamespace(images=SimpleNamespace(load=lambda path, check_existing=True: ("image", path)))
        )
        with mock.patch.dict(sys.modules, {"bpy": fakeBpy}):
            blender_re_tex = importlib.import_module("modules.tex.blender_re_tex")

        warnings = []
        with tempfile.TemporaryDirectory() as tmpDir:
            texPath = os.path.join(tmpDir, "huge.tex.28")
            with open(texPath, "wb") as f:
                f.write(b"tex")
            outputPath = os.path.join(tmpDir, "huge.png")

            def fakeConvertTexFileToDDS(_texPath, ddsPath):
                root = os.path.splitext(ddsPath)[0]
                outDDSList = []
                for i in range(20):
                    arrDDS = f"{root} #ARRAY_{str(i).zfill(2)}.dds"
                    with open(arrDDS, "wb") as f:
                        f.write(b"dds")
                    outDDSList.append(arrDDS)
                return {"isArray": True, "arrayNum": 20, "outDDSList": outDDSList}

            class FakeTexConv:
                def convert_to_png(self, ddsPath, out=None, verbose=False):
                    pngPath = os.path.join(out, os.path.splitext(os.path.basename(ddsPath))[0] + ".png")
                    with open(pngPath, "wb") as f:
                        f.write(b"png")

            with mock.patch.object(blender_re_tex, "bpy", fakeBpy), \
                    mock.patch.object(blender_re_tex, "convertTexFileToDDS", side_effect=fakeConvertTexFileToDDS), \
                    mock.patch.object(blender_re_tex, "wildCardFileSearchList", return_value=[]), \
                    mock.patch.object(blender_re_tex, "raiseWarning", side_effect=warnings.append):
                images = blender_re_tex.loadTex(texPath, outputPath, FakeTexConv(), False, False)

            self.assertEqual(len(images), 1)
            self.assertTrue(images[0][1].endswith("huge #ARRAY_00.png"), images)
            self.assertFalse(os.path.exists(os.path.join(tmpDir, "huge #ARRAY_00.dds")))

            # useDDS=True loads the #ARRAY_00.dds directly and keeps it on disk.
            with mock.patch.object(blender_re_tex, "bpy", fakeBpy), \
                    mock.patch.object(blender_re_tex, "convertTexFileToDDS", side_effect=fakeConvertTexFileToDDS), \
                    mock.patch.object(blender_re_tex, "wildCardFileSearchList", return_value=[]):
                imagesDDS = blender_re_tex.loadTex(texPath, outputPath, FakeTexConv(), True, True)

            self.assertEqual(len(imagesDDS), 1)
            self.assertTrue(imagesDDS[0][1].endswith("huge #ARRAY_00.dds"), imagesDDS)
            self.assertTrue(os.path.isfile(imagesDDS[0][1]))

            # _removeTempDDS reports via raiseWarning on failure.
            with mock.patch("os.remove", side_effect=OSError("locked")), \
                    mock.patch.object(blender_re_tex, "raiseWarning", side_effect=warnings.append):
                blender_re_tex._removeTempDDS("missing.dds")
            self.assertEqual(warnings[-1], "Could not delete temporary dds file: missing.dds")


if __name__ == "__main__":
    unittest.main()