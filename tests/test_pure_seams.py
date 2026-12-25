"""Pure tests for MDF flags/GPBF/SF6 seams, node value routing, list moves, and module seams.

Runs in system Python and Blender's Python without bpy.
"""

import ast
import contextlib
import io
import os
import random
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ADDON_ROOT = str(Path(__file__).resolve().parents[1])
if ADDON_ROOT not in sys.path:
    sys.path.insert(0, ADDON_ROOT)

from modules.gen_functions import computeListMove
from modules.mdf.file_re_mdf import (
    GPBFEntry,
    MDFFile,
    Material,
    Property,
    TextureBinding,
    applySF6CMDMaterial,
    findSF6CMDUserPath,
    flagIntsFromProperties,
    flagPropertiesFromInts,
    sf6CMDLookupPaths,
    sf6RGBToLinear,
)
from modules.mdf.node_factories import applyPropValueToNode, sf6DetailRouting, textureNodeType
from modules.workspace.texturepacker import re_texture_analysis


def _gpbf_entry(name):
    entry = GPBFEntry()
    entry.name = name
    return entry


def _build_mdf(with_gpbf):
    mdf = MDFFile()
    mdf.fileVersion = 31
    specs = [
        ("Mat_A", ["BaseColorMap", "NormalMap"], [("Roughness", [0.5])],
         [("bufA", "buffers/a"), ("bufB", "buffers/b")] if with_gpbf else []),
        ("Mat_B", [], [], []),
        ("Mat_C", ["EmissiveMap"], [("EmissiveColor", [1.0, 0.5, 0.25, 1.0])],
         [("bufC", "buffers/c")] if with_gpbf else []),
    ]
    for name, textures, props, gpbf in specs:
        material = Material()
        material.materialName = name
        material.mmtrPath = f"{name}.mmtr"
        for texType in textures:
            tex = TextureBinding()
            tex.textureType = texType
            tex.texturePath = f"textures/{texType.lower()}.tex"
            material.textureList.append(tex)
        for propName, values in props:
            prop = Property()
            prop.propName = propName
            prop.propValue = values
            material.propertyList.append(prop)
        material.gpbfBufferNameList = [_gpbf_entry(n) for n, _ in gpbf]
        material.gpbfBufferPathList = [_gpbf_entry(p) for _, p in gpbf]
        mdf.materialList.append(material)
    return mdf


class _FakeNode:
    def __init__(self, with_alpha=True):
        inputs = {i: SimpleNamespace(default_value=None) for i in range(4)}
        if with_alpha:
            inputs.update({"Color": SimpleNamespace(default_value=None),
                           "Alpha": SimpleNamespace(default_value=None)})
        else:
            inputs["Color"] = SimpleNamespace(default_value=None)
        self.inputs = inputs
        self.outputs = {"Value": SimpleNamespace(default_value=None)}


class PureSeamTests(unittest.TestCase):
    def test_mdf_flag_roundtrip_bit_exact(self):
        rng = random.Random(1234)
        cases = [0, -1, 0x7FFFFFFF, -0x80000000, 0xF800 & 0x7FFFFFFF, 63488]
        pairs = [(v, cases[i % len(cases)]) for i, v in enumerate(cases)]
        pairs += [(rng.randint(-0x80000000, 0x7FFFFFFF), rng.randint(-0x80000000, 0x7FFFFFFF))
                  for _ in range(1000)]
        for valueA, valueB in pairs:
            props = flagPropertiesFromInts(valueA, valueB)
            outA, outB = flagIntsFromProperties(props)
            self.assertEqual((outA, outB), (valueA, valueB), (hex(valueA), hex(valueB)))
            for key, value in props.items():
                self.assertTrue(0 <= value <= 0xFFFFFFFF)
        propsA = flagPropertiesFromInts(0xF800, 0xFFFFFF00)
        key = next(iter(propsA))
        propsA[key] = 99
        propsB = flagPropertiesFromInts(0xF800, 0xFFFFFF00)
        self.assertEqual(propsB[key], 0, "each call must build fresh values, not shared state")

    def test_apply_prop_value_to_node(self):
        colorNode = _FakeNode()
        rgba = [0.1, 0.2, 0.3, 0.4]
        applyPropValueToNode(colorNode, "COLOR", rgba)
        self.assertEqual(colorNode.inputs["Color"].default_value, rgba)
        self.assertEqual(colorNode.inputs["Alpha"].default_value, 0.4)

        rgbOnly = _FakeNode(with_alpha=False)
        applyPropValueToNode(rgbOnly, "COLOR", rgba)
        self.assertEqual(rgbOnly.inputs["Color"].default_value, rgba)

        vecNode = _FakeNode()
        applyPropValueToNode(vecNode, "VEC4", [1.0, 2.0, 3.0, 4.0])
        self.assertEqual([vecNode.inputs[i].default_value for i in range(4)], [1.0, 2.0, 3.0, 4.0])

        scalar = _FakeNode()
        applyPropValueToNode(scalar, "FLOAT", [0.75])
        applyPropValueToNode(scalar, "BOOL", [0.0])
        self.assertEqual(scalar.outputs["Value"].default_value, 0.0)
        applyPropValueToNode(scalar, "OTHER", [])
        self.assertEqual(scalar.outputs["Value"].default_value, 0.0)

    def test_compute_list_move(self):
        self.assertEqual(computeListMove(1, 'UP', 3), (0, 1, 0))
        self.assertEqual(computeListMove(1, 'DOWN', 3), (2, 1, 2))
        for args in ((0, 'UP', 3), (2, 'DOWN', 3), (-1, 'UP', 3), (3, 'DOWN', 3), (0, 'UP', 0)):
            self.assertIsNone(computeListMove(*args), args)

    def test_gpbf_offsets_and_string_table_roundtrip(self):
        with contextlib.redirect_stdout(io.StringIO()):
            buf = io.BytesIO()
            mdf = _build_mdf(True)
            mdf.write(buf, 31)
            raw = buf.getvalue()
            buf.seek(0)
            out = MDFFile()
            out.read(buf, 31)

            self.assertLess(mdf._stringTableOffset, len(raw))
            nonEmptyOffsets = []
            for got, expected in zip(out.materialList, mdf.materialList):
                self.assertEqual(got.materialName, expected.materialName)
                self.assertEqual([p.name for p in got.gpbfBufferNameList],
                                 [p.name for p in expected.gpbfBufferNameList])
                self.assertEqual([p.name for p in got.gpbfBufferPathList],
                                 [p.name for p in expected.gpbfBufferPathList])
                self.assertEqual([(t.textureType, t.texturePath) for t in got.textureList],
                                 [(t.textureType, t.texturePath) for t in expected.textureList])
                self.assertEqual([(p.propName, list(p.propValue)) for p in got.propertyList],
                                 [(p.propName, list(p.propValue)) for p in expected.propertyList])
                if expected.gpbfBufferNameList:
                    nonEmptyOffsets.append(got.GPUBufferOffset)
            self.assertEqual(len(nonEmptyOffsets), len(set(nonEmptyOffsets)))
            self.assertTrue(all(off < mdf._stringTableOffset for off in nonEmptyOffsets))

            plainBuf = io.BytesIO()
            _build_mdf(False).write(plainBuf, 31)
            plainBuf.seek(0)
            plainOut = MDFFile()
            plainOut.read(plainBuf, 31)
            self.assertEqual([m.materialName for m in plainOut.materialList], ["Mat_A", "Mat_B", "Mat_C"])

    def test_sf6_cmd_lookup_and_material_application(self):
        self.assertIsNone(sf6CMDLookupPaths(None))
        self.assertIsNone(sf6CMDLookupPaths(r"F:\char\esf030\000\body.mmd"))

        with tempfile.TemporaryDirectory() as tmp:
            charDir = os.path.join(tmp, "esf030")
            meshDir = os.path.join(charDir, "000")
            os.makedirs(meshDir)
            meshPath = os.path.join(meshDir, "meshes", "esf030_body.mesh.27")

            cmdPath, cmdDir, suffix = sf6CMDLookupPaths(meshPath, cmdIndex=1, costumeIndex=0)
            self.assertEqual(cmdDir, os.path.join(charDir, "000"))
            self.assertEqual(suffix, "_cmd_001.user.2")
            self.assertEqual(cmdPath, os.path.join(cmdDir, "esf030_000_cmd_001.user.2"))
            self.assertIsNone(findSF6CMDUserPath(meshPath, cmdIndex=1, costumeIndex=0))

            os.makedirs(cmdDir, exist_ok=True)
            with open(cmdPath, "wb") as handle:
                handle.write(b"dummy")
            self.assertEqual(findSF6CMDUserPath(meshPath, cmdIndex=1, costumeIndex=0), cmdPath)

            altCmdPath = os.path.join(cmdDir, "alt_cmd_002.user.2")
            with open(altCmdPath, "wb") as handle:
                handle.write(b"dummy")
            self.assertEqual(findSF6CMDUserPath(meshPath, cmdIndex=2, costumeIndex=0), altCmdPath)

        self.assertAlmostEqual(sf6RGBToLinear(0), 0.0)
        self.assertAlmostEqual(sf6RGBToLinear(255), 1.0)
        self.assertAlmostEqual(sf6RGBToLinear(10), (10 / 255.0) / 12.92)

        materialMap = {"Mat_Head": [
            {"color": (10, 20, 30, 128), "blendRate": (1, 0.5), "roughness": (0, 0.9), "metalness": (1, 0.2)},
        ]}
        originalColor = materialMap["Mat_Head"][0]["color"]
        props = {
            "CustomizeColor_0": SimpleNamespace(propValue=[9.0]),
            "CustomizeColor_0_BlendRate": SimpleNamespace(propValue=[0.0]),
            "CustomizeRoughness_0": SimpleNamespace(propValue=[0.1]),
        }
        applySF6CMDMaterial("mat_head", materialMap, props)
        self.assertAlmostEqual(props["CustomizeColor_0"].propValue[3], 128 / 255.0)
        self.assertEqual(props["CustomizeColor_0_BlendRate"].propValue, [0.5])
        self.assertEqual(props["CustomizeRoughness_0"].propValue, [0.1])
        self.assertEqual(materialMap["Mat_Head"][0]["color"], originalColor)

        # C. Viper scalp override copies records and must not mutate the caller's map.
        headRecords = [{"color": (i, i, i, 255), "blendRate": (0, 0.0), "roughness": (0, 0.0), "metalness": (0, 0.0)}
                       for i in range(5)]
        mapWithHair = {
            "esf_Head00": headRecords,
            "esf_hair": [{"color": (1, 2, 3, 4), "blendRate": (0, 0.0), "roughness": (0, 0.0), "metalness": (0, 0.0)}],
        }
        scalpProps = {"CustomizeColor_4": SimpleNamespace(propValue=[0.0, 0.0, 0.0, 1.0])}
        applySF6CMDMaterial("esf_Head00", mapWithHair, scalpProps, meshPathParts={"esf030"})
        self.assertEqual(scalpProps["CustomizeColor_4"].propValue[:3],
                         [sf6RGBToLinear(1), sf6RGBToLinear(2), sf6RGBToLinear(3)])
        self.assertEqual(headRecords[4]["color"], (4, 4, 4, 255))

    def test_texture_node_type_routing(self):
        self.assertEqual(textureNodeType("UniqueAlbedoOcclusionMap", "x", "PRAG", None, False), "PRAGHAIR")
        self.assertEqual(textureNodeType("NormalRoughnessMap", "x", "RE4", None, False), "NRMR")
        self.assertEqual(textureNodeType("NormalMap", "x", "RE4", None, False), "NRM")
        self.assertEqual(textureNodeType("NormalMap", "x", "RE4", None, False), "NRM")
        self.assertEqual(textureNodeType("NRMR_NRRTMap", "a_NRRT.tex", "RE4", None, False), "NRRT")
        self.assertEqual(textureNodeType("NRMR_NRRTMap", "a.tex", "RE4", None, False), "NRMR")
        self.assertEqual(textureNodeType("DetailAlbedoMap", "a.tex", "RE4",
                                         {"Use_DetailAlbedoMap": SimpleNamespace(propValue=[0.0])}, False), "UNKN")
        self.assertEqual(textureNodeType("DetailAlbedoMap", "a.tex", "RE4",
                                         {"Use_DetailAlbedoMap": SimpleNamespace(propValue=[1.0])}, False), "ALBA")
        self.assertEqual(textureNodeType("SecondaryBaseColorMap", "a.tex", "RE9", None, False), "UNKN")
        self.assertEqual(textureNodeType("BaseColorMap", "a.tex", "RE4", None, False), "ALB")
        self.assertEqual(textureNodeType("UnknownBinding", "a.tex", "RE4", None, True), "ALB")
        self.assertEqual(textureNodeType("UnknownBinding", "a.tex", "RE4", None, False), "UNKN")
        detailKey = next(iter(sf6DetailRouting))
        self.assertEqual(textureNodeType(detailKey, "a.tex", "SF6", None, False), sf6DetailRouting[detailKey])

    def test_texture_preset_analysis(self):
        material = SimpleNamespace(
            name="Body_Skin",
            node_tree=SimpleNamespace(nodes=[SimpleNamespace(
                type="TEX_IMAGE", image=SimpleNamespace(name="body_alb", size=(512, 512)))]),
        )
        presets = ["Character Weapon.json", "Character Skin.json", "Skin.json"]
        result = re_texture_analysis.analyzeMaterial(material, presets, "RE4", "ch_hero.mesh")
        self.assertEqual((result["imageXRes"], result["imageYRes"]), (512, 512))
        self.assertEqual(result["materialPreset"], "Character Skin.json")
        tieResult = re_texture_analysis.analyzeMaterial(
            SimpleNamespace(name="Skin", node_tree=SimpleNamespace(nodes=[])),
            ["Skin Extra.json", "Skin.json"], "RE4")
        self.assertEqual(tieResult["materialPreset"], "Skin.json")
        self.assertFalse(result["uv2AOBake"])

        fallback = re_texture_analysis.analyzeMaterial(material, [], "RE4")
        self.assertIsNone(fallback["materialPreset"])
        self.assertEqual((fallback["imageXRes"], fallback["imageYRes"]), (512, 512))

        re_texture_analysis._texTypeWhitelist = {"BaseColorMap"}
        re_texture_analysis._texBindingTypeDict = {"BaseColorMap": "albedo"}
        re_texture_analysis._presetDictCache["synthetic.json"] = {
            "Texture Bindings": [
                {"Texture Type": "BaseColorMap"},
                {"Texture Type": "UnknownMap"},
            ]
        }
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                info = re_texture_analysis.analyzePreset("synthetic.json")
            self.assertEqual(info, {"BaseColorMap": "albedo"})
        finally:
            re_texture_analysis._presetDictCache.pop("synthetic.json", None)
            re_texture_analysis._texTypeWhitelist = None
            re_texture_analysis._texBindingTypeDict = None

    def test_module_boundaries_and_clean_code_gates(self):
        self.assertFalse(os.path.exists(os.path.join(ADDON_ROOT, "modules", "mesh", "blender_re_mesh.py")))

        mdf_dir = os.path.join(ADDON_ROOT, "modules", "mdf")
        package_modules = {p.stem: p for p in Path(mdf_dir).glob("*.py")}
        graph = {name: set() for name in package_modules}
        for name, path in package_modules.items():
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.level == 1 and node.module:
                    target = node.module.split(".")[0]
                    if target in graph:
                        graph[name].add(target)

        def visit(start, current, seen):
            for nxt in graph[current]:
                self.assertNotEqual(nxt, start, f"MDF module import cycle through {current} -> {nxt}")
                if nxt not in seen:
                    visit(start, nxt, seen | {nxt})

        for name in graph:
            visit(name, name, {name})

        forbidden_imports = ("modules.mesh.blender_re_mesh",)
        for pyFile in Path(ADDON_ROOT).rglob("*.py"):
            if "vendor" in pyFile.parts or "addon_updater" in pyFile.name:
                continue
            tree = ast.parse(pyFile.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertNotIn(alias.name, forbidden_imports)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    self.assertNotIn(node.module, forbidden_imports)
                    if node.level == 2 and node.module == "mesh.blender_re_mesh":
                        self.fail(f"Relative facade import in {pyFile}")


if __name__ == "__main__":
    unittest.main()
