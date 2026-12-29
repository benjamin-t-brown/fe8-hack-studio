/* Shared custom mechanics for FE8 Hack Studio.
 *
 * Each .c file holds a portable rule core (plain C99: no globals, no FE8 types),
 * usable by a native engine such as super-sacred-stones, followed by the GBA
 * glue for the FE8 US ROM inside `#ifdef MECH_GBA`. tools/build_rom.py compiles
 * the glue build to Thumb, links it into ROM free space and overwrites
 * gMechConfig with the project's settings (see mech_blob layout there).
 */
#ifndef MECHANICS_H
#define MECHANICS_H

#include <stdint.h>

#define MECH_CONFIG_MAGIC 0x4843454Du /* "MECH" */
#define MECH_MAX_TELEPORTERS 32
#define MECH_MAX_BLOCKS 32
#define MECH_MAX_PLATES 32
#define MECH_MAX_INTERCEPTS 32
#define MECH_MAX_FOOTPRINTS 32
#define MECH_MAX_FOOTPRINT_SIZE 3
#define MECH_NAME_SIZE 16
#define MECH_MAX_GIANTS 8
#define MECH_GIANT_FRAMES 3
#define MECH_GIANT_PIECES 4          /* four 32x32 OBJs make one 64x64 frame */
#define MECH_RANKLESS_TYPE 0x0D /* first FE8 item type with no vanilla item */
#define MECH_COUNTER_ANY 0xFFFFFFFFu
#define MECH_NO_CHAPTER 0xFF

/* FE8 item attribute bits used by the rules. */
#define MECH_IA_WEAPON 0x1u
#define MECH_IA_MAGIC 0x2u

struct MechTeleporter { uint8_t chapter, ax, ay, bx, by; };
struct MechBlock { uint8_t chapter, x, y, pad; uint16_t tile, floorTile; };
struct MechPlate { uint8_t chapter, x, y, flag; };
/* A stopOnEntry AREA trigger: inclusive rectangle, active while `flag` is unset. */
struct MechIntercept { uint8_t chapter, x1, y1, x2, y2, flag; };

/* A multi-tile unit kind. `character` 0 matches every unit of the class. */
struct MechFootprint { uint8_t character, classId, width, height; };

/* A giant standing map sprite (48x48 art is centred, bottom aligned, in 64x64).
 * Each frame is LZ77 data of four 32x32 pieces (TL, TR, BL, BR), 16 tiles each. */
struct MechGiant {
    uint8_t sprite, size;  /* map sprite id; 3 = 48x48, 4 = 64x64 */
    uint16_t pad;
    uint32_t frames[MECH_GIANT_FRAMES];
};

/* Byte layout is shared with tools/build_rom.py (pack_mech_config). */
struct MechConfig {
    uint32_t magic;
    uint32_t counterTypeMask;  /* COUNTER_ELIGIBLE weapon types, bit per type */
    uint8_t counterItems[32];  /* COUNTER_ELIGIBLE item ids, bit per id */
    uint8_t ranklessType;
    uint8_t teleporterCount, blockCount, plateCount;
    struct MechTeleporter teleporters[MECH_MAX_TELEPORTERS];
    struct MechBlock blocks[MECH_MAX_BLOCKS];
    struct MechPlate plates[MECH_MAX_PLATES];
    char ranklessName[MECH_NAME_SIZE];
    uint8_t interceptCount;
    struct MechIntercept intercepts[MECH_MAX_INTERCEPTS];
    uint8_t footprintCount;
    struct MechFootprint footprints[MECH_MAX_FOOTPRINTS];
    uint8_t giantCount;
    struct MechGiant giants[MECH_MAX_GIANTS];
};

/* The tiles a unit covers; (x, y) is its top-left anchor. */
struct MechRect { int x, y, width, height; };

struct MechTile { uint8_t x, y; };

/* What the intercept rule asks the host engine. */
struct MechInterceptHost {
    int (*flagSet)(void *ctx, int flag);
    int (*blocked)(void *ctx, int x, int y); /* the mover cannot stop on this tile */
    void *ctx;
};

struct MechStop {
    int step; /* index into the path */
    int x, y;
};

/* A map as the rules see it. Callbacks are only asked about in-bounds tiles. */
struct MechGrid {
    int width, height;
    int (*occupied)(void *ctx, int x, int y); /* a unit stands there */
    int (*passable)(void *ctx, int x, int y); /* terrain the mover could enter */
    void *ctx;
};

/* Item lookups of the host engine. */
struct MechItemDb {
    int (*type)(void *ctx, uint16_t item);
    uint32_t (*attributes)(void *ctx, uint16_t item);
    void *ctx;
};

/* Live position of a block; `index` is into MechConfig.blocks. */
struct MechBlockState { uint8_t x, y, index; };

enum MechDirection { MECH_NORTH, MECH_EAST, MECH_SOUTH, MECH_WEST, MECH_DIRECTIONS };

struct MechPush {
    int block;          /* index into the state array */
    int fromX, fromY;
    int toX, toY;
};

/* counter_rule.c: inventory-gated retaliation */
int Mech_ItemIsCounterEligible(const struct MechConfig *cfg, uint16_t item,
                               const struct MechItemDb *db);
int Mech_CanCounter(const struct MechConfig *cfg, const uint16_t *items, int count,
                    const struct MechItemDb *db);

/* rankless_weapon.c */
int Mech_IsRankless(const struct MechConfig *cfg, int itemType);
int Mech_CanUseRankless(uint32_t attributes, int silenced);
int Mech_WeaponExp(const struct MechConfig *cfg, int itemType, int vanillaWexp);
const char *Mech_WeaponTypeName(const struct MechConfig *cfg, int itemType);

/* teleporter.c */
int Mech_TeleportDestination(const struct MechConfig *cfg, int chapter, int x, int y,
                             int *outX, int *outY);
int Mech_Teleport(const struct MechConfig *cfg, int chapter, const struct MechGrid *grid,
                  int x, int y, int *outX, int *outY);

/* intercept_trigger.c */
int Mech_FindIntercept(const struct MechConfig *cfg, int chapter, const struct MechTile *path,
                       int length, const struct MechInterceptHost *host, struct MechStop *out);

/* multi_tile.c */
int Mech_Footprint(const struct MechConfig *cfg, int character, int classId, int *width, int *height);
int Mech_FootprintContains(const struct MechRect *unit, int x, int y);
int Mech_FootprintInBounds(const struct MechRect *unit, int mapWidth, int mapHeight);
int Mech_FootprintFits(const struct MechGrid *grid, const struct MechRect *unit);
void Mech_StampFootprint(uint8_t *const *map, int mapWidth, int mapHeight, const struct MechRect *unit,
                         uint8_t id);
void Mech_FootprintNearest(const struct MechRect *unit, int fromX, int fromY, int *x, int *y);
int Mech_FootprintDistance(const struct MechRect *a, const struct MechRect *b);
void Mech_FootprintClosest(const struct MechRect *a, const struct MechRect *b, int *ax, int *ay,
                           int *bx, int *by);
int Mech_HasTarget(const uint8_t *list, int stride, int count, int unitId, int extra);

/* giant_sprite.c */
const struct MechGiant *Mech_GiantSprite(const struct MechConfig *cfg, int sprite);
int Mech_GiantFrame(int phase);
void Mech_GiantOrigin(int footWidth, int footHeight, int *dx, int *dy);
void Mech_ObjTiles(int shape, int size, int *width, int *height);
int Mech_TilesOverlap(int a, int aWidth, int aHeight, int b, int bWidth, int bHeight);

/* push_blocks.c */
int Mech_BlockAt(const struct MechBlockState *blocks, int count, int x, int y);
int Mech_CheckPush(const struct MechGrid *grid, const struct MechBlockState *blocks, int count,
                   int unitX, int unitY, int direction, struct MechPush *out);
int Mech_PlateFlag(const struct MechConfig *cfg, int chapter, int x, int y);
int Mech_DamageObstacle(int *hp, int damage);

#ifdef MECH_GBA
/* ---- FE8 US (BE8E01) RAM, ROM data and functions ------------------------- */

extern const volatile struct MechConfig gMechConfig;
/* The struct is patched after linking: hide its address from the optimizer, or
 * it folds the placeholder initializer into the rules. */
static inline const struct MechConfig *MechConfigPointer(void)
{
    const struct MechConfig *config;

    __asm__("" : "=l"(config) : "0"(&gMechConfig));
    return config;
}
#define MECH_CONFIG MechConfigPointer()

typedef uint8_t u8;
typedef int8_t s8;
typedef uint16_t u16;
typedef int16_t s16;
typedef uint32_t u32;

struct Unit {
    const u8 *pCharacterData;
    const u8 *pClassData;
    s8 level;
    u8 exp, aiFlags;
    s8 index;
    u32 state;
    s8 xPos, yPos;
    u8 stats[0x1E - 0x12];
    u16 items[5];
    u8 ranks[8];
    u8 statusByte; /* 0x30: status id in the low nibble */
    u8 rest[0x48 - 0x31];
};

struct BattleUnit {
    struct Unit unit;
    u16 weapon, weaponBefore;
    u32 weaponAttributes;
    u8 weaponType, weaponSlotIndex;
    s8 canCounter;
};

struct Trap { u8 xPos, yPos, type, extra; s8 data[4]; };

#define TRAP_MAX 64
#define MOVE_SCRIPT_MAX 0x40
#define TRAP_MECH_BLOCK 0x42 /* unused by the game; saved with the other traps */
#define UNIT_STATUS_SILENCED 3
#define US_HAS_MOVED (1u << 6)
#define UNIT_ACTION_WAIT 1

#define gTraps ((struct Trap *)0x0203A614)
#define gBattleActor ((struct BattleUnit *)0x0203A4EC)
#define gBattleTarget ((struct BattleUnit *)0x0203A56C)
#define gActiveUnit (*(struct Unit **)0x03004E50)
#define gWorkingMoveScr ((u8 *)0x02033EFC) /* gWorkingMovementScript */
#define gChapterIndex (*(volatile s8 *)0x0202BCFE)
#define gMapWidth (*(volatile s16 *)0x0202E4D4)
#define gMapHeight (*(volatile s16 *)0x0202E4D6)
#define gBmMapUnit (*(u8 ***)0x0202E4D8)
#define gBmMapTerrain (*(u8 ***)0x0202E4DC)
#define gBmMapBaseTiles (*(u16 ***)0x0859A9D4)
#define gActionXMove (*(u8 *)0x0203A966)
#define gActionYMove (*(u8 *)0x0203A967)
#define gActionType (*(u8 *)0x0203A969)
#define gDisableSoundEffects ((*(volatile u8 *)0x0202BD31) & 2)

#define ROM_FN(ret, address, ...) ((ret (*)(__VA_ARGS__))((address) | 1))

struct MovMapFillNode { u8 xPos, yPos, connexion, leastMoveCost; };
struct MovMapFillState {
    struct MovMapFillNode *src, *dst;
    u8 hasUnit, movement, unitId, maxMovementValue;
};
struct SelectTarget { s8 x, y, uid, extra; struct SelectTarget *next, *prev; };
struct Point16 { s16 x, y; };

#define gMovMapFillState (*(volatile struct MovMapFillState *)0x03004E60)
#define gMovMapFillStPool1 ((struct MovMapFillNode *)0x030049B0)
#define gMovMapFillStPool2 ((struct MovMapFillNode *)0x03004C50)
#define gWorkingBmMap (*(u8 ***)0x030049A0)
#define gWorkingTerrainMoveCosts ((const s8 *)0x03004BB0)
#define gBmMapRange (*(u8 ***)0x0202E4E4)
#define gBmMapFog (*(u8 ***)0x0202E4E8)
#define gBmMapHidden (*(u8 ***)0x0202E4EC)
#define gChapterVisionRange (*(volatile u8 *)0x0202BCFD)
#define gSubjectUnit (*(struct Unit **)0x02033F3C)
#define gSelectTargetRoot (*(struct Point16 *)0x0203DDE8)
#define gSelectTargetList ((struct SelectTarget *)0x0203DDEC)
#define gSelectTargetCount (*(volatile int *)0x0203E0EC)
#define gBattleRange (*(u8 *)0x0203A4D6)

#define BmMapFill ROM_FN(void, 0x080197E4, u8 **, int)
#define GetUnit ROM_FN(struct Unit *, 0x08019430, int)
#define RefreshTorchlightsOnBmMap ROM_FN(void, 0x0801A174, void)
#define RefreshUnitsOnBmMap ROM_FN(void, 0x08019FA0, void)
#define RefreshMinesOnBmMap ROM_FN(void, 0x0801A1A0, void)
#define CallARM_FillMovementMap ROM_FN(void, 0x08002BF4, void)
#define InitTargets ROM_FN(void, 0x0804F8A4, int, int)
#define ForEachUnitInRange ROM_FN(void, 0x08024EAC, void (*)(struct Unit *))
#define AddUnitToTargetListIfNotAllied ((void (*)(struct Unit *))(0x0802517C | 1))
#define TryAddTrapsToTargetList ROM_FN(void, 0x080250BC, void)
#define GetItemMinRange ROM_FN(int, 0x0801766C, int)
#define GetItemMaxRange ROM_FN(int, 0x08017684, int)
#define MapAddInBoundedRange ROM_FN(void, 0x0801B9A4, int, int, int, int)
#define RefreshEntityBmMaps ROM_FN(void, 0x0801A1F4, void)
#define RefreshTerrainBmMap ROM_FN(void, 0x08019A64, void)
#define RenderBmMap ROM_FN(void, 0x08019C3C, void)
#define RefreshUnitSprites ROM_FN(void, 0x080271A0, void)
#define StartEventWarpAnim ROM_FN(void, 0x08021D34, void *, int, int, int, int)
#define EventWarpAnimExists ROM_FN(int, 0x08021DF8, void)
#define BG_SetPosition ROM_FN(void, 0x0800148C, int, int, int)
#define SetDefaultColorEffects ROM_FN(void, 0x08001F80, void)
#define ClearBg0Bg1 ROM_FN(void, 0x0804E884, void)
#define ReadGameSaveCoreGfx ROM_FN(void, 0x080156F4, void)
#define LockGame ROM_FN(void, 0x08015360, void)
#define UnlockGame ROM_FN(void, 0x08015370, void)
#define Proc_Start ROM_FN(void *, 0x08002C7C, const void *, void *)
#define Proc_Break ROM_FN(void, 0x08002E94, void *)
#define AddTrap ROM_FN(struct Trap *, 0x0802E2B8, int, int, int, int)
#define SetFlag ROM_FN(void, 0x08083D80, int)
#define CheckFlag ROM_FN(int, 0x08083DA8, int)
#define GetMovementScriptFromPath ROM_FN(void, 0x08032C88, void)
#define UnitApplyWorkingMovementScript ROM_FN(void, 0x0801A82C, struct Unit *, int, int)
#define SetAutoMuMoveScript ROM_FN(void, 0x08078700, const u8 *)
#define UnitFinalizeMovement ROM_FN(void, 0x0801849C, struct Unit *)
#define ResetTextFont ROM_FN(void, 0x08003D20, void)
#define PlayerPhase_ApplyUnitMovement ROM_FN(void, 0x0801D470, void *)
#define GetItemType ROM_FN(int, 0x08017548, int)
#define GetItemAttributes ROM_FN(u32, 0x0801756C, int)
#define PlaySoundSong ROM_FN(void, 0x080D01FC, int)

int Mech_GbaPassable(void *ctx, int x, int y);
int Mech_GbaOccupied(void *ctx, int x, int y);
void Mech_GbaGrid(struct MechGrid *grid);
void Mech_GbaRefreshMap(void);
#endif /* MECH_GBA */

#endif /* MECHANICS_H */
