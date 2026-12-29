"""Tier 2 compile-time GBA UI/QoL hooks for the FE8 US ROM.

The Thumb code is generated from fe8_features_src/features.c (see
gen_fe8_features.py). The blob is placed in free space once, the enabled
features are recorded in its mask word, and each feature repoints only its own
hook sites, every one guarded by the exact vanilla bytes.
"""
import struct

import fe8_features_blob as blob

GBA = 0x08000000

# Pointers in ROM data / literal pools: offset -> (vanilla function, replacement).
PLAYER_IDLE = ((0x59AB54, 0x0801C940, "DangerIdle"),)  # gProcScr_PlayerPhase
MAP_SPRITES = ((0x59D934, 0x080273A4, "MapSprites"),)  # gProc_BMapMain: PutUnitSpritesOam
STAT_SCREEN = ((0x205B24, 0x08087184, "GrowthPage0"),  # DisplayPage's table: pages 0, 1, 2, 0
               (0x205B28, 0x08087484, "GrowthPage1"),
               (0x205B2C, 0x0808784C, "GrowthPage2"),
               (0x205B30, 0x08087184, "GrowthPage0"),
               (0xA00A54, 0x0808873C, "GrowthIdle"))  # gProcScr_StatScreen: StatScreen_OnIdle
# gProcScr_MapBattleInfoBox's PROC_CALL(ProcMapInfoBox_OnDraw): the window MapAnim_InitInfoBox opens.
MAP_BATTLE_BOX = ((0x9A36A4, 0x0807BC00, "MapInfoBoxStats"),)
# Functions replaced at their entry: offset -> (vanilla first 8 bytes, replacement).
SUPPORT_GAIN = (0x28290, bytes.fromhex("f0b5021c1068c06a"), "GainSupportExp")  # UnitGainSupportExp
# The main routines a skip speeds up: the map loop and the two full-animation battle loops.
MAIN_LOOPS = (
    (0x152F4, bytes.fromhex("10b516480068ecf7"), "MainLoop"),  # OnMain
    (0x4FE40, bytes.fromhex("00b505480068b1f7"), "MainLoop"),  # InBattleMainRoutine
    (0x55C68, bytes.fromhex("10b518480068abf7"), "MainLoop"),  # MainUpdate_8055C68 (battle fades)
)

# feature key -> (mask bit, pointer sites, entry sites)
FEATURES = {
    "dangerZone": (1, PLAYER_IDLE, ()),
    "supportHearts": (2, MAP_SPRITES, (SUPPORT_GAIN,)),
    "enemyPhaseSkip": (4, MAP_SPRITES, MAIN_LOOPS),
    "mapHpBars": (8, MAP_SPRITES, ()),
    "growthDisplay": (16, STAT_SCREEN, ()),
    "mapBattleStats": (32, MAP_BATTLE_BOX, ()),
}


def _place_blob(rom):
    """Copy the code into free space once per ROM and return its GBA address."""
    address = getattr(rom, "fe8_blob", None)
    if address is None:
        address = rom.alloc(blob.CODE)
        for offset in blob.RELOCATIONS:
            at = address - GBA + offset
            struct.pack_into("<I", rom.data, at, rom.u32(at) + address)
        rom.fe8_blob, rom.fe8_hooked = address, set()
    return address


def apply(rom, key, require):
    bit, pointers, entries = FEATURES[key]
    address = _place_blob(rom)
    mask = address - GBA + blob.ENTRIES["gFeatureMask"]
    struct.pack_into("<I", rom.data, mask, rom.u32(mask) | bit)

    def record(offset, old, new):
        rom.repointed.append({"table": f"feature:{key}", "index": 0, "entry": GBA + offset,
                              "old": old, "new": new})
        rom.fe8_hooked.add(offset)

    for offset, function, name in pointers:
        if offset in rom.fe8_hooked:  # shared with another enabled feature
            continue
        require(rom.base[offset:offset + 4] == struct.pack("<I", function | 1),
                f"{key}: unexpected pointer at {offset:#x}")
        target = address + blob.ENTRIES[name] | 1
        struct.pack_into("<I", rom.data, offset, target)
        record(offset, function | 1, target)
    for offset, expected, name in entries:
        if offset in rom.fe8_hooked:
            continue
        require(rom.base[offset:offset + len(expected)] == expected,
                f"{key}: unexpected code at {offset:#x}")
        target = address + blob.ENTRIES[name] | 1
        # ldr r3, [pc, #0]; bx r3; .word target  (these functions take at most 2 arguments)
        rom.data[offset:offset + 8] = struct.pack("<2HI", 0x4B00, 0x4718, target)
        record(offset, GBA + offset | 1, target)
