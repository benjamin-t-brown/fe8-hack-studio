// Tier 2 QoL/UI hooks for the FE8 US ROM.
//
// Compiled once by tools/gen_fe8_features.py into tools/fe8_features_blob.py;
// build_rom.py only needs that blob. Struct layouts come from the
// super-sacred-stones decomp headers, addresses from the FE8U symbol list.
// No .data/.bss and no libgcc (no division, no jump tables).
#include "global.h"
#include "proc.h"
#include "bm.h"
#include "bmunit.h"
#include "bmmap.h"
#include "bmidoten.h"
#include "bmreliance.h"
#include "bmbattle.h"
#include "bmudisp.h"
#include "hardware.h"
#include "statscreen.h"
#include "playerphase.h"
#include "ekrbattle.h"
#include "mapanim.h"
#include "event.h"
#include "popup.h"
#include "ctc.h"
#include "soundwrapper.h"
#include "fontgrp.h"
#include "cgtext.h"
#include "scene.h"
#include "uimenu.h"
#include "constants/songs.h"

extern struct ProcCmd sProcScr_MoveLimitView[], ProcScr_GameOverScreen[];
extern struct ProcCmd gProcScr_YesNoChoice[], gProcScr_TalkChoice[];
extern int sSupportMaxExpLookup[];
extern struct Font gDefaultFont;
extern struct Font *gActiveFont;

#define FEATURE_DANGER_ZONE 1
#define FEATURE_SUPPORT_HEARTS 2
#define FEATURE_PHASE_SKIP 4
#define FEATURE_HP_BARS 8
#define FEATURE_GROWTHS 16
#define FEATURE_MAP_BATTLE_STATS 32

// Patched by build_rom.py with the enabled features.
__attribute__((section(".rodata.mask"), used)) const volatile u32 gFeatureMask = 0;

// The game's static EWRAM ends at gLoadUnitBuffer (0x0203EFB8), a scratch buffer
// that grows upwards (event unit definitions, palette backups). The last bytes of
// EWRAM are far above anything it holds.
#define STATE ((struct State *)0x0203FF80)
#define STATE_MAGIC 0x51A7E008
#define MAX_HEARTS 16
#define HEART_FRAMES 96
#define SKIP_EXTRA_TICKS 7

struct State {
    u32 magic;
    u8 dangerOn;
    u8 growthOn;
    u8 skipMode;      // 0, 1 (CPU phase) or 2 (one battle)
    u8 skipDead;      // dead blue units when the skip started
    u8 heartCount;
    u8 heartChapter;
    u16 heartTurn;
    u32 skipTicks;    // extra logic ticks run (for tests)
    u32 heartsShown;  // for tests
    struct { u8 unit, age; } hearts[MAX_HEARTS];
    u8 extraTick;     // this logic tick is never shown
    u8 tilesLoaded;   // overlay tiles uploaded for this frame
};

// 16 tiles in the middle of the map sprite sheet (tiles 0x80-0x17F), laid out
// as a 4x4 block so they cover only the four 16x16 sprite slots 0x2C-0x2F. The
// game fills that sheet with 16x32 sprites from slot 0 up and 16x16 sprites from
// slot 0x3F down, and re-copies it from gSMSGfxBuffer, so the tiles go into VRAM
// and the three animation buffers.
#define OBJ_TILE 0x10C
#define SHEET_OFFSET ((OBJ_TILE - 0x80) * 32)
#define TILE_IN_BLOCK(k) ((((k) >> 2) * 32) + ((k) & 3)) // tiles from OBJ_TILE
#define FIRST_SLOT 0x2C
#define END_SLOT 0x30
#define TILE_BAR_LEFT 0   // 7 fill levels
#define TILE_BAR_RIGHT 7  // 7 fill levels
#define TILE_HEART 14
#define TILE_DROP 15
#define BAR_PALETTE 0xD                // enemy unit palette: green, dim, outline
#define HEART_PALETTE 0xB              // its colors 6 and up are unused
#define OBJ_WORDS ((vu32 *)(0x06010000 + OBJ_TILE * 32))

extern u8 gSMSGfxBuffer[3][0x2000];
extern int gSMS16xGfxIndexCounter, gSMS32xGfxIndexCounter;

static struct State *State(void)
{
    struct State *st = STATE;
    if (st->magic != STATE_MAGIC) {
        u32 *word = (u32 *)st;
        for (unsigned i = 0; i < sizeof(*st) / 4; i++)
            word[i] = 0;
        st->magic = STATE_MAGIC;
    }
    return st;
}

static void Sound(int song)
{
    PlaySoundEffect(song);
}

// ---- dangerZone -------------------------------------------------------------

void DangerIdle(ProcPtr proc)
{
    struct State *st = State();
    const u16 keys = gKeyStatusPtr->newKeys;

    // Everything that leaves the idle map (menus, unit selection, trade, stat
    // screen, minimap) starts with one of these, so the overlay is gone first.
    if (st->dangerOn && (keys & (A_BUTTON | R_BUTTON | START_BUTTON)))
        HideMoveRangeGraphics();

    if (keys & SELECT_BUTTON) {
        st->dangerOn ^= 1;
        if (!st->dangerOn)
            HideMoveRangeGraphics();
        Sound(st->dangerOn ? SONG_SE_SYS_WINDOW_SELECT1 : SONG_SE_SYS_WINDOW_CANSEL1);
    }

    PlayerPhase_MainIdle(proc);

    if (!st->dangerOn || ((struct Proc *)proc)->proc_idleCb != (ProcFunc)DangerIdle ||
        ((struct Proc *)proc)->proc_lockCnt || EventEngineExists() ||
        Proc_Find(sProcScr_MoveLimitView))
        return;

    GenerateDangerZoneRange(FALSE);
    BmMapFill(gBmMapMovement, -1);
    DisplayMoveRangeGraphics(3); // red squares only, as movement is all -1
}

// ---- supportHearts ----------------------------------------------------------

void GainSupportExp(struct Unit *unit, int num)
{
    const struct SupportData *data = unit->pCharacterData->pSupportData;
    if (!data)
        return;

    int gain = data->supportExpGrowth[num];
    const int current = unit->supports[num];
    const int max = sSupportMaxExpLookup[GetUnitSupportLevel(unit, num)];
    if (current + gain > max)
        gain = max - current;
    unit->supports[num] = current + gain;
    gPlaySt.chapterTotalSupportGain += gain;

    if (gain <= 0)
        return;

    struct State *st = State();
    if (st->heartChapter != (u8)gPlaySt.chapterIndex || st->heartTurn != gPlaySt.chapterTurnNumber) {
        st->heartCount = 0;
        st->heartChapter = gPlaySt.chapterIndex;
        st->heartTurn = gPlaySt.chapterTurnNumber;
    }
    for (int i = 0; i < st->heartCount; i++)
        if (st->hearts[i].unit == (u8)unit->index)
            return;
    if (st->heartCount < MAX_HEARTS) {
        st->hearts[st->heartCount].unit = unit->index;
        st->hearts[st->heartCount].age = 0;
        st->heartCount++;
    }
}

// ---- map overlay sprites (supportHearts, mapHpBars) -------------------------

// A bar tile: 2 pixels tall, no black outline — `fill` of 6 pixels (green over dim background).
static u32 BarRow(int right, int fill)
{
    u32 out = 0;
    const int first = right ? 0 : 2;
    for (int x = first; x < first + 6; x++) {
        u32 color = (x - first < fill) ? 11 : 13;
        out |= color << (x * 4);
    }
    return out;
}

static u32 HeartRow(int row)
{
    // Colors: 6 outline, 7 pink, 8 glint.
    switch (row) {
    case 0: return 0x00660660;
    case 1: return 0x06776786;
    case 2: return 0x06777776;
    case 3: return 0x00677760;
    case 4: return 0x00067600;
    case 5: return 0x00006000;
    }
    return 0;
}

static u32 DropRow(int row)
{
    if (row == 0 || row == 4)
        return 0x000FFF00;
    if (row > 0 && row < 4)
        return 0x00FCCCF0;
    return 0;
}

static void Upload(int index, u32 value)
{
    const int word = TILE_IN_BLOCK(index >> 3) * 8 + (index & 7);
    if (OBJ_WORDS[word] != value)
        OBJ_WORDS[word] = value;
    for (int frame = 0; frame < 3; frame++) {
        u32 *sheet = (u32 *)(gSMSGfxBuffer[frame] + SHEET_OFFSET);
        if (sheet[word] != value)
            sheet[word] = value;
    }
}

static void LoadTiles(void)
{
    int word = 0;
    for (int side = 0; side < 2; side++)
        for (int fill = 0; fill < 7; fill++)
            for (int row = 0; row < 8; row++)
                Upload(word++, row < 2 ? BarRow(side, fill) : 0);
    for (int row = 0; row < 8; row++)
        Upload(word++, HeartRow(row));
    for (int row = 0; row < 8; row++)
        Upload(word++, DropRow(row));
}

static void PutTile(int x, int y, int tile, int palette)
{
    if (x < -8 || x > 240 || y < -8 || y > 160)
        return;
    // Uploaded only on frames that draw something, so the tiles stay untouched otherwise.
    if (!State()->tilesLoaded) {
        LoadTiles();
        State()->tilesLoaded = 1;
    }
    CallARM_PushToSecondaryOAM((x + 0x200) & 0x1FF, (y + 0x100) & 0xFF, gObject_8x8,
                               OBJ_TILE + TILE_IN_BLOCK(tile) + palette * 0x1000 + 2 * 0x400);
}

static void PutHpBars(void)
{
    for (int i = 1; i < 0xC0; i++) {
        struct Unit *unit = GetUnit(i);
        if (!UNIT_IS_VALID(unit) || (unit->state & (US_HIDDEN | US_DEAD | US_NOT_DEPLOYED | US_BIT9)) ||
            !unit->pMapSpriteHandle || GetUnitSpriteHideFlag(unit))
            continue;

        const int x = unit->xPos * 16 - gBmSt.camera.x;
        const int y = unit->yPos * 16 - gBmSt.camera.y;
        if (x < -16 || x > 240 || y < -16 || y > 160)
            continue;

        if ((unit->index & 0x80) && (unit->state & US_DROP_ITEM))
            PutTile(x + 10, y - 1, TILE_DROP, BAR_PALETTE);

        const int max = GetUnitMaxHp(unit);
        const int cur = GetUnitCurrentHp(unit);
        if (cur <= 0 || cur >= max)
            continue;
        int width = 1;
        while (width < 11 && (width + 1) * max <= cur * 12)
            width++;
        const int left = width > 6 ? 6 : width;
        PutTile(x, y + 14, TILE_BAR_LEFT + left, BAR_PALETTE);
        PutTile(x + 8, y + 14, TILE_BAR_RIGHT + width - left, BAR_PALETTE);
    }
}

static void PutHearts(struct State *st)
{
    if (!st->heartCount)
        return;
    if (st->heartChapter != (u8)gPlaySt.chapterIndex || st->heartTurn != gPlaySt.chapterTurnNumber) {
        st->heartCount = 0;
        return;
    }
    // Wait for the phase banner: hearts age once the player can see the map.
    struct Proc *player = Proc_Find(gProcScr_PlayerPhase);
    if (!player || !player->proc_idleCb || player->proc_lockCnt || EventEngineExists())
        return;

    gPaletteBuffer[0x100 + HEART_PALETTE * 16 + 6] = 0x1C4A;
    gPaletteBuffer[0x100 + HEART_PALETTE * 16 + 7] = 0x499F;
    gPaletteBuffer[0x100 + HEART_PALETTE * 16 + 8] = 0x6B5F;
    EnablePaletteSync();

    int kept = 0;
    for (int i = 0; i < st->heartCount; i++) {
        struct Unit *unit = GetUnit(st->hearts[i].unit);
        const int age = st->hearts[i].age;
        if (!UNIT_IS_VALID(unit) || (unit->state & (US_HIDDEN | US_DEAD)) || age >= HEART_FRAMES)
            continue;
        if (age == 0)
            st->heartsShown++;
        // Float up 12 px and flicker out over the last frames.
        if (age < HEART_FRAMES - 20 || (age & 2))
            PutTile(unit->xPos * 16 - gBmSt.camera.x + 4 + ((age >> 4) & 1),
                    unit->yPos * 16 - gBmSt.camera.y - 2 - (age >> 3), TILE_HEART, HEART_PALETTE);
        st->hearts[kept].unit = st->hearts[i].unit;
        st->hearts[kept].age = age + 1;
        kept++;
    }
    st->heartCount = kept;
}

void MapSprites(void)
{
    const u32 mask = gFeatureMask;
    struct State *st = State();
    if ((mask & FEATURE_PHASE_SKIP) && st->extraTick)
        return; // sprites of skipped ticks are discarded: don't build them
    // With an unusually large number of sprite types the sheet has no room.
    if (gBmMapSize.x > 0 && gSMS32xGfxIndexCounter <= FIRST_SLOT &&
        gSMS16xGfxIndexCounter >= END_SLOT - 1) {
        st->tilesLoaded = 0;
        // Pushed before the unit sprites, so these are drawn on top of them.
        if (mask & FEATURE_SUPPORT_HEARTS)
            PutHearts(st);
        if (mask & FEATURE_HP_BARS)
            PutHpBars();
    }
    PutUnitSpritesOam();
}

// ---- enemyPhaseSkip ---------------------------------------------------------

static int DeadBlueUnits(void)
{
    int dead = 0;
    for (int i = 1; i < 0x40; i++) {
        struct Unit *unit = GetUnit(i);
        if (UNIT_IS_VALID(unit) && ((unit->state & US_DEAD) || unit->curHP <= 0))
            dead++;
    }
    return dead;
}

static int InBattle(void)
{
    return Proc_Find(gProc_ekrBattle) || Proc_Find(gProc_ekrBattleDeamon) ||
           Proc_Find(ProcScr_MapAnimBattle) || Proc_Find(ProcScr_MapAnimEventBattle);
}

static int BlueUnitDying(struct BattleUnit *bu)
{
    return bu->unit.pCharacterData && !(bu->unit.index & 0xC0) && bu->unit.curHP <= 0;
}

// Game Over, dialogue, events, popups and a blue death always stop a skip.
static int SkipBlocked(void)
{
    if (!Proc_Find(gProc_BMapMain) || Proc_Find(ProcScr_GameOverScreen))
        return 1;
    if (EventEngineExists() || BattleEventEngineExists() || IsTalkActive() ||
        Proc_Find(gProcScr_BoxDialogue) || Proc_Find(ProcScr_BrownTextBox) ||
        Proc_Find(gProcScr_YesNoChoice) || Proc_Find(gProcScr_TalkChoice) ||
        Proc_Find(ProcScr_Popup) || CgTextExists())
        return 1;
    return InBattle() && (BlueUnitDying(&gBattleActor) || BlueUnitDying(&gBattleTarget));
}

static int SkipActive(struct State *st)
{
    if (!st->skipMode || gPlaySt.faction == FACTION_BLUE || SkipBlocked() ||
        DeadBlueUnits() > st->skipDead)
        return 0;
    return st->skipMode == 2 ? InBattle() : 1;
}

static void RunProcs(void)
{
    ClearSprites();
    Proc_Run(gProcTreeRootArray[1]);
    if (GetGameLock() == 0)
        Proc_Run(gProcTreeRootArray[2]);
    Proc_Run(gProcTreeRootArray[3]);
    Proc_Run(gProcTreeRootArray[5]);
    PushSpriteLayerObjects(0);
    Proc_Run(gProcTreeRootArray[4]);
    PushSpriteLayerObjects(13);
}

// The main routines a skip can speed up: the map loop and the two loops that
// replace it during full-animation battles. gMainCallback holds the vanilla
// address of whichever one is current.
static int RoutineIs(void (*routine)(void))
{
    return (((u32)gMainCallback ^ (u32)routine) & ~1u) == 0;
}

static int KnownRoutine(void)
{
    return RoutineIs(OnMain) || RoutineIs(InBattleMainRoutine) || RoutineIs(MainUpdate_8055C68);
}

// One logic tick of the current routine: its vanilla body without the key
// update and the vblank wait.
static void Tick(void)
{
    if (RoutineIs(InBattleMainRoutine)) {
        if (gEkrDebugUnk1 == 0 || gEkrDebugUnk2 == 1)
            MainUpdateEkrBattle();
        if (gEkrBattleEndFlag == 1 || gEkrBattleEndFlag == 2) {
            if (gEkrDebugModeMaybe == 0) {
                Proc_End(gpProcEkrBattle);
                EkrMainEndExec();
            } else if (gEkrBattleEndFlag == 2) {
                Proc_End(gpProcEkrBattle);
                EndEkrGauge();
            }
        }
    } else if (RoutineIs(MainUpdate_8055C68)) { // battle fade in and out
        ClearSprites();
        Proc_Run(gProcTreeRootArray[1]);
        if (GetGameLock() == 0)
            Proc_Run(gProcTreeRootArray[2]);
        Proc_Run(gProcTreeRootArray[3]);
        Proc_Run(gProcTreeRootArray[5]);
        PushSpriteLayerObjects(0);
        Proc_Run(gProcTreeRootArray[4]);
        AnimUpdateAll();
        BattleAIS_ExecCommands();
        PushSpriteLayerObjects(13);
    } else {
        RunProcs();
    }
}

// Replaces all three routines: a skip runs extra game logic ticks in one frame.
void MainLoop(void)
{
    UpdateKeyStatus(gKeyStatusPtr);
    struct State *st = State();

    if ((gKeyStatusPtr->newKeys & START_BUTTON) && !st->skipMode &&
        gPlaySt.faction != FACTION_BLUE && !SkipBlocked()) {
        // One battle if one is running, else the rest of the Enemy/NPC phase.
        st->skipMode = InBattle() ? 2 : 1;
        st->skipDead = DeadBlueUnits();
        gKeyStatusPtr->newKeys &= ~START_BUTTON;
    }

    for (int i = 0; i < SKIP_EXTRA_TICKS && st->skipMode; i++) {
        if (!SkipActive(st)) {
            st->skipMode = 0;
            break;
        }
        if (!KnownRoutine())
            break;
        st->extraTick = 1;
        Tick();
        st->extraTick = 0;
        FlushTiles(); // keep the VRAM transfer queue from overflowing
        st->skipTicks++;
        gKeyStatusPtr->newKeys = 0;
        gKeyStatusPtr->repeatedKeys = 0;
        gKeyStatusPtr->newKeys2 = 0;
    }

    if (KnownRoutine())
        Tick();
    gBmSt.main_loop_ended = 1;
    gBmSt.prevVCount = REG_VCOUNT;
    VBlankIntrWait();
}

// ---- growthDisplay ----------------------------------------------------------

// Growths are drawn into text tiles the stat screen has already allocated for the
// item and support lines, which page 0 never shows. Allocating new digit glyphs
// instead would run the font past its area into the halo graphics.
static void PutGrowth(u16 *tm, int textId, int growth)
{
    struct Text *text = &gStatScreen.text[textId];
    ClearText(text);
    // Green: 60% and up, blue: 30% and up, white below.
    const int color = growth >= 60 ? TEXT_COLOR_SYSTEM_GREEN
                    : growth >= 30 ? TEXT_COLOR_SYSTEM_BLUE : TEXT_COLOR_SYSTEM_WHITE;
    // x is the units digit; the other digits go left of it.
    Text_InsertDrawNumberOrBlank(text, 16, color, growth);
    Text_InsertDrawString(text, 24, color, "%");
    // Only four of the text's tiles: the rest would cover the next column.
    int tile = gDefaultFont.tileref + (text->db_id * text->tile_width + text->chr_position) * 2;
    for (int i = 0; i < 4; i++) {
        tm[i] = tile++;
        tm[i + 32] = tile++;
    }
}

void GrowthPage0(void)
{
    DisplayPage0();
    if (!State()->growthOn)
        return;

    const struct CharacterData *who = gStatScreen.unit->pCharacterData;
    const u8 growths[6] = { who->growthPow, who->growthSkl, who->growthSpd,
                            who->growthLck, who->growthDef, who->growthRes };
    static const u8 texts[6] = {
        STATSCREEN_TEXT_ITEM0, STATSCREEN_TEXT_ITEM1, STATSCREEN_TEXT_ITEM2,
        STATSCREEN_TEXT_ITEM3, STATSCREEN_TEXT_ITEM4, STATSCREEN_TEXT_SUPPORT0,
    };
    for (int i = 0; i < 6; i++) {
        const int y = 1 + 2 * i;
        for (int x = 4; x < 9; x++) {
            gUiTmScratchA[y * 32 + x] = 0;
            gUiTmScratchA[(y + 1) * 32 + x] = 0;
        }
        for (int x = 3; x < 9; x++)
            gUiTmScratchC[(y + 1) * 32 + x] = 0; // stat bar
        PutGrowth(gUiTmScratchA + y * 32 + 4, texts[i], growths[i]);
    }

    // HP growth replaces "current/max" on the left panel.
    for (int x = 3; x < 9; x++) {
        gBG0TilemapBuffer[17 * 32 + x] = 0;
        gBG0TilemapBuffer[18 * 32 + x] = 0;
    }
    PutGrowth(gBG0TilemapBuffer + 17 * 32 + 4, STATSCREEN_TEXT_SUPPORT1, who->growthHP);
    BG_EnableSyncByMask(1);
}

// The item and support pages draw over their texts without clearing them.
void GrowthPage1(void)
{
    for (int i = STATSCREEN_TEXT_ITEM0; i <= STATSCREEN_TEXT_ITEM4; i++)
        ClearText(&gStatScreen.text[i]);
    DisplayPage1();
}

void GrowthPage2(void)
{
    ClearText(&gStatScreen.text[STATSCREEN_TEXT_SUPPORT0]);
    ClearText(&gStatScreen.text[STATSCREEN_TEXT_SUPPORT1]);
    DisplayPage2();
}

void GrowthIdle(struct Proc *proc)
{
    if ((gKeyStatusPtr->newKeys & SELECT_BUTTON) && gStatScreen.page == 0) {
        State()->growthOn ^= 1;
        Sound(SONG_SE_SYS_WINDOW_SELECT1);
        DisplayLeftPanel();
        DisplayPage(0);
        TileMap_CopyRect(gUiTmScratchA, gBG0TilemapBuffer + 2 * 32 + 12, 18, 18);
        TileMap_CopyRect(gUiTmScratchC, gBG2TilemapBuffer + 2 * 32 + 12, 18, 18);
        BG_EnableSyncByMask(1 | 2 | 4);
        return;
    }
    // Leaving page 0: restore current/max HP (GrowthPage0 redraws the growth on return).
    if (State()->growthOn && gStatScreen.page == 0 && !(gKeyStatusPtr->newKeys & B_BUTTON) &&
        (gKeyStatusPtr->repeatedKeys & (DPAD_LEFT | DPAD_RIGHT))) {
        DisplayLeftPanel();
        BG_EnableSyncByMask(1);
    }
    StatScreen_OnIdle(proc);
}

// ---- mapBattleStats ---------------------------------------------------------

// Each combatant gets a STATS_WIDTH x 2 tile panel on BG0 next to its HP box:
// "DMG nn  HIT nn" over "CRT nn  SPD nn". The tiles come out of the text font
// (released by MapAnim_Cleanup like the unit names), and the box's own end
// callback clears BG0/BG1, so nothing is left behind.
#define STATS_WIDTH 10
#define HP_BOX_HEIGHT 5
#define GLYPH_DASH 10
#define NO_VALUE -1
// Colors of the faction palette the HP box loaded. Color 1 is avoided: the box's
// scanline gradient rewrites it.
#define STATS_BACK 14
#define STATS_EDGE 4
#define STATS_LABEL 9
#define STATS_VALUE 2

enum { G_D = 11, G_M, G_G, G_H, G_I, G_T, G_C, G_R, G_S, G_P };

// 5x7 glyphs, bit 4 is the leftmost pixel.
static const u8 sStatsGlyphs[][7] = {
    { 14, 17, 19, 21, 25, 17, 14 }, { 4, 12, 4, 4, 4, 4, 14 },      // 0 1
    { 14, 17, 1, 2, 4, 8, 31 },     { 30, 1, 1, 14, 1, 1, 30 },     // 2 3
    { 2, 6, 10, 18, 31, 2, 2 },     { 31, 16, 30, 1, 1, 17, 14 },   // 4 5
    { 6, 8, 16, 30, 17, 17, 14 },   { 31, 1, 2, 4, 8, 8, 8 },       // 6 7
    { 14, 17, 17, 14, 17, 17, 14 }, { 14, 17, 17, 15, 1, 2, 12 },   // 8 9
    { 0, 0, 0, 14, 0, 0, 0 },                                       // -
    { 30, 17, 17, 17, 17, 17, 30 }, { 17, 27, 21, 21, 17, 17, 17 }, // D M
    { 14, 17, 16, 23, 17, 17, 15 }, { 17, 17, 17, 31, 17, 17, 17 }, // G H
    { 14, 4, 4, 4, 4, 4, 14 },      { 31, 4, 4, 4, 4, 4, 4 },       // I T
    { 14, 17, 16, 16, 16, 17, 14 }, { 30, 17, 17, 30, 20, 18, 17 }, // C R
    { 15, 16, 16, 14, 1, 1, 30 },   { 30, 17, 17, 30, 16, 16, 16 }, // S P
};

static void StatsPixel(vu32 *tiles, int x, int y, u32 color)
{
    vu32 *word = tiles + ((y >> 3) * STATS_WIDTH + (x >> 3)) * 8 + (y & 7);
    const int shift = (x & 7) * 4;
    *word = (*word & ~(0xFu << shift)) | (color << shift);
}

static void StatsGlyph(vu32 *tiles, int x, int line, int glyph, u32 color)
{
    for (int row = 0; row < 7; row++)
        for (int column = 0; column < 5; column++)
            if (sStatsGlyphs[glyph][row] & (16 >> column))
                StatsPixel(tiles, x + column, line * 8 + row, color);
}

// A three letter label and a right-aligned value of up to three digits ("--").
static void StatsField(vu32 *tiles, int x, int line, u32 label, int value)
{
    for (int i = 0; i < 3; i++)
        StatsGlyph(tiles, x + i * 6, line, (label >> (8 * i)) & 0xFF, STATS_LABEL);

    if (value < 0) {
        StatsGlyph(tiles, x + 24, line, GLYPH_DASH, STATS_VALUE);
        StatsGlyph(tiles, x + 30, line, GLYPH_DASH, STATS_VALUE);
        return;
    }
    if (value > 999)
        value = 999;
    int at = x + 30;
    do {
        int tens = 0;
        while (value >= 10) {
            value -= 10;
            tens++;
        }
        StatsGlyph(tiles, at, line, value, STATS_VALUE);
        value = tens;
        at -= 6;
    } while (value);
}

#define LABEL(a, b, c) ((a) | (b) << 8 | (c) << 16)

// Whether a STATS rows tall strip at tile row `y` would cover a combatant.
static int CoversUnit(int y)
{
    for (int i = 0; i < 2; i++) {
        const int top = (gManimSt.actor[i].unit->yPos * 16 - gBmSt.camera.y) >> 3;
        if (y < top + 2 && top < y + 2)
            return 1;
    }
    return 0;
}

// Directly above or below the HP boxes: on screen, and off the units if possible.
static int StatsRow(int boxY)
{
    const int above = boxY - 2;
    const int below = boxY + HP_BOX_HEIGHT;
    const int belowFits = below + 2 <= 20;
    if (above >= 0 && !CoversUnit(above))
        return above;
    if (belowFits && (above < 0 || !CoversUnit(below)))
        return below;
    return above;
}

static void PutStatsPanel(int side, int y)
{
    struct BattleUnit *bu = gManimSt.actor[side].bu;
    struct BattleUnit *foe = gManimSt.actor[1 - side].bu;

    // A defender without a counter attack keeps only its speed.
    const int helpless = bu == &gBattleTarget &&
        (!bu->canCounter || (!bu->weapon && !bu->weaponBroke) || bu->battleEffectiveHitRate == 0xFF);
    int damage = bu->battleAttack - foe->battleDefense;
    if (damage < 0)
        damage = 0;

    struct Text text;
    InitText(&text, STATS_WIDTH * 2); // 2 rows of 20 tiles: 40 tiles of our own
    const int first = (gActiveFont->tileref & 0x3FF) + text.chr_position * 2;
    vu32 *tiles = (vu32 *)((u8 *)gActiveFont->vramDest + text.chr_position * 2 * 32);

    for (int i = 0; i < STATS_WIDTH * 2 * 8; i++)
        tiles[i] = STATS_BACK * 0x11111111u;
    for (int row = 0; row < 16; row++) {
        StatsPixel(tiles, 0, row, STATS_EDGE);
        StatsPixel(tiles, STATS_WIDTH * 8 - 1, row, STATS_EDGE);
    }

    StatsField(tiles, 2, 0, LABEL(G_D, G_M, G_G), helpless ? NO_VALUE : damage);
    StatsField(tiles, 43, 0, LABEL(G_H, G_I, G_T), helpless ? NO_VALUE : bu->battleEffectiveHitRate);
    StatsField(tiles, 2, 1, LABEL(G_C, G_R, G_T), helpless ? NO_VALUE : bu->battleEffectiveCritRate);
    StatsField(tiles, 43, 1, LABEL(G_S, G_P, G_D), bu->battleSpeed);

    // The HP box of actor i uses BG palette 1 + i.
    u16 *map = gBG0TilemapBuffer + y * 32 + gManimSt.actor[side].hp_info_x + 1;
    for (int row = 0; row < 2; row++)
        for (int column = 0; column < STATS_WIDTH; column++)
            map[row * 32 + column] = (first + row * STATS_WIDTH + column) | ((1 + side) << 12);
}

// Replaces ProcMapInfoBox_OnDraw in ProcScr_MapBattleInfoBox, the window that
// MapAnim_InitInfoBox starts.
void MapInfoBoxStats(struct MAInfoFrameProc *proc)
{
    ProcMapInfoBox_OnDraw(proc);

    // Staves, stealing, dancing and single-unit damage have nothing to show.
    if (gManimSt.actorCount != 2 || gManimSt.mapAnimKind != MANIM_KIND_DAMAGE ||
        !(GetItemAttributes(gManimSt.actor[0].bu->weaponBefore) & IA_WEAPON))
        return;

    const int y = StatsRow(gManimSt.actor[0].hp_info_y);
    PutStatsPanel(0, y);
    PutStatsPanel(1, y);
    BG_EnableSyncByMask(1);
}
