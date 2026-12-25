# System-python test: per-version mesh header layouts and the in-memory mesh seam (no bpy needed)
import contextlib
import ctypes
import itertools
import json
import base64
import os
import struct
import sys
import tempfile
from io import BytesIO

ADDON_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ADDON_ROOT)

import numpy as np
from modules.gen_functions import getPaddedPos
from modules.mesh import file_re_mesh_mply as mply_mod
from modules.mesh import re_mesh_parse as parse_mod
from modules.mesh.file_re_mesh import (DEFAULT_MESH_FILE_VERSION, PRAG_COL_BLEND_HDR, PRAG_COL_EXTRA,
                                       PRAG_COL_NVERTS, PRAG_COL_VESIZE, VERTEX_ELEMENT_DTYPE,
                                       AABB, ContentFlag, FileHeader, Matrix4x4, MeshBufferHeader,
                                       MESH_FILE_MAGIC, REMesh, assemblePragmataBlendAuxInfo,
                                       readMesh, resolveMeshVersion, writeMesh)
from modules.mesh.mesh_versions import (VERSION_PRAG, VERSION_SF6, weightPackingFor,
                                        getNearestRemapVersion,
                                        meshFileVersionToInternalVersionDict,
                                        newVersionToMeshFileVersion)

# The versions the header layouts are keyed by, i.e. the remapped versions
FILE_VERSIONS = sorted(newVersionToMeshFileVersion)

# Header sizes measured from the hand-written readers/writers these declarative layouts
# replaced. A change here means a version's on-disk layout changed, which breaks existing
# files, so it must be a deliberate edit. Versions added later are only round-trip tested.
FILE_HEADER_SIZES = {75: 128, 80: 128, 85: 128, 90: 128, 95: 128, 96: 128, 100: 128,
                     105: 168, 110: 168, 115: 176, 120: 176, 124: 176, 125: 176, 127: 176,
                     130: 176, 135: 176, 136: 176, 140: 176}
MESH_BUFFER_HEADER_SIZES = {75: 48, 80: 48, 85: 48, 90: 48, 95: 64, 96: 64, 100: 64,
                            105: 80, 110: 80, 115: 80, 120: 80, 124: 80, 125: 80, 127: 80,
                            130: 80, 135: 96, 136: 96, 140: 96}

# Fields that hold a negative sentinel or are signed in the header; everything else is unsigned
SIGNED_FIELDS = {"nameCount", "sf6UnknCount", "sf6unkn3", "wilds_unkn5", "vertexElementSize",
                 "unkn1"}
# Not plain header scalars: bitflag object and the bulk buffers that post_read/post_write handle
NON_SCALAR_FIELDS = {"contentFlag", "vertexElementList", "vertexBuffer", "faceBuffer",
                     "streamingBufferHeaderList", "secondaryWeightBuffer"}


def scalars(obj):
    return {name: value for name, value in vars(obj).items()
            if name not in NON_SCALAR_FIELDS and isinstance(value, int)}


def fillScalars(obj):
    """Give every field a unique non-zero value so a lost field cannot hide behind a default."""
    for index, name in enumerate(list(vars(obj))):
        if name in NON_SCALAR_FIELDS:
            continue
        value = index * 7 + 1
        setattr(obj, name, -value if name in SIGNED_FIELDS else value)


def writeHeader(header, version):
    stream = BytesIO()
    header.write(stream, version)
    return stream.getvalue()


def checkRoundTrip(header, version, label, derived=()):
    """Write `header`, read it back and compare every field the version writes."""
    data = writeHeader(header, version)
    restored = type(header)()
    stream = BytesIO(data)
    restored.read(stream, version)
    restoredScalars = scalars(restored)
    defaultScalars = scalars(type(header)())
    sourceScalars = scalars(header)
    written = {name: value for name, value in restoredScalars.items()
               if value != defaultScalars[name] and name not in derived}
    for name, value in written.items():
        assert value == sourceScalars[name], (
            f"v{version}: {label} {name} read {value}, wrote {sourceScalars[name]}")
    return data, stream, written


def checkFileHeader(version):
    source = FileHeader()
    fillScalars(source)
    source.magic = MESH_FILE_MAGIC
    source.contentFlag.setBitFlag(True, False, True, True, False, True, True)

    data, stream, written = checkRoundTrip(source, version, "FileHeader")
    assert stream.tell() == len(data), (
        f"v{version}: FileHeader read consumed {stream.tell()} of {len(data)} bytes")
    # magic holds its default value, so it is not in `written`; a 2nd version guard is the size
    assert len(written) >= 18, f"v{version}: only {len(written)} FileHeader fields round-tripped"
    assert len(data) == FILE_HEADER_SIZES.get(version, len(data)), (
        f"v{version}: FileHeader is {len(data)} bytes, was {FILE_HEADER_SIZES[version]}")

    restored = FileHeader()
    restored.read(BytesIO(data), version)
    assert restored.contentFlag.bitFlag == source.contentFlag.bitFlag, (
        f"v{version}: contentFlag {restored.contentFlag.bitFlag} != {source.contentFlag.bitFlag}")
    for flag in ("hasAABB", "hasSkeleton", "hasBlendShape", "hasGroupPivot", "hasUnknFlag8",
                 "hasUnknFlag10", "hasUnknFlag16"):
        assert getattr(restored.contentFlag, flag) == getattr(source.contentFlag, flag), (
            f"v{version}: contentFlag.{flag} did not round-trip")
    return len(data), len(written)


def checkMeshBufferHeader(version):
    source = MeshBufferHeader()
    fillScalars(source)
    # No DD2 secondary weight buffer and no streaming header in this test
    source.sunbreakOffset = 0
    # The element table starts right after the header; two entries exercise the batch read
    source.vertexElementList = np.array([(1, 12, 0), (2, 16, 32)], dtype=VERTEX_ELEMENT_DTYPE)
    source.mainVertexElementCount = 1
    source.vertexElementCount = 2

    headerOnly = MeshBufferHeader()
    for name, value in scalars(source).items():
        setattr(headerOnly, name, value)
    headerOnly.vertexElementOffset = 0
    headerOnly.vertexElementCount = 0
    headerSize = len(writeHeader(headerOnly, version))
    assert headerSize == MESH_BUFFER_HEADER_SIZES.get(version, headerSize), (
        f"v{version}: MeshBufferHeader is {headerSize} bytes, was {MESH_BUFFER_HEADER_SIZES[version]}")
    source.vertexElementOffset = headerSize

    # faceBufferOffset/faceBufferSize are stored below SF6, derived from the buffer block above it
    derived = {"faceBufferOffset", "faceBufferSize"} if version >= VERSION_SF6 else set()
    data, stream, written = checkRoundTrip(source, version, "MeshBufferHeader", derived)
    assert len(written) >= 11, f"v{version}: only {len(written)} fields round-tripped"

    # Buffer reads only need the file to be long enough; their sizes come back from the header
    restored = MeshBufferHeader()
    restored.read(BytesIO(data + b"\x00" * 4096), version)
    assert [tuple(entry) for entry in restored.vertexElementList] == [
        tuple(entry) for entry in source.vertexElementList], f"v{version}: vertex elements"
    if version >= VERSION_SF6:
        assert restored.faceBufferOffset == (
            restored.vertexBufferOffset + restored.vertexBufferSize), f"v{version}: faceBufferOffset"
        assert restored.faceBufferSize == (
            restored.block2FaceBufferOffset - restored.vertexBufferSize), f"v{version}: faceBufferSize"
    return headerSize, len(written)


def checkVersionResolution():
    """The three version namespaces must resolve into each other without ambiguity."""
    for remappedVersion, fileVersion in sorted(newVersionToMeshFileVersion.items()):
        assert resolveMeshVersion(remappedVersion).fileVersion == fileVersion, remappedVersion
        assert resolveMeshVersion(fileVersion).remapVersion == remappedVersion, fileVersion
    unversioned = resolveMeshVersion(None, "natives/STM/foo/bar.mesh")
    assert unversioned.fileVersion == DEFAULT_MESH_FILE_VERSION, unversioned.fileVersion
    assert unversioned.fallbackReason == "unversioned", unversioned.fallbackReason
    unsupported = resolveMeshVersion(1)
    assert unsupported.fileVersion == 1 and unsupported.fallbackReason == "unsupported"
    assert unsupported.remapVersion == getNearestRemapVersion(1), unsupported.remapVersion


def checkInMemoryRoundTrip(fileVersion):
    resolved = resolveMeshVersion(fileVersion)
    reMesh = REMesh()
    reMesh.fileHeader.version = resolved.internalVersion
    reMesh.fileHeader.contentFlag.setBitFlag(True, True, True, True, True, True, True)
    reMesh.fileHeader.fileSize = getPaddedPos(
        len(writeHeader(reMesh.fileHeader, resolved.remapVersion)), 16)

    stream = BytesIO()
    writeMesh(reMesh, stream, fileVersion)
    # REMesh.write pads with seek(), which leaves a hole in a BytesIO that a real file fills
    # with zeros, so pad here to get the bytes an on-disk file would hold
    data = stream.getvalue().ljust(reMesh.fileHeader.fileSize, b"\x00")
    assert len(data) == reMesh.fileHeader.fileSize, (
        f"{fileVersion}: wrote {len(data)} bytes, fileSize says {reMesh.fileHeader.fileSize}")

    restored = readMesh(BytesIO(data), versionIdentifier=fileVersion)
    assert restored.fileHeader.magic == MESH_FILE_MAGIC
    assert restored.fileHeader.fileSize == reMesh.fileHeader.fileSize
    assert restored.fileHeader.version == resolved.internalVersion
    assert restored.fileHeader.contentFlag.bitFlag == reMesh.fileHeader.contentFlag.bitFlag
    assert restored.meshVersion == fileVersion, (
        f"{fileVersion}: meshVersion read back as {restored.meshVersion}")
    # A header-only mesh has every section offset at zero
    assert restored.lodHeader is None and restored.meshBufferHeader is None
    assert restored.streamingInfoHeader is None and restored.isMPLY is False
    return len(data)


def checkBitFlag128():
    # setBitFlag signature order is high-to-low flag, _CONTENT_FLAG_BITS is by bit index
    expectedBits = (15, 9, 7, 3, 2, 1, 0)
    attrs = ("hasUnknFlag16", "hasUnknFlag10", "hasUnknFlag8", "hasGroupPivot",
             "hasBlendShape", "hasSkeleton", "hasAABB")
    cf = ContentFlag()
    seenMasks = set()
    for combo in itertools.product((False, True), repeat=7):
        cf.setBitFlag(*combo)
        expectedMask = 0
        for flagVal, bit, attr in zip(combo, expectedBits, attrs):
            if flagVal:
                expectedMask |= (1 << bit)
            assert getattr(cf, attr) is flagVal, (combo, attr, getattr(cf, attr))
        assert cf.bitFlag == expectedMask, (combo, cf.bitFlag, expectedMask)
        seenMasks.add(cf.bitFlag)
    assert len(seenMasks) == 128, len(seenMasks)
    for mask in (0, 0xFFFF, 0x808B, 0xA5A5):
        cf.bitFlag = mask
        cf.parseBitFlag()
        cf2 = ContentFlag()
        cf2.setBitFlag(*(getattr(cf, a) for a in attrs))
        assert cf2.bitFlag == (mask & 0x828F), (hex(mask), hex(cf2.bitFlag))
    print("TEST H5 PASSED: ContentFlag.setBitFlag identical over all 128 combinations")


def checkWeightPacking():
    from modules.mesh.game_profile import ALL_PROFILES, DEFAULT_WEIGHT_PACKING, profilesByFileVersion
    from modules.mesh.mesh_versions import SIX_WEIGHT_MESH_FILE_VERSIONS

    gameProfiles = {
        gp.name: gp.weightPacking for gp in ALL_PROFILES
        if gp.reportedName == gp.name and gp.weightPacking != DEFAULT_WEIGHT_PACKING
    }

    def refSettings(gameName, fileVersion):
        mw, mew, mb, pad, ext = gameProfiles.get(gameName, DEFAULT_WEIGHT_PACKING)
        if fileVersion in SIX_WEIGHT_MESH_FILE_VERSIONS:
            mw, mew, mb = 6, 12, 1024
        return mw, mew, mb, pad, ext

    assert weightPackingFor("RE4", 221108797) == (8, 16, 256, False, False)
    assert weightPackingFor(None, None) == (8, 16, 256, False, False)
    assert weightPackingFor("UNKNOWN_GAME", -1) == (8, 16, 256, False, False)
    # RE9 pads with last weight index (pad=True, ext=False)
    assert weightPackingFor("RE9", 250925211) == (8, 16, 256, True, False)
    # Build variants keep default packing; six-weight file versions override mw/mew/mb only
    assert weightPackingFor("DD2NEW", 240423143) == (8, 16, 256, False, False)
    assert weightPackingFor("MHWILDSBETA", 240820143) == (6, 12, 1024, False, False)
    assert weightPackingFor("MHWILDS", 241111606) == (6, 12, 1024, False, True)
    assert weightPackingFor("MHS3", 250604100) == (6, 12, 1024, True, True)
    assert weightPackingFor("MHS3", -1) == (8, 16, 256, True, True)

    gameNames = [gp.name for gp in ALL_PROFILES] + [None, "NO_SUCH_GAME", "MHR"]
    fileVersions = sorted(set(profilesByFileVersion.keys())) + [-1, 0, 999999999]
    for g in gameNames:
        for fv in fileVersions:
            got = weightPackingFor(g, fv)
            assert got == refSettings(g, fv) and isinstance(got, tuple) and len(got) == 5, (g, fv, got)
    print(f"TEST H6 PASSED: weightPackingFor matches reference for {len(gameNames)} games x {len(fileVersions)} versions")


def checkWriteMeshAtomic():
    resolved = resolveMeshVersion(221108797)
    reMesh = REMesh()
    reMesh.fileHeader.version = resolved.internalVersion
    reMesh.fileHeader.contentFlag.setBitFlag(True, False, True, False, False, True, True)
    reMesh.fileHeader.fileSize = getPaddedPos(
        len(writeHeader(reMesh.fileHeader, resolved.remapVersion)), 16)

    class FailingMesh:
        isMPLY = False
        meshVersion = 221108797

        def write(self, file, version):
            file.write(b"TRUNCATED_PARTIAL_WRITE")
            file.flush()
            raise RuntimeError("simulated mid-write failure")

    with tempfile.TemporaryDirectory() as tmpDir:
        target = os.path.join(tmpDir, "out.mesh.221108797")
        tempPath = target + ".tmp"
        writeMesh(reMesh, target, 221108797)
        assert os.path.exists(target) and os.path.getsize(target) > 0
        assert not os.path.exists(tempPath), "temp file left behind after successful write"
        goodBytes = open(target, "rb").read()

        # Failure mid-write leaves the previous file byte-for-byte intact and removes .tmp
        try:
            writeMesh(FailingMesh(), target, 221108797)
        except RuntimeError:
            pass
        else:
            raise AssertionError("expected RuntimeError from failing write")
        assert open(target, "rb").read() == goodBytes, "failed write damaged existing target"
        assert not os.path.exists(tempPath), "temp file left behind after failed write"

        # Success replaces pre-existing different content and removes .tmp
        with open(target, "wb") as f:
            f.write(b"old")
        writeMesh(reMesh, target, 221108797)
        assert open(target, "rb").read() == goodBytes
        assert not os.path.exists(tempPath)
    print("TEST H7 PASSED: writeMesh atomic replace on success and target preservation + cleanup on failure")


class _Stub:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def _skeletonReMesh(bboxHeader):
    boneInfos = [_Stub(boneParent=0, boneSibling=0, boneChild=0, boneSymmetric=0, useSecondaryWeight=0)
                 for _ in range(3)]
    return _Stub(
        isMPLY=False,
        rawNameList=["B0", "B1", "B2"],
        boneNameRemapList=[0, 1, 2],
        materialNameRemapList=[],
        boneBoundingBoxHeader=bboxHeader,
        skeletonHeader=_Stub(
            boneRemapList=[0, 1, 2], remapCount=3, boneCount=3, boneInfoList=boneInfos,
            worldMatList=[Matrix4x4() for _ in range(3)],
            localMatList=[Matrix4x4() for _ in range(3)],
            inverseMatList=[Matrix4x4() for _ in range(3)],
        ),
        meshBufferHeader=None,
        lodHeader=_Stub(lodGroupList=[_Stub(meshGroupList=[])], has32BitIndexBuffer=0),  # non-empty lodHeader, no mesh buffer (B6)
        shadowHeader=None,
        occlusionHeader=None,
        blendShapeHeader=None,
        meshVersion=221108797,
        fileHeader=_Stub(version=220822879),
    )


def checkParseSeams():
    # B6: meshBufferHeader=None with non-empty lodHeader must not raise UnboundLocalError
    reMesh = _skeletonReMesh(None)
    parsed = parse_mod.ParsedREMesh()
    with contextlib.redirect_stdout(_StringWriter()):
        parsed.ParseREMesh(reMesh)
    assert parsed.mainMeshLODList == []

    # B5: weighted bones with boneBoundingBoxHeader=None do not raise AttributeError
    assert len(parsed.skeleton.boneList) == 3
    assert all(b.boundingBox is None for b in parsed.skeleton.boneList)

    # B5: short bboxList advances weightedBoneIndex and warns instead of raising IndexError
    box0, box1 = AABB(), AABB()
    box0.min.x = 11.0
    box1.min.x = 22.0
    reMesh2 = _skeletonReMesh(_Stub(count=3, bboxList=[box0, box1]))
    parsed2 = parse_mod.ParsedREMesh()
    warnBuf = _StringWriter()
    with contextlib.redirect_stdout(warnBuf):
        parsed2.ParseREMesh(reMesh2)
    b0, b1, b2 = parsed2.skeleton.boneList
    assert b0.boundingBox is box0 and b1.boundingBox is box1 and b2.boundingBox is None
    assert "WARNING: Missing bone bounding box, likely incorrectly exported mesh mod" in warnBuf.getvalue()
    print("TEST H8 PASSED: ParseREMesh B6 (missing mesh buffer) and B5 (None / short bone bbox) handled safely")

    # B4: main buffer (index 0) determines vertexCount and vertex data, not last streaming buffer
    mainBuf = bytearray(512)
    streamBuf = bytearray(256)
    mainVerts = np.arange(12, dtype=np.float32).reshape(4, 3)
    streamVerts = np.full((2, 3), -99.0, dtype=np.float32)

    origReadVerts = parse_mod.ReadVertexElementBuffers
    origParseLOD = parse_mod.parseLODStructure
    capturedBlendBuffers = []

    def fakeReadVerts(elList, vbuf, tagSet):
        return {"Position": mainVerts if vbuf is mainBuf else streamVerts}

    def spyParseLOD(*args, **kwargs):
        capturedBlendBuffers.append(bytes(args[5]))
        return origParseLOD(*args, **kwargs)

    lodGroup = _Stub(
        distance=0.0,
        meshGroupList=[_Stub(
            visconGroupID=0, vertexCount=1,
            vertexInfoList=[_Stub(materialIndex=0, vertexBufferIndex=0, vertexStartIndex=3,
                                  faceCount=3, faceStartIndex=0)],
        )],
    )
    b4Mesh = _Stub(
        isMPLY=False,
        rawNameList=["M"],
        boneNameRemapList=[],
        materialNameRemapList=[0],
        skeletonHeader=None,
        boneBoundingBoxHeader=None,
        meshVersion=221108797,
        fileHeader=_Stub(version=220822879),
        meshBufferHeader=_Stub(
            vertexElementList=[{"typing": 0, "stride": 12, "posStartOffset": 0}],
            vertexBuffer=mainBuf, faceBuffer=b"\x00\x00\x01\x00\x02\x00",
            secondaryWeightBuffer=None,
            streamingBufferHeaderList=[_Stub(
                vertexElementList=[{"typing": 0, "stride": 12, "posStartOffset": 0}],
                vertexBuffer=streamBuf, faceBuffer=b"\x00\x00\x01\x00\x02\x00",
            )],
        ),
        streamingInfoHeader=_Stub(entryCount=1),
        streamingBuffer=b"stream-data",
        lodHeader=_Stub(has32BitIndexBuffer=0, sphere=None, bbox=AABB(),
                        lodGroupList=[lodGroup], lodGroupOffsetList=[0]),
        shadowHeader=None,
        occlusionHeader=None,
        blendShapeHeader=None,
    )
    parse_mod.ReadVertexElementBuffers = fakeReadVerts
    parse_mod.parseLODStructure = spyParseLOD
    try:
        parsedB4 = parse_mod.ParsedREMesh()
        parsedB4.ParseREMesh(b4Mesh)
    finally:
        parse_mod.ReadVertexElementBuffers = origReadVerts
        parse_mod.parseLODStructure = origParseLOD
    # blendShapeStartPos = 0 + mainVertexCount(4)*12 = 48 (buggy -1 buffer gave 2*12 = 24)
    assert capturedBlendBuffers[0] == bytes(mainBuf[48:]), len(capturedBlendBuffers[0])
    sub = parsedB4.mainMeshLODList[0].visconGroupList[0].subMeshList[0]
    assert len(sub.vertexPosList) == 1 and np.allclose(np.asarray(sub.vertexPosList), mainVerts[3:4])
    print("TEST H9 PASSED: B4 uses main buffer (index 0) vertex count when streaming buffer is smaller")


class _StringWriter:
    def __init__(self):
        self.parts = []

    def write(self, s):
        self.parts.append(s)

    def getvalue(self):
        return "".join(self.parts)


def checkLegacyBlendShapesMultiLOD():
    # typing values verified from BlendShapeData / original blendShapeNameMapping:
    # 0 = byte packed (stride 4), 1 = short <4H> (stride 8)
    assert parse_mod.BLEND_SHAPE_READERS[0] == (4, parse_mod.ReadBlendShapeByteBuffer)
    assert parse_mod.BLEND_SHAPE_READERS[1] == (8, parse_mod.ReadBlendShapeShortBuffer)
    # Positional NamedTuple layout still supports 6-tuple unpacking
    for typing, name, stride, reader, streamKey, fields in parse_mod.VERTEX_ELEMENTS:
        assert isinstance(name, str) and isinstance(fields, tuple)
    assert len(parse_mod.VERTEX_ELEMENTS) == 8 and len(parse_mod.ALL_VERTEX_ELEMENTS) == 9

    aabb = AABB()  # min 0, max 0 by default -> set min 0, max 1 for identity remap
    aabb.min.x = aabb.min.y = aabb.min.z = 0.0
    aabb.max.x = aabb.max.y = aabb.max.z = 1.0

    def makeLodData(typing):
        target = _Stub(blendShapeNum=1, subMeshEntryCount=0, subMeshVertexStartIndex=0, vertCount=2)
        return _Stub(typing=typing, vertCount=2, blendTargetList=[target], aabbList=[aabb])

    lod0Data = makeLodData(0)
    lod1Data = makeLodData(1)
    # LOD 0 block: 2 packed uint32 (8 bytes); LOD 1 block: 2 x <4H> (16 bytes)
    lod0Bytes = struct.pack("<2I", 0, 0x007FF800)  # second has y bits all 1
    lod1Bytes = struct.pack("<8H", 65535, 32768, 0, 0, 1000, 2000, 3000, 0)
    blendBuffer = lod0Bytes + lod1Bytes

    targetLODList = []
    for _ in range(2):
        info = _Stub(materialIndex=0, vertexBufferIndex=0, vertexStartIndex=0, faceCount=3, faceStartIndex=0)
        viscon = _Stub(visconGroupID=0, vertexCount=2, vertexInfoList=[info])
        targetLODList.append(_Stub(distance=0.0, meshGroupList=[viscon]))

    reMesh = _Stub(
        meshVersion=221108797,
        lodHeader=_Stub(has32BitIndexBuffer=0),
        blendShapeHeader=_Stub(blendShapeList=[lod0Data, lod1Data]),
        rawNameList=["ShapeA", "ShapeB"],
        blendShapeNameRemapList=[0, 1],
    )
    vertexDicts = [{"Position": np.zeros((2, 3), dtype=np.float32)}]
    faceBufs = [struct.pack("<3H", 0, 1, 2)]
    lods = parse_mod.parseLODStructure(reMesh, targetLODList, vertexDicts, faceBufs, [dict()],
                                       blendShapeBuffer=blendBuffer, parseBlendShapes=True)
    sub0 = lods[0].visconGroupList[0].subMeshList[0]
    sub1 = lods[1].visconGroupList[0].subMeshList[0]
    assert [bs.blendShapeName for bs in sub0.blendShapeList] == ["ShapeA"], sub0.blendShapeList
    assert [bs.blendShapeName for bs in sub1.blendShapeList] == ["ShapeB"], sub1.blendShapeList
    assert not sub0.blendShapeList[0] is sub1.blendShapeList[0]
    assert np.allclose(sub0.blendShapeList[0].deltas[1][1], 1.0, atol=1e-5)
    # LOD 1 deltas come from offset 8 with stride 8 (not offset 8 with stride 4 or shared buffer)
    assert np.allclose(sub1.blendShapeList[0].deltas[0], [1.0, 32768 / 65535, 0.0], atol=1e-4)
    assert np.allclose(sub1.blendShapeList[0].deltas[1], [1000 / 65535, 2000 / 65535, 3000 / 65535], atol=1e-4)
    print("TEST H10 PASSED: legacy blend shapes per-LOD non-shared dicts, cumulative names and typing 0/1 readers")


def checkPragmataAuxAndMply():
    parsedMesh = _Stub(pragmataBlendAux=None)
    wt, ew, ax, mp = b"W" * 16, b"E" * 16, b"A" * 16, b"M" * 4
    extraRaw = b"EXTRA-BLOB"
    props = {
        PRAG_COL_NVERTS: 1,
        PRAG_COL_EXTRA: base64.b64encode(extraRaw).decode("ascii"),
        PRAG_COL_VESIZE: "27104",
        PRAG_COL_BLEND_HDR: json.dumps({"typing": 2}),
    }
    chunks = [(wt, ew, ax, mp, np.array([0], dtype=np.int32))]
    info = assemblePragmataBlendAuxInfo(props, parsedMesh, chunks)
    assert info is not None and parsedMesh.pragmataBlendAux is info
    assert info["weight"] == wt and info["extraW"] == ew
    assert info["auxExtra"] == extraRaw and info["map"] == mp
    assert info["aux"] == ax + extraRaw + mp
    assert info["veSize"] == 27104 and info["blendHeader"] == {"typing": 2}
    assert info["topologyValid"] is True and info["nverts"] == 1

    fresh = _Stub(pragmataBlendAux=None)
    assert assemblePragmataBlendAuxInfo(props, fresh, None) is None and fresh.pragmataBlendAux is None
    assert assemblePragmataBlendAuxInfo(props, fresh, [(None, ew, ax, mp, [0])]) is None

    badProps = dict(props, **{PRAG_COL_EXTRA: "!!!not-valid-base64!!!"})
    try:
        with contextlib.redirect_stdout(_StringWriter()):
            assemblePragmataBlendAuxInfo(badProps, _Stub(pragmataBlendAux=None), chunks)
    except Exception:
        pass
    else:
        raise AssertionError("invalid base64 auxExtra should raise via raiseError")

    # MPLY ctypes layouts from factory
    assert ctypes.sizeof(mply_mod.ContentFlagsA) == 1
    assert ctypes.sizeof(mply_mod.ContentFlagsB) == 1
    assert ctypes.sizeof(mply_mod.ClusterFlagsMHWILDS) == 4
    assert ctypes.sizeof(mply_mod.ClusterFlagsRE9) == 4
    assert ctypes.sizeof(mply_mod.MeshletCompactedClusterHeaderBitField) == 8
    assert ctypes.sizeof(mply_mod.MeshletCompactedClusterHeaderBitField_bits) == 8
    assert len(mply_mod.ClusterFlagsMHWILDS_bits._fields_) == 32
    assert len(mply_mod.ClusterFlagsRE9_bits._fields_) == 32
    assert mply_mod.ClusterFlagsMHWILDS_bits._fields_[16] == ("scaleBit1", ctypes.c_uint8, 1)
    assert mply_mod.ClusterFlagsMHWILDS_bits._fields_[-1][0] == "scaleBit16"
    assert mply_mod.MeshletCompactedClusterHeaderBitField._anonymous_ == ("fields",)
    bf = mply_mod.MeshletCompactedClusterHeaderBitField()
    bf.fields.materialId = 7
    bf.fields.indexCount = 300
    assert bf.asUInt64 != 0 and bf.fields.materialId == 7 and bf.fields.indexCount == 300
    mh = mply_mod.MeshletHeader()
    assert len(mh.lodFactor) == 8
    stream = BytesIO(bytes(128))
    mh.read(stream)
    assert stream.tell() == 128 and len(mh.lodFactor) == 8 and len(mh.lodClustersOffset) == 8
    print("TEST H11 PASSED: pure assemblePragmataBlendAuxInfo and MPLY ctypes/header specs")


def main():
    sizes = []
    fieldCounts = []
    for version in FILE_VERSIONS:
        size, count = checkFileHeader(version)
        sizes.append(size)
        fieldCounts.append(count)
    print(f"TEST H1 PASSED: FileHeader write/read identical for {len(FILE_VERSIONS)} versions "
          f"({min(sizes)}-{max(sizes)} bytes, {min(fieldCounts)}-{max(fieldCounts)} fields)")

    sizes = []
    fieldCounts = []
    for version in FILE_VERSIONS:
        size, count = checkMeshBufferHeader(version)
        sizes.append(size)
        fieldCounts.append(count)
    print(f"TEST H2 PASSED: MeshBufferHeader write/read identical for {len(FILE_VERSIONS)} versions "
          f"({min(sizes)}-{max(sizes)} bytes, {min(fieldCounts)}-{max(fieldCounts)} fields)")

    # File versions are what call sites pass; 2102020001 shares RE3 RT's profile but has no
    # internal version of its own, so it is covered by the header tests only
    roundTripSizes = [checkInMemoryRoundTrip(fileVersion)
                      for fileVersion in sorted(meshFileVersionToInternalVersionDict)]
    print(f"TEST H3 PASSED: writeMesh/readMesh round-trip in memory for {len(roundTripSizes)} versions "
          f"({min(roundTripSizes)}-{max(roundTripSizes)} bytes)")

    checkVersionResolution()
    print(f"TEST H4 PASSED: version namespaces resolve for "
          f"{len(newVersionToMeshFileVersion)} versions plus both fallbacks")

    assert VERSION_PRAG > VERSION_SF6
    checkBitFlag128()
    checkWeightPacking()
    checkWriteMeshAtomic()
    checkParseSeams()
    checkLegacyBlendShapesMultiLOD()
    checkPragmataAuxAndMply()
    print("\nALL MESH HEADER TESTS PASSED")


if __name__ == "__main__":
    main()
