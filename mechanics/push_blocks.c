/* Pushable blocks with pressure plates, and destructible obstacle HP.
 *
 * A block is a map tile. Its live position is a trap record (so suspend saves
 * keep it) and is painted over the map whenever terrain is rebuilt. On GBA,
 * destructible obstacles are the vanilla wall/snag + map change pair that
 * build_rom.py writes; Mech_DamageObstacle is for hosts without that. */
#include "mechanics.h"

static const signed char sDx[MECH_DIRECTIONS] = { 0, 1, 0, -1 };
static const signed char sDy[MECH_DIRECTIONS] = { -1, 0, 1, 0 };

int Mech_BlockAt(const struct MechBlockState *blocks, int count, int x, int y)
{
    int i;

    for (i = 0; i < count; i++)
        if (blocks[i].x == x && blocks[i].y == y)
            return i;
    return -1;
}

/* Can a unit at (unitX, unitY) push the adjacent block in `direction`? The tile
 * behind the block must be on the map, passable, free of units and blocks. */
int Mech_CheckPush(const struct MechGrid *grid, const struct MechBlockState *blocks, int count,
                   int unitX, int unitY, int direction, struct MechPush *out)
{
    int x, y, tx, ty, block;

    if (direction < 0 || direction >= MECH_DIRECTIONS)
        return 0;
    x = unitX + sDx[direction];
    y = unitY + sDy[direction];
    tx = x + sDx[direction];
    ty = y + sDy[direction];
    block = Mech_BlockAt(blocks, count, x, y);
    if (block < 0 || tx < 0 || ty < 0 || tx >= grid->width || ty >= grid->height)
        return 0;
    if (Mech_BlockAt(blocks, count, tx, ty) >= 0 || grid->occupied(grid->ctx, tx, ty)
        || !grid->passable(grid->ctx, tx, ty))
        return 0;
    out->block = block;
    out->fromX = x;
    out->fromY = y;
    out->toX = tx;
    out->toY = ty;
    return 1;
}

/* The event flag of the pressure plate at (x,y), or 0. */
int Mech_PlateFlag(const struct MechConfig *cfg, int chapter, int x, int y)
{
    int i;

    for (i = 0; i < cfg->plateCount; i++) {
        const struct MechPlate *plate = &cfg->plates[i];
        if (plate->chapter == chapter && plate->x == x && plate->y == y)
            return plate->flag;
    }
    return 0;
}

/* Returns 1 when the obstacle breaks. */
int Mech_DamageObstacle(int *hp, int damage)
{
    if (damage > 0)
        *hp = damage >= *hp ? 0 : *hp - damage;
    return *hp == 0;
}

#ifdef MECH_GBA

#define SONG_SE_PUSH 0x6A

/* ---- map access shared with teleporter.c ----------------------------------- */

int Mech_GbaOccupied(void *ctx, int x, int y)
{
    (void)ctx;
    return gBmMapUnit[y][x] != 0;
}

/* Terrain the active unit's class can walk on (clear-weather move costs). */
int Mech_GbaPassable(void *ctx, int x, int y)
{
    const s8 *costs = *(const s8 *const *)(gActiveUnit->pClassData + 0x38);

    (void)ctx;
    return costs[gBmMapTerrain[y][x]] > 0;
}

void Mech_GbaGrid(struct MechGrid *grid)
{
    grid->width = gMapWidth;
    grid->height = gMapHeight;
    grid->occupied = Mech_GbaOccupied;
    grid->passable = Mech_GbaPassable;
    grid->ctx = 0;
}

void Mech_GbaRefreshMap(void)
{
    RefreshEntityBmMaps();
    RefreshTerrainBmMap(); /* hooked: paints the blocks first */
    RenderBmMap();
    RefreshUnitSprites();
}

/* ---- block state ------------------------------------------------------------ */

static int ReadBlocks(struct MechBlockState *out, struct Trap **traps)
{
    int i, count = 0;

    for (i = 0; i < TRAP_MAX && gTraps[i].type; i++) {
        struct Trap *trap = &gTraps[i];
        if (trap->type != TRAP_MECH_BLOCK || count == MECH_MAX_BLOCKS)
            continue;
        out[count].x = trap->xPos;
        out[count].y = trap->yPos;
        out[count].index = trap->extra;
        if (traps)
            traps[count] = trap;
        count++;
    }
    return count;
}

/* ASMC run by each chapter's opening: register its blocks. */
void Mech_SpawnBlocksASMC(void *eventProc)
{
    struct MechBlockState blocks[MECH_MAX_BLOCKS];
    const struct MechConfig *cfg = MECH_CONFIG;
    int i;

    (void)eventProc;
    if (ReadBlocks(blocks, 0))
        return;
    for (i = 0; i < cfg->blockCount; i++)
        if (cfg->blocks[i].chapter == gChapterIndex)
            AddTrap(cfg->blocks[i].x, cfg->blocks[i].y, TRAP_MECH_BLOCK, i);
}

static void PaintBlocks(void)
{
    struct MechBlockState blocks[MECH_MAX_BLOCKS];
    const struct MechConfig *cfg = MECH_CONFIG;
    u16 **tiles = gBmMapBaseTiles;
    const int count = ReadBlocks(blocks, 0);
    int i;

    /* All origins become floor first: a block may rest on another's origin. */
    for (i = 0; i < count; i++) {
        const struct MechBlock *block = &cfg->blocks[blocks[i].index];
        tiles[block->y][block->x] = block->floorTile;
    }
    for (i = 0; i < count; i++)
        tiles[blocks[i].y][blocks[i].x] = cfg->blocks[blocks[i].index].tile;
}

__attribute__((naked)) static void VanillaRefreshTerrain(void)
{
    __asm__(
        "push {r4, r5, r6, r7, lr}\n"
        "mov r7, r10\n"
        "mov r6, r9\n"
        "mov r5, r8\n"
        "ldr r3, =0x08019A6D\n"
        "bx r3\n"
        ".ltorg\n");
}

/* Replaces RefreshTerrainBmMap (0x08019A64). */
void Hook_RefreshTerrainBmMap(void)
{
    PaintBlocks();
    VanillaRefreshTerrain();
}

/* ---- the Push unit commands -------------------------------------------------- */

static int FindPush(int direction, struct MechPush *push, struct Trap **traps)
{
    struct MechBlockState blocks[MECH_MAX_BLOCKS];
    struct MechGrid grid;
    const struct Unit *unit = gActiveUnit;
    const int count = ReadBlocks(blocks, traps);

    if (!count || !unit || (unit->state & US_HAS_MOVED))
        return 0;
    Mech_GbaGrid(&grid);
    return Mech_CheckPush(&grid, blocks, count, unit->xPos, unit->yPos, direction, push);
}

static u8 PushUsability(int direction)
{
    struct MechPush push;
    struct Trap *traps[MECH_MAX_BLOCKS];

    return FindPush(direction, &push, traps) ? 1 : 3; /* MENU_ENABLED : MENU_NOTSHOWN */
}

static u8 PushSelected(int direction)
{
    struct MechPush push;
    struct Trap *traps[MECH_MAX_BLOCKS];
    int flag;

    if (FindPush(direction, &push, traps)) {
        traps[push.block]->xPos = push.toX;
        traps[push.block]->yPos = push.toY;
        /* Uncover the tile the block leaves (PaintBlocks only floors origins). */
        gBmMapBaseTiles[push.fromY][push.fromX] =
            MECH_CONFIG->blocks[traps[push.block]->extra].floorTile;
        Mech_GbaRefreshMap();
        if (!gDisableSoundEffects)
            PlaySoundSong(SONG_SE_PUSH);
        flag = Mech_PlateFlag(MECH_CONFIG, gChapterIndex, push.toX, push.toY);
        if (flag)
            SetFlag(flag); /* flag events run after the action */
        gActionType = UNIT_ACTION_WAIT;
    }
    return 0x17; /* skip cursor, end, sound, clear */
}

#define PUSH_COMMAND(name, direction)                                                   \
    u8 Mech_Push##name##Usability(const void *def, int number)                          \
    {                                                                                   \
        (void)def;                                                                      \
        (void)number;                                                                   \
        return PushUsability(direction);                                                \
    }                                                                                   \
    u8 Mech_Push##name##Selected(void *menu, void *menuItem)                            \
    {                                                                                   \
        (void)menu;                                                                     \
        (void)menuItem;                                                                 \
        return PushSelected(direction);                                                 \
    }

PUSH_COMMAND(North, MECH_NORTH)
PUSH_COMMAND(East, MECH_EAST)
PUSH_COMMAND(South, MECH_SOUTH)
PUSH_COMMAND(West, MECH_WEST)

#endif /* MECH_GBA */
