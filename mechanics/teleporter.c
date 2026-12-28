/* Paired teleporter tiles (x1,y1) <-> (x2,y2): a "Portal" unit command, also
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

/* Move the active unit to the paired tile. Returns 1 and writes destination to
 * (outX, outY) on success. */
static int MoveActiveUnitToPortal(int *outX, int *outY)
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
    *outX = x;
    *outY = y;
    return 1;
}

/* ASMC entry: events pass their own proc. */
void Mech_TeleportASMC(void *eventProc)
{
    int x, y;
    if (MoveActiveUnitToPortal(&x, &y))
        StartEventWarpAnim(eventProc, x, y, 1 /* warp in */, 0);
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

struct MechProcCmd {
    u16 opcode;
    u16 dataImm;
    const void *dataPtr;
};

/* User data slots inside the 0x6C-byte FE8 Proc struct (+0x2C..+0x6B). */
#define PORTAL_SRC_X(p) (*(s16 *)((u8 *)(p) + 0x2C))
#define PORTAL_SRC_Y(p) (*(s16 *)((u8 *)(p) + 0x2E))
#define PORTAL_DST_X(p) (*(s16 *)((u8 *)(p) + 0x30))
#define PORTAL_DST_Y(p) (*(s16 *)((u8 *)(p) + 0x32))

static void PortalAnim_StartOut(void *proc)
{
    StartEventWarpAnim(proc, PORTAL_SRC_X(proc), PORTAL_SRC_Y(proc), 0 /* warp out */, 0);
}

static void PortalAnim_WaitOut(void *proc)
{
    if (!EventWarpAnimExists())
        Proc_Break(proc);
}

static void PortalAnim_StartIn(void *proc)
{
    int x = PORTAL_DST_X(proc);
    int y = PORTAL_DST_Y(proc);
    struct Unit *unit = gActiveUnit;

    if (unit) {
        unit->xPos = x;
        unit->yPos = y;
    }
    gActionXMove = x;
    gActionYMove = y;
    RefreshEntityBmMaps();
    RenderBmMap();
    RefreshUnitSprites();
    StartEventWarpAnim(proc, x, y, 1 /* warp in */, 0);
}

static void PortalCleanup_Wait(void *proc)
{
    if (!EventWarpAnimExists()) {
        BG_SetPosition(0, 0, 0);
        SetDefaultColorEffects();
        ClearBg0Bg1();
        ReadGameSaveCoreGfx();
        UnlockGame();
        Proc_Break(proc);
    }
}

static const struct MechProcCmd sPortalAnimProc[] = {
    { 0x0E, 2, (const void *)0 },    /* PROC_SLEEP(2): let Unit Menu finish clearing BG0 */
    { 0x02, 0, PortalAnim_StartOut },/* PROC_CALL: warp-out circle at starting portal */
    { 0x0E, 1, (const void *)0 },    /* PROC_SLEEP(1): let EventWarpAnim init */
    { 0x03, 0, PortalAnim_WaitOut }, /* PROC_REPEAT: wait for warp-out to finish */
    { 0x02, 0, PortalAnim_StartIn }, /* PROC_CALL: move unit + warp-in circle at destination */
    { 0x0E, 1, (const void *)0 },    /* PROC_SLEEP(1): let EventWarpAnim init */
    { 0x03, 0, PortalCleanup_Wait }, /* PROC_REPEAT: wait for warp-in, restore UI & unlock */
    { 0x00, 0, (const void *)0 },    /* PROC_END */
};

u8 Mech_WarpSelected(void *menu, void *menuItem)
{
    int dx, dy;
    void *proc;
    struct Unit *unit = gActiveUnit;

    (void)menu;
    (void)menuItem;
    gActionType = UNIT_ACTION_WAIT;
    if (unit && ActiveDestination(&dx, &dy)) {
        int sx = unit->xPos;
        int sy = unit->yPos;
        LockGame();
        proc = Proc_Start(sPortalAnimProc, (void *)3 /* PROC_TREE_3 */);
        if (proc) {
            PORTAL_SRC_X(proc) = (s16)sx;
            PORTAL_SRC_Y(proc) = (s16)sy;
            PORTAL_DST_X(proc) = (s16)dx;
            PORTAL_DST_Y(proc) = (s16)dy;
        } else {
            MoveActiveUnitToPortal(&dx, &dy);
            UnlockGame();
        }
    } else if (!gDisableSoundEffects) {
        PlaySoundSong(SONG_SE_DENIED);
    }
    return 0x17; /* skip cursor, end, sound, clear */
}

#endif /* MECH_GBA */
