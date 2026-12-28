/* Paired teleporter tiles (x1,y1) <-> (x2,y2): a "Warp" unit command, also
 * callable from events as an ASMC. */
#include "mechanics.h"

int Mech_TeleportDestination(const struct MechConfig *cfg, int chapter, int x, int y,
                             int *outX, int *outY)
{
    int i;

    for (i = 0; i < cfg->teleporterCount; i++) {
        const struct MechTeleporter *pad = &cfg->teleporters[i];
        if (pad->chapter != chapter)
            continue;
        if (pad->ax == x && pad->ay == y) {
            *outX = pad->bx;
            *outY = pad->by;
            return 1;
        }
        if (pad->bx == x && pad->by == y) {
            *outX = pad->ax;
            *outY = pad->ay;
            return 1;
        }
    }
    return 0;
}

/* The destination of a warp from (x,y), if it is on the map and free. */
int Mech_Teleport(const struct MechConfig *cfg, int chapter, const struct MechGrid *grid,
                  int x, int y, int *outX, int *outY)
{
    int dx, dy;

    if (!Mech_TeleportDestination(cfg, chapter, x, y, &dx, &dy))
        return 0;
    if (dx < 0 || dy < 0 || dx >= grid->width || dy >= grid->height
        || grid->occupied(grid->ctx, dx, dy))
        return 0;
    *outX = dx;
    *outY = dy;
    return 1;
}

#ifdef MECH_GBA

#define SONG_SE_DENIED 0x6C

static int ActiveDestination(int *x, int *y)
{
    struct MechGrid grid;
    const struct Unit *unit = gActiveUnit;

    if (!unit || !unit->pCharacterData)
        return 0;
    Mech_GbaGrid(&grid);
    return Mech_Teleport(MECH_CONFIG, gChapterIndex, &grid, unit->xPos, unit->yPos, x, y);
}

/* Move the active unit to the paired tile, with the Warp staff's flash and SFX. */
static int WarpActiveUnit(void *parent)
{
    int x, y;
    struct Unit *unit;

    if (!ActiveDestination(&x, &y))
        return 0;
    unit = gActiveUnit;
    unit->xPos = x;
    unit->yPos = y;
    /* FinishAction moves the unit to the action's destination. */
    gActionXMove = x;
    gActionYMove = y;
    RefreshEntityBmMaps();
    RenderBmMap();
    RefreshUnitSprites();
    StartEventWarpAnim(parent, x, y, 1 /* warp in */, 0);
    return 1;
}

/* ASMC entry: events pass their own proc. */
void Mech_TeleportASMC(void *eventProc)
{
    WarpActiveUnit(eventProc);
}

u8 Mech_WarpUsability(const void *def, int number)
{
    int x, y;

    (void)def;
    (void)number;
    if (!gActiveUnit || (gActiveUnit->state & US_HAS_MOVED) || !ActiveDestination(&x, &y))
        return 3; /* MENU_NOTSHOWN */
    return 1;
}

u8 Mech_WarpSelected(void *menu, void *menuItem)
{
    (void)menu;
    (void)menuItem;
    gActionType = UNIT_ACTION_WAIT;
    if (!WarpActiveUnit((void *)3 /* PROC_TREE_3 */) && !gDisableSoundEffects)
        PlaySoundSong(SONG_SE_DENIED);
    return 0x17; /* skip cursor, end, sound, clear */
}

#endif /* MECH_GBA */
