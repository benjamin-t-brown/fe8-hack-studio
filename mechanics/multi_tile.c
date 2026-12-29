/* Multi-tile units: a W x H footprint anchored at its top-left tile. The unit's
 * position stays the anchor; the unit map holds its index on every covered tile. */
#include "mechanics.h"

/* The footprint of a unit; an entry naming its character beats a class entry.
 * Returns 1 and fills width/height if it covers more than one tile. */
int Mech_Footprint(const struct MechConfig *cfg, int character, int classId, int *width, int *height)
{
    int i;

    *width = 1;
    *height = 1;
    for (i = 0; i < cfg->footprintCount; i++) {
        const struct MechFootprint *entry = &cfg->footprints[i];

        if (entry->classId != classId || (entry->character && entry->character != character))
            continue;
        *width = entry->width;
        *height = entry->height;
        if (entry->character)
            break;
    }
    return *width > 1 || *height > 1;
}

int Mech_FootprintContains(const struct MechRect *unit, int x, int y)
{
    return x >= unit->x && y >= unit->y && x < unit->x + unit->width && y < unit->y + unit->height;
}

int Mech_FootprintInBounds(const struct MechRect *unit, int mapWidth, int mapHeight)
{
    return unit->x >= 0 && unit->y >= 0 && unit->x + unit->width <= mapWidth
        && unit->y + unit->height <= mapHeight;
}

/* Whether the whole footprint can stand there. `grid->occupied` must not report
 * the moving unit itself. */
int Mech_FootprintFits(const struct MechGrid *grid, const struct MechRect *unit)
{
    int x, y;

    if (!Mech_FootprintInBounds(unit, grid->width, grid->height))
        return 0;
    for (y = unit->y; y < unit->y + unit->height; y++)
        for (x = unit->x; x < unit->x + unit->width; x++)
            if (!grid->passable(grid->ctx, x, y) || grid->occupied(grid->ctx, x, y))
                return 0;
    return 1;
}

/* Spread `id` from the anchor over the footprint of a row-pointer unit map. A
 * unit that is not on the map at its anchor (hidden, in fog) stays off it, and
 * a tile already holding someone is left alone. */
void Mech_StampFootprint(uint8_t *const *map, int mapWidth, int mapHeight, const struct MechRect *unit,
                         uint8_t id)
{
    int x, y;

    if (unit->x < 0 || unit->y < 0 || unit->x >= mapWidth || unit->y >= mapHeight
        || map[unit->y][unit->x] != id)
        return;
    for (y = unit->y; y < unit->y + unit->height && y < mapHeight; y++)
        for (x = unit->x; x < unit->x + unit->width && x < mapWidth; x++)
            if (!map[y][x])
                map[y][x] = id;
}

/* The covered tile closest (in steps) to (fromX, fromY). */
void Mech_FootprintNearest(const struct MechRect *unit, int fromX, int fromY, int *x, int *y)
{
    const int right = unit->x + unit->width - 1, bottom = unit->y + unit->height - 1;

    *x = fromX < unit->x ? unit->x : fromX > right ? right : fromX;
    *y = fromY < unit->y ? unit->y : fromY > bottom ? bottom : fromY;
}

static int Gap(int a, int aSize, int b, int bSize)
{
    if (b > a + aSize - 1)
        return b - (a + aSize - 1);
    if (a > b + bSize - 1)
        return a - (b + bSize - 1);
    return 0;
}

/* Distance between the closest tiles of two footprints. */
int Mech_FootprintDistance(const struct MechRect *a, const struct MechRect *b)
{
    return Gap(a->x, a->width, b->x, b->width) + Gap(a->y, a->height, b->y, b->height);
}

/* A closest pair of tiles of two footprints: their distance is the footprint distance. */
void Mech_FootprintClosest(const struct MechRect *a, const struct MechRect *b, int *ax, int *ay,
                           int *bx, int *by)
{
    Mech_FootprintNearest(b, a->x, a->y, bx, by);
    Mech_FootprintNearest(a, *bx, *by, ax, ay);
    Mech_FootprintNearest(b, *ax, *ay, bx, by);
}

/* `list` holds `count` records of `stride` bytes: x, y, unit id, extra. */
int Mech_HasTarget(const uint8_t *list, int stride, int count, int unitId, int extra)
{
    int i;

    for (i = 0; i < count; i++, list += stride)
        if (list[2] == (uint8_t)unitId && list[3] == (uint8_t)extra)
            return 1;
    return 0;
}

#ifdef MECH_GBA

/* The footprint of `unit` if it stood at (x, y). Returns 1 if it is multi-tile. */
static int UnitRectAt(const struct Unit *unit, int x, int y, struct MechRect *rect)
{
    int width = 1, height = 1, multi = 0;

    if (unit && unit->pCharacterData && unit->pClassData)
        multi = Mech_Footprint(MECH_CONFIG, unit->pCharacterData[4], unit->pClassData[4], &width, &height);
    rect->x = x;
    rect->y = y;
    rect->width = width;
    rect->height = height;
    return multi;
}

static int UnitRect(const struct Unit *unit, struct MechRect *rect)
{
    return UnitRectAt(unit, unit ? unit->xPos : 0, unit ? unit->yPos : 0, rect);
}

/* ---- the unit map ------------------------------------------------------------ */

/* Replaces RefreshEntityBmMaps (0x0801A1F4): footprints are stamped before the
 * mines look for units. */
void Hook_RefreshEntityBmMaps(void)
{
    int id;

    BmMapFill(gBmMapUnit, 0);
    BmMapFill(gBmMapHidden, 0);
    BmMapFill(gBmMapFog, !gChapterVisionRange);
    RefreshTorchlightsOnBmMap();
    RefreshUnitsOnBmMap();
    if (gBmMapUnit)
        for (id = 1; id < 0xC0; id++) {
            const struct Unit *unit = GetUnit(id);
            struct MechRect rect;

            if (unit && unit->pCharacterData && UnitRect(unit, &rect))
                Mech_StampFootprint(gBmMapUnit, gMapWidth, gMapHeight, &rect, (uint8_t)id);
        }
    RefreshMinesOnBmMap();
}

/* ---- movement ---------------------------------------------------------------- */

struct Mover { int unitId; };

static int MoverPassable(void *ctx, int x, int y)
{
    (void)ctx;
    return gWorkingTerrainMoveCosts[gBmMapTerrain[y][x]] > 0;
}

/* Like the flood itself, unit id 0 means "ignore units". */
static int MoverBlocked(void *ctx, int x, int y)
{
    const int unitId = ((const struct Mover *)ctx)->unitId;

    return unitId && gBmMapUnit[y][x] && gBmMapUnit[y][x] != unitId;
}

/* Set every anchor where the footprint does not fit to `value`. A cost of 0
 * can never be improved, so the flood does not enter it. */
static void MarkBlockedAnchors(const struct MechGrid *grid, struct MechRect rect, int originX, int originY,
                               u8 from, u8 value)
{
    int x, y;

    for (y = 0; y < grid->height; y++)
        for (x = 0; x < grid->width; x++) {
            rect.x = x;
            rect.y = y;
            if ((x != originX || y != originY) && gWorkingBmMap[y][x] == from
                && !Mech_FootprintFits(grid, &rect))
                gWorkingBmMap[y][x] = value;
        }
}

/* Replaces GenerateMovementMap (0x0801A4EC). */
void Hook_GenerateMovementMap(int x, int y, int movement, int unitId)
{
    volatile struct MovMapFillState *state = &gMovMapFillState;
    const struct Unit *unit;
    struct MechRect rect;
    struct MechGrid grid;
    struct Mover mover;
    int multi;

    state->dst = gMovMapFillStPool1;
    state->src = gMovMapFillStPool2;
    state->movement = movement;
    state->hasUnit = unitId != 0;
    if (unitId)
        state->unitId = unitId;
    state->maxMovementValue = 120;
    BmMapFill(gWorkingBmMap, -1);
    state->dst->xPos = x;
    state->dst->yPos = y;
    state->dst->connexion = 5;
    state->dst->leastMoveCost = 0;
    gWorkingBmMap[y][x] = 0;
    state->dst++;
    state->dst->connexion = 4;

    /* The AI floods from the active unit without naming it. */
    unit = unitId ? GetUnit(unitId) : gActiveUnit;
    multi = unit && (unitId || (unit->pCharacterData && unit->xPos == x && unit->yPos == y))
        && UnitRect(unit, &rect);
    if (!multi) {
        CallARM_FillMovementMap();
        return;
    }
    mover.unitId = unitId & 0xFF; /* red ids arrive sign-extended */
    grid.width = gMapWidth;
    grid.height = gMapHeight;
    grid.passable = MoverPassable;
    grid.occupied = MoverBlocked;
    grid.ctx = &mover;
    MarkBlockedAnchors(&grid, rect, x, y, 0xFF, 0);
    CallARM_FillMovementMap();
    MarkBlockedAnchors(&grid, rect, x, y, 0, 0xFF);
}

/* ---- targets and battle range ------------------------------------------------ */

/* Replaces AddTarget (0x0804F8BC). A multi-tile unit is listed once, never for
 * itself, with the cursor on its tile nearest to whoever is targeting. */
void Hook_AddTarget(int x, int y, int unitId, int extra)
{
    const struct Unit *unit = (unitId & 0xFF) ? GetUnit(unitId & 0xFF) : 0;
    struct SelectTarget *entry;
    struct MechRect rect;

    if (unit && unit->pCharacterData && unit->xPos == x && unit->yPos == y && UnitRect(unit, &rect)) {
        if ((gSubjectUnit && gSubjectUnit->index == unit->index)
            || Mech_HasTarget((const uint8_t *)gSelectTargetList, sizeof(struct SelectTarget),
                              gSelectTargetCount, unitId, extra))
            return;
        Mech_FootprintNearest(&rect, gSelectTargetRoot.x, gSelectTargetRoot.y, &x, &y);
    }
    entry = &gSelectTargetList[gSelectTargetCount];
    entry->x = x;
    entry->y = y;
    entry->uid = unitId;
    entry->extra = extra;
    gSelectTargetCount++;
}

/* A multi-tile pair can have tiles in the range ring while the closest ones are
 * inside the minimum range: drop those targets. */
static void DropTooClose(const struct Unit *subject, int minRange)
{
    struct MechRect attacker, target;
    const int multi = UnitRect(subject, &attacker);
    int i, kept = 0;

    for (i = 0; i < gSelectTargetCount; i++) {
        const int id = (uint8_t)gSelectTargetList[i].uid;

        if (id && (UnitRect(GetUnit(id), &target) || multi)
            && Mech_FootprintDistance(&attacker, &target) < minRange)
            continue;
        gSelectTargetList[kept++] = gSelectTargetList[i];
    }
    gSelectTargetCount = kept;
}

/* Replaces MakeTargetListForWeapon (0x080251B4). */
void Hook_MakeTargetListForWeapon(struct Unit *unit, int item)
{
    const int x = unit->xPos, y = unit->yPos;
    struct MechRect rect;

    gSubjectUnit = unit;
    InitTargets(x, y);
    BmMapFill(gBmMapRange, 0);
    if (UnitRect(unit, &rect)) {
        /* Range is measured from the whole footprint, not the anchor. */
        const int minRange = GetItemMinRange(item), maxRange = GetItemMaxRange(item);
        struct MechRect tile;
        int tx, ty;

        tile.width = tile.height = 1;
        for (ty = 0; ty < gMapHeight; ty++)
            for (tx = 0; tx < gMapWidth; tx++) {
                int distance;

                tile.x = tx;
                tile.y = ty;
                distance = Mech_FootprintDistance(&rect, &tile);
                if (distance >= minRange && distance <= maxRange)
                    gBmMapRange[ty][tx] = 1;
            }
    } else {
        MapAddInBoundedRange(x, y, GetItemMinRange(item), GetItemMaxRange(item));
    }
    ForEachUnitInRange(AddUnitToTargetListIfNotAllied);
    DropTooClose(unit, GetItemMinRange(item));
    TryAddTrapsToTargetList();
}

/* Called from both BattleGenerate*Internal functions in place of their inline
 * anchor-to-anchor distance. The battle animation and terrain bonuses read the
 * positions again, so the battle copies of the units move to their closest
 * tiles. The units themselves stay on their anchors. */
void Hook_BattleRange(void)
{
    struct Unit *actorUnit = &gBattleActor->unit, *targetUnit = &gBattleTarget->unit;
    struct MechRect actor, target;
    int ax, ay, bx, by;

    UnitRect(actorUnit, &actor);
    UnitRect(targetUnit, &target);
    Mech_FootprintClosest(&actor, &target, &ax, &ay, &bx, &by);
    actorUnit->xPos = ax;
    actorUnit->yPos = ay;
    targetUnit->xPos = bx;
    targetUnit->yPos = by;
    gBattleRange = Mech_FootprintDistance(&actor, &target);
}

#endif /* MECH_GBA */
