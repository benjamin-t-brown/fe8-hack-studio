/* stopOnEntry AREA triggers: a unit walking into one stops on the entry tile,
 * ends its turn there, and the AREA event fires as for any wait. */
#include "mechanics.h"

/* The first step of `path` (path[0] is where the mover starts) that lies in an
 * active intercept rect and can be stopped on. Returns 1 and fills `out`. */
int Mech_FindIntercept(const struct MechConfig *cfg, int chapter, const struct MechTile *path,
                       int length, const struct MechInterceptHost *host, struct MechStop *out)
{
    int step, i;

    for (step = 1; step < length; step++) {
        int x = path[step].x, y = path[step].y;

        for (i = 0; i < cfg->interceptCount; i++) {
            const struct MechIntercept *rect = &cfg->intercepts[i];

            if (rect->chapter != chapter || x < rect->x1 || x > rect->x2
                || y < rect->y1 || y > rect->y2 || host->flagSet(host->ctx, rect->flag))
                continue;
            /* An ally's tile can only be walked through: try the next step. */
            if (host->blocked(host->ctx, x, y))
                break;
            out->step = step;
            out->x = x;
            out->y = y;
            return 1;
        }
    }
    return 0;
}

#ifdef MECH_GBA

/* gWorkingMovementScript commands (include/mu.h). */
enum { CMD_LEFT, CMD_RIGHT, CMD_DOWN, CMD_UP, CMD_HALT };

static int FlagSet(void *ctx, int flag)
{
    (void)ctx;
    return CheckFlag(flag);
}

static int Blocked(void *ctx, int x, int y)
{
    (void)ctx;
    return gBmMapUnit[y][x] != 0;
}

/* Cut the path the player drew at the first intercept. Returns 1 if it was cut. */
static int TruncatePath(const struct Unit *unit)
{
    const struct MechConfig *cfg = MECH_CONFIG;
    struct MechTile path[MOVE_SCRIPT_MAX + 1];
    struct MechInterceptHost host;
    struct MechStop stop;
    u8 *script = gWorkingMoveScr;
    int x = unit->xPos, y = unit->yPos;
    int length = 1;

    if (!cfg->interceptCount)
        return 0;
    path[0].x = x;
    path[0].y = y;
    while (length < MOVE_SCRIPT_MAX && script[length - 1] < CMD_HALT) {
        u8 command = script[length - 1];

        x += command == CMD_RIGHT ? 1 : command == CMD_LEFT ? -1 : 0;
        y += command == CMD_DOWN ? 1 : command == CMD_UP ? -1 : 0;
        path[length].x = x;
        path[length].y = y;
        length++;
    }
    host.flagSet = FlagSet;
    host.blocked = Blocked;
    host.ctx = 0;
    if (!Mech_FindIntercept(cfg, gChapterIndex, path, length, &host, &stop))
        return 0;
    script[stop.step] = CMD_HALT;
    return 1;
}

/* Replaces PlayerPhase_DisplayUnitMovement in gProcScr_PlayerPhase. */
void Hook_PlayerPhaseDisplayUnitMovement(void *proc)
{
    struct Unit *unit = gActiveUnit;
    int intercepted;

    (void)proc;
    GetMovementScriptFromPath();
    intercepted = TruncatePath(unit);
    /* Sets the destination, and stops short at hidden units and traps. */
    UnitApplyWorkingMovementScript(unit, unit->xPos, unit->yPos);
    if (intercepted && !gActionType) /* an ambush on the way wins */
        gActionType = UNIT_ACTION_WAIT;
    SetAutoMuMoveScript(gWorkingMoveScr);
}

/* Replaces PlayerPhase_ApplyUnitMovement in gProcScr_PlayerPhase. The action is
 * only already "wait" here when the move was intercepted: skip the unit menu,
 * so the phase goes on to end the turn and run the wait events. */
void Hook_PlayerPhaseApplyUnitMovement(void *proc)
{
    struct Unit *unit;

    if (!MECH_CONFIG->interceptCount || gActionType != UNIT_ACTION_WAIT) {
        PlayerPhase_ApplyUnitMovement(proc);
        return;
    }
    unit = gActiveUnit;
    unit->xPos = gActionXMove;
    unit->yPos = gActionYMove;
    UnitFinalizeMovement(unit);
    ResetTextFont();
    Proc_Break(proc);
}

#endif /* MECH_GBA */
