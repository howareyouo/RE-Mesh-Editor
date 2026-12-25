# System-python test: material name rules and bulk rename planning (no bpy needed)
import os
import sys

ADDON_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ADDON_ROOT)

import glob
import io
import random

from modules.gen_functions import StringTableBuilder, isVersionedExportPath, planMDFPathLookup, shouldSaveChunkPath
from modules.naming import (getMaterialNamePassError, getMaterialNameRenameError,
                            materialNamesByStrippedName, parseREMeshGroupID,
                            parseREMeshObjectMaterialName, planMaterialNameReplacement,
                            replaceREMeshMaterialSuffix, resolveSymmetricBoneIndex,
                            symmetricBoneName)


def testSingleRename():
    # A material name can't be empty or carry the mesh/material separator
    assert getMaterialNameRenameError([], "Shirt", "") == "Material name can't be empty."
    assert getMaterialNameRenameError([], "Shirt", "   ") == "Material name can't be empty."
    assert getMaterialNameRenameError(
        [], "Shirt", "Bad__Name") == ("\"__\" can't be part of a material name, "
                                      "it separates the mesh name from the material name.")

    # An MDF holds every material name once, compared case-insensitively
    assert getMaterialNameRenameError(
        ["Shirt", "Pants"], "Pants",
        "shirt") == "\"shirt\" is already used by another material in the MDF collection."
    assert getMaterialNameRenameError(["Shirt", "Pants"], "Pants", "Jacket") is None

    # A rename to a different case is the same material, not a duplicate
    assert getMaterialNameRenameError(["Shirt", "Pants"], "Shirt", "SHIRT") is None
    assert getMaterialNameRenameError(["Shirt", "Pants"], "Shirt", "Shirt") is None

    # The object the rename came from already carries the new name, so callers leave it out
    # of the list - the entry beside it is what decides whether the name is free
    assert getMaterialNameRenameError(["Shirt"], "Shirt", "Jacket") is None
    assert getMaterialNameRenameError(
        ["Jacket", "Pants"], "Shirt",
        "Jacket") == "\"Jacket\" is already used by another material in the MDF collection."
    print("TEST 1 PASSED: one-name rules (empty, \"__\", duplicate, case-only, source object)")


def testPassRules():
    assert getMaterialNamePassError(["Shirt", "Pants"], []) is None

    # Two materials renamed onto one name is refused before anything is written
    assert getMaterialNamePassError(
        ["shirt", "Shirt_Mat"], [(0, "Shirt"), (1, "Shirt")]) == (
        "\"Shirt\" would be the name of two materials: \"shirt\" and \"Shirt_Mat\".")

    # A planned name that an unplanned material keeps is a clash too
    assert getMaterialNamePassError(
        ["Shirt", "Shirt_Mat"],
        [(1, "Shirt")]) == "\"Shirt\" is already used by another material in the MDF collection."

    # ...but a name another planned material vacates is not
    assert getMaterialNamePassError(["Shirt", "Pants"], [(0, "Jacket"), (1, "Shirt")]) is None

    assert getMaterialNamePassError(["Shirt"], [(0, "")]) == \
        "\"Shirt\" would become an empty material name."
    assert getMaterialNamePassError(
        ["Shirt"], [(0, "A__B")]) == ("\"A__B\" can't contain \"__\", "
                                      "it separates the mesh name from the material name.")
    print("TEST 2 PASSED: pass rules (duplicate result, untouched clash, vacated name, empty/\"__\")")


def testReplacePlan():
    assert planMaterialNameReplacement(["Shirt"], "", "Extra") == ([], "Find text can't be empty.")
    assert planMaterialNameReplacement(["Shirt"], "Pants", "Extra") == ([], None)

    # Only the names holding the text are planned, and each entry keeps its index into the
    # names as they were passed in
    planList, error = planMaterialNameReplacement(["Shirt", "Pants", "Shirt_Mat"], "Shirt", "Jacket")
    assert error is None
    assert planList == [(0, "Shirt", "Jacket"), (2, "Shirt_Mat", "Jacket_Mat")]

    # A replacement that contains the text it replaces is still derived from the old name once
    planList, error = planMaterialNameReplacement(["Shirt", "Shirt_Mat"], "Shirt", "Shirt_Extra")
    assert error is None
    assert planList == [(0, "Shirt", "Shirt_Extra"), (1, "Shirt_Mat", "Shirt_Extra_Mat")]

    # The pass is refused as a whole when it would duplicate a name or clash with a kept one
    assert planMaterialNameReplacement(
        ["Ashirt", "AAshirt"], "A", "") == (
        [], "\"shirt\" would be the name of two materials: \"Ashirt\" and \"AAshirt\".")
    assert planMaterialNameReplacement(
        ["Shirt_Mat", "Shirt"], "_Mat", "") == (
        [], "\"Shirt\" is already used by another material in the MDF collection.")
    print("TEST 3 PASSED: replace plan (matching, original indices, duplicate and clash refusals)")


def testReplaceResolvesBeforeRenaming():
    # A replacement may contain the text it replaces, so one entry's new name can be another
    # entry's old name. Every mesh is resolved before the first rename (see
    # replaceMaterialNameText): a lookup made while renaming finds the objects an earlier entry
    # already renamed, and renames them twice.
    planList, error = planMaterialNameReplacement(["Shirt", "Pants_Shirt"], "Shirt", "Pants_Shirt")
    assert error is None
    assert planList == [(0, "Shirt", "Pants_Shirt"), (1, "Pants_Shirt", "Pants_Pants_Shirt")]
    meshNameList = ["Group_0_Sub_0__Shirt", "Group_0_Sub_1__Pants_Shirt"]

    def matches(objectName, materialName):
        return objectName.endswith("__" + materialName)

    def rename(objectName, oldName, newName):
        return objectName[:-len(oldName)] + newName

    eagerList = [(oldName, newName,
                  [objectName for objectName in meshNameList if matches(objectName, oldName)])
                 for _, oldName, newName in planList]
    assert eagerList == [("Shirt", "Pants_Shirt", ["Group_0_Sub_0__Shirt"]),
                         ("Pants_Shirt", "Pants_Pants_Shirt", ["Group_0_Sub_1__Pants_Shirt"])]

    lazyNameList = list(meshNameList)
    lazyList = []
    for _, oldName, newName in planList:
        lazyList.append((oldName, [objectName for objectName in lazyNameList
                                   if matches(objectName, oldName)]))
        lazyNameList = [rename(objectName, oldName, newName) if matches(objectName, oldName) else objectName
                        for objectName in lazyNameList]
    assert lazyList[1][1] == ["Group_0_Sub_0__Pants_Shirt", "Group_0_Sub_1__Pants_Shirt"]

    renamedList = []
    for oldName, newName, meshNames in eagerList:
        renamedList.extend(rename(meshName, oldName, newName) for meshName in meshNames)
    assert renamedList == ["Group_0_Sub_0__Pants_Shirt", "Group_0_Sub_1__Pants_Pants_Shirt"]
    print("TEST 4 PASSED: replacement resolves every name before the first rename")


def testNamingAndMaterialGrouping():
    assert parseREMeshGroupID("Group_12_Sub_3__Mat") == 12
    assert parseREMeshGroupID("LOD_0_Group_7_Sub_1") == 7
    assert parseREMeshGroupID("no group token") == 0
    assert parseREMeshGroupID("Group_x_Sub") == 0
    assert parseREMeshGroupID("") == 0

    assert parseREMeshObjectMaterialName("Group_0_Sub_0__Shirts_Mat.001") == "Shirts_Mat"
    assert parseREMeshObjectMaterialName("Group_0_Sub_0") == ""
    assert parseREMeshObjectMaterialName("a____b") == "__b"
    assert parseREMeshObjectMaterialName("__Body") == "Body"
    assert replaceREMeshMaterialSuffix("Group_0_Sub_0__Shirt", "Pants") == "Group_0_Sub_0__Pants"
    assert replaceREMeshMaterialSuffix("Group_0_Sub_0", "Pants") == "Group_0_Sub_0"
    assert replaceREMeshMaterialSuffix("a____b", "X") == "a__X"

    grouped = materialNamesByStrippedName(["Body", "Body.001", "Char.v2", "Body.002", "Char.v2"])
    assert grouped == {
        "Body": ["Body", "Body.001", "Body.002"],
        "Char.v2": ["Char.v2", "Char.v2"],
    }, grouped
    print("TEST 5 PASSED: Group_/__ parsing, suffix replace and materialNamesByStrippedName")


def _referenceSymmetryIndex(boneName, boneIndexDict, allBoneNames):
    # Verbatim logic from the original _resolve_symmetry_bone_index
    rules = (
        ("L_", lambda n: "R" + n[1:]),
        ("R_", lambda n: "L" + n[1:]),
        ("_L", lambda n: n[:-1] + "R"),
        ("_R", lambda n: n[:-1] + "L"),
    )
    for prefix, maker in rules:
        if boneName.startswith(prefix) or boneName.endswith(prefix):
            symName = maker(boneName)
            if symName in allBoneNames:
                return boneIndexDict.get(symName, -1)
            return -1
    return boneIndexDict.get(boneName, -1)


def testSymmetryDifferential():
    # First matching rule wins even if its partner is absent; startswith OR endswith per rule
    boneIndexDict = {"L_foo_L": 1, "R_foo_L": 2, "R_foo_R": 3, "plain": 9}
    allBoneNames = {"R_foo_L", "plain"}
    assert symmetricBoneName("L_foo_L") == "R_foo_L"
    assert resolveSymmetricBoneIndex("L_foo_L", boneIndexDict, allBoneNames) == 2
    # Rule matched but partner missing -> -1 (no fallback to self)
    assert resolveSymmetricBoneIndex("L_missing", {"L_missing": 4}, set()) == -1
    # No rule matched -> own bone index lookup
    assert resolveSymmetricBoneIndex("plain", boneIndexDict, allBoneNames) == 9
    assert resolveSymmetricBoneIndex("absent_plain", boneIndexDict, allBoneNames) == -1
    assert symmetricBoneName("plain") is None

    rng = random.Random(2024)
    tokens = ["L_", "R_", "_L", "_R", "L", "R", "foo", "hand", "", "_", "armL", "L_foo_L"]
    explicit = ["L_foo_L", "L_L", "_L_", "L_", "R_", "_L", "_R", "foo_L_", "_R_hand_R", "plain"]
    pool = sorted(set(explicit) | {
        "".join(rng.choice(tokens) for _ in range(rng.randint(1, 4))) for _ in range(2000)
    })
    for _ in range(10000):
        name = rng.choice(pool)
        allBones = set(rng.sample(pool, min(len(pool), rng.randint(0, 30))))
        idxDict = {b: i for i, b in enumerate(pool) if rng.random() < 0.85}
        expected = _referenceSymmetryIndex(name, idxDict, allBones)
        assert resolveSymmetricBoneIndex(name, idxDict, allBones) == expected, name
    print("TEST 6 PASSED: symmetric bone rules match original over 10,000 generated cases")


def testExportPathChunkAndMdfPlanner():
    assert isVersionedExportPath(r"C:\out\foo.mesh.221108797") is True
    assert isVersionedExportPath("foo.123") is True
    assert isVersionedExportPath("foo.mesh") is False
    assert isVersionedExportPath(".221108797") is False
    assert isVersionedExportPath("foo.12a") is False
    assert isVersionedExportPath("") is False
    assert isVersionedExportPath(r"C:\dir.with.dot\foo") is False

    chunk = r"D:\extract\re_chunk_000\natives\STM"
    assert shouldSaveChunkPath(chunk, [chunk], "RE4") is True
    assert shouldSaveChunkPath(chunk, [chunk, chunk], "RE4") is False
    assert shouldSaveChunkPath(chunk, [], "RE4") is True
    assert shouldSaveChunkPath(chunk, [chunk], -1) is False
    assert shouldSaveChunkPath(r"D:\other\natives\STM", [chunk], "RE4") is False
    assert shouldSaveChunkPath(r"D:\extract\re_dlc_stm\natives\STM", [], "SF6") is True

    # Known version: ordered file steps, unescaped root, underscore-basename in same dir
    meshPath = r"C:\extract\foo_f.mesh.221108797"
    isKnown, steps = planMDFPathLookup(meshPath)
    assert isKnown is True
    expectedPrefix = [
        ("file", r"C:\extract\foo_f.mdf2.32"),
        ("file_warn", r"C:\extract\_foo_f.mdf2.32"),
        ("file_warn", r"C:\extract\foo_f_Mat.mdf2.32"),
        ("file_warn", r"C:\extract\foo_f.mdf2_.32"),
        ("file_warn", r"C:\extract\foo_f.mdf2_o.32"),
    ]
    assert steps[:5] == expectedPrefix, steps[:5]
    assert steps[5] == ("file", r"C:\extract\foo_m.mdf2.32")  # _f -> _m fallback

    # Runner helper following the documented protocol
    def runSteps(meshPath, gameName, existingFiles):
        isKnown, steps = planMDFPathLookup(meshPath, gameName)
        for kind, value in steps:
            if kind in ("file", "file_warn") and value in existingFiles:
                return value
        return None

    assert runSteps(meshPath, None, {r"C:\extract\foo_m.mdf2.32"}) == r"C:\extract\foo_m.mdf2.32"
    # First hit stops later candidates
    assert runSteps(meshPath, None, {r"C:\extract\foo_f_Mat.mdf2.32", r"C:\extract\foo_m.mdf2.32"}) == \
        r"C:\extract\foo_f_Mat.mdf2.32"

    # RE9 fallbacks
    _, re9Steps = planMDFPathLookup(r"C:\r9\item.mesh.250925211", "RE9")
    assert [s[1] for s in re9Steps[5:8]] == [
        r"C:\r9\item_00.mdf2.51", r"C:\r9\item_01.mdf2.51", r"C:\r9\item_02.mdf2.51"]

    # Unknown version: ordered globs with glob.escape applied ONLY to glob patterns
    bracketMesh = r"C:\ex\[pack]\ch_f.mesh.999999999"
    isKnown, unkSteps = planMDFPathLookup(bracketMesh)
    assert isKnown is False
    escRoot = glob.escape(r"C:\ex\[pack]\ch_f")
    assert escRoot == r"C:\ex\[[]pack]\ch_f", escRoot
    assert unkSteps == [
        ("glob", f"{escRoot}.mdf2.*"),
        ("glob", f"{escRoot}_Mat.mdf2.*"),
        ("glob", f"{escRoot}_v00.mdf2.*"),
        ("glob", f"{escRoot[:-1] + 'm'}.mdf2.*"),
    ], unkSteps
    isKnown, brKnownSteps = planMDFPathLookup(bracketMesh.replace("999999999", "221108797"))
    assert isKnown is True
    assert all("[" in value and "[[]" not in value for _, value in brKnownSteps)

    # Path without ".mesh" never raises
    isKnown, noMeshSteps = planMDFPathLookup("just_a_name")
    assert isKnown is False and isinstance(noMeshSteps, list) and noMeshSteps

    # SM_ -> M_ and MHWILDS gender swap + minimap order
    _, smSteps = planMDFPathLookup(r"C:\dr\SM_12.mesh.240424828", "DR")
    assert (r"C:\dr\M_12.mdf2.40" in [v for _, v in smSteps])
    _, chSteps = planMDFPathLookup(r"C:\game\Character\ch01\000\10\ch01_000_10.mesh.241111606", "MHWILDS")
    assert r"C:\game\Character\ch01\001\10\ch01_001_10.mdf2.45" in [v for _, v in chSteps]
    _, uiSteps = planMDFPathLookup(r"C:\game\ui_mesh\stage\mesh_s01_00_x.mesh.241111606", "MHWILDS")
    uiFiles = [v for _, v in uiSteps if v.endswith(".mdf2.45") and "mat_" in v]
    assert uiFiles == [
        r"C:\game\ui_material\s01_a00\mat_s01_x.mdf2.45",
        r"C:\game\ui_material\s01_a00\mat_s01_00.mdf2.45",
    ], uiFiles
    print("TEST 7 PASSED: isVersionedExportPath, shouldSaveChunkPath and planMDFPathLookup")


def testStringTableBuilder():
    table = StringTableBuilder()
    a0 = table.add("AB")
    c0 = table.add("C")
    a1 = table.add("AB")
    a2 = table.add_always("AB")
    assert (a0, c0, a1, a2) == (0, 6, 0, 10), (a0, c0, a1, a2)
    assert table.size == 16
    buf = io.BytesIO()
    table.write(buf)
    assert buf.getvalue() == "AB\0C\0".encode("utf-16le"), buf.getvalue()

    dupTable = StringTableBuilder(write_duplicates=True)
    o1 = dupTable.add("X")
    o2 = dupTable.add("X")
    assert (o1, o2) == (0, 0) and dupTable.size == 4
    buf2 = io.BytesIO()
    dupTable.write(buf2)
    assert buf2.getvalue() == "X\0X\0".encode("utf-16le")
    print("TEST 8 PASSED: StringTableBuilder shared/always offsets and UTF-16 serialization")


def main():
    testSingleRename()
    testPassRules()
    testReplacePlan()
    testReplaceResolvesBeforeRenaming()
    testNamingAndMaterialGrouping()
    testSymmetryDifferential()
    testExportPathChunkAndMdfPlanner()
    testStringTableBuilder()
    print("\nALL MATERIAL NAME TESTS PASSED")


if __name__ == "__main__":
    main()
